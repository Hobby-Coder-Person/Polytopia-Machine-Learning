"""Board symmetries, the critic that learns on turned boards, and the temperature of the trained policy."""
import tempfile
import unittest
from pathlib import Path

import numpy as np
import torch

import polylearn  # noqa: F401
from polylearn import kernel, ppo
from polylearn.arena import Policy
from polylearn.encoding import INDEX, SYMMETRIES, turned, turned_actions
from polylearn.parallel import Shared, short_of_memory
from polylearn.model import Ensemble, fresh, load, masked_log_softmax, save
from polylearn.encoding import Rollout
from polylearn.tests.test_kernel import decisions, network


def dataset(n, seed):
    """``n`` random decisions on 6x5 boards."""
    rows = Rollout()
    for k, (planes, scalars, features) in enumerate(zip(*decisions([(6, 5)] * n, seed))):
        rows.add(planes, scalars, features, k % len(features), -1.0, 0.0, 0.0, 0.0, k, 1, 0)
    return rows.finish()


class Symmetries(unittest.TestCase):
    def test_actions_follow_their_tiles(self):
        """Whatever stands on a tile is found again at the coordinates the turned action points to."""
        rng = np.random.default_rng(0)
        board = torch.from_numpy(rng.permutation(7 * 9).reshape(1, 1, 7, 9)).float()
        rows = np.full((1, 63, 7), -1, np.int64)
        rows[0, :, 1], rows[0, :, 2] = np.arange(63) % 9, np.arange(63) // 9
        rows[0, :, 3], rows[0, :, 4] = rows[0, ::-1, 1], rows[0, ::-1, 2]
        rows = torch.from_numpy(rows)
        before = board[0, 0][rows[0, :, 2], rows[0, :, 1]]
        seen = set()
        for k in range(SYMMETRIES):
            b, a = turned(board, k), turned_actions(rows, k, 7, 9)
            self.assertTrue(torch.equal(b[0, 0][a[0, :, 2], a[0, :, 1]], before), k)
            self.assertTrue(torch.equal(b[0, 0][a[0, :, 4], a[0, :, 3]], before.flip(0)), k)
            self.assertTrue(torch.equal(a[..., 5:], rows[..., 5:]))
            seen.add((tuple(b.shape), tuple(b.flatten().tolist())))
        self.assertEqual(len(seen), 8)

    def test_no_target_stays_no_target(self):
        rows = torch.full((1, 3, 7), -1)
        for k in range(SYMMETRIES):
            self.assertTrue(torch.equal(turned_actions(rows, k, 11, 11), rows))

    def test_an_eight_view_ensemble_does_not_care_how_the_board_lies(self):
        data = dataset(12, 5)
        planes, scalars, features, mask = ppo.batch(data, np.arange(12))
        net = Ensemble([network(1)], symmetries=8).eval()
        h, w = planes.shape[-2:]
        with torch.no_grad(), kernel.disabled():
            logits, value = net(planes, scalars, features, mask)
            for k in range(1, 8):
                l2, v2 = net(turned(planes, k).contiguous(), scalars, turned_actions(features, k, h, w), mask)
                self.assertTrue(torch.allclose(masked_log_softmax(logits, mask)[mask], masked_log_softmax(l2, mask)[mask], atol=1e-4))
                self.assertTrue(torch.allclose(value, v2, atol=1e-4))
        with tempfile.TemporaryDirectory() as folder:
            save(net, Path(folder) / 'e.pt')
            again, _ = load(Path(folder) / 'e.pt')
        with torch.no_grad():
            self.assertTrue(torch.allclose(again(planes, scalars, features, mask)[1], value, atol=1e-4))

    def test_critic_learns_on_turned_boards(self):
        """With ``symmetry`` the value learns a target in every view, and the policy term does not change."""
        data = dataset(64, 3)
        n = len(data['action'])
        mine = data['planes'][:, INDEX['unit_self']].reshape(n, -1).sum(1)
        target = np.where(mine > np.median(mine), 1, -1).astype(np.float32)
        model = fresh(2, width=16, blocks=1)
        flat = np.zeros(n, np.float32)
        first = ppo.train(model, ppo.optimizer_for(model, 3e-3), data, flat, target, epochs=1, minibatch=n, target_kl=0, symmetry=True)[0]
        last = ppo.train(model, ppo.optimizer_for(model, 3e-3), data, flat, target, epochs=60, minibatch=n, target_kl=0, entropy_coef=0,
                         symmetry=True)[-1]
        self.assertLess(last['value'], 0.5 * first['value'])

    def test_value_share_moves_on(self):
        """Each epoch teaches the value on another share of the decisions."""
        data = dataset(60, 4)
        n, seen = len(data['action']), []
        original = ppo.minibatch_loss

        def spy(model, data, index, a, ret, *rest, **kw):
            seen.append(set(index[np.isfinite(ret[index])].tolist()))
            return original(model, data, index, a, ret, *rest, **kw)
        ppo.minibatch_loss = spy
        try:
            model = fresh(0, width=16, blocks=1)
            ppo.train(model, ppo.optimizer_for(model, 1e-4), data, np.zeros(n, np.float32), np.ones(n, np.float32), epochs=4, minibatch=n,
                      target_kl=0, value_share=0.25)
        finally:
            ppo.minibatch_loss = original
        self.assertEqual(len(seen), 4)
        self.assertEqual(set.union(*seen), set(range(n)))
        self.assertEqual(sum(map(len, seen)), n)


class Memory(unittest.TestCase):
    def test_only_the_decisions_that_are_used_are_kept(self):
        """The rows kept and their auxiliary targets are the same boards as before."""
        data = dataset(50, 8)
        rng = np.random.default_rng(1)
        aux = dict(near=rng.integers(0, 50, 50), end=rng.integers(0, 50, 50), lead=rng.random((50, 2)).astype(np.float32))
        used = rng.random(50) < .3
        small, targets, rows = ppo.only(data, aux, used)
        self.assertTrue(set(np.flatnonzero(used)) <= set(rows))
        self.assertLess(len(rows), 50)
        for new, old in enumerate(rows):
            np.testing.assert_array_equal(small['planes'][new], data['planes'][old])
            if used[old]:
                for name in ('near', 'end'):
                    np.testing.assert_array_equal(small['planes'][targets[name][new]], data['planes'][aux[name][old]])
                np.testing.assert_array_equal(targets['lead'][new], aux['lead'][old])
        lazy = ppo.only(data, aux, used, lazy=True)[0]
        shared = Shared(lazy)                                    # the boards go straight into shared memory
        try:
            for name in small:
                np.testing.assert_array_equal(shared.arrays[name], small[name])
        finally:
            shared.close()
        with self.assertRaises(AssertionError):                  # the check itself can fail
            np.testing.assert_array_equal(small['planes'][0], data['planes'][rows[1]])


    def test_a_shortage_is_recognised(self):
        shortage = OSError(22, 'The paging file is too small', None, 1455)
        self.assertTrue(short_of_memory(MemoryError()))
        self.assertTrue(short_of_memory(shortage))
        self.assertTrue(short_of_memory(RuntimeError(f'A training process failed:\n{shortage}')))
        self.assertFalse(short_of_memory(RuntimeError('shapes do not match')))


class Temperature(unittest.TestCase):
    def test_trained_policy_is_the_one_that_played(self):
        """At any temperature the recorded log-probabilities are the sampling ones and PPO starts at ratio 1."""
        data = dataset(40, 6)
        model = network(3)
        with torch.no_grad():                        # a fresh head is nearly uniform: sharpen it
            model.score[3].weight.mul_(30)
        rows = [dict(observation=dict(planes=p), inputs=s, action_features=f) for p, s, f in zip(*decisions([(6, 5)] * 40, 6))]
        action, logp, _ = Policy(model, 0.3).act(rows, torch.Generator().manual_seed(0))
        played = dict(data, action=action.astype(data['action'].dtype), logp=logp, net_logp=logp)
        flat = np.zeros(40, np.float32)
        for heat, right in ((0.3, True), (1.0, False)):
            _, sums = ppo.minibatch_loss(model, played, np.arange(40), flat, flat, dict(clip=.2, value_coef=0, entropy_coef=0, teacher_coef=0,
                                         aux_coef=0, sil_coef=0, temperature=heat), (40, 0))
            kl = dict(zip(ppo.STATS, sums))['kl_all'] / 40
            (self.assertLess if right else self.assertGreater)(abs(kl), 1e-4, heat)


if __name__ == '__main__':
    unittest.main()
