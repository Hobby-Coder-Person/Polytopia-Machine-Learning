# First results: imitation, then self-play (4–5 October 2026)

The first night of training after the learning code was complete: from 0% to
44% against the Crazy bot (60% with turn search).

## What was built

| Area | Change | Where |
|---|---|---|
| Engine driver | The bot labels every decision with its own choice (`expert`), and `expert_step` plays its move | `Polysharp.Native/NativeEnvironment.cs`, `Polysharp.Cli/NativeServer.cs` |
| Learning | Imitation of the Crazy bot: AI games, DAgger, cross-entropy and value | `polylearn/imitate.py` |
| Learning | Recipe keys `difficulty` (economy), `teacher_coef` and `teacher_decay` (KL to the starting model) | `recipes.py`, `ppo.py`, `perpetual.py` |
| Search | Turn-level search on the real engine (save/load); bot benchmark `--search K`; Watch **Turn search** | `polylearn/search.py`, `jobs.py`, `spectate.py`, dashboard |
| Search | Search distillation (expert iteration) option for imitation rounds | `imitate.py --search-games` |
| Parity | Ten Core fixes; stress divergences 893 → 283, exceptions 22 → 0, closed-loop drift 423k → 104k | [docs/engine/stress-parity.md](../engine/stress-parity.md) |
| Studio | New fields in the run form, the bot benchmark and Watch; Economy row in the recipe summary | `dashboard/web/*` |
| Tests | 38 tests (was 32) | `polylearn/tests/` |

## Play strength

All games are Domination on 11×11, with a 50-turn cap and regular tribes.
Every cell is a small sample: 48 games, about ±7 points.

| Model | Easy | Normal | Hard | Crazy |
|---|---:|---:|---:|---:|
| Before: "Regular tribes 11x11" g26 (pure self-play) | — | 0% | — | — |
| Imitation round 1 | 10% | 4% | 10% | 2% |
| Imitation round 2 | 25% | 15% | 12% | 12% |
| Imitation round 3 (`models/imitation_crazy_48x4_r3.pt`) | 40% | 27% | 15% | 6% |

Self-play from round 3 is the run "Crazy imitation → self-play". Notes on its
start:
- **Generations 1–3:** with the default PPO settings, self-play eroded the
  copied play (35–40% against its start), and the rollback rule reset it twice.
- **The patch:** from generation 7 the run uses learning rate 1e-4, entropy
  bonus 0.003 and a teacher pull of 1.0 fading ×0.93 per generation.
- **After the patch:** it overtook its start. g10 and then g18 were promoted
  by the lifetime-α test, and by g23 the run was at +164 internal Elo. Its
  per-generation samples against Crazy rose to 29–46%.

## Final measurements

The same 48 Domination games against the **Crazy** bot (`reports/strength_eval_2026-10-05.json`):

| Model | Plain | Turn search k=8 |
|---|---:|---:|
| Before: pure self-play anchor g24 | 0/48 | 0/48 |
| Imitation round 3 | 11/48 (23%) | 9/48 (19%) |
| Imitation + self-play g18 (anchor) | 15/48 (31%) | 23/48 (48%) |
| Imitation + self-play g23 | **21/48 (44%)** | **29/48 (60%)** |

What came next: [league training](league.md).
