"""Auxiliary heads and their targets, and mixed-size inference batches."""
import unittest

import numpy as np
import torch

import polylearn  # noqa: F401
from polylearn import ppo
from polylearn.arena import Policy, size_groups
from polylearn.encoding import EMPIRE, INDEX, INPUTS, SCALARS, STRATEGY_COLUMNS, Rollout, pad_features
from polylearn.model import FEATURES, OPTIONAL, fresh, upgrade
from polylearn.tests.test_range import board, run


def perturbed(model):
    with torch.no_grad():
        for p in model.parameters():
            p.add_(torch.randn_like(p) * 0.05)
    return model.eval()


class AuxHeads(unittest.TestCase):
    def test_adding_the_heads_changes_no_output(self):
        rng = np.random.default_rng(0)
        model = perturbed(fresh(1, width=16, blocks=2, features=FEATURES))
        planes, lists = board(rng, 4, 11)
        before = run(model, planes, lists)
        upgrade(model, ('aux',))
        self.assertEqual(model.config['features'], list(OPTIONAL))
        after = run(model, planes, lists)
        for x, y in zip(before, after):
            torch.testing.assert_close(x, y, rtol=0, atol=0)

    def test_targets_follow_each_seat_through_its_game(self):
        rollout = Rollout()
        planes = np.zeros((24, 11, 11), np.float32)
        lists = np.zeros((2, 7), np.int16)
        # game 0 seat 1 decides on turns 1, 1, 3, 7, 8; seat 2 on turns 1, 2; game 1 seat 1 on turn 4
        for game, seat, turns in ((0, 1, (1, 1, 3, 7, 8)), (0, 2, (1, 2)), (1, 1, (4,))):
            for step, turn in enumerate(turns):
                scalars = np.zeros(SCALARS, np.float32)
                scalars[0] = turn / 100
                rollout.add(planes, scalars, lists, 0, 0.0, 0.0, 0.0, 0.0, game, seat, step)
        data = rollout.finish()
        finals = {(0, 1): (1.0, 2.5, 3.0), (0, 2): (-1.0, -9.0, -3.0), (1, 1): (0.0, 0.0, 0.0)}
        aux = ppo.aux_targets(data, finals, horizon=5)
        self.assertEqual(aux['near'].tolist(), [2, 2, 4, 4, 4, 6, 6, 7])
        self.assertEqual(aux['end'].tolist(), [4, 4, 4, 4, 4, 6, 6, 7])
        np.testing.assert_allclose(aux['lead'][0], [2.5, 0.6])
        np.testing.assert_allclose(aux['lead'][5], [-3.0, -0.6])     # clipped

    def test_training_with_the_heads_learns_territory(self):
        rng = np.random.default_rng(3)
        model = fresh(2, width=16, blocks=1)
        planes, lists = board(rng, 24, 11)
        planes[:, INDEX['visible']] = 1
        planes[:, INDEX['owner_self'], :, :5] = 1                    # own territory on the left
        planes[:, INDEX['owner_enemy'], :, 7:] = 1                   # the enemy's on the right
        rollout = Rollout()
        for k in range(24):
            rollout.add(planes[k], np.zeros(SCALARS), lists[k], 1, -2.5, 0.0, 0.0, 0.0, k // 4, 1, k % 4)
        data = rollout.finish()
        finals = {(g, 1): (1.0, 0.5, 1.0) for g in range(6)}
        aux = ppo.aux_targets(data, finals)
        adv, ret = np.zeros(24, np.float32), np.zeros(24, np.float32)
        optimizer = ppo.optimizer_for(model, 3e-3)
        history = ppo.train(model, optimizer, data, adv, ret, epochs=150, minibatch=24, target_kl=0, aux=aux, aux_coef=1.0)
        self.assertLess(history[-1]['aux'], 0.5 * history[0]['aux'])
        with torch.no_grad():
            _, _, out = model(*ppo.batch(data, np.arange(4)), aux=True)
        guess = out['tiles'][:, :3].argmax(1)
        self.assertTrue((guess[:, :, :5] == 1).float().mean() > 0.9)
        self.assertTrue((guess[:, :, 7:] == 2).float().mean() > 0.9)


class MixedSizeBatches(unittest.TestCase):
    def test_groups_cover_every_decision_once(self):
        shapes = [(24, 11, 11)] * 5 + [(24, 16, 16)] * 3 + [(24, 30, 30)]
        groups = size_groups(shapes)
        self.assertEqual(sorted(i for g in groups for i in g), list(range(len(shapes))))
        self.assertIn([8], groups)                                   # a lone 30x30 board is not worth padding to
        self.assertEqual(size_groups(shapes, call_tiles=10 ** 9), [list(range(9))])
        self.assertEqual(len(size_groups(shapes, call_tiles=0)), 3)

    def test_a_merged_batch_chooses_what_separate_batches_choose(self):
        rng = np.random.default_rng(5)
        model = perturbed(fresh(4, width=16, blocks=2))
        small, small_lists = board(rng, 3, 11)
        large, large_lists = board(rng, 2, 14)
        results = [dict(observation=dict(planes=p), inputs=np.zeros(SCALARS, np.float32), action_features=f)
                   for p, f in list(zip(small, small_lists)) + list(zip(large, large_lists))]
        policy = Policy(model, 0.0)
        merged = policy.act(results, torch.Generator().manual_seed(0))
        alone = [policy.act(results[:3], torch.Generator()), policy.act(results[3:], torch.Generator())]
        np.testing.assert_array_equal(merged[0], np.concatenate([a[0] for a in alone]))
        np.testing.assert_allclose(merged[1], np.concatenate([a[1] for a in alone]), rtol=1e-5, atol=1e-5)
        np.testing.assert_allclose(merged[2], np.concatenate([a[2] for a in alone]), rtol=1e-5, atol=1e-5)


class Empire(unittest.TestCase):
    def inputs(self, rng, n=3):
        planes, lists = board(rng, n, 11)
        features, mask = pad_features(lists)
        return torch.from_numpy(np.stack(planes).astype(np.float32)), torch.from_numpy(features), torch.from_numpy(mask)

    def test_adding_the_part_changes_no_output_and_then_it_learns(self):
        rng = np.random.default_rng(8)
        planes, features, mask = self.inputs(rng)
        model = perturbed(fresh(2, width=16, blocks=1, features=('global', 'threat', 'geometry')))
        core = torch.rand(3, SCALARS)
        full = torch.cat([core, torch.rand(3, EMPIRE)], 1)
        with torch.no_grad():
            before = model(planes, core, features, mask)
            blind = model(planes, full, features, mask)             # a model without the part ignores the columns
            after = upgrade(model)(planes, full, features, mask)
        for a, b, c in zip(before, blind, after):
            torch.testing.assert_close(a, b); torch.testing.assert_close(a, c)
        model(planes, full, features, mask)[1].sum().backward()
        self.assertGreater(float(model.empire[2].weight.grad.abs().sum()), 0)

    def test_the_strategy_code_keeps_its_columns(self):
        self.assertEqual(STRATEGY_COLUMNS.stop, SCALARS)
        self.assertEqual(INPUTS, SCALARS + EMPIRE)


if __name__ == '__main__':
    unittest.main()
