# League training, personas, search distillation and a second machine (5 October 2026)

The goal was the strongest bot the project's rules allow. The starting point was the run "Self play
after crazy imitation", g16. This page records what was built, what worked and
what did not.

## Where g16 stood

`tools/profile_play.py` plays a model against the bot and reports the unit mix
it fields (96 games each, Domination, Crazy bot):

| Setting | g16 score |
|---|---:|
| 11×11, regular tribes | 94.8% |
| 16×16, 60-turn cap | 95.8% |
| 11×11, all 16 tribes | 83.3%. Aquarion 30%, Elyrion 33%, Cymanti 44%: never trained on special tribes |
| 14×14 against **three** Crazy bots at once (free for all), 48 games | 37.5–52%, depending on the seeds |

Its army is siege-heavy: 34% catapults, 25% warriors, 15%
giants, 0.2% knights, 0.5% riders.

## What was added

| Piece | What it does | Where |
|---|---|---|
| League opponents | `league_models` (fixed model files) join the panel as self-play opponents. `league_self` turns the panel off. `pfsp` > 0 picks opponents in proportion to (1−p)^pfsp, where p is the learner's decayed score against each (prioritised fictitious self-play). | `perpetual.Run.league`, `loop.selfplay` |
| Bot games in training | `bot_fraction` of self-play games are against the built-in bot at `bot_difficulty`. Only the learner's seat is recorded. | `loop.selfplay` |
| Several bots at once | `bot_players` (1–7) bots per bot game (free for all). `bot_size` sets the yardstick's map size, `bot_extra_turns` its turn cap. The arena's end rules now handle any number of players. | `loop.bot_game`, `arena.ending` |
| Map sizes | `sizes` (e.g. `11,14`) cycles the map size per generation. | `loop.selfplay` |
| **Personas** | `persona_fraction` of games are against a copy of the learner forced into a random style. Training 1–2 favourite unit types and researching the techs that lead to them (plus a random tech) get a logit bonus of 1.5–3.5. Sometimes one unit type gets the same malus. The persona seat is not recorded, so PPO's log-probabilities stay exact. | `strategy.persona`, `arena.Policy.act` |
| Exploiters | `--companion` runs beside the lock holder without taking the compute lock. An exploiter is a run with `league_fraction 1`, `--no-league-self` and the target in `league_models`. | `perpetual.py` |
| League manager | Snapshots each run's anchor into `models/league/` and patches the other runs' `league_models` with the newest snapshots. | `tools/league_manager.py` |
| Strategy codes | A 7-number code (unit-class shares + a flag) appended to the network's scalars (polynet-v3; older models load unchanged with zero-weight columns). It comes with hindsight labelling, strategy imprinting, an `auto` strategy chosen by value, a strategy-following reward, and strategic search over codes. | `strategy.py`, `imprint.py` |
| GPU training on a second machine | `train_host gpu-box`: each generation's PPO epochs run on the RTX 3070 over SSH, falling back to local training on any failure. | `polylearn/remote.py` |
| Self-play on the second machine | `play_host gpu-box`, `remote_fraction`: that share of each generation's games is played on the laptop. The real engine runs there under Wine (a self-contained win-x64 build) and the network on its GPU. If the laptop fails, the games are played here. | `remote.play_remote`, `loop.split_remote` |
| Search distillation | Search games against the bot (1 vs 1 on 11×11 and 1 vs 3 on 14×14). The network is fitted, on the GPU, to the plans the search chose, then measured without search. | `polylearn/distill.py` |
| Turn search options | Candidates can follow strategy codes (`strategies`) or random personas (`personas`). Inference batches are grouped by board size. | `search.py`, `tools/strength_eval.py --bots --size --strategic --personas` |

## Findings

**Exploiters from g16 found nothing.** Exploiter 1 trained only against a frozen
g16 for 7 generations and stayed at 44–53%. PPO starting from g16 does not
discover a counter-strategy by itself, even though one (knights) exists.

**Strategy imprinting failed.** Hindsight-labelled training on 690k decisions
(own games, games against the AI, AI against AI) did not make the code steer
the army: every code gave about the same mix (37–40% ranged). Agreement with no
code fell from 54.0% to 52.4%. Knights and riders are only 1–6% of the army
in every data source, including Crazy's. The code machinery stays in, but
personas are what steer play now.

**Personas steer directly.** A copy of g16 with an archer persona fields 31%
archers (g16 alone: 1%). Rider+defender fields 41% riders and defenders.
Knights reach 8%, because they need three techs first. In training, the
learner's score against personas started at 43%: forced styles do beat it at
first, which is exactly the signal it needs.

**Search is worth a lot against several bots.** g16 against three Crazy bots on
14×14, the same 48 games: plain 37.5% (18 wins), turn search k=8 **60.4%**
(29 wins), at 7× the play time. That is the reason for search distillation.

**A second machine with a GPU** (a laptop with an RTX 3070, on a gigabit cable). A 167k-decision generation trains in 20 s on the 3070
against about 5 minutes on this CPU. Under Wine the laptop plays 3,800
decisions per second with GPU inference, against 2,600 for one workstation
process. A league generation fell from 900–1,400 s to about 175–400 s.

## Results

**Runs.**
- `league_main_20261005` ("League main (from g16)"): all 16 tribes, 11×11 and 14×14 maps, league with PFSP, personas 30%, bot games, GPU training, 55% of games played on the laptop.
  From generation 26 its bot games, both in training (15%) and on the yardstick, are 1 vs 3 Crazy on 14×14.
- `league_b_20261005` ("League B"): regular tribes on 11×11, personas 40%.
- `tools/league_manager.py` feeds each run's anchors to the other.

Both promoted anchors over g16 through the lifetime-α ladder (main g18; B g6, then g15).

**Against Crazy, no search, 96 games each (same seeds per column; ±6–8 points is noise):**

| Model | Duel 11×11 regular | Duel 11×11 all tribes | 1 vs 3 on 14×14 |
|---|---:|---:|---:|
| g16 (start) | 91.7% | 83.3% | 58.3% |
| Main g18 | 88.5% | 88.5% | 61.5% |
| B g15 | 90.6% | 78.1% | 60.4% |

Duels against Crazy are saturated at about 90%: the anchors beat g16 head to
head, but the bot cannot show it. The 1 vs 3 game is the yardstick with room
left.

**Search distillation hurt** (from main g10; no search, 64 + 64 games):

| | Start | Round 1 | Round 2 |
|---|---:|---:|---:|
| Duel | 95.3% | 90.6% | 87.5% |
| 1 vs 3 | 59.4% | 64.1% | 42.2% |

Each label is one sampled plan, not a distribution over plans, so the
cross-entropy (about 2.0, 43–50% agreement) mostly pushes sampling noise into
the policy. The job was stopped after round 2. Search stays a play-time tool.

**Search settings for play** (main g18 against three Crazy bots, 14×14, 60-turn cap):

| Setting | 48 games (seed 4242) | 96 fresh games (seed 9191) |
|---|---:|---:|
| No search | 66.7% | 63.5% |
| k=8 | 72.9% | — |
| k=16 | 66.7% | — |
| k=8, 30% of candidates play a random persona | 79.2% | **74.0%** (95% range 64–82%) |

Persona candidates make the turn search try strategic detours (other units,
other techs) beside ordinary sampling, and are also cheaper than plain k=8:
691 s against 948 s for the 48 games. k=16 bought nothing over k=8.

## Capacity, a wider network, GPU inference

**The network was short of capacity, in width.** `tools/capacity_probe.py`
trained four shapes from scratch on the same 328k Crazy-AI decisions and
scored 51k held-out ones (`reports/league/capacity_probe.json`):

| Shape | Parameters | Held-out move agreement | Log-loss |
|---|---:|---:|---:|
| 48×4 | 289k | 45.6% | 1.85 |
| 48×6 | 372k | 45.8% | 1.84 |
| 64×6 | 575k | 50.3% | 1.66 |
| 96×6 | 1.15M | 54.7% | 1.51 |

Depth alone changed nothing. 96×6 fits its training data about 4 points
better than held-out data, but it is still far better on unseen games.

**Widening by distillation.** `tools/widen.py` recorded 708k positions from
main g18's own games, persona games and Crazy games on 11×11 and 14×14. A
fresh 96×6 network learned g18's full move distribution and value on the
laptop's GPU. Results (`models/league/wide96_from_A_g18.json`):
- held-out agreement with g18: 83.0% on 11×11 and 79.8% on 14×14 (KL 0.048);
- head to head against g18: 43.8% over 96 games;
- against Crazy: 96 of 96 duels.

It started the run "League wide (96x6, from main g18)", which replaces the
48×4 main line.

**GPU inference over the cable.** `polylearn/inference.py` serves forward
passes from the second machine's GPU. The recipe key `infer_host`
sends the workstation's games there and falls back to the local network
when the server is down. Each generation checks the server and restarts it
over SSH if needed. Self-play on a busy workstation:

| Network | Local inference | GPU inference |
|---|---:|---:|
| 48×4 | 1,032 decisions/s | 1,404 (5 engine workers) |
| 96×6 | 436 decisions/s | 1,094 |

**Smaller generations (League B, from g28).** Settings: 96 games, 3 epochs,
the bot yardstick every 3rd generation and the panel every 2nd
(`bot_every`, `panel_every`). The policy was moving only about 0.015 per
update against the 0.05 limit, and measurement took 35–50% of every
generation.

## The Watch view's game art

`tools/import_assets.py` copies 1,312 sprites (13 MB of WebP) from the
official asset pack into `dashboard/web/assets/` (not committed). The
renderer in `dashboard/web/watch.js` follows the layout of the community map
generator (quasistellar.github.io/Polytopia-Map-Generator). It draws:
- every tile in its region's tribe style;
- resources, cities by level, buildings and monuments;
- every unit in its owner's tribe art;
- territory, fog and roads.

The pack numbers tribes in the game's order (Xin-xi 1 … Ai-Mo 10, Aquarion 11,
Quetzali 12, Elyrion 13, Yadakk 14, Polaris 15, Cymanti 16). The renderer maps
the engine's TribeType ids onto those numbers. Without the import, Watch draws
the old vector map.
