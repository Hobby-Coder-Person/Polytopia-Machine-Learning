"""python -m polylearn: every command leads somewhere."""
import contextlib
import io
import unittest
from unittest import mock

from polylearn import ROOT
from polylearn import __main__ as cli


class Commands(unittest.TestCase):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return cli.main(argv), out.getvalue(), err.getvalue()

    def test_every_command_exists_and_is_listed(self):
        from importlib import import_module
        code, listed, _ = self.run_cli('--help')
        self.assertEqual(code, 0)
        for commands in cli.COMMANDS.values():
            for name, (_, where, _) in commands.items():
                self.assertIn(f'  {name} ', listed)
                if where and where.endswith('.py'):
                    self.assertTrue((ROOT / where).is_file(), where)
                elif where:
                    self.assertTrue(callable(import_module('polylearn.' + where).main), where)

    def test_unknown_command(self):
        code, _, err = self.run_cli('tarin')
        self.assertEqual(code, 2)
        self.assertIn('Unknown command: tarin', err)

    def test_arguments_are_passed_on(self):
        with mock.patch('polylearn.jobs.main') as jobs, mock.patch('sys.argv', ['x']):
            self.assertEqual(cli.main(['compare', 'a.pt', 'b.pt', '--pairs', '3']), 0)
        jobs.assert_called_once_with(['compare', 'a.pt', 'b.pt', '--pairs', '3'])

    def test_doctor_tells_what_is_missing(self):
        import sys
        sys.path.insert(0, str(ROOT / 'dashboard'))
        import readiness
        import store
        item = dict(id='x', title='Engine', status='missing', detail='not built', required=True, command='build it')
        with mock.patch.object(store, 'catalog', list), \
                mock.patch.object(readiness, 'summary', lambda models: dict(checks=[item], ready=False, done=0, total=1)):
            code, out, _ = self.run_cli('doctor')
        self.assertEqual(code, 1)
        self.assertIn('build it', out)

    def test_presets_are_valid_and_flags_win(self):
        from polylearn.perpetual import parse
        from polylearn.recipes import PERPETUAL, PRESETS, SMOKE, validate
        for name, preset in PRESETS.items():
            self.assertLessEqual(set(preset), set(PERPETUAL))
            c = validate(dict(lr=2e-4), {**PERPETUAL, **preset, **SMOKE})
            self.assertEqual((c['lr'], c['shaping']), (2e-4, preset['shaping']))
            self.assertEqual(parse(['--preset', name]).preset, name)


if __name__ == '__main__':
    unittest.main()
