# Changelog

## 0.5.0 — a new studio (30 December 2026)

- **Polytopia Studio, redesigned** around chess ([pages](docs/guides/training.md#studio-pages)): the menu is a file of the board, the newest model
  challenges the champion, and every run has an evaluation bar.
- **Training feedback in words:** the Analysis page says whether a lead is real, whether the run still improves, where it is weak and what to do
  next. Each statement is tested against luck. New too: a score sheet, a board of generations, results by opponent and game mode,
  comparing two runs, and a CSV file.
- **Replays like annotated games:** the model's chances after every move, key moments, board coordinates, and a move list to jump in.
- **Forms that help:** search the settings, see what you changed, the expected time, and how precise a match will be. Search everything with `Ctrl K`.
- **Fixed:** a perfect result was shown with a 95% range of 100% to 100%. Ranges are Wilson intervals now, so 12 wins in 12 games is 76% to 100%.

## 0.4.0 — a stronger player (29 December 2026)

- **Stronger model** `models/sharp_48x4.pt`: 59.2 ± 1.5% against the previous best over 600 fresh games, at the same size and speed
  ([results](docs/research/strength.md#self-play-works-again-sharp_48x4)). The first gain from self-play alone since October.
- **A better critic** ([measurements](docs/research/strength.md#a-critic-that-learns-on-turned-boards)): with `symmetry` the value is learned on
  boards turned and mirrored at random. Its error on unseen games falls from about 0.32 to 0.27.
- **Promotion tests that can pass** ([how likely](docs/research/strength.md#promotion-tests-were-too-short)): `rung_max_pairs` 960 instead of 240,
  with an early stop when a candidate is not ahead after 240.
- **Turn search no longer looks under the fog** ([results](docs/research/strength.md#turn-search-made-fair)): a plan ends when it uncovers something.
- `temperature` is part of the policy that is trained: before, sharper self-play was learned from as if it had been played at temperature 1.
- `value_share` teaches the critic a new share of the decisions in every epoch.
- **Less memory:** a generation no longer keeps up to four copies of its games, and if memory still runs short it is trained with
  fewer processes instead of ending the run.
- **Preset `continue`** (`--preset continue`, and the studio's default recipe): the settings that suit the recommended model. The studio used to
  offer recipe defaults that reward score leads, which that model's critic does not expect, and did not show the critic's settings at all.
- **One command**, `python -m polylearn` (or `polytopia` after `pip install -e .`), for everything: `doctor`, `run`, `train`, `compare`, `watch`...
- **Runs survive crashes better:** a stop during a commit, a rollback or a remote training step no longer loses the optimizer, deletes a model still in
  use, or counts games of a rolled-back line. A lock left without an owner expires.
- Dashboard: only one server per port, pending recipe changes are shown and merged, runs that never started are hidden; the training form starts from the recommended model.
- The engine driver also runs on a newer .NET than 9.
- Code checks with ruff in CI, on Python 3.10, 3.12 and 3.14.

## 0.3.0 — twice as fast (29 December 2026)

- **About twice as fast** ([measurements](docs/research/performance.md#a-compiled-network-december-2026)): `Polysharp.Kernels`, a compiled
  version of the network and its gradient, is built with the engine driver and used automatically (`polylearn/kernel.py`). Self-play
  gains 2.1×, training 1.7×, on 7 processes. PyTorch stays the reference and the fallback; `POLYLEARN_KERNEL=0` switches the kernel off.
  The download has it built; with the source code, rebuild the engine driver once (Start page, or `dotnet build polysharp/src/Polysharp.Cli -c Release`).
- `tools/edit_weights.py` changes a model's weights directly and keeps an edit only if it wins on fresh games. None of the seven
  edits tried did ([results](docs/research/strength.md#editing-the-weights-directly)), so the recommended model is unchanged.
- The dashboard no longer calls the driver stale after a rebuild that changed only one of its libraries.

## 0.2.0 — stronger, faster, tidier (28 December 2026)

- **Repository tidied:** a short README, documentation grouped into [guides, engine and research](docs/README.md), and
  no more files extracted from the game (`gamedata/`, `dumps/`, test fixtures): the setup makes them from your own copy.
- **Release downloads** contain the compiled engine driver, so they need the .NET runtime and not the SDK.
- `tools/check_release.py` looks for personal details, game files and broken links; CI runs it on every push.
- **Stronger model** `models/distilled_ens5_48x4.pt`: 60.0% against `mainA_g18` over 900 games at the same size
  ([results](docs/research/strength.md#ensembles-and-distillation-the-first-gain-since-g18)). New: `model.Ensemble`, `tools/ensemble.py`, `tools/distill_ensemble.py`.
- **A critic that predicts the result** ([measurements](docs/research/strength.md#why-training-had-stopped-helping-december-2026)):
  - `value_lambda`: the critic can learn from the game's result instead of its own estimate half a turn ahead;
  - `value_share`: only a random share of the decisions teaches it, because all ~1,000 decisions of a game share one result and it memorised them;
  - `turn_lambda`: advantages can decay per turn rather than per decision;
  - `tools/fit_critic.py` gives an existing model such a critic while a KL term holds its play still.
- **Empire inputs** (`model.FEATURES` `empire`, 104 columns): standings, techs and tribe of the observing player, sent by
  `Polysharp.Native`. They hold only what the player's own screen shows; new weights start at zero, so an old model plays as before.
- **Parallel self-play and training** ([performance](docs/research/performance.md#processes-instead-of-threads-december-2026)):
  `players` plays games in many single-threaded processes (`polylearn/fleet.py`), `trainers` computes gradients in them (`polylearn/parallel.py`).
  `range_eval.py` and `strength_eval.py` take `--players`.
- `TurnSearch` scores plans with the shaping of the run that trained the model, and a turn the engine ended by itself with the last value seen.
- **Game update 2.18.0.16751 (game version 124)** ([write-up](docs/engine/game-update-2.18.md)):
  - `tools/unitybundle.py` reads the new bundle layout;
  - `Polysharp.Native` accepts rules 123 and 124;
  - `Polysharp.Core` models both: `HoudiniAction` on a blocked spawn, and Explode running `CommandBase.Execute` from 124;
  - trace headers record the game `build`;
  - `tools/decompile/diff_builds.py` compares two decompiles method by method.
- **Exploration injection** (`explore_fraction`, `explore_eps`, `explore_kinds`, `sil_coef`):
  - a share of learner seats draws some decisions from a kind-stratified random proposal (attacks, research, training and abilities as often as moves);
  - PPO uses the mixture's probability, cuts GAE traces at random moves (Retrace) and keeps KL statistics on-policy;
  - optional self-imitation learns the random moves that paid off.
- **Weight average** (`ema_decay`, `tools/average_models.py`): the perpetual loop keeps an EMA of the working line and measures it against the bot.
- **Advantage filtering** (`adv_keep`): train on the decisions with the largest |advantage| only; on this CPU training is the slowest stage.
- **Mixed free-for-all tables** (`ffa_bots`, `ffa_bot_difficulty`, `ffa_league`): the
  learner's free-for-alls now include built-in bots and league opponents, not only
  copies of itself; a free-for-all ends once every recorded seat is out.
- **Auxiliary targets** (`aux_coef`, `aux_horizon`): territory a few turns ahead and at
  the end of the game, and the final leads, learned beside PPO by new `aux` heads that
  never change play.
- Inference batches merge map sizes when that is cheaper (`arena.size_groups`).
- Runs created earlier resume with their old behaviour (`perpetual.LEGACY`).
- [Research roadmap](docs/research/roadmap.md) and two literature surveys.

## 0.1.0 — first public release (October 2026)

- **Engine access:** the shipped `GameAssembly.dll` driven headless from Python
  (`polyheadless/`) and C# (`Polysharp.Native`), with fast legal-move
  enumeration and batched binary transport for training.
- **Polysharp.Core**, an independent rules engine, exact against the real
  engine:
  - on the acceptance corpus (106,943 actions in 23 games);
  - on ten long 16-tribe 30×30 stress games (about 682,000 actions);
  - in random-play fuzzing, on all but one of the 10.7M decisions of the final
    round ([parity fuzzing](docs/engine/parity-fuzzing.md)).
  It includes a forward simulator, ported from the decompiled engine code. Five
  forward-parity campaigns checked it against the engine's full state at about
  2.8M commands; every diverging game they kept is now exact.
- **Training:** PolyNet, PPO self-play with a perpetual loop (anchors,
  promotions, rollback), league training with personas and exploiters,
  imitation of the game's Crazy AI, turn-level search, and an optional GPU
  machine over SSH (training, Wine self-play, inference).
- **Polytopia Studio** (`Dashboard-Polytopia.cmd`): guided setup, training runs,
  models and game replays in the browser, on 127.0.0.1 only.
- **Models:** the best checkpoints win about 90% of 1-vs-1 Domination games
  and about 60% of free-for-alls against three Crazy bots, without search
  ([models/README.md](models/README.md)).
