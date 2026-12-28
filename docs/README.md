# Documentation

New here? Start with the [setup guide](guides/setup.md), then the [training guide](guides/training.md).

## Guides

| Document | Subject |
|---|---|
| [Setup](guides/setup.md) | Installing, the command line, common problems |
| [Training](guides/training.md) | The studio, training runs, every setting |

## The engine

| Document | Subject |
|---|---|
| [Headless engine](engine/headless-engine.md) | Running the real game engine from Python: quick start and pitfalls |
| [Native API](engine/native-api.md) | The fast C# driver used for training |
| [Forward simulator](engine/forward-simulator.md) | The independent rules engine and its Python API |
| [Game mechanics](engine/game-mechanics.md), [rule tables](engine/rule-tables.md) | How the game works, with every number (game version 123) |
| [Game update 2.18](engine/game-update-2.18.md) | What version 124 changed in the rules |
| [Reverse engineering](engine/reverse-engineering.md), [decompiling](engine/decompiling.md) | How the engine was understood |
| [Stress parity](engine/stress-parity.md), [parity fuzzing](engine/parity-fuzzing.md), [differential fuzzing](engine/differential-fuzzing.md) | Proving that the independent engine matches the real one |

## Research

| Document | Subject |
|---|---|
| [Strength](research/strength.md) | How strong the models are, and what did and did not help. Read this one first |
| [Performance](research/performance.md), [model sizing](research/model-sizing.md) | Speed of self-play and training; how large the network should be |
| [First results](research/first-results.md), [imitation and search](research/imitation-and-search.md), [league training](research/league.md) | The experiments, in order |
| [Roadmap](research/roadmap.md), [CPU plan](research/cpu-plan.md) | What to try next, and why |
| [Survey: search](research/survey-search.md), [survey: training](research/survey-training.md) | Literature behind the roadmap |

[Project history](history.md) · [Tools](../tools/README.md) · [Models](../models/README.md) · [Polysharp](../polysharp/README.md)
