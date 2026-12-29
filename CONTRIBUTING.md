# Contributing

Set the project up with the [setup guide](docs/guides/setup.md) and run `Test-Polytopia.cmd` before you send a change. Tests that need the game
skip themselves when it is not installed. CI also runs `ruff check .`.

## Never commit

- Anything from the game: binaries, `gamedata/`, `dumps/`, decompiled code, recorded engine states or art. `.gitignore` covers these folders.
- Personal details: user names, home folders, host names, addresses. `tools/check_release.py` looks for them and runs in CI.

## Rules for experiments

- **One compute owner at a time.** Runs take `logs/loop.lock`; `--companion` runs are the exception. Measure speed on an otherwise idle machine.
- **Play fair.** The network sees only what a player sees. Never feed it the engine's hidden state.
- **Learn from the game itself:** self-play, and the game's own bots as teachers or opponents. No outside engines, human replays or pretrained weights.
- **Nothing replaces a model automatically.** Save every candidate separately. Training telemetry only describes a run; a claim that a model is
  stronger needs fresh games, played with sides swapped, that were not used to pick it.
- **Keep records.** A run's config, ledger and state are only added to. Resume a run instead of rewriting it.

## Changing the rules engine

After a change to `Polysharp.Core`, run `python tools/core_regression.py`. After a change to `Polysharp.Native`, run
`python tools/check_native_parity.py`. Both need recorded fixtures; see [tools](tools/README.md).
