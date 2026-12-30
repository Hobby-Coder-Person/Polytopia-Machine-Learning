# Training guide

A self-play learning workspace for the original Polytopia engine: launchers, a loopback dashboard,
one-off jobs, and an open-ended perpetual loop with a separate anchor line,
lifetime-alpha promotions and rollback. Everything runs on the CPU. Learning
uses the network's own games. The game's built-in bot is a measuring
instrument and, since 5 October 2026, may also be imitated before self-play
starts ([imitation and turn search](../research/imitation-and-search.md)).

## Commands

`python -m polylearn` lists every command: `studio`, `doctor` (is this PC ready, and what is missing?), `run`, `train`,
`imitate`, `ensemble`, `distill`, `fit-critic`, `compare`, `bot`, `range`, `search`, `watch`, `capacity`. Each explains its own
options with `--help`. After `pip install -e .` the same thing is called `polytopia`. The launchers below are shortcuts to them:

| Launcher | What it does |
|---|---|
| `Dashboard-Polytopia.cmd` | Opens **Polytopia Studio** at `http://127.0.0.1:8780` (ports 8780–8789). Reuses a running studio, restarts one whose code changed. `--stop`, `--restart`, `--no-browser`. |
| `Perpetual-Polytopia.cmd` | Starts an open-ended run: `--name`, `--generations N` (0 = until stopped), `--init MODEL.pt` (start from a saved model), `--preset continue` (the settings for training on from the recommended model), `--smoke`, any recipe key (`--modes 2 --bot-difficulty 1 ...`). `--resume RUN_ID [--<key> VALUE ...]` continues one, with any changed settings recorded; `--terminate RUN_ID` kills a live run now. |
| `Train-Polytopia.cmd` | Trains a separate candidate: `--model PATH` (default: random), `--rounds`, `--games`, then a paired screen against the start and a bot benchmark. Outputs in `logs/manual/`. |
| `Playtest-Polytopia.cmd` | `compare A.pt B.pt --pairs N` (seat-reversed pairs) or `bot MODEL.pt --games N --difficulty 0-3`. |
| `Test-Polytopia.cmd` | The unit and integration tests (under a minute): statistics, PPO targets, end rules, recipe changes, growth, the network, imitation and the teacher term, real-engine games (including bot-labelled seats and turn search), terminate, recovery after crashes, dashboard guards, first-run setup. |
| `python -m polylearn.capacity` | Capacity diagnostics for a saved model and a cost table of network shapes; see [model sizing](../research/model-sizing.md). |

All launchers find Python through `tools/find-python.cmd` (`POLY_PYTHON`, a
project `.venv`, the standard Python 3.12 install, the `py` launcher, then
`python` on PATH; it explains how to install Python if none is found) and use
the Release Polysharp CLI (`polysharp/src/Polysharp.Cli/bin/Release/net9.0`).
The game folder comes from `POLYTOPIA_DIR`, else the folder saved on the Home
page (`polytopia.local.json`), else the Steam libraries (`polysharp/locate.py`).

## Studio pages

The menu is one file of a chessboard: the number on a square is also its key (`1` to `8`). The newest model of a run is
the **challenger**, the model it is measured against the **champion** (the *anchor* in logs and commands).

- **1 Home:** where the latest run stands, the best model, and what makes sense to do next. Until the engine can run it
  shows the setup steps instead, each with a one-click fix that runs `dashboard/setup_task.py`; **Set up everything** runs
  the missing ones in order. Starting games or runs is refused until then.
- **2 Analysis:** one run, read like an annotated game.
  - The evaluation bar and graph show the score against the champion: white is the challenger's share. Average it over
    1, 5 or 10 generations, or lay a second run over it.
  - **Coach** says in words what the numbers mean: whether the lead is real, whether the run still improves, how well it
    judges positions, weak game modes, opponents it loses to. Each statement is tested against luck, and most lead to a next step.
  - The **score sheet** pools ten generations per line and marks a line only when the change is larger than luck explains.
  - **Generations** is a board with one square per generation: pick one to see its numbers, watch it, match it or train from it.
  - Results by opponent and by game mode, the curves, the time per step, and every generation as a table or CSV file.
- **3 Runs:** start a run (continue the best model, raise a new one, or a quick check), and pause, stop, resume or re-tune
  any run, also those from the command line. The form finds settings by name, marks what you changed and estimates the time.
- **4 Matches:** model against model, a model against the bot, or training a single candidate. The form says how precise a
  result will be, and the result says what it proves and what it does not.
- **5 Models:** every saved network with its measured results, among them the eight standard settings of
  `tools/range_eval.py`. Descriptions and the recommended model come from `models/catalog.json`.
- **6 Replay:** records a game in under a minute and plays it back with board coordinates, a move list and the model's own
  estimate of its chances. `!` and `?` mark the turns that changed it most. The map shows only what the player could see;
  against the bot that is the model's own view.
- **7 Guide** explains the words, **8 Search** (also `Ctrl K` or `/`) finds runs, models, pages and words.

What the coach and the score sheet say is computed in `dashboard/insights.py`.

The service only starts, signals and reads processes; runs live in their own
processes and survive a dashboard restart or a closed tab. It is
loopback only, Host and Origin checks, a CSRF token on every
POST, a fixed static allowlist and a strict CSP.

## The learner

**Environment.** `polylearn/arena.py` drives `workers` Polysharp.Native C#
processes with `envs_per_worker` games each. Episodes alternate between two
groups so the engine simulates one group while PyTorch evaluates the other;
decisions are batched per policy. Both seats are caller-controlled in
self-play; against the bot, seat 2 is the game's own AI.

**Game modes.** `modes` chooses what is trained: `2` Domination (default),
`1` Perfection, `3` Glory, or a mixture such as `2,1` or `2,2,1` (repeat a mode
to weight it). Games cycle through the list. The network is told the mode and
its progress through the game (a mode one-hot, turn / horizon and the horizon
appended to the observed scalars), so one model can learn several modes and
play each one appropriately. Telemetry, bot games and statistics are recorded
per mode.

**Game end.** The engine ends a match by itself only in some setups: it ends
bot games at the Perfection turn limit, and ends any match once no human player
is alive (which is how the bot's conquest of us ends a game). With two
caller-controlled seats neither Perfection's limit nor Domination's
extermination rule fires, so the arena applies the win conditions itself from
the cities and scores the engine reports:

- any mode: a player left with no cities is eliminated (**conquest**, ±1);
- Perfection: the score leader wins at `turns`;
- Glory: the first to 10,000 points wins;
- Domination and Glory: a game still undecided at its turn cap
  (`domination_turns`, `glory_turns`) goes to the score leader but is rewarded
  only `cap_reward` (0.5), so a real conquest is always worth more.

Reward shaping counts score lead (`shaping` per 1,000 points) and city lead
(`city_shaping` per city), both potential-based, so they guide play without
changing which outcome is best.

**Network** (`polylearn/model.py`, PolyNet). Categorical planes (terrain, unit,
improvement, resource, climate, passenger) are embedded, effect bit masks
expanded, numeric planes scaled; a residual 3×3 tower (default width 48,
4 blocks, 288,626 parameters; see [model sizing](../research/model-sizing.md)) gives
per-tile features and a pooled global vector, which also takes the observed
scalars and the game-mode context. The value head reads the global vector. The policy is pointer-style:
each legal action is scored from its kind, parameter and opponent embeddings
plus the tower's features at its origin and target tiles, so the dynamic legal
list never needs fixed slots. It is independent of map size.

Since 8 October 2026 (`polynet-v4`) the network has three optional parts, all on
for new networks and added to older ones by `model.upgrade` without changing a
single output (each starts at zero):

- **Global pooling** in every residual block: a bias from the mean and max of
  the block's features over the whole board, so every tile sees the whole map
  at every depth, not only the 17 tiles across that four 3×3 blocks reach.
- **Threat planes**: eight planes computed from the unit table
  (`polylearn/units.py`, generated from the game data): for own and enemy units,
  how many can attack each tile next turn (range, plus movement for units that
  may attack after moving), their health-weighted attack, how many can hit it
  without moving, and how many can move onto it. Catapults, archers, knights,
  dragons and ships are seen at their true reach.
- **Action distance**: the policy is told each action's chessboard distance.

A batch may mix map sizes: smaller boards are padded with off-board terrain
(`encoding.OFF_BOARD`), which the tower keeps at zero and leaves out of every
pooled statistic, so a padded board computes what it would alone. PPO groups
its minibatches by board size, so training never pays for the padding.

**Learning** (`polylearn/ppo.py`). PPO with GAE (γ = 1, λ = 0.95) over each
seat's own decisions. Reward is potential-based: the change in
`shaping × (own score − best opponent score) / 1000`, plus ±1 for the result.
To keep the network plastic, training is capped at two epochs per generation with a
constant learning rate and Adam moments carried across generations. A fraction
of self-play games (`league_fraction`, 0.2) are against older anchors.

## Starting from the Crazy bot, and searching

`python polylearn/imitate.py` records the built-in AI (default Crazy) playing
both seats and trains a network to copy its choices, adding DAgger games from
round 2. The result goes to `models/` and starts a run with `--init`. Three
recipe keys support that:

| Key | Default | Meaning |
|---|---:|---|
| `difficulty` | 1 | Star handicap of self-play and model games (Easy 0 … Crazy 3). Every seat shares it, so use the economy the starting model learned. |
| `teacher_coef` | 0 | KL(origin g0 ‖ policy) weight added to PPO: keeps an imitation start close to its teacher. |
| `teacher_decay` | 0.85 | Multiplies `teacher_coef` each generation; below 0.001 the term stops. |

`polylearn/search.py` adds turn-level search on the real engine: several
sampled plans per turn, scored by shaping potential plus value, with the best
one played. A plan stops at the first action that uncovers something, so the
search never uses what the player could not know. It is available in the bot benchmark (`--search K`, **Turn search** on the
studio's Matches page) and in recorded games (Replay page). Details and measurements are
in [docs/research/imitation-and-search.md](../research/imitation-and-search.md).

## Changing a run as it improves

A campaign's settings can change at any time without restarting it: raise the
bot difficulty as the model beats it, move to bigger maps, switch or mix game
modes, change budgets or the learning rate, or deepen the network.

- **Studio:** select the run on the Runs page, press **Change settings**, edit, and press
  *Use from the next generation* (running or paused run: written to
  `recipe.patch.json` and applied at the next generation boundary) or *Resume
  with these settings* (stopped run).
- **Command line:** `Perpetual-Polytopia.cmd --resume RUN_ID --bot-difficulty 1 --size 14 --blocks 5`.

Every change is recorded in `state.json` (`recipe_changes`) and appears as ⚙
on the Analysis page's graph and generation board. The run's seed, network width and
lifetime α cannot change inside a run. Depth may only grow: new residual blocks
start as the identity, so the model's outputs are unchanged, and Adam's moments
restart because the parameter shapes change. To change width or begin a
separate line, start a new run from any saved model (*Starting model* on the
form, or `--init MODEL.pt`). Its anchor line, ladder and ratings start fresh
from that model.

Telemetry against the anchor stays a fair paired comparison after a change,
because both models play under the new settings. The bot is rated as a
separate opponent per difficulty and mode, so internal Elo spans changes, but
read trends across a ⚙ marker with that in mind.

## Range: maps, players, tribes and modes

The default recipe trains one model for the whole game rather than for 11×11
duels alone:

| Key | Default | Meaning |
|---|---:|---|
| `tribes` | `all` | all 16 tribes, the four special ones included |
| `sizes` | `11,14,16` | map sizes trained on |
| `size_mix` | on | draw a size per game, so every generation covers all of them (off: one size per generation in turn) |
| `modes` | `2,2,1,3` | Domination half of the time, Perfection and Glory a quarter each |
| `ffa_fraction` | 0.2 | share of self-play games that are free-for-alls (learner in seat 1) |
| `ffa_bots` | 0.5 | each other seat of a free-for-all is a built-in bot with this probability |
| `ffa_bot_difficulty` | −1 | those bots' level: 0–3 (Easy–Crazy), or −1 to draw Normal, Hard or Crazy per game |
| `ffa_league` | 0.25 | each remaining seat is a league opponent with this probability (when the run has a league), else a learner copy |
| `ffa_players` | 4 | free-for-alls have 3 up to this many players (at most 8); the map grows to at least 14 for 3–4 players, 16 for 5–6 and 18 for 7–8 |
| `scale_turns` | on | Domination and Glory caps grow by 2 turns per map size above 11 and 5 per player above two, so conquest stays possible on big maps |
| `vision` | on | the network's global pooling, threat planes and action distance (see above); can be switched on inside a run, not off |
| `aux_coef` | 0.1 | weight of the auxiliary losses (0 = off); see below |
| `aux_horizon` | 5 | turns ahead for the near territory target |
| `value_lambda` | 0 | what the critic learns: 1 = the game's return, 0 = its own estimate a few decisions ahead (the old way) |
| `value_share` | 1 | share of the decisions that teach the critic; use about 0.05 with `value_lambda` 1, or it memorises the games |
| `symmetry` | off | the critic and the auxiliary heads see their boards turned or mirrored at random, one of eight ways ([why](../research/strength.md#a-critic-that-learns-on-turned-boards)) |
| `temperature` | 1 | how sharply self-play follows the network; the policy that is trained is the one that played, softmax(logits / temperature) |
| `turn_lambda` | 0 | decay of the advantage trace where a turn ends, with `gae_lambda` inside a turn; 0 = `gae_lambda` everywhere |
| `players`, `player_envs` | 0, 4 | self-play in this many single-threaded processes with this many games each (0 = one process) |
| `trainers` | 0 | gradients in this many single-threaded processes (0 = one process) |

In a free-for-all the learner's seats are recorded; bots and league opponents
are not. The arena plays it until one player is left (the engine skips
eliminated players but never ends such a game itself), until every recorded
seat is out (their places can no longer change), or to the cap, and gives each
seat an outcome from its final rank: survivors by score, the eliminated by how
long they lasted. The PPO result runs from +1 for first place to −1 for the
first one out, so surviving and placing are rewarded and winning most of all.

Why mixed tables (23 October): nine generations of free-for-alls between
learner copies did not improve free-for-alls against the bot
([range and strength](../research/strength.md)). The same thing happened in
seven-player Diplomacy, where self-play settled into conventions of its own
that failed among other players (Bakhtin et al., NeurIPS 2021); training
against the population one will meet is the standard remedy
([research roadmap](../research/roadmap.md)). Self-play statistics report the
mixed tables separately (`ffa_mixed_games`, `ffa_mixed_score`: the learner's
mean placement outcome in seat 1).

**Auxiliary targets.** With `aux_coef` > 0 the network gains the `aux` heads
(they start at zero and never change how it plays) and PPO adds, at weight
`aux_coef`, the cross-entropy of two territory maps (none, own, enemy per tile,
as the player will see it `aux_horizon` turns later and at its last decision of
the game, over the tiles it will see) and a regression of the final score and
city leads. All targets come from the generation's own rollout, so they cost
no extra games. In KataGo the analogous ownership and score targets were worth
1.65× in training compute; here, over three generations of fine-tuning
mainA_g18, they neither helped nor hurt the value's prediction of held-out
games ([measurements](../research/roadmap.md#offline-ab-of-the-auxiliary-loss)),
so their effect on strength is still to be measured. The per-generation
`aux_loss` is in the ratings.

Anchor telemetry and the bot yardstick follow the recipe: with `size_mix`, pairs
cycle through the sizes, and the bot games do too unless `bot_size` fixes one.
Runs created before these keys resume with their old behaviour
(`perpetual.LEGACY`: no free-for-alls, one size per generation, fixed caps, the
v3 network, no auxiliary heads, learner-only free-for-alls). The measurement tools (`strength_eval`, `profile_play`, `search`,
`imitate` and the others) keep their documented setup (`recipes.CLASSIC`: 11×11
Domination duels between regular tribes) unless their command line says otherwise.

`python tools/range_eval.py NAME=MODEL.pt ...` measures range against the bot:
the same seeded games in each cell of a grid (1v1 on 11, 16 and 20, three,
four and six player free-for-alls on 14 and 18, Perfection and Glory), all 16
tribes, Crazy by default. Its range score is the mean over cells.

## The perpetual loop

Each generation (`polylearn/perpetual.py`):

1. **Self-play** — `games` fresh games from disjoint seed streams.
2. **Train** — PPO on those decisions. The prequential value loss is measured
   first: each network scored on its own unseen games.
3. **Anchor telemetry** — `telemetry_games` seat-reversed games against the
   frozen anchor (same seed and tribes, seats swapped).
4. **Panel** — `panel_games` against one older anchor.
5. **Built-in bot** — `bot_games` against the game's AI at `bot_difficulty`.
6. **Promotion** — when the anchor score reaches `trigger_score`, the candidate
   spends one rung of the lifetime ladder: rung k is tested at
   `alpha × 6 / (π² k²)` with an anytime-valid betting test (`polylearn/evidence.py`) on
   fresh pairs, so the chance that *any* promotion of an unbounded run is false
   stays below `alpha`. A PASS makes the candidate the new anchor. A rung ends early
   if the candidate is not ahead after 240 pairs, and otherwise after `rung_max_pairs`
   (960; it was 240 until December 2026, which missed most real improvements:
   [how likely a rung is to pass](../research/strength.md#promotion-tests-were-too-short)).
7. **Rollback** — if pooled telemetry over `rollback_window` generations
   against the same anchor falls below `rollback_score` with an upper bound
   under 50%, the working line returns to the anchor. The scores of a line that was
   rolled back do not count against its successor.
8. **Commit** — model file, then ledger, then `state.json`, atomically. A crash
   leaves the previous generation intact; resume discards the uncommitted one.

Internal Elo is a Bradley–Terry fit over the run's own telemetry, panel, rung
and bot games with the random origin at 0. It is a relative, descriptive scale
inside one run; telemetry scores are never strength claims.

`PAUSE` and `STOP` files in the run folder (written by the dashboard buttons)
are honoured at generation boundaries. Pausing releases `logs/loop.lock`, so a
job can run meanwhile; continuing waits for the lock. A run also pauses itself
below `min_free_gb` of free disk or above `run_budget_gb`. Models are about
1 MB; a run keeps the origin, every anchor, every tenth generation and the
newest `keep_generations`.

**Terminate** stops a run immediately instead of at the boundary: the worker
and its engine processes are killed, the run is marked `terminated`, the
compute lock is released and pending PAUSE/STOP/recipe changes are cleared.
Committed generations are untouched; the generation in progress is discarded
when the run resumes (the same recovery as after a crash), and an open
promotion rung counts as abandoned with its alpha still spent. Dashboard:
**Terminate now** (asks for confirmation). Command line:
`Perpetual-Polytopia.cmd --terminate RUN_ID`.

## Recipes

`--preset continue` (`recipes.PRESETS`) trains on from a model whose critic predicts the result, like the recommended one: no shaping, value
learned from results on turned boards, learning rate 1e-4, self-play temperature 0.3, half of the decisions (the most surprising ones), a fifth
of the games against Crazy bots, and a weight average (`models/ema_gNNNNN.pt` in the run's folder) that is usually the model to test.
Expect to need dozens of generations of 160 games or more: one generation's step is mostly noise.

The defaults below suit a new network:

| Setting | Default | Notes |
|---|---|---|
| Mode | Domination half the games, Perfection and Glory a quarter each | Domination cap 50, Glory 60, Perfection 30 turns, caps longer on larger maps; capped wins worth 0.5, conquests 1 |
| Maps | 11×11, 14×14 and 16×16, mixed in every generation | free-for-alls on 14×14 or larger |
| Tribes | all 16 | random tribes per seed |
| Self-play | 144 games / generation, a fifth of them 3–4 player free-for-alls | half of the other free-for-all seats built-in bots, a quarter of the rest league opponents |
| Rewards | score lead 0.25 / 1,000 points, city lead 0.2 per city | potential-based |
| Network | width 48, 4 blocks, global pooling, threat planes, action distance (310,034 parameters) | see [model sizing](../research/model-sizing.md); plus the auxiliary heads, used only in training |
| PPO | 2 epochs, LR 3e-4, clip 0.2, entropy 0.01 | persistent Adam; from an imitation model use LR 1e-4, entropy 0.003, teacher 1.0 × 0.93ⁿ (5 October run) |
| Telemetry | 48 anchor + 24 panel + 24 Easy-bot games | per mode |
| Promotion | trigger 55%, lifetime α 0.05, rungs of 24 pairs up to 960 | |
| Rollback | below 42% over 3 generations | |
| Compute | 6 cores: 3 engine workers + 3 inference threads; training uses all 6 | |

## Measured so far (4 October 2026)

- Throughput: about 1,400–1,600 self-play decisions/s (≈300 games/min at
  30 turns) with 3 workers × 24 episodes and 3 inference threads. Pipelining
  the arena cut engine wait from 15 s to 3.6 s per 144 games; channels-last
  made the tower about 25% faster. Inference is now the bottleneck.
- A standard generation took about 3 minutes (182 s), of which PPO is the
  largest part.
- A random network wins none of 32 games against the Normal bot, which often
  conquers it before turn 30, so the bot leaves plenty of headroom as a yardstick.
- In a stopped two-generation check run with the standard budget, generation 2
  scored 81% against the random origin over 48 games and won 2 of 24 against the
  Easy bot. That is descriptive telemetry from a check, not a strength result.

Later results are in [strength](../research/strength.md).

**5 October (overnight):** imitation of the Crazy bot, then self-play, reached
21/48 (44%) against **Crazy** plain and 29/48 (60%) with turn search. The pure
self-play anchor g24 scored 0/48. See [the overnight report](../research/first-results.md)
and [imitation and search](../research/imitation-and-search.md).

## Files

```
polylearn/      encoding, model, arena, ppo, evidence, recipes, loop, perpetual,
                jobs, spectate, locking, artifact_io, tests/
dashboard/      launch.py, server.py, store.py (read-side), process_control.py,
                shared_io.py, version.py, readiness.py and setup_task.py (setup),
                insights.py (what the Analysis page says), web/
logs/perpetual/<run>/   config, state, ledger, run.log, models/gNNNNN.pt, working/
logs/dashboard/runs/    dashboard jobs (config, status, job.log, candidate.pt)
logs/dashboard/watch/   recorded games (meta.json, frames.jsonl)
logs/dashboard/setup/   setup steps (<step>.json, <step>.log, engine_result.json)
logs/manual/            command-line jobs
```

Readers of live run files use `shared_io` (FILE_SHARE_DELETE) and writers retry
`os.replace` on sharing violations, because a
dashboard read can otherwise crash a long run.
