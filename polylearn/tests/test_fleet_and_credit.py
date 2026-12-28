"""The player fleet (transport, sharing of games, what it records) and turn-aware GAE."""
import multiprocessing as mp
from pathlib import Path
import unittest

import numpy as np
import torch

import polylearn  # noqa: F401
from polylearn import fleet, ppo
from polylearn.arena import REGULAR_TRIBES, Game, Policy, seed_of, tribes_for
from polylearn.encoding import INPUTS, SCALARS, Rollout, ragged, subset
from polylearn.model import fresh
from polylearn.tests.test_aux_and_batching import perturbed


def rollout(turns, values, size=5, game=0):
    r = Rollout()
    for k, (turn, value) in enumerate(zip(turns, values)):
        scalars = np.zeros(INPUTS, np.float32); scalars[0] = turn / 100
        r.add(np.zeros((24, size, size), np.float32), scalars, np.zeros((2, 7), np.int32), 0, -.7, value, 0.0, 0.0, game, 1, k)
    return r


class Credit(unittest.TestCase):
    turns, values = [1, 1, 1, 2, 2, 3], [.1, .3, -.2, .4, 0.0, .5]

    def advantages(self, **kw):
        data = rollout(self.turns, self.values).finish()
        return ppo.targets(data, {(0, 1): (1.0, 0.0, 0.0)}, **kw)

    def test_turn_decay_matches_the_definition(self):
        adv, _, _ = self.advantages(lam=0.9, turn_lam=0.5)
        v = np.append(self.values, 0.0)
        delta = v[1:] - v[:-1]; delta[-1] += 1.0
        decay = [.9, .9, .5, .9, .5]                # between decisions k and k + 1
        want = np.zeros(6); want[5] = delta[5]
        for k in range(4, -1, -1):
            want[k] = delta[k] + decay[k] * want[k + 1]
        np.testing.assert_allclose(adv, want, atol=1e-6)

    def test_off_and_equal_decays_are_plain_gae(self):
        a = self.advantages(lam=0.8)[0]
        np.testing.assert_allclose(a, self.advantages(lam=0.8, turn_lam=0.8)[0])

    def test_the_critic_can_learn_the_games_return(self):
        adv, ret, mc = self.advantages(lam=0.8, value_lam=1.0)
        np.testing.assert_allclose(ret, mc, atol=1e-6)
        np.testing.assert_allclose(adv, self.advantages(lam=0.8)[0])             # the policy's side is unchanged
        near = self.advantages(lam=0.8)
        np.testing.assert_allclose(near[1], near[0] + np.float32(self.values), atol=1e-6)

    def test_fitting_the_critic_keeps_the_policy(self):
        data = rollout(list(range(16)), [0.0] * 16).finish()
        model = perturbed(fresh(0, width=8, blocks=1))
        args = ppo.batch(data, np.arange(16))
        target = np.full(16, 0.7, np.float32)
        with torch.no_grad():
            before, _ = model(*args)
        ppo.fit_critic(model, data, target, epochs=60, minibatch=16, lr=3e-3)
        with torch.no_grad():
            after, value = model(*args)
        self.assertLess(float((value - 0.7).abs().max()), 0.1)
        torch.testing.assert_close(before.softmax(1), after.softmax(1), atol=0.02, rtol=0)


class Ensembles(unittest.TestCase):
    def test_an_ensemble_survives_a_file_and_the_fleet_and_averages_its_members(self):
        import tempfile
        from polylearn.model import Ensemble, load, masked_log_softmax, save
        a, b = perturbed(fresh(1, width=8, blocks=1)).eval(), perturbed(fresh(2, width=16, blocks=1)).eval()
        with tempfile.TemporaryDirectory() as folder:
            save(Ensemble([a, b]), Path(folder) / 'e.pt')
            both, _ = load(Path(folder) / 'e.pt')
        both = fleet.unpack(fleet.pack(both))
        rng = np.random.default_rng(0)
        features = np.stack([rng.integers(0, 9, (3, 5)), *(rng.integers(-1, 7, (3, 5)) for _ in range(4)), rng.integers(-1, 9, (3, 5)), np.full((3, 5), -1)], -1)
        mask = torch.ones(3, 5, dtype=torch.bool); mask[0, 3:] = False
        x = torch.from_numpy(rng.integers(0, 3, (3, 24, 7, 7)).astype(np.float32)), torch.rand(3, INPUTS), torch.from_numpy(features), mask
        with torch.no_grad():
            (la, _), (lb, vb), (logits, value) = a(*x), b(*x), both(*x)
        want = (masked_log_softmax(la, mask) + masked_log_softmax(lb, mask)) / 2
        self.assertLess(float((logits - want)[mask].abs().max()), 1e-5)
        self.assertTrue(torch.equal(value, vb) or float((value - vb).abs().max()) < 1e-6)


class SearchShaping(unittest.TestCase):
    def test_a_saved_model_is_searched_with_the_shaping_it_was_trained_with(self):
        import tempfile
        from polylearn.model import load, save
        from polylearn.search import TurnSearch
        recipe = dict(shaping=0.25, city_shaping=0.2)
        with tempfile.TemporaryDirectory() as folder:
            for metadata, want in ((dict(shaping=0.0, city_shaping=0.0), 0.0), (dict(), 0.25)):
                save(fresh(1, width=8, blocks=1), Path(folder) / 'm.pt', **metadata)
                model, _ = load(Path(folder) / 'm.pt')
                self.assertEqual(TurnSearch(model, recipe, pool=[]).cfg['shaping'], want)


class ParallelTraining(unittest.TestCase):
    def test_processes_compute_the_same_steps(self):
        rng = np.random.default_rng(4)
        r = Rollout()
        for k in range(150):
            n = int(rng.integers(2, 9))
            lists = np.stack([rng.integers(0, 9, n), *(rng.integers(-1, 7, n) for _ in range(4)), rng.integers(-1, 9, n), np.full(n, -1)], 1)
            r.add(rng.integers(0, 3, (24, 7, 7)).astype(np.float32), rng.random(INPUTS), lists, int(rng.integers(n)), -1.2, .1, 0.0, 0.0,
                  k // 10, 1, k % 10, net_logp=-1.2 if k % 3 else -2.0, explored=k % 3 == 0)
        data = r.finish()
        adv, ret = rng.normal(size=150).astype(np.float32), rng.normal(size=150).astype(np.float32)
        ends = []
        for processes in (0, 3):
            torch.manual_seed(1)
            model = perturbed(fresh(1, width=8, blocks=1))
            stats = ppo.train(model, ppo.optimizer_for(model, 1e-3), data, adv, ret, epochs=2, minibatch=70, sil_coef=0.1, value_share=0.4,
                              teacher=fresh(2, width=8, blocks=1).eval(), teacher_coef=0.1, target_kl=0.0, processes=processes)
            ends.append((torch.cat([p.detach().reshape(-1) for p in model.parameters()]), stats))
        (a, x), (b, y) = ends
        self.assertLess(float((a - b).abs().max()), 2e-4)
        self.assertEqual(len(x), 2)
        for one, two in zip(x, y):
            for key in one:
                self.assertAlmostEqual(one[key], two[key], places=3, msg=key)


class Transport(unittest.TestCase):
    def test_arrays_survive_the_pipe_in_pieces(self):
        original, fleet.CHUNK = fleet.CHUNK, 1000
        try:
            import threading
            a, b = mp.Pipe()
            data = dict(rollout([1, 2, 3], [0, 0, 0], size=11).finish(), empty=np.zeros((0, 3), np.int16))
            sender = threading.Thread(target=fleet.send_arrays, args=(a, data)); sender.start()
            got = fleet.receive_arrays(b); sender.join()
        finally:
            fleet.CHUNK = original
        self.assertEqual(set(got), set(data))
        for k in data:
            np.testing.assert_array_equal(got[k], data[k]); self.assertEqual(got[k].dtype, data[k].dtype)

    def test_absorbed_rollouts_join_the_callers(self):
        r = rollout([1, 2], [0, 0], size=5)
        r.absorb(rollout([1, 2, 3], [0, 0, 0], size=7, game=1).finish())
        self.assertEqual(len(r), 5)
        data = r.finish()
        self.assertEqual(data['planes'].shape, (5, 24, 7, 7))
        self.assertEqual(list(data['extent']), [5, 5, 7, 7, 7])
        self.assertEqual(len(data['offsets']), 6)

    def test_a_subset_keeps_each_decisions_own_actions(self):
        r = Rollout()
        for k, n in enumerate((3, 1, 4, 2)):
            r.add(np.full((24, 3, 3), k, np.float32), np.zeros(INPUTS), np.full((n, 7), k), 0, 0, 0, 0, 0, k, 1, 0)
        data = r.finish()
        part = subset(data, np.array([True, False, True, True]))
        self.assertEqual(list(part['offsets']), [0, 3, 7, 9])
        self.assertEqual([set(f.ravel()) for f in ragged(part, range(3))], [{0}, {2}, {3}])
        self.assertEqual(list(part['game']), [0, 2, 3])

    def test_a_packed_model_computes_the_same(self):
        model = fresh(3, width=8, blocks=1).eval()
        twin = fleet.unpack(fleet.pack(model))
        for a, b in zip(model.state_dict().values(), twin.state_dict().values()):
            torch.testing.assert_close(a, b)


class Engine(unittest.TestCase):
    def games(self):
        out = []
        for i in range(6):
            seed = seed_of(5, 0, 0, i)
            out.append(Game(i, seed, tribes_for(seed, REGULAR_TRIBES), {1: 'p', 2: 'p'}, record=(1, 2), mode=2, turns=4))
        return out

    def test_a_fleet_plays_and_records_the_policys_own_decisions(self):
        """Identical runs of the engine may place one resource differently or start with 5 points more, so
        two runs are not compared move by move; every recorded decision must be the network's instead."""
        torch.set_num_threads(1)
        model = perturbed(fresh(0, width=8, blocks=1))
        rollout, games = Rollout(), self.games()
        try:
            players = fleet.Fleet(2, 2, 11, 1)
        except RuntimeError as error:
            raise unittest.SkipTest(f'the real engine is not available here: {error}')
        with players:
            results = players.play(games, {'p': Policy(model, 0.0)}, rollout=rollout)
            again = players.play(games, {'p': Policy(model, 0.0)})          # the weights are not sent twice
            with torch.no_grad():
                model.value[2].bias += 1.0
            changed = Rollout()
            players.play(games[:2], {'p': Policy(model, 0.0)}, rollout=changed)      # but new weights are
        self.assertEqual([r.index for r in results], [g.index for g in games])
        self.assertEqual([r.index for r in again], [g.index for g in games])
        self.assertTrue(all(r.turns == 4 for r in results))
        data = rollout.finish()
        self.assertEqual({(g, s) for g, s in zip(data['game'], data['seat'])}, {(g.index, s) for g in games for s in (1, 2)})
        self.assertEqual(data['scalars'].shape[1], INPUTS)
        self.assertTrue(data['scalars'][:, SCALARS:].any())
        for recorded, shift in ((data, 1.0), (changed.finish(), 0.0)):
            with torch.no_grad():
                logits, value = model(*ppo.batch(recorded, np.arange(len(recorded['action']))))
            np.testing.assert_array_equal(logits.argmax(1).numpy(), recorded['action'])
            np.testing.assert_allclose(value.numpy() - shift, recorded['value'], atol=1e-4)


if __name__ == '__main__':
    unittest.main()
