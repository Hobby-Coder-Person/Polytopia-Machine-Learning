"""Range: the v4 network parts, mixed map sizes, free-for-all self-play and the range defaults."""
from pathlib import Path
import unittest

import numpy as np
import torch

import polylearn  # noqa: F401
from polylearn import loop, ppo, units
from polylearn.arena import Game, Result, ffa_ending, ranks
from polylearn.encoding import INDEX, OFF_BOARD, Rollout, merge, pad_features
from polylearn.model import FEATURES, PolyNet, fresh, upgrade
from polylearn.recipes import CLASSIC, PERPETUAL, RECIPE, horizon, validate

ROOT = Path(__file__).resolve().parents[2]


def board(rng, n, size, armies=True):
    """Random observations ``[n, 24, size, size]`` with units of both sides and their legal lists."""
    planes = np.zeros((n, 24, size, size), np.float32)
    planes[:, INDEX['terrain']] = rng.integers(1, 8, (n, size, size))
    if armies:
        kind = np.where(rng.random((n, size, size)) < .2, rng.choice([2, 3, 4, 8, 9, 19, 42], (n, size, size)), 0)
        planes[:, INDEX['unit_type']] = kind
        planes[:, INDEX['unit_self']] = (kind > 0) & (rng.random((n, size, size)) < .5)
        planes[:, INDEX['unit_enemy']] = (kind > 0) & (planes[:, INDEX['unit_self']] == 0)
        planes[:, INDEX['unit_health']] = (kind > 0) * 1.0
    lists = []
    for _ in range(n):
        f = rng.integers(0, size, (12, 7))
        f[:, 0] = rng.integers(0, 6, 12); f[:, 5:] = -1; f[0, 1:5] = -1
        lists.append(f)
    return planes, lists


def run(model, planes, lists):
    features, mask = pad_features(lists)
    with torch.no_grad():
        return model(torch.from_numpy(planes), torch.zeros(len(lists), 20), torch.from_numpy(features), torch.from_numpy(mask))


class Units(unittest.TestCase):
    def test_table_matches_the_installed_game_data(self):
        path = ROOT / 'gamedata/GameLogicData28.json'
        if not path.is_file():
            raise unittest.SkipTest('gamedata/ is extracted from a local install')
        self.assertEqual(units.from_gamedata(path), units.UNITS)


class Network(unittest.TestCase):
    def test_upgrade_keeps_every_output(self):
        rng = np.random.default_rng(0)
        old = fresh(2, width=16, blocks=2, features=())
        with torch.no_grad():
            for p in old.parameters():
                p.add_(torch.randn_like(p) * 0.05)
        old.eval()
        planes, lists = board(rng, 5, 11)
        before = run(old, planes, lists)
        upgrade(old)
        self.assertEqual(old.config['features'], list(FEATURES))
        after = run(old, planes, lists)
        for x, y in zip(before, after):
            torch.testing.assert_close(x, y, rtol=0, atol=0)

    def test_a_padded_board_computes_what_it_computes_alone(self):
        rng = np.random.default_rng(1)
        model = fresh(3, width=16, blocks=2)
        with torch.no_grad():
            for p in model.parameters():
                p.add_(torch.randn_like(p) * 0.05)
        model.eval()
        small, small_lists = board(rng, 3, 11)
        large, large_lists = board(rng, 2, 16)
        rollout = Rollout()
        for k in range(3):
            rollout.add(small[k], np.zeros(20), small_lists[k], 0, 0.0, 0.0, 0.0, 0.0, 0, 1, k)
        for k in range(2):
            rollout.add(large[k], np.zeros(20), large_lists[k], 0, 0.0, 0.0, 0.0, 0.0, 1, 1, k)
        data = rollout.finish()
        self.assertEqual(data['planes'].shape[-2:], (16, 16))
        self.assertEqual(list(data['extent']), [11, 11, 11, 16, 16])
        self.assertTrue((data['planes'][:3, INDEX['terrain'], 11:] == OFF_BOARD).all())
        logits, value = run(model, data['planes'].astype(np.float32), small_lists + large_lists)
        alone_small = run(model, small, small_lists)
        alone_large = run(model, large, large_lists)
        torch.testing.assert_close(value[:3], alone_small[1], rtol=1e-5, atol=1e-5)
        torch.testing.assert_close(value[3:], alone_large[1], rtol=1e-5, atol=1e-5)
        torch.testing.assert_close(logits[:3, :12], alone_small[0][:, :12], rtol=1e-5, atol=1e-5)
        # ppo.batch crops a single-size selection back to its own board
        planes, *_ = ppo.batch(data, np.array([0, 2]))
        self.assertEqual(tuple(planes.shape[-2:]), (11, 11))
        chunks = ppo.minibatches(data, 5, 2, np.random.default_rng(0))
        self.assertEqual(sorted(int(i) for c in chunks for i in c), [0, 1, 2, 3, 4])
        self.assertTrue(all(len(set(data['extent'][c])) == 1 for c in chunks))
        both = merge([data, rollout.finish()])
        self.assertEqual(len(both['action']), 10)

    def test_training_stays_finite_with_a_board_size_seen_once(self):
        """A size with a single decision makes a one-decision minibatch, whose advantage std is NaN."""
        rng = np.random.default_rng(4)
        small, small_lists = board(rng, 5, 11)
        large, large_lists = board(rng, 1, 16)
        rollout = Rollout()
        for k in range(5):
            rollout.add(small[k], np.zeros(20), small_lists[k], 1, -2.0, 0.0, 0.0, 0.0, 0, 1, k)
        rollout.add(large[0], np.zeros(20), large_lists[0], 1, -2.0, 0.0, 0.0, 0.0, 1, 1, 0)
        data = rollout.finish()
        chunks = ppo.minibatches(data, 6, 4, np.random.default_rng(0))
        self.assertEqual(sorted(len(c) for c in chunks), [1, 2, 3])     # 5 small split 3 + 2, not 4 + 1
        model = fresh(0, width=16, blocks=1)
        adv = np.linspace(-1, 1, 6).astype(np.float32)
        ppo.train(model, ppo.optimizer_for(model, 1e-3), data, adv, adv, epochs=2, minibatch=4)
        self.assertTrue(all(torch.isfinite(p).all() for p in model.parameters()))

    def test_threat_planes_see_an_archer_at_its_real_reach(self):
        planes = np.zeros((1, 24, 11, 11), np.float32)
        planes[0, INDEX['terrain']] = 3
        planes[0, INDEX['unit_type'], 5, 5] = 9          # archer: range 2, movement 1, dash
        planes[0, INDEX['unit_enemy'], 5, 5] = 1
        planes[0, INDEX['unit_health'], 5, 5] = 1.0
        threat = PolyNet(width=8, blocks=1, features=FEATURES).threats(torch.from_numpy(planes))[0] * 4
        reach, in_range, moves = threat[4], threat[6], threat[7]          # enemy planes (scaled back by 4)
        self.assertEqual(float(reach[5, 8]), 1.0)                          # distance 3: move 1 + range 2
        self.assertEqual(float(reach[5, 9]), 0.0)
        self.assertEqual(float(in_range[5, 7]), 1.0)                       # distance 2 without moving
        self.assertEqual(float(in_range[5, 8]), 0.0)
        self.assertEqual(float(moves[6, 6]), 1.0)
        self.assertEqual(float(threat[:4].abs().sum()), 0.0)               # nothing of our own


class FreeForAll(unittest.TestCase):
    def reply(self, cities, scores, turn=10, **extra):
        return dict(turn=turn, action_count=5, scores=[dict(id=k, cities=cities[k], score=scores[k]) for k in cities], **extra)

    def test_ranks_order_survivors_by_score_and_the_fallen_by_how_long_they_lasted(self):
        reply = self.reply({1: 3, 2: 0, 3: 2, 4: 0}, {1: 500, 2: 900, 3: 800, 4: 100})
        out = ranks(reply, {2: 7, 4: 4})
        self.assertEqual(sorted(out, key=out.get, reverse=True), [3, 1, 2, 4])
        for seat, expected in {3: 1.0, 1: 2 / 3, 2: 1 / 3, 4: 0.0}.items():
            self.assertAlmostEqual(out[seat], expected)
        tied = ranks(self.reply({1: 1, 2: 1, 3: 0}, {1: 5, 2: 5, 3: 0}), {3: 2})
        self.assertEqual(tied, {1: 0.75, 2: 0.75, 3: 0.0})

    def test_a_free_for_all_ends_with_one_player_left(self):
        game = Game(0, 1, [2, 4, 6], {1: 'p', 2: 'p', 3: 'p'}, record=(1, 2, 3), mode=2, turns=60)
        self.assertIsNone(ffa_ending(self.reply({1: 2, 2: 1, 3: 0}, {1: 5, 2: 5, 3: 0}), game, {3: 4}))
        score1, how = ffa_ending(self.reply({1: 0, 2: 4, 3: 0}, {1: 5, 2: 5, 3: 0}), game, {3: 4, 1: 9})
        self.assertEqual((score1, how), (0.5, 'conquest'))
        result = Result(0, 1, [2, 4, 6], game.seats, score1, 10, 99, {}, True, outcome={1: 0.5, 2: 1.0, 3: 0.0}, ending=how)
        cfg = validate({}, PERPETUAL)
        self.assertEqual([loop.result_value(result, seat, cfg) for seat in (1, 2, 3)], [0.0, 1.0, -1.0])

    def test_without_the_lead_reward_the_return_is_the_result(self):
        data = dict(action=np.zeros(3, np.int64), game=np.zeros(3, np.int64), seat=np.ones(3, np.int64), step=np.arange(3),
                    value=np.zeros(3, np.float32), potential=np.array([0.0, 2.0, 5.0], np.float32),
                    cities=np.array([0.0, 1.0, 3.0], np.float32))
        finals = {(0, 1): (1.0, 20.0, 6.0)}            # a win with a 20,000-point and six-city lead
        _, _, with_lead = ppo.targets(data, finals, 0.25, 0.95, 0.2)
        _, _, win_only = ppo.targets(data, finals, 0.25, 0.95, 0.2, lead=False)
        self.assertAlmostEqual(float(with_lead[0]), 1.0 + 0.25 * 20 + 0.2 * 6, places=5)
        self.assertAlmostEqual(float(win_only[0]), 1.0, places=5)
        self.assertAlmostEqual(float(win_only[2]), 1.0 - 0.25 * 5 - 0.2 * 3, places=5)

    def test_horizon_grows_with_the_map_and_the_players(self):
        cfg = validate({}, PERPETUAL)
        self.assertEqual(horizon(cfg, 2, 11, 2), cfg['domination_turns'])
        self.assertEqual(horizon(cfg, 2, 16, 4), cfg['domination_turns'] + 10 + 10)
        self.assertEqual(horizon(cfg, 1, 16, 4), cfg['turns'])
        self.assertEqual(horizon(dict(cfg, scale_turns=False), 2, 16, 4), cfg['domination_turns'])

    def test_bot_mix_cycles_the_number_of_bots_on_maps_that_fit(self):
        cfg = validate(dict(bot_players=3, bot_mix=True), PERPETUAL)
        self.assertEqual([loop.bot_count(cfg, k) for k in range(4)], [1, 2, 3, 1])
        self.assertEqual(loop.bot_count(dict(cfg, bot_mix=False), 0), 3)
        games = [loop.bot_game(k, 5, (2, 4, 6, 7), 'm', cfg, 2, 50, 3, 11, bots=loop.bot_count(cfg, k)) for k in range(3)]
        self.assertEqual([(len(g.tribes), g.size) for g in games], [(2, 11), (3, 14), (4, 14)])

    def test_a_run_refuses_a_recipe_key_it_does_not_know(self):
        import tempfile
        from polylearn import perpetual
        with tempfile.TemporaryDirectory() as folder:
            run = perpetual.Run(Path(folder) / 'demo', validate({}, PERPETUAL), companion=True)
            with self.assertRaises(ValueError):
                run.apply_changes(dict(no_such_key=1), 'test')
            self.assertEqual(run.apply_changes(dict(entropy_coef=0.003), 'test'), {'entropy_coef': [0.01, 0.003]})

    def test_measurement_tools_keep_the_classic_setup(self):
        c = validate({}, dict(RECIPE, **CLASSIC, seed=1))
        self.assertEqual((c['modes'], c['tribes'], c['sizes'], c['ffa_fraction']), ('2', 'regular', '', 0.0))


class Engine(unittest.TestCase):
    def test_free_for_all_and_mixed_sizes_in_one_generation(self):
        try:
            cfg = validate(dict(games=6, modes='2', domination_turns=6, workers=2, envs_per_worker=3, cores=3, minibatch=64,
                                ffa_fraction=0.5, ffa_players=4, sizes='11,14', seed=5, ffa_bots=0.0), PERPETUAL)
            arena = loop.open_arena(cfg, 1)
        except (OSError, RuntimeError, ValueError) as error:
            raise unittest.SkipTest(f'the real engine is not available here: {error}')
        torch.set_num_threads(1)
        try:
            model = fresh(0, width=16, blocks=1).eval()
            data, finals, stats = loop.selfplay(arena, model, cfg, cfg['seed'], 1)
        finally:
            arena.close()
        self.assertGreater(stats['ffa_games'], 0)
        self.assertGreater(len(set(data['extent'])), 1)
        seats = {(int(g), int(s)) for g, s in zip(data['game'], data['seat'])}
        self.assertTrue(seats <= set(finals))
        self.assertTrue(any(s > 2 for _, s in seats))           # free-for-all seats beyond two are recorded
        learned = loop.learn(model, ppo.optimizer_for(model, 1e-4), data, finals, cfg)
        self.assertGreater(len(learned['epochs']), 0)

    def test_free_for_alls_mix_learner_copies_with_built_in_bots(self):
        try:
            cfg = validate(dict(games=4, modes='2', domination_turns=5, workers=2, envs_per_worker=2, cores=3, minibatch=64,
                                ffa_fraction=1.0, league_fraction=0.0, ffa_players=4, sizes='11', seed=9, ffa_bots=0.5), PERPETUAL)
            arena = loop.open_arena(cfg, 1)
        except (OSError, RuntimeError, ValueError) as error:
            raise unittest.SkipTest(f'the real engine is not available here: {error}')
        torch.set_num_threads(1)
        try:
            model = fresh(0, width=16, blocks=1).eval()
            data, finals, stats = loop.selfplay(arena, model, cfg, cfg['seed'], 1)
        finally:
            arena.close()
        self.assertEqual(stats['ffa_games'], 4)
        self.assertGreater(stats['ffa_mixed_games'], 0)               # some tables had bots in them
        self.assertEqual(stats['bot_train_games'], 0)                 # and are not counted as duels against the bot
        seats = {(int(g), int(s)) for g, s in zip(data['game'], data['seat'])}
        self.assertTrue(seats <= set(finals))
        self.assertTrue(all(-1.0 <= finals[k][0] <= 1.0 for k in seats))
        learned = loop.learn(model, ppo.optimizer_for(model, 1e-4), data, finals, cfg)
        self.assertGreater(len(learned['epochs']), 0)


if __name__ == '__main__':
    unittest.main()
