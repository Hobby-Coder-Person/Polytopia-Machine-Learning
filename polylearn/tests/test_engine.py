"""Integration tests against the real engine (Polysharp.Native). About half a minute."""
import unittest

import torch

import polylearn  # noqa: F401
from polylearn import loop
from polylearn.arena import (REGULAR_TRIBES, Arena, Game, Policy, pair_scores, paired_games, seed_of, tribe_pool,
                             tribes_for)
from polylearn.encoding import INPUTS, SCALARS, Rollout
from polylearn.model import fresh
from polylearn.recipes import PERPETUAL, validate

CONFIG = validate(dict(games=6, modes='1,2', turns=4, domination_turns=5, workers=2, envs_per_worker=3, cores=3,
                       minibatch=128, seed=7), PERPETUAL)


class Engine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        torch.set_num_threads(1)
        try:
            cls.arena = Arena(workers=2, envs_per_worker=3, size=11, seed=1)
        except (OSError, RuntimeError, ValueError) as error:   # no Release build, no game install, or not Windows
            raise unittest.SkipTest(f'the real engine is not available here: {error}')
        cls.model = fresh(0, width=16, blocks=1).eval()

    @classmethod
    def tearDownClass(cls):
        cls.arena.close()

    def test_tribes_and_seeds_are_deterministic(self):
        self.assertEqual(tribes_for(123, REGULAR_TRIBES), tribes_for(123, REGULAR_TRIBES))
        self.assertNotEqual(*tribes_for(123, REGULAR_TRIBES))
        self.assertEqual(seed_of(1, 2, 3, 4), seed_of(1, 2, 3, 4))
        self.assertLess(seed_of(10 ** 9, 9, 10 ** 6, 10 ** 5), 2 ** 31)
        self.assertEqual(tribe_pool('4,5'), (4, 5))

    def test_self_play_records_both_seats_and_finishes(self):
        rollout = Rollout()
        games = [Game(i, seed_of(3, 0, 0, i), tribes_for(seed_of(3, 0, 0, i), REGULAR_TRIBES), {1: 'p', 2: 'p'}, record=(1, 2),
                      mode=1 + i % 2, turns=4)
                 for i in range(4)]
        results = self.arena.play(games, {'p': Policy(self.model, 1.0)}, rollout=rollout)
        self.assertEqual([r.index for r in results], [0, 1, 2, 3])
        self.assertTrue(all(r.turns == 4 and r.score1 in (0, .5, 1) for r in results))
        self.assertEqual([r.ending for r in results], ['limit', 'cap', 'limit', 'cap'])
        data = rollout.finish()
        self.assertEqual(set(data['seat']), {1, 2})
        self.assertEqual(len(data['offsets']), len(data['action']) + 1)

    def test_paired_games_swap_seats(self):
        seeds = [seed_of(3, 1, 0, k) for k in range(2)]
        games = paired_games(('a', 'b'), seeds, REGULAR_TRIBES, (1, 2), {1: 4, 2: 5})
        self.assertEqual([g.seats[1] for g in games], ['a', 'b', 'a', 'b'])
        self.assertEqual([(g.mode, g.turns) for g in games], [(1, 4), (1, 4), (2, 5), (2, 5)])
        results = self.arena.play(games, {'a': Policy(self.model, 0.5), 'b': Policy(self.model, 0.5)})
        scores = pair_scores(results, 'a')
        self.assertEqual(len(scores), 4)

    def test_expert_seats_record_the_ai_choice(self):
        from polylearn.arena import EXPERT
        rollout = Rollout()
        games = [Game(i, seed_of(5, 0, 0, i), tribes_for(seed_of(5, 0, 0, i), REGULAR_TRIBES), {1: EXPERT, 2: EXPERT},
                      record=(1, 2), difficulty=3, mode=2, turns=5) for i in range(2)]
        results = self.arena.play(games, {}, rollout=rollout)
        data = rollout.finish()
        self.assertEqual(len(results), 2)
        self.assertGreater(len(data['action']), 20)
        counts = data['offsets'][1:] - data['offsets'][:-1]
        self.assertTrue(((data['action'] >= 0) & (data['action'] < counts)).all())

    def test_search_plays_whole_games_against_the_bot(self):
        from polylearn.search import TurnSearch, bot_games
        rollout = Rollout()
        with TurnSearch(self.model, CONFIG, k=2, workers=1, seed=1) as search:
            results = search.play(bot_games(dict(CONFIG, modes='2'), 2, 0, 3), rollout=rollout)
        self.assertEqual(len(results), 2)
        self.assertGreater(search.stats['candidates'], 0)
        self.assertGreater(search.stats['uncovered'], 0)          # plans that lift the fog stop there
        self.assertEqual(len(search.ruins), 1)
        data = rollout.finish()                     # search distillation: the chosen plans, labelled
        counts = data['offsets'][1:] - data['offsets'][:-1]
        self.assertGreater(len(data['action']), 5)
        self.assertTrue(((data['action'] >= 0) & (data['action'] < counts)).all())

    def test_bot_games_end_at_the_turn_limit(self):
        scores, results = loop.bot_match(self.arena, self.model, 2, 0, CONFIG, 7, 0)
        self.assertEqual(len(scores), 2)
        self.assertEqual([r.mode for r in results], [1, 2])
        self.assertEqual(results[0].ending, 'engine')       # Perfection: the engine ends bot games itself
        self.assertIn(results[1].ending, ('cap', 'conquest', 'engine'))

    def test_one_generation_learns_without_error(self):
        model = fresh(1, width=16, blocks=1).eval()
        data, finals, play = loop.selfplay(self.arena, model, CONFIG, 7, 1)
        self.assertEqual(play['games'], CONFIG['games'])
        self.assertEqual(set(play['modes']), {'Perfection', 'Domination'})
        self.assertEqual(data['scalars'].shape[1], INPUTS)
        empire = data['scalars'][:, SCALARS:]
        self.assertTrue((empire[:, -24:].sum(1) == 1).all())                    # exactly one tribe
        self.assertTrue((empire[:, 16:80].sum(1) >= 1).all())                   # every player owns the basic tech
        self.assertTrue((empire[:, 7] > 0).all())                               # and a city to decide from
        learned = loop.learn(model, loop.ppo.optimizer_for(model, 1e-3), data, finals, CONFIG)
        self.assertTrue(learned['epochs'])
        self.assertIsNotNone(learned['prequential']['value_loss'])


if __name__ == '__main__':
    unittest.main()
