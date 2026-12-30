# Polytopia-ML

[![tests](https://github.com/Hobby-Coder-Person/Polytopia-Machine-Learning/actions/workflows/tests.yml/badge.svg)](https://github.com/Hobby-Coder-Person/Polytopia-Machine-Learning/actions/workflows/tests.yml)

A neural network that learns to play **The Battle of Polytopia** on the game's own engine.

The project runs the rules engine from your installed copy of the game without opening the game itself, and trains on it:
first by imitating the built-in Crazy bot, then by playing against itself. **Polytopia Studio**, a local web page, lets you
watch it play, measure it and train your own.

![A recorded game in Polytopia Studio, with the model's estimate of its chances](docs/images/studio-replay.png)

![A training run in Polytopia Studio, read like an annotated chess game](docs/images/studio-analysis.png)

## Quick start

You need a Windows x64 PC, **The Battle of Polytopia** from Steam,
[Python 3.12](https://www.python.org/downloads/) (64-bit) and [.NET 9](https://dotnet.microsoft.com/download/dotnet/9.0):
the runtime for a release download, or the SDK if you clone the repository.

1. Download the latest [release](https://github.com/Hobby-Coder-Person/Polytopia-Machine-Learning/releases) and unzip it, or clone this repository.
2. Double-click **`Dashboard-Polytopia.cmd`**. The studio opens in your browser.
3. Press **Set up everything**. It finds your game, installs the Python packages and prepares the engine.
4. Watch the best model play the Crazy bot, or start your own training run.

Everything stays on your PC. Prefer the command line? See the [setup guide](docs/guides/setup.md).

## How strong is it?

The recommended model, `models/sharp_48x4.pt`, against the game's hardest bot (Crazy), 48 games each, all 16 tribes:

| 1v1, 11×11 | 1v1, 16×16 | 1v1, 20×20 | 3 players | 4 players | 6 players | Perfection | Glory |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 94% | 94% | 92% | 65% | 67% | 44% | 92% | 96% |

It is a small network (326,000 parameters) that runs on an ordinary CPU. Large free-for-alls are its weak spot.
[How this was measured, and what helped](docs/research/strength.md).

## What's inside

| Folder | Contents |
|---|---|
| [`polylearn/`](polylearn) | The learning code: network, self-play, PPO training, search |
| [`polysharp/`](polysharp) | C# engine: a driver for the real game engine, and an independent reimplementation of its rules |
| [`polyheadless/`](polyheadless) | The original Python driver, used for research into the engine |
| [`dashboard/`](dashboard) | Polytopia Studio |
| [`models/`](models) | Trained models |
| [`tools/`](tools) | Evaluation, training helpers and engine checks |
| [`docs/`](docs) | Guides, engine notes and research results |

## Learn more

- [Setup guide](docs/guides/setup.md) and [training guide](docs/guides/training.md)
- [All documentation](docs/README.md) and the [project history](docs/history.md)
- [Changelog](CHANGELOG.md) and [how to contribute](CONTRIBUTING.md)

## Fair use

This is an independent research project, not affiliated with or endorsed by Midjiwan AB. It plays only local games against
the offline bot and never touches Polytopia's servers, multiplayer or accounts. It contains none of the game's binaries, data files
or art: those are read from the copy you own.

The code, documentation and trained models are under the [MIT License](LICENSE). The game belongs to its owners.
