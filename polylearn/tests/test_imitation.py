"""Imitation pretraining, the teacher term of PPO, and the recipe keys they added (no engine needed)."""
import unittest

import numpy as np
import torch

import polylearn  # noqa: F401
from polylearn import imitate, ppo
from polylearn.encoding import CHANNELS, Rollout, SCALARS
from polylearn.model import fresh
from polylearn.recipes import RECIPE, validate


def rollout(n, seed, game=0):
    rng = np.random.default_rng(seed)
    r = Rollout()
    for k in range(n):
        a = int(rng.integers(1, 6))
        features = np.stack([rng.integers(0, 5, a), rng.integers(0, 11, a), rng.integers(0, 11, a),
                             rng.integers(0, 11, a), rng.integers(0, 11, a), np.full(a, -1), np.full(a, -1)], 1)
        r.add(rng.integers(0, 3, (len(CHANNELS), 11, 11)).astype(np.float32), rng.random(SCALARS), features,
              int(rng.integers(0, a)), 0.0, 0.0, 0.0, 0.0, game, 1 + k % 2, k)
    data = r.finish()
    data['target'] = rng.random(n).astype(np.float32)
    return data


class Imitation(unittest.TestCase):
    def test_merge_and_subset_keep_rows_with_their_decisions(self):
        a, b = rollout(5, 1, game=0), rollout(7, 2, game=1)
        merged = imitate.merge([a, b])
        self.assertEqual(len(merged['action']), 12)
        self.assertEqual(merged['offsets'][-1], len(merged['features']))
        np.testing.assert_array_equal(merged['features'][merged['offsets'][5]:merged['offsets'][6]],
                                      b['features'][b['offsets'][0]:b['offsets'][1]])
        part = imitate.subset(merged, np.array([2, 9]))
        np.testing.assert_array_equal(part['action'], merged['action'][[2, 9]])
        np.testing.assert_array_equal(part['features'][part['offsets'][1]:part['offsets'][2]],
                                      merged['features'][merged['offsets'][9]:merged['offsets'][10]])

    def test_fit_learns_the_labels(self):
        data = rollout(64, 3)
        model = fresh(0, width=16, blocks=1)
        before = imitate.measure(model, data)['nll']
        cfg = dict(lr=3e-3, minibatch=32, value_coef=0.5)
        imitate.fit(model, ppo.optimizer_for(model, cfg['lr']), data, cfg, epochs=15, seed=0)
        after = imitate.measure(model, data)
        self.assertLess(after['nll'], before)
        self.assertGreater(after['accuracy'], 0.5)


class Teacher(unittest.TestCase):
    def test_teacher_term_is_zero_for_the_same_policy_and_reported(self):
        data = rollout(32, 4)
        model = fresh(0, width=16, blocks=1)
        teacher = fresh(0, width=16, blocks=1).eval()
        adv = np.zeros(32, np.float32)
        history = ppo.train(model, ppo.optimizer_for(model, 0.0), data, adv, adv, epochs=1, minibatch=32,
                            teacher=teacher, teacher_coef=1.0)
        self.assertAlmostEqual(history[0]['teacher_kl'], 0.0, places=5)
        without = ppo.train(fresh(0, width=16, blocks=1), ppo.optimizer_for(model, 0.0), data, adv, adv, epochs=1, minibatch=32)
        self.assertEqual(without[0]['teacher_kl'], 0.0)

    def test_new_recipe_keys_default_to_the_old_behaviour(self):
        c = validate({}, dict(RECIPE))
        self.assertEqual((c['difficulty'], c['teacher_coef']), (1, 0.0))
        with self.assertRaises(ValueError):
            validate(dict(difficulty=4), dict(RECIPE))
        with self.assertRaises(ValueError):
            validate(dict(teacher_decay=1.5), dict(RECIPE))


if __name__ == '__main__':
    unittest.main()
