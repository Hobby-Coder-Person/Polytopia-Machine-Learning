# Range and strength (October 2026)

How well the bot plays across the whole game, not only 11×11 duels, and what
did and did not make it stronger. Every number here is against the built-in
**Crazy** bot unless noted, measured with `tools/range_eval.py`.

## The range grid

`tools/range_eval.py` plays the same seeded games in eight cells, all 16
tribes, the bot taking every other seat:

| Cell | Map | Players | Mode | Turn cap |
|---|---|---:|---|---:|
| duel11 | 11×11 | 2 | Domination | 50 |
| duel16 | 16×16 | 2 | Domination | 60 |
| duel20 | 20×20 | 2 | Domination | 70 |
| ffa3_14 | 14×14 | 3 | Domination | 60 |
| ffa4_14 | 14×14 | 4 | Domination | 60 |
| ffa6_18 | 18×18 | 6 | Domination | 75 |
| perfection11 | 11×11 | 2 | Perfection | 30 |
| glory14 | 14×14 | 2 | Glory | 60 |

The **range score** is the mean of the cells. With 24 games per cell its
standard error is about 3 points; a single cell's is about 10. Differences
smaller than that are noise; decisions use 48 games per cell or fresh seeds.
A cell keeps its seeds whichever cells are selected, so subsets compare with
full runs.

## Baselines (24 games per cell, play temperature 0.5)

| Model | Range | duel11 | duel16 | duel20 | ffa3 | ffa4 | ffa6 | perf | glory |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| main_g16 | 66.1% | 79 | 79 | 88 | 42 | 33 | 42 | 83 | 83 |
| **mainA_g18** | **72.4%** | 83 | 83 | 88 | 54 | 50 | 38 | 96 | 88 |
| wide96 (96×6) | 69.8% | 75 | 92 | 92 | 50 | 50 | 38 | 75 | 88 |

Duels on every map size are already strong; **free-for-alls are the weakness**
(33–54%). About 90% of those games end in conquest: the model either conquers
everybody or is eliminated, so it plays a high-variance aggressive game.

## Findings

**Play greedily.** The same model on the same seeds:

| mainA_g18 | Range |
|---|---:|
| temperature 0.5 (the old `match_temperature`) | 72.4% |
| temperature 0.25 | 75.0% |
| **greedy (temperature 0)** | **77.1%** |

Every cell is at least as good greedy. Sampling is for training and for
varied telemetry pairs; for playing strength use temperature 0.

**Turn search adds little over greedy play, and hurts without a margin.**
mainA_g18, 8 plans per turn (30% of the sampled plans in a random persona style),
cells duel16 / ffa4_14 / ffa6_18:

| Setting | duel16 | ffa4 | ffa6 | Mean |
|---|---:|---:|---:|---:|
| greedy, no search | 88 | 54 | 46 | 62.7% |
| search, margin 0 | 88 | 38 | 29 | 51.4% |
| search, margin 0.1 | 92 | 58 | 38 | 62.5% |
| search, margin 0.2 | 92 | 58 | 42 | 63.9% |

The earlier "+10 points from search" was measured against sampled play at 0.5,
so most of it was the removal of sampling noise. Plan scores are noisy value
estimates: the best sampled plan beats the greedy one in 78% of turns, by a
median of 0.065 when the spread of plan scores within a turn is 0.081, so most
switches chase noise (the winner's curse, which also explains why k=16 did no
better than k=8). `TurnSearch` now keeps the greedy plan unless another scores
at least `margin` (default 0.2) more.

**Self-play free-for-alls between copies did not teach free-for-all play
against the bot.** Nine generations of the range recipe from mainA_g18 (all
tribes, 11/14/16 maps, all modes, 20% learner-only free-for-alls) gave 67.2%
(free-for-alls 33–42%), below the start.

**The old league runs had plateaued.** `league_main` produced no promotion in
the 24 generations after g18; 15 generations with 15% of games against three
Crazy bots did not raise its 1-vs-3 training score.

**The return rewarded the final score lead more than the win.** Shaping ended
at the final score and city lead, so a game's return was about `result + 0.25 ×
final score lead / 1000 + 0.2 × final city lead`; on 14×14 and 16×16 maps a
20–30k lead is worth 5–7 wins. `lead_reward = false` ends the potential at zero:
per-turn shaping still guides play, the return is the result.

**A NaN bug** (fixed 10 October): minibatches grouped by board size could
leave a single decision, whose advantage standard deviation is NaN; it
poisoned all weights. Sizes now split into near-equal chunks, a single
decision gets zero advantage, and a non-finite loss skips the step.

## Runs

| Run | Start | Recipe | Result |
|---|---|---|---|
| `range_20261008` | mainA_g18 + vision | range defaults, league, personas, 10% duels vs Crazy | g9: 67.2% (T 0.5); stopped |
| `botffa_20261010` | mainA_g18 + vision | half the games against 1–3 Crazy bots (`bot_mix`), 10% learner free-for-alls, Domination-heavy | g5: 74.5% greedy, g10: 76.0% greedy (mainA_g18 77.1% greedy) |

A patch queued for g7 (`lead_reward = false`) was silently dropped: the running process predated the key, so its validation discarded it. g1–g10 all used the lead reward. A run now refuses a recipe key it does not know (logged as a refused change) instead of dropping it.

## Why training had stopped helping (December 2026)

`control_20261103` (26 generations, 10 hours) promoted nothing: g25 scores 75.5% and its weight average 75.0% greedy, `mainA_g18` 77.1%
(seed 20261008). Two causes were measured on 256 of its self-play games.

**The critic was worse than a constant.** With `gae_lambda` 0.95 per decision and about 26 decisions per turn, its targets were its own
estimates half a turn later. Held-out squared error against the game's return:

| Predictor | Error |
|---|---:|
| always the mean | 0.40 |
| linear fit on score and city lead | 0.30 |
| the critic with its shaping potential | 2.25 |

Trained on results (`value_lambda` 1), it memorises games, because all ~1,000 decisions of a game share one target: on 30% of the decisions it
reached 0.03 in training and 0.42 on held-out games (a constant: 0.52). On about 4% of them it reached 0.241, against 0.324 for a constant and
0.245 for a linear fit on the empire columns, on another split. Hence `value_share`. During `horizon_20261222` it scored 0.27 to 0.38 on
every generation's new games before training on them.

**The policy gradient is mostly noise.** One gradient per game, 256 games, seven credit settings (per-decision 0.95; per-turn 0.3, 0.6, 0.9, 1;
two with `adv_keep` 0.5): for none of them could the improvement direction be told from zero (z at most 1.0), and none was reliably better than
another. At a learning rate of 3e-4 a generation is therefore largely a random step. Many more games per update or much smaller steps are needed.

**A good critic alone did not make PPO work.** `horizon_20261222` (from control g25; `value_lambda` 1, `value_share` 0.05, `turn_lambda` 0.9,
shaping 0, 240 games per generation) averaged about 45% against its start over 12 generations and was rolled back at g9.

**Nor did it rescue turn search.** g12 with 8 plans, from a comparison stopped early: margin 0.05 scored 18.8 ± 8.2 points below greedy play on
32 paired games (duel16 and ffa4_14); margins 0.1 and 0.2 equalled greedy play on 16 (ffa4_14); margin 0 was inconclusive there (+12.5 ± 15.0).

## Ensembles and distillation: the first gain since g18

Models that drifted apart from similar starts make partly different mistakes, so `tools/ensemble.py` averages their log-probabilities, and
`tools/distill_ensemble.py` teaches one network to copy the result (4 rounds of 240 games, KL to the teacher 0.013). All greedy, all tribes.

| Model | Head to head against `mainA_g18` | Range (seed 20261226, 48 per cell) | Time for the grid |
|---|---:|---:|---:|
| `mainA_g18` | | 70.8% | 359 s |
| `ensemble5.pt` | 58.7 ± 2.0% (600 games) | 76.0% | 1,215 s |
| **`distilled_ens5_48x4.pt`** | 57.7 ± 2.9% (300), then **61.1 ± 2.0%** (600) | 75.3% | 486 s |

The ensemble was picked from two after a first 200 games each (56.0%, and 53.0% for three members); the figures above are from later, fresh
games. Head to head mixes 11, 14 and 16 maps and all three modes. The range differences (about 5 points) are 1.5 to 1.7 standard errors, so the head-to-head
results carry the claim. `mainA_g18` scores 70.8% here and 77 to 79% on other seeds: compare models on the same seeds only.
Free-for-alls of four and more remain the weakness (35 to 58%).

## Editing the weights directly

`tools/edit_weights.py` changes weights without training and judges the result by games: every edit plays 80 seat-reversed pairs of
greedy games against `distilled_ens5_48x4.pt`, and the best one 300 pairs on fresh seeds
([report](../../reports/edit_weights.json), 29 December 2026).

| Edit | Score against the unedited model |
|---|---:|
| Task arithmetic: 1.25 × the change distillation made to its starting model | 50.6 ± 1.9% |
| the same, 1.5 × | 46.9 ± 2.4% |
| End turn, 0.5 logits less likely | 47.5 ± 1.5% |
| End turn, 0.5 more likely | 50.0 ± 1.3% |
| Attack, 0.5 more likely | 48.1 ± 1.7% |
| Research, 0.5 more likely | 52.5 ± 2.0% |
| Train, 0.5 more likely | 51.3 ± 2.2% |
| Control: a random vector as long as the End turn edit | 50.6 ± 0.6% |
| **Research again, 600 fresh games** | **49.5 ± 1.2%** |

Nothing was gained, and the model was left alone. The 52.5% was the luck of the best of seven, which is why only the fresh games count.
The network's overall taste for each of these kinds of action is about right; what it lacks is in the single decisions.

## Checks on game 2.18.3

The engine tests and training were run on 2.18.3.16970 (game version 124). `native-golden`, `native-differential` and
`validate_polysharp_transport.py` fail there with the original sources too: their fixtures were recorded with game version 123, whose number is
part of every encoded command. Observations and legal lists of the new and the original driver agree on all 872 golden states.
