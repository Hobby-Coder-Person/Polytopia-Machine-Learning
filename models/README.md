# Models

Each file is a PolyNet checkpoint (`polylearn/model.py`). Load with
`polylearn.model.load(path)`. Older architectures load unchanged (new input
columns get zero weights); `polylearn.model.upgrade(model)` adds the v4 parts
(global pooling, threat planes, action distance) to an older model without
changing its outputs.

## Kept models

Polytopia Studio lists every `.pt` file here (the archive behind a filter) with the
name and summary from `catalog.json`; the model marked `recommended` there is the
default in the studio's forms. Update both files when the kept set changes.

| File | Shape | What it is | Against Crazy, no search |
|---|---|---|---|
| `imitation_crazy_48x4_r3.pt` | 48×4 | Round 3 of imitation of the Crazy bot (52.4% move agreement) | 23% (11×11 duel, 48 games) |
| `league/main_g16.pt` | 48×4 | g16 of the run "Self play after crazy imitation" (imitation → PPO self-play); the reference model of 5 October | 91.7% duel, 83.3% all tribes, 58.3% vs 3 bots |
| `sharp_48x4.pt` | 48×4 | Recommended. `distilled_ens5_48x4.pt` with a refitted critic, then 60 generations of self-play (`--preset continue`, `sharp_20261229`); their weight average | 94% duel, 67% vs 3 bots, range 80.2%; **59.2% head to head against `distilled_ens5_48x4.pt`** (600 games) |
| `distilled_ens5_48x4.pt` | 48×4 | One network taught to play like `ensemble5.pt` (`tools/distill_ensemble.py`); the strongest until 29 December | 85% duel, 58% vs 3 bots, range 75.3%; **60.0% head to head against `mainA_g18`** (900 games) |
| `ensemble5.pt` | 5 × 48×4 | `mainA_g18`, `mainB_g26`, `swa_botffa_g5-11`, `control_20261103` EMA g27 and `horizon_20261222` EMA g12 voting on every move (`tools/ensemble.py`) | 90% duel, 54% vs 3 bots, range 76.0%; 58.7% against `mainA_g18` (600 games) |
| `league/mainA_g18.pt` | 48×4 | Anchor g18 of "League main": all tribes, 11/14 maps, PFSP league, personas | 88.5% duel, 88.5% all tribes, 61.5% vs 3 bots |
| `league/mainB_g15.pt` | 48×4 | Anchor g15 of "League B": regular tribes 11×11, personas | 90.6% duel, 78.1% all tribes, 60.4% vs 3 bots |
| `league/wide96_from_A_g18.pt` | 96×6 | `mainA_g18` grown 4× by distillation (`tools/widen.py`); origin of "League wide". Details in the `.json` beside it | 100% duel (96 games); 43.8% against its teacher |

The duel and free-for-all columns are 96 games each on the same seeds
(`reports/league/eval_*.json`). The first and the two ensemble rows are greedy play, 48 games per cell and all
tribes (the first on other games: there `distilled_ens5_48x4.pt` has 77.3%,
`reports/range/sharp_20261229.json`); `mainA_g18` on those same games: 81% duel, 56% vs 3 bots, range 70.8%
(`reports/range/ensemble_20261223.json`, `reports/range/distilled_20261223.json`).

## League opponents

These are not in the repository; they exist only where the league was trained.
`league/selfplay_g10.pt`, `league/imitation_selfplay_g36.pt`, `league/mainB_g6.pt`
and `league/mainB_g26.pt` are snapshots that runs list in their
`league_models`. Keep them where they are: a run cannot resume if a league
model it lists has moved.

## Archive

`archive/` holds models from finished experiments that no run refers to:

| File | Why it is archived |
|---|---|
| `distilled_mainA_g10.pt` | Search distillation; it made the network weaker (1 vs 3: 59% → 42%) |
| `imprint_g16.pt` | Strategy imprinting; the codes did not steer the army |
| `mainA_g10.pt` | The starting copy for the distillation above |
| `imitation_crazy_48x4.pt` | Imitation round 2, superseded by round 3 |

Run generations live under `logs/perpetual/<run>/models/`. Only the kept
models above are committed (see `.gitignore`).
