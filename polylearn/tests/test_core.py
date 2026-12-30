"""Fast tests: statistics, PPO targets, recipes and the network. No game engine needed."""
import math
import tempfile
import unittest
from pathlib import Path

import numpy as np
import torch

import polylearn  # noqa: F401 - puts the project root on sys.path
from polylearn import ppo
from polylearn.arena import Game, ending
from polylearn.encoding import CHANNELS, SCALARS, Rollout, pad_features
from polylearn.evidence import bradley_terry, evidence, rung_alpha, score_interval
from polylearn.model import fresh, grow, load, masked_log_softmax, save
from polylearn.recipes import PERPETUAL, changes, validate


class Evidence(unittest.TestCase):
    def test_ladder_spends_less_than_its_budget(self):
        total = sum(rung_alpha(k, 0.05) for k in range(1, 100000))
        self.assertLess(total, 0.05)
        self.assertGreater(total, 0.0499)
        self.assertAlmostEqual(rung_alpha(1, 0.05), 0.05 * 6 / math.pi ** 2)

    def test_clear_winner_passes_and_parity_does_not(self):
        self.assertEqual(evidence([1, 1] * 40, 0.01)['status'], 'PASS')
        self.assertEqual(evidence([1, 0] * 200, 0.05)['status'], 'INCONCLUSIVE')
        with self.assertRaises(ValueError):
            evidence([1, 0, 1], 0.05)

    def test_bradley_terry_orders_players_and_fixes_origin(self):
        ledger = [dict(a='g1', b='g0', score_a=30, games=40), dict(a='g2', b='g1', score_a=28, games=40)]
        fit = bradley_terry(ledger, 'g0')
        self.assertEqual(fit['g0'][0], 0.0)
        self.assertGreater(fit['g1'][0], 0)
        self.assertGreater(fit['g2'][0], fit['g1'][0])
        self.assertGreater(fit['g2'][1], 0)

    def test_score_interval(self):
        mean, lo, hi = score_interval([1, 0, 1, 1, 0, 1, 1, 1])
        self.assertAlmostEqual(mean, 0.75)
        self.assertLess(lo, mean)
        self.assertGreater(hi, mean)

    def test_a_perfect_record_still_has_a_range(self):
        mean, lo, hi = score_interval([1] * 12)
        self.assertEqual((mean, hi), (1.0, 1.0))
        self.assertAlmostEqual(lo, 0.757, places=2)
        split = score_interval([1, 0] * 12)                             # every pair splits: no spread, but no certainty
        self.assertLess(split[1], 0.4)


class Targets(unittest.TestCase):
    def rollout(self):
        r = Rollout()
        planes, scalars, features = np.zeros((24, 3, 3), np.float32), np.zeros(SCALARS, np.float32), np.zeros((2, 7), np.int32)
        # game 0, seat 1: three decisions with potentials 0, .5, 1; final potential 2, won.
        for step, potential in enumerate((0.0, 0.5, 1.0)):
            r.add(planes, scalars, features, 0, -0.5, 0.0, potential, 1.0, 0, 1, step)
        r.add(planes, scalars, features, 1, -0.5, 0.0, 0.0, -1.0, 0, 2, 0)  # seat 2: one decision, lost
        return r.finish()

    def test_returns_sum_shaping_and_result(self):
        data = self.rollout()
        finals = {(0, 1): (1.0, 2.0, 1.0), (0, 2): (-1.0, -2.0, -1.0)}   # city leads unchanged
        adv, ret, mc = ppo.targets(data, finals, shaping=0.5, lam=1.0, city_shaping=0.3)
        # Seat 1 first decision: 0.5 * (2 - 0) + 1 = 2.
        self.assertAlmostEqual(mc[0], 2.0)
        self.assertAlmostEqual(mc[2], 0.5 * (2 - 1) + 1)
        self.assertAlmostEqual(mc[3], 0.5 * (-2 - 0) - 1)
        np.testing.assert_allclose(adv, mc)            # zero values and lambda 1: advantage = return
        np.testing.assert_allclose(ret, mc)

    def test_city_shaping_rewards_a_capture(self):
        data = self.rollout()
        finals = {(0, 1): (0.0, 0.0, 3.0), (0, 2): (0.0, 0.0, -1.0)}   # seat 1 gained two cities, no score change
        _, _, mc = ppo.targets(data, finals, shaping=0.0, lam=1.0, city_shaping=0.25)
        self.assertAlmostEqual(mc[0], 0.5)
        self.assertAlmostEqual(mc[3], 0.0)

    def test_prequential(self):
        data = self.rollout()
        _, _, mc = ppo.targets(data, {(0, 1): (1.0, 2.0, 1.0), (0, 2): (-1.0, -2.0, -1.0)})
        stats = ppo.prequential(data, mc)
        self.assertAlmostEqual(stats['value_loss'], float(np.mean(mc ** 2)), places=5)


class Recipes(unittest.TestCase):
    def test_defaults_validate(self):
        c = validate({}, PERPETUAL)
        self.assertEqual(c['games'], PERPETUAL['games'])
        self.assertIsInstance(c['seed'], int)

    def test_rejections(self):
        for bad in (dict(telemetry_games=5), dict(workers=6, cores=6), dict(tribes='1,99'), dict(lr='fast'),
                    dict(persist_optimizer=1), dict(turns=0)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate(bad, PERPETUAL)

    def test_run_changes_refuse_frozen_settings_and_shrinking(self):
        c = validate({}, PERPETUAL)
        self.assertEqual(changes(c, dict(c, bot_difficulty=2, modes='1,2')), {'bot_difficulty': [0, 2], 'modes': [c['modes'], '1,2']})
        for bad in (dict(width=64), dict(seed=c['seed'] + 1), dict(alpha=0.1), dict(blocks=1), dict(vision=False)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                changes(c, dict(c, **bad))
        self.assertEqual(changes(c, dict(c, blocks=c['blocks'] + 1)), {'blocks': [c['blocks'], c['blocks'] + 1]})

    def test_ints_promote_to_floats(self):
        self.assertEqual(validate(dict(temperature=1), PERPETUAL)['temperature'], 1.0)


class Network(unittest.TestCase):
    def batch(self, size, actions=(3, 5)):
        planes = torch.zeros(len(actions), len(CHANNELS), size, size)
        planes[:, 0] = 3
        features = [np.array([[0, -1, -1, -1, -1, -1, -1]] + [[1, k % size, 0, (k + 1) % size, 1, -1, -1] for k in range(n - 1)])
                    for n in actions]
        f, m = pad_features(features)
        return planes, torch.zeros(len(actions), SCALARS), torch.from_numpy(f), torch.from_numpy(m)

    def test_masks_padding_and_handles_any_map_size(self):
        model = fresh(0, width=16, blocks=1).eval()
        for size in (11, 16):
            logits, value = model(*self.batch(size))
            self.assertEqual(logits.shape, (2, 5))
            self.assertEqual(value.shape, (2,))
            p = masked_log_softmax(logits, self.batch(size)[3]).exp()
            self.assertAlmostEqual(p[0, 3:].sum().item(), 0.0, places=6)
            np.testing.assert_allclose(p.sum(1).detach().numpy(), [1, 1], rtol=1e-5)

    def test_save_load_round_trip(self):
        model = fresh(1, width=16, blocks=2).eval()
        with tempfile.TemporaryDirectory() as folder:
            sha = save(model, Path(folder) / 'm.pt', generation=3)
            again, meta = load(Path(folder) / 'm.pt')
        self.assertEqual(len(sha), 64)
        self.assertEqual(meta['generation'], 3)
        args = self.batch(11)
        with torch.no_grad():
            torch.testing.assert_close(model(*args)[0], again(*args)[0])

    def test_v1_models_migrate_without_changing_outputs(self):
        model = fresh(4, width=16, blocks=1).eval()
        state = {k: v.clone() for k, v in model.state_dict().items()}
        state['scalar.0.weight'] = state['scalar.0.weight'][:, :5].clone()     # v1 read five scalars
        with tempfile.TemporaryDirectory() as folder:
            torch.save(dict(architecture='polynet-v1', config=model.config, metadata={}, state=state), Path(folder) / 'v1.pt')
            migrated, meta = load(Path(folder) / 'v1.pt')
        self.assertEqual(meta['migrated_from'], 'polynet-v1')
        planes, scalars, features, mask = self.batch(11)
        scalars[:, :5] = 0.4
        varied = scalars.clone(); varied[:, 5:] = 0.9
        with torch.no_grad():
            torch.testing.assert_close(migrated(planes, scalars, features, mask)[0], migrated(planes, varied, features, mask)[0])
        self.assertTrue(torch.equal(migrated.scalar[0].weight[:, :5], state['scalar.0.weight']))

    def test_growing_depth_preserves_outputs(self):
        model = fresh(3, width=16, blocks=2).eval()
        args = self.batch(11)
        with torch.no_grad():
            before = model(*args)
            grow(model, 4)
            after = model(*args)
        self.assertEqual(len(model.tower), 4)
        self.assertEqual(model.config['blocks'], 4)
        torch.testing.assert_close(before[0], after[0]); torch.testing.assert_close(before[1], after[1])

    def test_ppo_update_moves_toward_advantaged_action(self):
        torch.manual_seed(0)
        model = fresh(2, width=16, blocks=1).eval()
        planes, scalars, features, mask = self.batch(11, actions=(4,) * 32)
        with torch.no_grad():
            before = masked_log_softmax(model(planes, scalars, features, mask)[0], mask)
        odd = np.arange(32) % 2 == 1
        action = np.where(odd, 2, 1)                     # identical states: action 2 helps, action 1 hurts
        data = dict(planes=planes.numpy().astype(np.float16), scalars=scalars.numpy(),
                    features=np.concatenate([f[m].numpy() for f, m in zip(features, mask)]).astype(np.int16),
                    offsets=np.arange(33) * 4, action=action, logp=before[np.arange(32), action].numpy(),
                    value=np.zeros(32, np.float32))
        adv = np.where(odd, 1.0, -1.0).astype(np.float32)
        optimizer = ppo.optimizer_for(model, 1e-3)
        ppo.train(model, optimizer, data, adv, np.zeros(32, np.float32), epochs=3, minibatch=32, entropy_coef=0.0, target_kl=0)
        with torch.no_grad():
            after = masked_log_softmax(model(planes, scalars, features, mask)[0], mask)
        self.assertGreater(after[:, 2].mean().item(), before[:, 2].mean().item())


if __name__ == '__main__':
    unittest.main()


class EndRules(unittest.TestCase):
    """The arena's own win conditions (the engine does not end two-seat games)."""

    def reply(self, turn=5, cities=(2, 1), scores=(1000, 900), **extra):
        return dict(turn=turn, action_count=10, scores=[dict(id=i + 1, cities=c, score=s) for i, (c, s) in
                                                        enumerate(zip(cities, scores))], **extra)

    def test_elimination_is_conquest_in_every_mode(self):
        for mode in (1, 2, 3):
            self.assertEqual(ending(self.reply(cities=(3, 0)), Game(0, 0, [], {}, mode=mode)), (1.0, 'conquest'))
            self.assertEqual(ending(self.reply(cities=(0, 2)), Game(0, 0, [], {}, mode=mode)), (0.0, 'conquest'))

    def test_game_continues_while_both_hold_cities(self):
        self.assertIsNone(ending(self.reply(), Game(0, 0, [], {}, mode=2)))
        self.assertIsNone(ending(self.reply(turn=0, cities=(1, 0)), Game(0, 0, [], {}, mode=2)))

    def test_turn_limit_versus_cap(self):
        capped = self.reply(truncated=True, scores=(500, 900))
        self.assertEqual(ending(capped, Game(0, 0, [], {}, mode=1)), (0.0, 'limit'))
        self.assertEqual(ending(capped, Game(0, 0, [], {}, mode=2)), (0.0, 'cap'))

    def test_glory_score_limit(self):
        self.assertEqual(ending(self.reply(scores=(10050, 9000)), Game(0, 0, [], {}, mode=3)), (1.0, 'limit'))
        self.assertIsNone(ending(self.reply(scores=(10050, 9000)), Game(0, 0, [], {}, mode=2)))

    def test_engine_end_against_the_bot(self):
        self.assertEqual(ending(self.reply(terminated=True, winner=2), Game(0, 0, [], {}, mode=2)), (0.0, 'engine'))
