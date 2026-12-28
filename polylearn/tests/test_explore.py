"""Exploration: the kind-stratified proposal, mixture sampling, and how PPO treats explored decisions."""
import unittest

import numpy as np
import torch

import polylearn  # noqa: F401
from polylearn import loop, ppo
from polylearn.arena import END_TURN, Game, Policy, explore_proposal
from polylearn.encoding import SCALARS, Rollout
from polylearn.model import fresh, masked_log_softmax
from polylearn.recipes import explore_weights, validate
from polylearn.tests.test_aux_and_batching import perturbed
from polylearn.tests.test_range import board


class Proposal(unittest.TestCase):
    def test_kinds_are_drawn_first_then_actions(self):
        kinds = np.array([END_TURN, 1, 1, 1, 1, 1, 1, 2, 5, 5])
        u = explore_proposal(kinds)
        self.assertAlmostEqual(u.sum(), 1.0)
        self.assertEqual(u[0], 0.0)                                  # ending the turn is never explored
        np.testing.assert_allclose(u[1:7], 1 / 3 / 6)
        self.assertAlmostEqual(u[7], 1 / 3)                          # the lone attack is as likely as all moves
        np.testing.assert_allclose(u[8:], 1 / 6)
        w = explore_proposal(kinds, explore_weights('2:2,5:1'))
        self.assertAlmostEqual(w[7], 0.5)
        self.assertAlmostEqual(explore_proposal(np.array([END_TURN]))[0], 1.0)

    def test_recipe_keys(self):
        c = validate(dict(explore_fraction=0.3, explore_eps=0.1, explore_kinds='2:3,5:3', sil_coef=0.5))
        self.assertEqual(explore_weights(c['explore_kinds']), {2: 3.0, 5: 3.0})
        with self.assertRaises(ValueError):
            validate(dict(explore_kinds='attack'))
        self.assertEqual(validate({})['explore_fraction'], 0.0)     # off unless asked for


class Sampling(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(1)
        self.model = perturbed(fresh(6, width=16, blocks=1))
        planes, lists = board(rng, 64, 11)
        self.results = [dict(observation=dict(planes=planes[0]), inputs=np.zeros(SCALARS, np.float32),
                             action_features=lists[0]) for _ in range(4000)]

    def test_no_exploration_changes_nothing(self):
        policy = Policy(self.model, 1.0)
        plain = policy.act(self.results[:32], torch.Generator().manual_seed(4))
        detail = {}
        zero = policy.act(self.results[:32], torch.Generator().manual_seed(4), explore=[0.0] * 32, details=detail)
        for x, y in zip(plain, zero):
            np.testing.assert_array_equal(x, y)
        np.testing.assert_array_equal(detail['net_logp'], plain[1])
        self.assertFalse(detail['explored'].any())

    def test_behaviour_probability_is_the_mixture(self):
        eps = 0.5
        policy = Policy(self.model, 1.0)
        detail = {}
        actions, logps, _ = policy.act(self.results, torch.Generator().manual_seed(9), explore=[eps] * len(self.results),
                                       details=detail)
        r = self.results[0]
        u = explore_proposal(r['action_features'][:, 0])
        with torch.no_grad():
            from polylearn.encoding import pad_features
            f, m = pad_features([r['action_features']])
            logits, _ = self.model(torch.from_numpy(r['observation']['planes'][None].astype(np.float32)),
                                   torch.zeros(1, SCALARS), torch.from_numpy(f), torch.from_numpy(m))
            pi = masked_log_softmax(logits, torch.from_numpy(m))[0].exp().numpy()
        mu = (1 - eps) * pi + eps * u
        for a in np.unique(actions):
            rows = actions == a
            np.testing.assert_allclose(logps[rows], np.log(mu[a]), rtol=1e-4)
            np.testing.assert_allclose(detail['net_logp'][rows], np.log(pi[a]), rtol=1e-4, atol=1e-6)
        freq = np.bincount(actions, minlength=len(mu)) / len(actions)
        self.assertLess(np.abs(freq - mu).max(), 0.04)               # sampled from the mixture
        self.assertAlmostEqual(detail['explored'].mean(), eps, delta=0.03)


class Learning(unittest.TestCase):
    def test_traces_cut_after_an_explored_decision(self):
        rollout = Rollout()
        planes = np.zeros((24, 11, 11), np.float32)
        lists = np.zeros((2, 7), np.int16)
        for step in range(4):
            explored_step = step == 2
            rollout.add(planes, np.zeros(SCALARS), lists, 0, np.log(0.5), 0.0, 0.0, 0.0, 0, 1, step,
                        net_logp=np.log(0.05) if explored_step else np.log(0.5), explored=explored_step)
        data = rollout.finish()
        np.testing.assert_allclose(ppo.traces(data), [1, 1, 0.1, 1], rtol=1e-5)
        self.assertEqual(ppo.explored(data).tolist(), [False, False, True, False])
        self.assertEqual(ppo.exploring(data).tolist(), [False, False, True, False])
        del data['explored']                                         # older rollouts: inferred from the ratio
        self.assertEqual(ppo.explored(data).tolist(), [False, False, True, False])
        adv, _, mc = ppo.targets(data, {(0, 1): (1.0, 0.0, 0.0)}, shaping=0.0, lam=1.0, lead=False)
        # the final reward reaches decision 1 only through the explored decision 2's trace of 0.1
        np.testing.assert_allclose(adv, [0.1, 0.1, 1.0, 1.0], rtol=1e-5)
        np.testing.assert_allclose(mc, [1, 1, 1, 1])

    def test_self_imitation_raises_a_good_explored_action(self):
        rng = np.random.default_rng(2)
        model = fresh(3, width=16, blocks=1)
        planes, lists = board(rng, 16, 11)
        rollout = Rollout()
        for k in range(16):
            rollout.add(planes[k], np.zeros(SCALARS), lists[k], 1, np.log(0.4), 0.0, 0.0, 0.0, k, 1, 0,
                        net_logp=np.log(1.0 / len(lists[k])), explored=True)   # an explored action 1 with a good result
        data = rollout.finish()
        adv = np.linspace(0.5, 2.0, 16).astype(np.float32)

        def prob_after(sil):
            m = fresh(3, width=16, blocks=1)
            m.load_state_dict(model.state_dict())
            ppo.train(m, ppo.optimizer_for(m, 3e-3), data, adv, np.zeros(16, np.float32), epochs=20, minibatch=16,
                      target_kl=0, entropy_coef=0.0, value_coef=0.0, sil_coef=sil)
            with torch.no_grad():
                logits, _ = m(*ppo.batch(data, np.arange(16)))
                _, mask = ppo.batch(data, np.arange(16))[2:]
                return masked_log_softmax(logits, mask)[:, 1].exp().mean().item()
        self.assertGreater(prob_after(1.0), prob_after(0.0) + 0.01)

    def test_advantage_filter_keeps_the_largest_and_every_explored_decision(self):
        adv = np.array([0.1, -2.0, 0.05, 1.5, -0.2, 3.0, 0.0, -0.01], np.float32)
        always = np.zeros(8, bool)
        always[6] = True
        keep = ppo.kept(adv, 0.5, always)
        self.assertEqual(np.flatnonzero(keep).tolist(), [1, 3, 4, 5, 6])
        self.assertTrue(ppo.kept(adv, 1.0).all())
        data = dict(extent=np.array([11] * 4 + [14] * 4, np.int16), action=np.zeros(8))
        batches = ppo.minibatches(data, 8, 2, np.random.default_rng(0), keep)
        self.assertEqual(sorted(int(i) for b in batches for i in b), [1, 3, 4, 5, 6])

    def test_explore_seats_marks_only_recorded_learners(self):
        games = [Game(i, i, [2, 3], {1: 'learner', 2: 'bot'}, record=(1,)) for i in range(200)]
        games += [Game(200, 0, [2, 3], {1: 'learner', 2: 'league:x'}, record=(1,))]
        cfg = dict(explore_fraction=0.25, explore_eps=0.1)
        marked = loop.explore_seats(games, cfg, np.random.default_rng(0))
        self.assertTrue(30 < marked < 75)
        self.assertTrue(all(set(g.explore) <= {1} for g in games))
        self.assertEqual(loop.explore_seats(games, dict(explore_fraction=0.0, explore_eps=0.1), np.random.default_rng(0)), 0)


if __name__ == '__main__':
    unittest.main()
