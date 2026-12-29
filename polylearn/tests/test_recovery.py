"""What happens when something goes wrong: dead workers, stale locks, waiting settings, rollbacks, odd requests."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

import polylearn
sys.path.insert(0, str(polylearn.ROOT / 'dashboard'))
import readiness  # noqa: E402
import server  # noqa: E402
import store  # noqa: E402
from polylearn import jobs, locking  # noqa: E402
from polylearn.encoding import CHANNELS, INDEX  # noqa: E402
from polylearn.perpetual import recent_ratings  # noqa: E402
from polylearn.recipes import PERPETUAL  # noqa: E402


class Folder(unittest.TestCase):
    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.folder = Path(held.name)

    def patch(self, target, name, value):
        p = mock.patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)

    def write(self, path, value):
        path = self.folder / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value if isinstance(value, str) else json.dumps(value), encoding='utf-8')
        return path


GONE = dict(pid=0, identity=1, started=5.0)              # a process that no longer exists


@unittest.skipUnless(os.name == 'nt', 'process identities are read from Windows')
class Locks(Folder):
    def setUp(self):
        super().setUp()
        self.patch(locking, 'LOCK', self.folder / 'loop.lock')

    def test_a_dead_owners_lock_is_taken_over(self):
        self.write('loop.lock/owner.json', GONE)
        lock = locking.Lock('mine', 'test')
        self.assertTrue(lock.acquire())
        self.assertEqual(locking.owner()['run'], 'mine')
        with self.assertRaisesRegex(RuntimeError, 'mine'):
            locking.Lock('other', 'test').acquire()
        lock.release()
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_a_lock_without_an_owner_expires(self):
        (self.folder / 'loop.lock').mkdir()
        with self.assertRaisesRegex(RuntimeError, 'unknown'):
            locking.Lock('mine', 'test').acquire()            # its owner may be about to write its name
        old = time.time() - 2 * locking.OWNERLESS
        os.utime(self.folder / 'loop.lock', (old, old))
        self.assertTrue(locking.Lock('mine', 'test').acquire())

    def test_a_newer_lock_is_put_back(self):
        self.write('loop.lock/owner.json', dict(GONE, run='new'))
        locking.take_away(dict(GONE, run='old'))
        self.assertEqual(locking.owner()['run'], 'new')


class Projections(Folder):
    def setUp(self):
        super().setUp()
        for name, path in (('ROOT', self.folder), ('WATCH', self.folder / 'watch'), ('PERPETUAL', self.folder / 'perpetual')):
            self.patch(store, name, path)

    def test_a_recording_whose_worker_died_has_failed(self):
        self.write('watch/a/meta.json', dict(status='running', a='x', frames=3))
        self.assertEqual(store.watches()[0]['status'], 'running')
        self.write('watch/a/worker.json', GONE)
        self.write('watch/a/console.log', 'Traceback\nRuntimeError: no engine\n')
        self.assertEqual(store.watches()[0]['status'], 'failed')
        self.assertIn('no engine', store.watch_frames('a')['meta']['error'])

    def test_a_recording_that_never_began_has_failed(self):
        self.write('watch/b/worker.json', GONE)
        self.assertEqual(store.watch_frames('b')['meta']['status'], 'failed')

    def test_a_run_that_died_before_its_first_state_is_shown(self):
        self.write('perpetual/r/worker.json', dict(GONE, name='My run'))
        self.write('perpetual/r/console.log', 'No model at x.pt\n')
        run, = store.runs()
        self.assertEqual((run['name'], run['status'], run['can_resume'], run['live']), ('My run', 'failed', False, False))
        self.assertIn('No model at x.pt', run['error'])
        self.assertIn('No model', store.run_detail('r')['log'])

    def test_promotions_are_counted_over_the_whole_run(self):
        row = dict(generation=1, rung=1, candidate='g1', anchor='g0', alpha=.01)
        rows = [dict(row, verdict=dict(status='PASS' if k % 3 else 'INCONCLUSIVE', pairs=1, score=.5)) for k in range(99)]
        self.write('perpetual/r/state.json', dict(status='stopped', promotions=rows))
        self.assertEqual(store.runs()[0]['promoted'], 66)

    def test_waiting_changes_are_kept(self):
        self.write('perpetual/r/config.json', dict(PERPETUAL, seed=1))
        run = dict(id='r', generation=3)
        self.assertEqual(server.run_changes(run, dict(lr=1e-4)), dict(lr=1e-4))
        self.write('perpetual/r/recipe.patch.json', dict(lr=1e-4))
        self.assertEqual(server.run_changes(run, dict(games=200)), dict(lr=1e-4, games=200))
        self.assertEqual(server.run_changes(run, dict(lr=PERPETUAL['lr'])), {})          # taken back


class Requests(unittest.TestCase):
    def test_only_plain_asset_names(self):
        for name in ('manifest.json', 'units/warrior.webp', 'a/b/c-d_e.webp'):
            self.assertTrue(server.ASSET.fullmatch(name), name)
        for name in ('/host/share/x.json', '//host/x.json', '\\\\host\\x.json', 'C:/x.json', 'C:x.json', '../x.json', 'a/../x.json', 'a/x.js',
                     'x.json:s', 'a//x.json', 'x.json\n'):
            self.assertFalse(server.ASSET.fullmatch(name), name)

    def test_one_service_per_port(self):
        first = server.Server(('127.0.0.1', 0), server.Handler)
        try:
            with self.assertRaises(OSError):
                server.Server(('127.0.0.1', first.server_port), server.Handler)
        finally:
            first.server_close()

    def test_set_up_everything_is_named_before_its_steps(self):
        with mock.patch.object(readiness, 'task', lambda step: dict(status='running' if step in ('build', 'all') else 'complete')):
            self.assertEqual(readiness.running(), 'all')

    def test_switches_of_the_training_command(self):
        for flag, value in (('--symmetry', True), ('--no-vision', False)):
            with mock.patch.object(jobs, 'execute', return_value={}) as run, mock.patch('builtins.print'):
                jobs.main(['train', flag, '--out', 'x'])
            self.assertIs(run.call_args.args[1][flag.rpartition('-')[2]], value)


class Ladder(unittest.TestCase):
    def test_a_rollback_starts_the_evidence_afresh(self):
        rating = [dict(generation=g, anchor='g0', anchor_score=.3) for g in range(1, 6)]
        self.assertEqual(len(recent_ratings(dict(ratings=rating, rollbacks=[]), 0, 2)), 2)
        self.assertEqual(recent_ratings(dict(ratings=rating, rollbacks=[dict(generation=5)]), 0, 2), [])
        self.assertEqual(len(recent_ratings(dict(ratings=rating, rollbacks=[dict(generation=4)]), 0, 2)), 1)


class FairSearch(unittest.TestCase):
    """A toy engine: action 1 ends the turn, action 0 uncovers a tile that shows a won position."""
    class Worker:
        metadata = dict(action_kinds=['EndTurnCommand', 'MoveCommand'])

        def __init__(self):
            self.state = {0: 0}

        def reply(self, env):
            planes = np.zeros((len(CHANNELS), 3, 3), np.float32)
            planes[INDEX['visible']].reshape(-1)[:1 + self.state[env]] = 1
            rows = np.array([[1, 0, 0, 1, 0, -1, -1], [0, -1, -1, -1, -1, -1, -1]], np.int32)
            return dict(agent=1, turn=1, observation=dict(planes=planes), action_features=rows, action_count=2, scores=[], state=self.state[env])

        def send(self, op, requests):
            self.out = []
            for r in requests:
                if r['op'] == 'load':
                    self.state[r['env']] = r['state']
                elif r['op'] == 'step' and r['action'] == 0:
                    self.state[r['env']] += 1
                self.out.append(self.reply(r['env']))

        def receive(self):
            return self.out

    class Player:
        """Greedy ends the turn at once, the others explore first; a position is worth what is uncovered."""
        def __init__(self, greedy):
            self.greedy = greedy

        def act(self, replies, *_):
            known = [int((r['observation']['planes'][INDEX['visible']] > 0).sum()) for r in replies]
            return [1 if self.greedy or k > 1 else 0 for k in known], None, [float(k > 1) for k in known]

    def plan(self, fair):
        from polylearn import search
        from polylearn.model import fresh
        s = search.TurnSearch(fresh(0, width=8, blocks=1), dict(shaping=0.0, city_shaping=0.0), k=2, pool=[self.Worker()], fair=fair)
        s.greedy, s.policy, s.inputs = self.Player(True), self.Player(False), lambda reply, game, code=None: reply
        slot = dict(worker=0, main=0, cands=[1, 2], reply=self.Worker().reply(0), game=None, steps=0)
        with mock.patch.object(search, 'ending', lambda reply, game: None), mock.patch.object(search, 'score_diff', lambda *_: 0.0), \
                mock.patch.object(search, 'city_diff', lambda *_: 0.0), mock.patch.object(search, 'END_TURN', 0):
            return s.plan([slot])[0][1], s.stats

    def test_a_plan_is_not_chosen_for_what_it_uncovers(self):
        self.assertEqual(self.plan(fair=False)[0], [0, 1])         # it looked under the fog
        actions, stats = self.plan(fair=True)
        self.assertEqual(actions, [1])
        self.assertEqual(stats['uncovered'], 1)


@unittest.skipUnless(os.name == 'nt', 'process identities are read from Windows')
class Spawned(Folder):
    def test_worker_file_names_the_process(self):
        process = server.spawn([sys.executable, '-c', 'pass'], self.folder / 'x.log', self.folder / 'worker.json', name='N')
        process.wait(30)
        row = json.loads((self.folder / 'worker.json').read_text())
        self.assertEqual((row['pid'], row['name']), (process.pid, 'N'))
        self.assertIsInstance(process, subprocess.Popen)


if __name__ == '__main__':
    unittest.main()
