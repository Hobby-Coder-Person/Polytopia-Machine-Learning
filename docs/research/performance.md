# Self-play performance (4 October 2026)

Where the time goes in a training generation, what was changed, and how each
change was shown not to alter results. Measured on the i9-13900HK laptop with
the machine otherwise idle; `tools/benchmark_selfplay.py` reproduces the
end-to-end numbers.

## Where the time went

A generation is self-play, then PPO training, then telemetry games. Before
these changes, on Domination 11×11 with a 50-turn cap and the 48 × 4 network:

- **Training** was the largest stage (80 s for 56k decisions, two epochs).
- **Self-play** ran at about 1,750 decisions/s on six cores (3 engine workers ×
  24 games, 3 inference threads, pipelined). 12.7 s of each 33 s was spent
  waiting for the engine.
- Inside the engine, **76–88% of self-play time was legal-action
  enumeration**, not executing commands or building observations. Its share
  grows with game length and board crowding.

`polysharp native-profile` now breaks enumeration down by stage. Over the 248
large-map golden states:

| Stage | Share | Calls | Per call |
|---|---:|---:|---:|
| Validating every move candidate with the engine | 50% | 12,554 | 21.5 µs |
| `GetBuildableImprovements` on every explored tile | 30% | 53,898 | 2.9 µs |
| Everything else | 20% | | |

## Change 1: trust the engine's own move search (engine driver)

`MoveCommand.IsValid` re-plans the same path that the engine's move-options
search has just produced for the whole unit. Of 12,554 move candidates only 5
were rejected, all belonging to units with **zero movement**. For those, the
driver asks the search with a movement of at least 1, which is why they appear
at all. Moves of units that can move are now accepted from the search without
re-validation; zero-movement units are still validated. Set
`POLYSHARP_FULL_VALIDATION=1` (or `NativeMatch.FullValidation`) for the
reference path.

**Exactness.** The change has to produce identical ordered legal lists, and it
was checked four ways:

- `check_native_parity.py`: episodes, the 561-state Python-driver
  differential, neutral road/bridge fixtures, and golden ordered legal-list and
  observation hashes for 872 states. All pass.
- `polysharp native-legal-diff` computes the list both ways at every decision
  of long, crowded games and compares the encoded commands one for one. Games
  alternate between the Crazy AI playing every seat and uniformly random play,
  which reaches stranded and zero-movement units.

| Run | Decisions | Legal actions | Mismatches | Fast | Full | Speed-up |
|---|---:|---:|---:|---:|---:|---:|
| 11×11, 2 tribes, Domination, 60 games × 60 turns | 46,393 | 2,776,413 | 0 | 0.86 ms | 1.80 ms | 2.1× |
| 30×30, 16 tribes, Glory, 2 games to turn 100 | 34,338 | 1,967,323 | 0 | 2.03 ms | 3.74 ms | 1.8× |
| 30×30, 16 tribes, Domination, 2 games to turn 100 | 40,378 | 3,565,979 | 0 | 2.48 ms | 4.76 ms | 1.9× |
| 30×30, 16 tribes, Perfection, 2 games to turn 100 | 61,505 | 26,010,981 | 0 | 4.84 ms | 23.1 ms | 4.8× |
| **Total** | **182,614** | **34.3 M** | **0** | | | |

(The background parity recordings were running during these comparisons, so
absolute times are inflated; the ratios are what matter.) The gain grows with
crowding: late-game 16-tribe boards are where move validation dominated.

A second idea was tried and dropped. Outside its territory a player can only
build the data's four "freelance" improvements (road, canal, bridge,
starfishing), so `GetBuildableImprovements` could be skipped on other terrain.
It removed 17% of those calls but only about 4% of their time, because the
engine already rejects such tiles cheaply. It wasn't worth another rule
assumption.

## Change 2: packed policy head (network)

The pointer head used to score every slot up to the longest legal list in the
batch. In a training minibatch of 1,024 decisions that is the longest of about
1,000 lists (often 150+) against a mean of 25–40. The head now scores only
real actions and scatters the results into the logits. The arithmetic per
action is unchanged (max difference 5×10⁻⁸; covered by a unit test against
the old implementation).

## Results (96 games, same seeds and network for every variant)

| Variant | Self-play | Decisions/s | Engine wait |
|---|---:|---:|---:|
| Reference (before) | 33.3 s | 1,751 | 12.7 s |
| Fast legal path | **21.0 s (1.59×)** | 2,790 | 2.4 s |
| + packed head | 21.4 s | 2,731 | 3.1 s |
| 2 workers / 4 inference threads | 26.9 s | 2,082 | 8.3 s |
| 4 workers / 2 inference threads | 22.7 s | 2,469 | 2.5 s |

| PPO training, 2 epochs, 56k decisions | Time |
|---|---:|
| Padded head | 80.5 s |
| Packed head | **51.0 s (1.58×)** |

Self-play plus training for these 96 games went from about 114 s to 72 s,
**1.57× per generation**, more on long or crowded games. The existing split of
3 engine workers and 3 inference threads remains the best on six cores.
Playing single-action (forced End turn) decisions without the network was also
tried; it covered only about 4% of decisions and gave no measurable gain, so it
was removed rather than changing what is recorded.

## What now limits speed

Self-play is now inference-bound: about 17.5 s of each 21 s is the network,
and 95% of that is the convolutional board tower. Further large gains would
come from cheaper inference rather than the engine. Options include:

- a lower-precision int8 tower (CPU VNNI);
- caching board features across the many small actions of one turn;
- fewer, larger inference batches;
- and on the recipe side, a smaller early-training network or shorter turn caps.

The Gen2 recipe's 150-turn Domination cap makes each game up to 5× longer than
50 turns, which costs far more than anything above saves.

## Processes instead of threads (December 2026)

The laptop's 14 cores were mostly idle: PyTorch's threads do not speed up a network this small. Measured with nothing else running.

**Self-play** (`players`, `player_envs`; 72 games with shortened turns, boards 11 to 16). Each process owns an engine and runs the network on one thread;
all of them take the next game from a shared counter.

| Runner | Decisions/s |
|---|---:|
| one process: 5 engine workers, 4 inference threads | 537 |
| 8 processes × 8 games | 1,118 |
| 10 × 4 | 1,332 |
| **14 × 4** | **1,437 (2.7×)** |

**Training** (`trainers`). Synthetic 14×14 minibatches, forward and backward only: one process reaches 1,004 to 1,243 decisions/s on anything from 4 to
20 threads; 14 single-threaded processes reach 2,384. On recorded decisions, with the optimiser and all copying included, 14 processes
reach about 1,680/s. Every minibatch is split over the processes and their gradients are summed, so the steps are those of one
process up to rounding (`test_fleet_and_credit.ParallelTraining`).

Decision counts are not comparable with the October tables above: those were 11×11 duels.

**Identical runs differ slightly.** The real engine is not perfectly repeatable: now and then the same seed gives a start score off by 5 or a
resource one tile over. The tests therefore check that the network reproduces each recorded decision, not that two runs match.
