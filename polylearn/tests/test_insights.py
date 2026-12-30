"""What the studio says about a run (dashboard/insights.py), and the files it serves."""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from dashboard import insights, server  # noqa: E402
from polylearn.recipes import PERPETUAL  # noqa: E402


def ratings(scores, games=100, anchor='g0', **extra):
    half = .98 / games ** .5
    return [dict(generation=i + 1, anchor=anchor, anchor_score=s, anchor_lo=max(0, s - half), anchor_hi=min(1, s + half),
                 anchor_games=games, value_loss=.25, value_constant=.5, entropy=.8, kl=.009, seconds=300, **extra)
            for i, s in enumerate(scores)]


def analyse(rows, **config):
    return insights.analyse(dict(ratings=rows, rungs=[], generation=len(rows)), dict(PERPETUAL, **config))


class Insights(unittest.TestCase):
    def level(self, out, ident):
        return next((n['level'] for n in out['notes'] if n['id'] == ident), None)

    def test_a_new_run_has_advice_but_no_claims(self):
        out = analyse([])
        self.assertEqual(out['sheet'], [])
        self.assertFalse([n for n in out['notes'] if n['level'] == 'good'])
        json.dumps(out, allow_nan=False)

    def test_a_clear_lead_is_reported(self):
        self.assertEqual(self.level(analyse(ratings([.62] * 20)), 'strength'), 'good')

    def test_a_lead_within_luck_is_not(self):
        self.assertNotEqual(self.level(analyse(ratings([.52] * 5, games=20)), 'strength'), 'good')

    def test_the_sheet_marks_only_clear_changes(self):
        marks = [b['mark'] for b in analyse(ratings([.5] * 10 + [.51] * 10 + [.65] * 10 + [.5] * 10))['sheet']]
        self.assertEqual([m or '' for m in marks], ['', '', '!', '?'])

    def test_every_block_covers_its_generations_once(self):
        sheet = analyse(ratings([.5] * 27))['sheet']
        self.assertEqual([g for b in sheet for g in range(b['from'], b['to'] + 1)], list(range(1, 28)))


class Pages(unittest.TestCase):
    web = ROOT / 'dashboard/web'

    def test_every_page_file_is_served_and_used(self):
        index = (self.web / 'index.html').read_text(encoding='utf-8')
        used = set(re.findall(r'(?:src|href)="/([\w.]+\.(?:js|css))"', index))
        self.assertEqual(used, set(server.PAGES))
        for name in server.PAGES:
            self.assertTrue((self.web / name).is_file(), name)

    def test_markup_has_no_inline_code(self):
        # The page's security policy blocks it, so it would silently do nothing.
        for path in [self.web / 'index.html', *self.web.glob('*.js')]:
            self.assertIsNone(re.search(r'<[^>]+\s(?:style|onclick|oninput)="', path.read_text(encoding='utf-8')), path.name)

    def test_scripts_only_use_elements_that_exist(self):
        code = '\n'.join(p.read_text(encoding='utf-8') for p in [*self.web.glob('*.js'), self.web / 'index.html'])
        made = set(re.findall(r'\bid="([\w-]+)"', code)) | set(re.findall(r'\bid: \'([\w-]+)\'', code))
        asked = set(re.findall(r"\$\('#([\w-]+)'\)", code))
        made |= {f'replay-{n}' for n in ('a', 'b')}                      # form fields are named by their prefix
        self.assertEqual(asked - made, set())

    def test_every_setting_of_the_form_is_a_real_one(self):
        runs = (self.web / 'runs.js').read_text(encoding='utf-8')
        names = set(re.findall(r"\{name: '(\w+)'", runs)) - {'name', 'init'}
        self.assertEqual(names - set(PERPETUAL), set())


if __name__ == '__main__':
    unittest.main()
