"""First-run setup: game folder lookup, the Start page checklist and its endpoints, the model catalog."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import polylearn
sys.path.insert(0, str(polylearn.ROOT / 'dashboard'))
import readiness  # noqa: E402
import server  # noqa: E402
import store  # noqa: E402
from polysharp import locate  # noqa: E402
from polylearn.spectate import enum_names  # noqa: E402

HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def fake_game(folder):
    folder = Path(folder)
    (folder / 'Polytopia_Data').mkdir(parents=True)
    (folder / 'GameAssembly.dll').write_bytes(b'')
    return folder


class GameFolder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.object(locate, 'CONFIG', Path(self.tmp.name) / 'polytopia.local.json')
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_save_accepts_only_a_game_folder(self):
        with self.assertRaises(ValueError):
            locate.save(Path(self.tmp.name) / 'nothing here')
        game = fake_game(Path(self.tmp.name) / 'Polytopia')
        self.assertEqual(locate.save(f'"{game}"'), game.resolve())      # pasted with quotes
        self.assertEqual(locate.saved(), game.resolve())

    def test_saved_folder_beats_a_stale_environment_variable(self):
        game = locate.save(fake_game(Path(self.tmp.name) / 'Polytopia'))
        with mock.patch.dict(os.environ, {'POLYTOPIA_DIR': str(Path(self.tmp.name) / 'gone')}):
            folder, how = locate.game_dir()
        self.assertEqual(folder, game)
        self.assertIn('polytopia.local.json', how)

    def test_valid_environment_variable_wins(self):
        locate.save(fake_game(Path(self.tmp.name) / 'saved'))
        env = fake_game(Path(self.tmp.name) / 'env')
        with mock.patch.dict(os.environ, {'POLYTOPIA_DIR': str(env)}):
            self.assertEqual(locate.game_dir()[0], env)


class Checklist(unittest.TestCase):
    def test_every_check_is_well_formed(self):
        summary = readiness.summary(store.catalog())
        ids = [c['id'] for c in summary['checks']]
        for required in ('packages', 'game', 'dotnet', 'gamedata', 'build', 'engine', 'assets'):
            self.assertIn(required, ids)
        for c in summary['checks']:
            self.assertIn(c['status'], {'ok', 'missing', 'blocked', 'running', 'failed', 'stale', 'optional'}, c)
            self.assertTrue(c['title'] and c['detail'])
        self.assertEqual(summary['ready'], summary['done'] == summary['total'])
        blockers = readiness.blockers()
        self.assertTrue(blockers is None or 'Start here' in blockers)

    def test_versions_compare_numerically(self):
        self.assertGreater(readiness.version_tuple('2.14.0+cpu'), readiness.version_tuple('2.4'))
        self.assertLess(readiness.version_tuple('1.26.4'), readiness.version_tuple('2.0'))


class Catalog(unittest.TestCase):
    def test_committed_models_are_listed_with_descriptions(self):
        models = {m['path']: m for m in store.catalog()}
        notes = json.loads((polylearn.ROOT / 'models/catalog.json').read_text(encoding='utf-8'))
        for key, note in notes.items():
            path = 'models/' + key
            if key.startswith('_') or not (polylearn.ROOT / path).is_file():
                continue
            self.assertIn(path, models, 'models below models/ (league/ too) belong in the library')
            self.assertEqual(models[path]['name'], note['name'])
        self.assertLessEqual(sum(bool(m.get('recommended')) for m in models.values()), 1)


class ActionLabels(unittest.TestCase):
    def test_names_fall_back_to_the_game_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'gamedata').mkdir()
            data = dict(unitData=dict(warrior=dict(idx=2), mindbender=dict(idx=10)), techData=dict(riding=dict(idx=1)),
                        improvementData=dict(lumber_hut=dict(idx=12)))
            (Path(tmp) / 'gamedata/GameLogicData28.json').write_text(json.dumps(data), encoding='utf-8')
            names = enum_names(tmp)
        self.assertEqual(names['UnitData.Type'][2], 'Warrior')
        self.assertEqual(names['TechData.Type'][1], 'Riding')
        self.assertEqual(names['ImprovementData.Type'][12], 'LumberHut')
        self.assertEqual(names['CityReward'][6], 'SuperUnit')


class SetupEndpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        cls.httpd.studio = server.Studio()
        cls.base = f'http://127.0.0.1:{cls.httpd.server_port}'
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def call(self, path, body=None, token=True):
        data = json.dumps(body).encode() if body is not None else None
        headers = {'Content-Type': 'application/json', **({'X-CSRF-Token': self.httpd.studio.token} if token else {})}
        try:
            with HTTP.open(urllib.request.Request(self.base + path, data=data, headers=headers), timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_checklist_and_pages_are_served(self):
        status, body = self.call('/api/setup?log=build')
        self.assertEqual(status, 200)
        self.assertIn('checks', body)
        for name in server.PAGES:
            with HTTP.open(f'{self.base}/{name}', timeout=10) as response:
                self.assertEqual(response.status, 200, name)

    def test_setup_commands_are_checked(self):
        self.assertEqual(self.call('/api/setup/run', {'step': 'build'}, token=False)[0], 403)
        self.assertEqual(self.call('/api/setup/run', {'step': 'rm -rf'})[0], 400)
        status, body = self.call('/api/setup/run', {'step': 'assets', 'path': ''})
        self.assertEqual(status, 400)
        self.assertIn('asset pack', body['error'])
        with mock.patch.object(locate, 'CONFIG', Path(tempfile.gettempdir()) / 'never-written.json'):
            status, body = self.call('/api/setup/game-dir', {'path': 'Z:/definitely/not/polytopia'})
        self.assertEqual(status, 400)
        self.assertIn('GameAssembly.dll', body['error'])


if __name__ == '__main__':
    unittest.main()
