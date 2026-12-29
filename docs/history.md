# Project history

What was built when, in 2026, and how strong each stage was.

## Timeline

| When | Milestone | Write-up |
|---|---|---|
| September | Headless IL2CPP embedding, reverse engineering of the game's state and command objects, oracle traces | [ENGINE](engine/headless-engine.md), [FINDINGS](engine/reverse-engineering.md) |
| Sept – Oct | Polysharp: Native ML backend (fast legal-move enumeration, batched transport) and the Core rules engine: 100% parity on 106,943 actions in 23 games, forward simulator on 44,159 transitions | [polysharp](../polysharp/README.md), [ML API](engine/native-api.md), [forward simulator](engine/forward-simulator.md) |
| 4 Oct | Training space: PolyNet, arena, PPO, perpetual loop with anchors, lifetime-α promotions and rollback; Polytopia Studio | [training space](guides/training.md), [model sizing](research/model-sizing.md), [self-play speed](research/performance.md) |
| 4–5 Oct | Imitation of the Crazy AI (with DAgger), teacher-KL handover to PPO, turn-level search on the real engine | [imitation and search](research/imitation-and-search.md), [first results](research/first-results.md) |
| 5 Oct | Core stress parity: 893 → 13 divergences in ten long 16-tribe games (all water routes solved) | [stress parity](engine/stress-parity.md) |
| 5 Oct | Self-play from the imitation model: 83%, then 95.8% against Crazy | — |
| 5 Oct | League training with PFSP and exploiters, **persona** opponents (forced styles), free-for-all games against several bots, a second machine for GPU training and self-play under Wine, search experiments | [league and laptop](research/league.md) |
| 7–8 Oct | Random-play parity fuzzing: 1,820 games on maps up to 30×30 with up to 16 tribes and 150 turns, 24.1M decisions compared; about 35 new engine rules in Core; the final 10.7M-decision round had 7 divergences, all but one since fixed | [parity fuzzing](engine/parity-fuzzing.md) |
| 17 Oct | Core exact on all ten long 16-tribe games (about 682,000 actions, unit facing included), with resync and in closed loop: the last 13 divergences fixed from the engine's own code | [stress parity](engine/stress-parity.md#exact-parity-17-october) |
| 18 Oct | The fuzz rules merged into the engine-code ports; Core exact on the stress games, the acceptance corpus and the forward corpora, and on 63 of 64 failing fuzz games (the last one is engine state no trace records) | [parity fuzzing](engine/parity-fuzzing.md#merged-with-the-engine-code-ports-18-october) |
| 19 Oct | Forward parity from the decompiled engine: the forward simulator generates every action itself and matches the engine's full state, action stack included, at each command; about 4,600 diverging commands per 640,000 down to 1 in the last campaign, then fixed | [parity fuzzing](engine/parity-fuzzing.md#forward-parity-from-the-decompiled-engine-19-october) |
| 18 Oct | The whole game-logic assembly decompiled to readable per-class C (names, field layouts, enums, vtables, string literals), with a map from each Core function to the engine methods it ports | [decompiled game logic](engine/decompiling.md) |
| 23 Oct | Mixed free-for-all tables (built-in bots and league opponents beside the learner), KataGo-style auxiliary targets, mixed-size inference batches; literature survey and roadmap | [research roadmap](research/roadmap.md) |
| 3 Nov | Game update 2.18.0.16751 (game version 124): the decompiles of both builds compared, four engine changes found and ported into Core. Parity is exact on 702k fuzzed actions (247k forward commands) on the new build and still exact on every 2.17 corpus. Exploration injection, weight averaging and advantage filtering added to training | [game update](engine/game-update-2.18.md), [CPU plan](research/cpu-plan.md) |
| 22–23 Dec | Self-play and training in many single-threaded processes (2.7× and about 2×); why PPO had plateaued, measured; the first stronger model since g18, by joining five models and distilling them into one | [range and strength](research/strength.md#why-training-had-stopped-helping-december-2026), [speed](research/performance.md#processes-instead-of-threads-december-2026) |
| 29 Dec | A critic trained on turned boards, self-play close to greedy, small steps: the first gain from self-play since g18 (59.2% against the distilled ensemble). A compiled network twice as fast; one command, `python -m polylearn` | [range and strength](research/strength.md#self-play-works-again-sharp_48x4) |

## Results against the Crazy bot

All games are Domination with regular tribes (unless noted) and equal star
handicaps. Ranges are noise at the stated game counts.

| Model | 1v1 11×11 | 1v1 all 16 tribes | 1 vs 3 bots, 14×14 | Notes |
|---|---:|---:|---:|---|
| Pure self-play from random (4 Oct) | 0% | — | — | 48 games |
| Imitation round 3 | 23% | — | — | 48 games |
| Imitation + self-play g23 | 44% (60% with search) | — | — | 48 games |
| **g16**, "Self play after crazy imitation" | 91.7% | 83.3% | 58.3% | 96 games each |
| League main g18 | 88.5% | 88.5% | 61.5% | 96 games each |
| League B g15 | 90.6% | 78.1% | 60.4% | 96 games each |
| 96×6 widened from main g18 | 100% | — | — | 96 games; 43.8% head to head against g18 |
| Main g18 **with turn search** (k=8, persona candidates) | — | — | **74.0%** (no search: 63.5%) | 96 fresh games, 95% range 64–82% |

The strongest model since 29 December is `models/sharp_48x4.pt`: 59.2% head to head against `models/distilled_ens5_48x4.pt` over 600 games, which
itself scored 60.0% against League main g18 over 900
([range and strength](research/strength.md)).

**What worked:**
- imitation before self-play, with a teacher term fading out;
- PPO self-play with anchors and promotions;
- persona opponents;
- GPU training;
- turn search at play time (over sampled play; it adds little to greedy play);
- joining five models and distilling them into one;
- a better critic, near-greedy self-play and small steps over 60 generations.

**What did not:**
- exploiters started from the main model;
- strategy codes learned by hindsight relabelling;
- distilling sampled search plans back into the network.

[League and laptop](research/league.md) has the measurements for each.
