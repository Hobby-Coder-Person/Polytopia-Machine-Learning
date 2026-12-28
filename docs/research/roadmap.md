# Research roadmap: stronger and faster play (23 October 2026)

What the 2023–2026 literature suggests for this agent, checked against this
project's own measurements, and what was built or measured on 23 October. The
two full surveys behind it, with every source and its verification status:

- [Search, planning and policy improvement](survey-search.md)
- [Training, architecture and speed](survey-training.md)

Both surveys mark each citation as checked during the survey, cited from
memory, or unverified. Numbers quoted below come from the cited papers, not
from runs here, unless the text says "measured".

## Where the agent stands

- About 90% against the Crazy bot in 1v1 Domination, but **33–54% in
  free-for-alls** ([range and strength](strength.md)).
- League runs plateaued after g18; nine generations of free-for-alls between
  learner copies made free-for-alls against the bot *worse* (67.2% range vs
  72.4%).
- A 96×6 network was not clearly better than 48×4.
- Turn search (k=8 sampled whole-turn plans, argmax of value with a margin)
  adds about one point over greedy play; distilling the chosen plans failed.
- Self-play is inference-bound.

No published deep-RL agent exists for Polytopia or for Tribes, its academic
clone (whose published agents are MCTS/RHEA, "far from human strength"), and
CivRealm (ICLR 2024) reports that RL and LLM agents both fail at full Freeciv.
The agent is very likely past the published state of the art for this kind of
game, so the closest evidence comes from Diplomacy (7-player, combinatorial
turns), Stratego (fog), Generals.io (fog, grid), microRTS and KataGo.

## What the literature says about the symptoms

1. **Self-play free-for-alls do not transfer.** In 7-player Diplomacy, DORA's
   pure self-play converged to conventions that did badly among other agents
   (Bakhtin et al., NeurIPS 2021); regularising toward a reference policy fixed
   it (piKL/Diplodocus, ICLR 2023, 1st and 3rd in a 62-human tournament). The
   microRTS competition winner went from under 20% to about 90% against
   specific scripted bots once they were in the training mix (Goodfriend 2024).
   This matches the range-run result exactly.
2. **The turn search fails for known reasons.** An argmax over 8 noisy value
   estimates picks the biggest error (winner's curse; this project measured the
   best sampled plan beating greedy in 78% of turns by less than the spread).
   Plans are scored before the opponent replies, on states the value head
   rarely trains on. Distilling one-hot argmax plans trains on that noise.
   Methods that work (Gumbel MuZero, SPO, Muesli/MPO, Diplomacy's sampled best
   response, Ataraxos for Stratego 2025) evaluate after sampled opponent
   replies, spend more evaluations on the leading candidates, and choose or
   distil a *regularised soft* distribution, π'(a) ∝ π(a)·exp(Q(a)/η), not an
   argmax.
3. **Capacity is not the bottleneck; signal is.** KataGo's ablations: ownership
   and score auxiliary targets were worth 1.65× training compute, global
   pooling 1.60×, opponent-move prediction 1.30×. BBF, SimBa/SimbaV2 and BRO
   (2023–2025) all find bigger RL networks pay only once normalisation and
   regularisation are in place. Plasticity loss under a shifting opponent mix
   is pervasive in on-policy PPO (Juliani & Ash, NeurIPS 2024), and continual
   shrink-and-perturb plus LayerNorm and weight decay are the robust remedies.

## Built and measured on 23 October

| Change | Where | Status |
|---|---|---|
| **Mixed free-for-all tables**: each other seat is a built-in bot (`ffa_bots`, default 0.5, difficulty drawn Normal–Crazy by `ffa_bot_difficulty` −1), a league opponent (`ffa_league` 0.25) or a learner copy; only learner seats recorded; a game ends once every recorded seat is out | `loop.ffa_game`, `arena.ffa_ending`, recipes | Runs on the real engine (new engine test); its effect on strength needs a training run |
| **Auxiliary targets** (KataGo-style): territory none/own/enemy per tile at +`aux_horizon` turns and at the seat's last decision, final score and city leads; `aux_coef` 0.1 | `model.py` (`aux` part, zero effect on play), `ppo.aux_targets/aux_loss`, `loop.learn` | Unit-tested (the heads learn a territory map; adding them changes no output); offline A/B below: neutral for value prediction |
| **Mixed map sizes in one inference batch** when cheaper (cost-model partition) | `arena.size_groups`, `Policy.act` | Exact (test); measured speed-neutral on a full generation, kept because it never hurts and helps small, fragmented batches |
| int8 tower (oneDNN, PyTorch FX) | measured only | 1.5–1.7× faster tower at batch 4–64 with channels-last; not wired in |

Old runs resume unchanged: `perpetual.LEGACY` gives them `aux_coef` 0 and
learner-only free-for-alls.

### Offline A/B of the auxiliary loss

Setup: mainA_g18 with the heads added played 4 generations of default-recipe
self-play (96 games each, about 180,000 decisions each). Copies were trained
with PPO on generations 1–3 (2 epochs each, the default recipe) and scored on
generation 4: mean squared error of the value against the Monte-Carlo return,
and how often the value has the return's sign. Self-play is not bit-for-bit
reproducible, so the two runs used different data; compare only within a run.

| Run | Variant | Value MSE | Sign right | Aux loss (held out) |
|---|---|---:|---:|---:|
| 1 | before training | 7.090 | 70.0% | 4.17 |
| 1 | PPO only | 7.065 | 70.3% | 4.11 |
| 1 | + aux 0.1, randomly initialised heads | 7.252 | 69.3% | 1.63 |
| 1 | + aux 0.3, randomly initialised heads | 7.255 | 70.0% | 1.68 |
| 2 | before training | 6.780 | 69.0% | 3.49 |
| 2 | PPO only (another seed) | 6.708 | 69.8% | 3.49 |
| 2 | + aux 0.1, zero-initialised heads | 6.693 | 69.4% | 1.66 |
| 2 | + aux 0.1, zero-initialised heads, another seed | 6.726 | 69.3% | 1.66 |

Measured result: the heads learn the territory and lead targets well (held-out
loss 3.5–4.2 down to about 1.65), but over three generations of fine-tuning an
already trained network they did **not** improve the value's prediction of
held-out games. Randomly initialised heads made it slightly worse (+0.19 MSE),
so the heads now start at zero, as every other added part does; with that the
effect is within seed noise (±0.02). KataGo's 1.65× was measured over whole
training runs from scratch, which this test cannot show. The default stays at
0.1 because the heads never change play and cost little training time, but
whether they help strength remains to be measured in a run.

### Speed measurements (this laptop, 3 inference threads, mainA_g18)

- Forward pass per call: 0.78 ms for one 11×11 decision, 1.5 ms for 4,
  10 ms for 64. Throughput per decision rises about 5× from batch 1 to 64.
- In a full 144-game default generation the network was called with **12
  decisions per call on average** (9 before merging map sizes), so most calls
  run in the small-batch regime. Conv layers take about 40% of wall time,
  waiting on the engine about 15%, Python glue about 20% (cProfile).
- At batch 64 the 3×3 tower runs at about 360 GFLOP/s on 3 cores, close to
  the float32 peak; TorchScript freezing was slower than eager. Only lower
  precision (int8, measured 1.5–1.7×), fewer forward passes, bigger batches
  (more games per inference call, or the GPU) or a cheaper trunk can make
  inference substantially faster.

## Recommended next steps, in order

Each is sized for this codebase; "evidence" is the strongest published result
behind it.

1. **Run the new defaults** (mixed free-for-alls + auxiliary targets) from
   mainA_g18 and measure with `tools/range_eval.py` greedy. Expect the
   free-for-all cells to move first. Evidence: Diplomacy (DORA → piKL),
   microRTS, KataGo.
2. **KL toward the Crazy-imitation policy in free-for-alls** (piKL): the
   `teacher` machinery exists; apply it at a small, slowly decaying weight on
   free-for-all decisions only, so the agent keeps the conventions the bots
   play by while it improves on them.
3. **Per-seat placement value and an HL-Gauss value loss.** One output per seat
   (relative order, masked for absent players) predicting placement; HL-Gauss
   (classification over bins, Farebrother et al. ICML 2024; used by the 2026
   superhuman Generals.io agent) for the shaped return. Optionally a
   privileged critic that sees the unfogged state at the learner only
   (asymmetric actor-critic, Suphx oracle guiding). Directly targets the
   free-for-all weakness and gives search a model of who is winning.
4. **Stability package**: an exponential moving average of the weights for
   evaluation and promotion (+30 Elo in Generals.io 2026), LayerNorm/GroupNorm
   in the blocks with AdamW weight decay, continual shrink-and-perturb
   (Juliani & Ash 2024), and an annealed shaping weight late in a run
   (microRTS, Generals.io). Re-test 96×6 only after this.
5. **Repair turn search** before using it again: deduplicate plans by end
   state; score plans after 2–4 sampled opponent replies (simulate only
   neighbouring opponents in a free-for-all), read the value at the start of
   the next own turn; sequential halving; choose by π' ∝ exp(Q/η) with η
   growing with each plan's standard error (Oren et al. 2026) instead of the
   fixed margin. Fog: build search states from the agent's observation, or a
   sampled determinisation, never the engine's true state.
6. **Gumbel / CMPO policy-improvement targets at the atomic-action level** on a
   fraction of training decisions: Gumbel-top-k over the legal list, children
   valued by engine save/load plus the value head, target
   softmax(logits + σ(completed Q)) as an extra KL term in PPO. This is the
   principled replacement for the failed plan distillation.
7. **Throughput**: a batching inference server with many games per call (the
   existing `infer_host` path on the RTX 3070, or int8 on CPU) is worth more
   than any CPU micro-optimisation, because calls average 12 decisions. A
   U-Net/nested-bottleneck trunk would widen the receptive field (about 17
   tiles now, smaller than a 30×30 map) while cutting FLOPs; adopt it by
   distillation or surgery, not a restart.
8. **SPO / TRT-SMC turn planner** (NeurIPS 2024, ICML 2025): particles of
   partial turns advanced with one batched forward pass per step, resampled by
   value gain; both a play-time planner and a source of soft training targets.
   Only after 3, 5 and 7.

Deprioritised: value-based methods such as PQN (poor fit for a variable
pointer action list), a full vision transformer trunk and recurrent cores
(data regime and CPU cost; memory planes such as last-seen age are cheaper),
bf16 on this CPU (no native support), ReBeL/Student of Games (public belief
states are intractable here and their guarantees are two-player).
