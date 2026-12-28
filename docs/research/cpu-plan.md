# What to build on this hardware (November 2026)

A follow-up to the [research roadmap](roadmap.md) of 23 October, narrowed to one
CPU-only machine, and to work published since. Results measured here
are in the [results log](#results-log) at the end.

## The hardware

| | |
|---|---|
| CPU | Intel Core i9-13900HK: 6 performance + 8 efficiency cores, 20 threads; AVX2 and AVX-VNNI, no AVX-512, no AMX, so no fast bf16 |
| Memory | 96 GB |
| GPU | Integrated graphics only, so every number below is CPU-only. |
| Engine | the real game's `GameAssembly.dll`, driven through Polysharp.Native; about 500–670 decisions/s in a full self-play generation |

Measured on this machine (botffa run, 192 games per generation):

| Stage | Seconds per generation |
|---|---:|
| Self-play | 350–480 |
| **PPO training (2 epochs, ~240k decisions)** | **510–635** |
| Anchor telemetry | 130–230 |
| Bot yardstick | 70–110 |
| Promotion rung (when triggered) | up to 1,300 |

Two facts shape the choice:

- Training, not self-play, is the largest share of a generation on this CPU.
- Self-play is inference-bound at small batches: about 12 decisions per network
  call ([roadmap](roadmap.md#speed-measurements-this-laptop-3-inference-threads-maina_g18)).

## Newer evidence (2026)

- **Superhuman Generals.io agent** (Straka & Schmid, ICML 2026,
  [arXiv 2606.23348](https://arxiv.org/pdf/2606.23348)): plain policy-gradient
  self-play with sparse win/loss reward. Two of its findings matter here:
  - a **parameter EMA** is consistently a stronger player than the last iterate;
  - **top-advantage sample filtering** improves wall-clock and sample efficiency.
  The closest published game to Polytopia: grid, fog, conquest.
- **Competitive overfitting in PPO self-play** (Territory Paint Wars,
  [arXiv 2604.04983](https://arxiv.org/pdf/2604.04983)): win rate against a
  fixed opponent fell from 73.5% to 21.6% while self-play stayed at 50%. Only an
  external fixed baseline reveals it. This matches the league plateau measured
  here: `league_main` g19–g42 scored about 50% against its anchor while its bot
  score fell. Keep the bot in training, and judge by the bot.
- **PPO plateaus from noisy loss estimates** (Preventing Learning Stagnation in
  PPO, [arXiv 2603.06009](https://arxiv.org/pdf/2603.06009)): with few samples
  per update, a smaller step or more samples per update helps more than more
  exploration.
- **Decoupled PPO** (rollout correction,
  [verl notes](https://verl.readthedocs.io/en/latest/algo/rollout_corr_math.html)):
  when the behaviour policy differs from the policy being improved (here:
  injected exploration), keep PPO's ratio against the policy that really acted
  and truncate the importance weights. That is what the exploration below does,
  with Retrace traces (Munos et al. 2016).

## Ranked for this machine

| # | Technique | Why here | Cost | Status |
|---|---|---|---|---|
| 1 | **Weight EMA / averaging** for evaluation and play | Generals.io 2026; PPO iterates oscillate (the league's anchor scores swing ±10 points) | free: one extra bot match per generation | built (`ema_decay`, `tools/average_models.py`); measured offline below |
| 2 | **Top-advantage filtering** | training is the largest stage on this CPU | none | built (`adv_keep`) |
| 3 | **Exploration injection with off-policy correction** | keep trying attacks, tech paths and abilities a converged policy stopped playing | small | built (`explore_*`, `sil_coef`): kind-stratified proposal, mixture behaviour log-prob, Retrace trace cutting, optional self-imitation |
| 4 | Bots in the training mix, judged against the bot | microRTS 2024, Territory Paint Wars 2026, measured here (botffa) | none | existing keys (`bot_fraction`, `bot_mix`) |
| 5 | int8 tower for self-play inference (AVX-VNNI) | 1.5–1.7× measured on the tower | medium (FX quantisation, calibration) | measured earlier, not wired in |
| 6 | piKL toward the Crazy imitation model in free-for-alls | Diplomacy 2021–2023 | small | not built |
| 7 | Per-seat placement value, HL-Gauss | free-for-all weakness | medium | not built |
| 8 | Repaired turn search (opponent replies, soft selection) | winner's curse measured | large | not built |

Not worth it on this machine: bigger networks (96×6 was not better and costs
inference), bf16 (no hardware support), and GPU-only methods such as large
transformers.

## Results log

All range scores are greedy (temperature 0), 24 games per cell, all 8 cells,
against Crazy bots on build 2.18 (`tools/range_eval.py`, seed 20261008), with a
standard error of about 3 points. Raw results: `reports/range/`.

### Baselines on the new build

| Model | Range | duel11 | duel16 | duel20 | ffa3 | ffa4 | ffa6 | perf | glory |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **mainA_g18** | **77.1%** | 88 | 88 | 92 | 58 | 54 | 46 | 96 | 96 |
| botffa g10 | 76.0% | 92 | 88 | 92 | 50 | 58 | 50 | 83 | 96 |

Both match their 2.17 measurements to the point. The Crazy bot's code did not
change (the decompile diff agrees), and greedy play on fixed seeds is
deterministic.

### Weight averaging of whole generations: no gain

| Average | Range | Against |
|---|---:|---|
| league_main g18, g20, g23–g26 (6 models) | 70.8% | mainA_g18 77.1% (−6.3) |
| botffa g5–g11 (7 models) | 74.0% | botffa g10 76.0% (−2.0) |
| botffa g0–g11 (12 models) | 76.0% | botffa g10 76.0% (±0) |

The Generals.io EMA averages many small optimizer steps. Here a generation is
two PPO epochs over a quarter of a million decisions, and the iterates differ
enough that their average is not better than its members. The in-run EMA
(`ema_decay` 0.8) is still measured in the A/B runs below, but whole-generation
averaging is not a free win on this line.

Also measured: the per-generation bot yardstick at play temperature 0.5 is very
noisy. The first EMA of the explore run *is* its g1, and the two scored 75% and
58% on the same 24 games. Use greedy range evaluations for decisions.
