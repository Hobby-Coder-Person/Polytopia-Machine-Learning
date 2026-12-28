"""Strategy codes, model migration to v3, multi-player endings and league weighting (no engine needed)."""
import io
import unittest

import numpy as np
import torch

import polylearn  # noqa: F401
from polylearn import strategy
from polylearn.arena import Game, ending, tribes_for
from polylearn.encoding import CHANNELS, INDEX, SCALARS, STRATEGY, Rollout
from polylearn.model import fresh, load


def planes_with(units):
    p = np.zeros((len(CHANNELS), 5, 5), np.float32)
    for k, unit in enumerate(units):
        p[INDEX['unit_type'], k // 5, k % 5] = unit
        p[INDEX['unit_self'], k // 5, k % 5] = 1
    return p


class Codes(unittest.TestCase):
    def test_army_counts_own_units_by_class(self):
        p = planes_with([8, 8, 4, 2])
        p[INDEX['unit_type'], 4, 4], p[INDEX['unit_enemy'], 4, 4] = 3, 1      # an enemy rider is not counted
        np.testing.assert_array_equal(strategy.army(p), [1, 1, 2, 0, 0, 0])

    def test_hindsight_uses_the_following_turns_of_the_same_player(self):
        r = Rollout()
        armies = {1: [2], 2: [8, 8], 3: [4, 4, 4], 4: [4]}
        step = 0
        for turn, units in armies.items():
            for _ in range(2):                      # two decisions per turn
                scalars = np.zeros(SCALARS, np.float32); scalars[0] = turn / 100
                r.add(planes_with(units), scalars, np.zeros((1, 7)), 0, 0, 0, 0, 0, 0, 1, step); step += 1
        z = strategy.hindsight(r.finish(), horizon=2)
        np.testing.assert_allclose(z[0], strategy.code([0, 0, 2, 0, 0, 0]) * 0 + strategy.code([0, 3, 2, 0, 0, 0]))
        np.testing.assert_allclose(z[4], strategy.code([0, 1, 0, 0, 0, 0]))
        np.testing.assert_array_equal(z[6], strategy.NONE)             # last turn: nothing follows
        self.assertEqual(z.shape[1], STRATEGY)


class Migration(unittest.TestCase):
    def test_v2_model_loads_with_identical_outputs(self):
        model = fresh(3, width=16, blocks=1).eval()
        state = model.state_dict()
        v2 = dict(state, **{'scalar.0.weight': state['scalar.0.weight'][:, :SCALARS - STRATEGY]})
        buffer = io.BytesIO()
        torch.save(dict(architecture='polynet-v2', config=model.config, metadata={}, state=v2), buffer)
        buffer.seek(0)
        path = 'test_migrate.tmp.pt'
        with open(path, 'wb') as out:
            out.write(buffer.getvalue())
        try:
            migrated, meta = load(path)
        finally:
            import os
            os.remove(path)
        self.assertEqual(meta['migrated_from'], 'polynet-v2')
        rng = np.random.default_rng(0)
        planes = torch.from_numpy(rng.integers(0, 4, (2, len(CHANNELS), 6, 6)).astype(np.float32))
        scalars = torch.rand(2, SCALARS - STRATEGY)
        features = torch.from_numpy(np.stack([np.array([[0, 1, 1, 2, 2, -1, -1], [1, 0, 0, -1, -1, 3, -1]])] * 2))
        mask = torch.ones(2, 2, dtype=torch.bool)
        with torch.no_grad():
            reference = fresh(3, width=16, blocks=1).eval()
            reference.load_state_dict(dict(state, **{'scalar.0.weight': torch.cat(
                [state['scalar.0.weight'][:, :SCALARS - STRATEGY], torch.zeros(state['scalar.0.weight'].shape[0], STRATEGY)], 1)}))
            a = reference(planes, scalars, features, mask)
            b = migrated(planes, torch.cat([scalars, torch.rand(2, STRATEGY) * 0], 1), features, mask)
        torch.testing.assert_close(a[0], b[0]); torch.testing.assert_close(a[1], b[1])


class Endings(unittest.TestCase):
    def reply(self, cities, scores=None, **kw):
        scores = scores or {k: 100 for k in cities}
        return dict(turn=5, action_count=3, scores=[dict(id=k, cities=c, score=scores[k]) for k, c in cities.items()], **kw)

    def test_free_for_all(self):
        game = Game(0, 1, [2, 4, 6, 7], {1: 'model', 2: 'bot', 3: 'bot', 4: 'bot'}, mode=2, turns=50)
        self.assertIsNone(ending(self.reply({1: 2, 2: 1, 3: 0, 4: 1}), game))
        self.assertEqual(ending(self.reply({1: 0, 2: 1, 3: 3, 4: 1}), game), (0.0, 'conquest'))
        self.assertEqual(ending(self.reply({1: 4, 2: 0, 3: 0, 4: 0}), game), (1.0, 'conquest'))
        capped = self.reply({1: 2, 2: 1, 3: 3, 4: 1}, {1: 900, 2: 100, 3: 1000, 4: 5}, truncated=True)
        self.assertEqual(ending(capped, game), (0.0, 'cap'))

    def test_tribes_for_two_players_is_unchanged_and_distinct_for_more(self):
        self.assertEqual(len(set(tribes_for(9, (2, 4, 6, 7, 8), 4))), 4)
        self.assertEqual(tribes_for(9, (2, 4, 6, 7, 8)), tribes_for(9, (2, 4, 6, 7, 8), 2))


if __name__ == '__main__':
    unittest.main()


class RemotePacking(unittest.TestCase):
    def test_pack_round_trip_is_exact(self):
        import tempfile
        from pathlib import Path
        from polylearn import remote
        r = Rollout()
        rng = np.random.default_rng(1)
        for k in range(5):
            planes = rng.integers(0, 40, (len(CHANNELS), 4, 4)).astype(np.float32)
            planes[INDEX['unit_health']] = rng.integers(0, 1500, (4, 4)) / 100
            r.add(planes, rng.random(SCALARS), rng.integers(-1, 5, (3, 7)), 1, -.5, .2, .1, 0, 7, 1, k)
        data = r.finish()
        finals = {(7, 1): (1.0, 0.25, 2.0)}
        with tempfile.TemporaryDirectory() as tmp:
            remote.pack(data, finals, Path(tmp))
            back, fin = remote.unpack(Path(tmp))
        self.assertEqual(fin, finals)
        for key, value in data.items():
            np.testing.assert_array_equal(back[key], value)


class InferenceServer(unittest.TestCase):
    def test_remote_model_matches_local_and_falls_back(self):
        import socket
        import threading
        from polylearn import inference
        model = fresh(5, width=16, blocks=1).eval()
        probe = socket.create_server(('127.0.0.1', 0)); port = probe.getsockname()[1]; probe.close()
        threading.Thread(target=inference.serve, args=('127.0.0.1', port), daemon=True).start()
        import time
        for _ in range(50):
            try:
                socket.create_connection(('127.0.0.1', port), timeout=1).close(); break
            except OSError:
                time.sleep(0.1)
        served = inference.RemoteModel(model, f'127.0.0.1:{port}')
        rng = np.random.default_rng(2)
        planes = torch.from_numpy(rng.integers(0, 4, (3, len(CHANNELS), 6, 6)).astype(np.float32))
        scalars = torch.rand(3, SCALARS)
        features = torch.from_numpy(np.stack([np.array([[0, 1, 1, 2, 2, -1, -1], [4, 0, 0, -1, -1, 3, -1]])] * 3))
        mask = torch.ones(3, 2, dtype=torch.bool)
        with torch.no_grad():
            a, b = model(planes, scalars, features, mask), served(planes, scalars, features, mask)
        torch.testing.assert_close(a[0], b[0]); torch.testing.assert_close(a[1], b[1])
        self.assertEqual(served.stats['remote'], 1)
        dead = inference.RemoteModel(model, '127.0.0.1:1', retry_s=0.0)
        with torch.no_grad():
            c = dead(planes, scalars, features, mask)
        torch.testing.assert_close(a[0], c[0])
        self.assertEqual((dead.stats['local'], dead.stats['errors']), (1, 1))
