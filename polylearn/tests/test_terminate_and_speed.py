"""Terminate (kill a live run now) and the speed changes that must not alter results."""
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np
import torch

import polylearn  # noqa: F401
from polylearn import perpetual
from polylearn.encoding import INPUTS, KINDS, OPPONENTS, PARAMETERS, SCALARS, pad_features
from polylearn.locking import identity
from polylearn.model import DISTANCES, fresh


class Terminate(unittest.TestCase):
    def test_kills_the_worker_and_marks_the_run_resumable(self):
        with tempfile.TemporaryDirectory() as folder:
            original = perpetual.RUNS
            perpetual.RUNS = Path(folder)
            worker = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])
            try:
                run = Path(folder) / 'demo'
                run.mkdir()
                for _ in range(50):
                    if identity(worker.pid):
                        break
                    time.sleep(.05)
                state = dict(status='running', generation=3, active_generation=4, stage='Self-play',
                             owner=dict(pid=worker.pid, identity=identity(worker.pid)))
                (run / 'state.json').write_text(json.dumps(state))
                (run / 'PAUSE').touch()
                lost = perpetual.terminate('demo')
                self.assertEqual(lost, 4)
                self.assertIsNotNone(worker.poll())
                after = json.loads((run / 'state.json').read_text())
                self.assertEqual(after['status'], 'terminated')
                self.assertEqual(after['generation'], 3)
                self.assertFalse((run / 'PAUSE').exists())
                with self.assertRaises(ValueError):
                    perpetual.terminate('demo')            # nothing live any more
            finally:
                perpetual.RUNS = original
                if worker.poll() is None:
                    worker.kill()


def padded_reference(self, planes, scalars, features, mask):
    """The policy head before packing (scores every padded slot), kept as the reference."""
    tiles = self.board(planes)
    b, c, h, w = tiles.shape
    g = self.trunk(torch.cat([tiles.mean((2, 3)), tiles.amax((2, 3)), self.scalar(scalars[:, :SCALARS].float())], 1))
    g = g + self.empire(scalars[:, SCALARS:].float())
    features = features.long()
    flat = tiles.flatten(2).transpose(1, 2)

    def tile(x, y, slot):
        present = (x >= 0) & (y >= 0) & (x < w) & (y < h)
        got = torch.gather(flat, 1, (y.clamp(0, h - 1) * w + x.clamp(0, w - 1)).unsqueeze(-1).expand(-1, -1, c))
        return torch.where(present.unsqueeze(-1), got, self.no_tile[slot].expand_as(got))

    ox, oy, tx, ty = features[..., 1], features[..., 2], features[..., 3], features[..., 4]
    both = (ox >= 0) & (tx >= 0)
    delta = torch.stack([torch.where(both, tx - ox, 0), torch.where(both, ty - oy, 0)], -1).float() / max(h, w)
    a = torch.cat([self.kind(features[..., 0].clamp(0, KINDS - 1)),
                   self.parameter((features[..., 5] + 1).clamp(0, PARAMETERS - 1)),
                   self.opponent((features[..., 6] + 1).clamp(0, OPPONENTS - 1)),
                   tile(ox, oy, 0), tile(tx, ty, 1), delta], -1)
    hidden = self.action(a) + self.context(g).unsqueeze(1)
    if hasattr(self, 'distance'):
        reach = torch.maximum((tx - ox).abs(), (ty - oy).abs()).clamp(max=DISTANCES - 2)
        hidden = hidden + self.distance(torch.where(both, reach, DISTANCES - 1))
    return self.score(hidden).squeeze(-1).masked_fill(~mask, -1e9)


class PackedHead(unittest.TestCase):
    def test_matches_the_padded_head(self):
        rng = np.random.default_rng(1)
        model = fresh(5, width=16, blocks=2).eval()
        for p in model.parameters():
            p.data.add_(torch.randn_like(p) * 0.05)
        lists = [np.stack([rng.integers(0, 31, n), *(rng.integers(-1, 11, n) for _ in range(4)), rng.integers(-1, 60, n),
                           rng.integers(-1, 3, n)], 1) for n in (1, 7, 40, 3)]
        f, m = pad_features(lists)
        args = (torch.from_numpy(rng.integers(0, 6, (4, 24, 11, 11)).astype(np.float32)), torch.rand(4, INPUTS),
                torch.from_numpy(f), torch.from_numpy(m))
        with torch.no_grad():
            packed, reference = model(*args)[0], padded_reference(model, *args)
        torch.testing.assert_close(packed[args[3]], reference[args[3]], rtol=1e-5, atol=1e-6)
        self.assertTrue(bool((packed[~args[3]] == -1e9).all()))


if __name__ == '__main__':
    unittest.main()
