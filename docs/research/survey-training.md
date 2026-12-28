# Training, Architecture and Speed: State of the Art for the Polytopia Agent

*Research survey, 2026-10-23. Scope: stronger and more sample- and compute-efficient training, plus faster play, for a PPO plus league agent on a grid 4X game with fog, 2–16 players and pointer-style actions.*

**Verification legend.** [V] means I checked it against the paper, abstract or official page during this survey. [K] means well-established foundational work cited from memory; the title, authors and year are reliable but the exact numbers were not re-checked. [U] means unverified or my own estimate; treat it with caution.

---

## 0. Diagnosis framing (why the agent plateaued in FFA)

Three findings from the literature map directly onto the symptoms: 1v1 is strong, FFA wins are 33–54%, self-play FFA did not transfer, and a bigger network did not help.

1. **Self-play in N-player games converges to equilibria that do not transfer.** In 7-player no-press Diplomacy, an agent trained purely by self-play (DORA) did very poorly as one of seven seats among agents trained on human-style play, and the reverse was also true. The authors call this "the first strong evidence of multiple equilibria" in Diplomacy (Bakhtin, Wu, Lerer, Brown, *No-Press Diplomacy from Scratch*, NeurIPS 2021, https://arxiv.org/abs/2110.02924) [V]. Ge, Wang, Li and Jin (2024, *Towards Principled Superhuman AI for Multiplayer Symmetric Games*, https://arxiv.org/abs/2406.04201) [V] argue that equilibria in >2-player symmetric games give weak guarantees. They propose "equal share" (≥ C/n expected payoff) as the target and show that meta-algorithms from earlier multiplayer systems can fail to secure it. Your observation that "self-play FFAs between copies did not transfer to FFAs vs bots" is this phenomenon. The fix is to **train FFAs against the population you will actually face**, mainly the built-in bots, and to regularize toward a reference (anchor) policy. More self-play alone will not fix it.
2. **A win/loss reward in an N-player FFA is a very weak signal.** The base rate is 1/N, outcomes have high variance, and credit assignment is poor. Suphx (Mahjong, 4-player) [K] and OpenAI Five (team spirit, zero-sum reward centering) [K] both reshaped the terminal signal to fit the multiplayer structure.
3. **Capacity is not the bottleneck; signal and representation are.** A 96x6 network not beating 48x4 fits the picture that value and representation learning are limited by targets, not by parameters. KataGo's ablations show the cheapest large gains come from **auxiliary targets and global pooling**, not from width (see §3).

---

## 1. RL algorithm improvements for PPO-style self-play

### 1.1 PPO implementation details that matter
- **Summary:** A large ablation study of on-policy design choices found the following. Separate policy and value networks beat a shared trunk. Value-loss clipping tends to hurt. Observation normalization matters. The last policy layer should be initialized ~100x smaller. GAE λ≈0.9 and a PPO clip around 0.25 are good defaults. Advantage normalization matters little.
- **Papers:** Andrychowicz et al., *What Matters in On-Policy RL? A Large-Scale Empirical Study*, ICLR 2021, https://arxiv.org/abs/2006.05990 [K]. Huang et al., *The 37 Implementation Details of PPO*, ICLR Blog Track 2022 [K].
- **Evidence:** About 250k agents were trained over 50+ choices on MuJoCo. The effects are large but environment-dependent.
- **Cost:** None.
- **For this project:** You use γ=1 and potential shaping, so the value scale changes with map size and player count. Two concrete checks:
  - **Turn off value clipping** if it is on.
  - **Normalize returns or use a categorical value** (see 1.2).

  A fully separate value network roughly doubles inference cost. Since 95% of the time is the tower, a separate value net is only affordable if the value is **not computed at acting time**. It is only needed at training time, on stored observations, so the actor can skip the value head entirely. That is a good use of PPG-style separation (1.3).

### 1.2 Value normalization: PopArt vs. categorical (HL-Gauss) value
- **Summary:** PopArt adaptively rescales value targets while preserving outputs. HL-Gauss turns value regression into classification over bins, with Gaussian label smoothing.
- **Papers:**
  - van Hasselt et al., *Learning values across many orders of magnitude* (PopArt), NeurIPS 2016, https://arxiv.org/abs/1602.07714 [K]. Hessel et al., *Multi-task Deep RL with PopArt*, AAAI 2019, https://arxiv.org/abs/1809.04474 [K].
  - Farebrother et al., *Stop Regressing: Training Value Functions via Classification for Scalable Deep RL*, ICML 2024 oral, https://arxiv.org/abs/2403.03950 [V].
- **Evidence:** HL-Gauss improves performance and scaling across Atari, robotics, chess and language-agent tasks (per the paper). The 2026 superhuman Generals.io agent uses HL-Gauss with 128 bins on [-1,1] and σ=0.04 as its value loss (https://arxiv.org/abs/2606.23348) [V]. SimbaV2 also uses a distributional critic with reward scaling [V].
- **Cost:** A softmax head with 51–128 bins, which is negligible.
- **For this project:** **High value, low effort.** The value head currently regresses a γ=1 shaped return whose scale varies with game length and player count. Replace it with HL-Gauss over a bounded target. One option is a per-seat win/placement value in [-1,1] plus a separate categorical head for the shaped score-share. This also makes multi-head value (aux targets) natural.

### 1.3 Phasic Policy Gradient (PPG) and auxiliary-phase training
- **Summary:** PPG alternates PPO policy phases with an auxiliary phase. The auxiliary phase distills value features into the policy net (behind a KL constraint) and trains the value network for many more epochs.
- **Paper:** Cobbe, Hilton, Klimov, Schulman, *Phasic Policy Gradient*, ICML 2021, https://arxiv.org/abs/2009.04416 [V].
- **Evidence:** It significantly improves sample efficiency over PPO on Procgen. A third-party listing gives normalized score 0.76 vs 0.58 [U].
- **Cost:** Extra learner compute only (the auxiliary epochs). Actors are unchanged.
- **For this project:** Good fit. The learner is cheap relative to actors, since actors spend 95% of their time in the tower. The **auxiliary phase is also the natural place to train KataGo-style auxiliary heads** (ownership, final score, who-wins) on a replay of recent games without disturbing the policy (§3.3). Keep the acting network policy-only plus a cheap value head. Optionally train a larger separate value network at the learner.

### 1.4 IMPALA / V-trace, Muesli, MPO / V-MPO
- **IMPALA / V-trace** (Espeholt et al., ICML 2018, https://arxiv.org/abs/1802.01561) [K]: off-policy correction for asynchronous actors with lagged policies. *For this project:* needed only if you go fully asynchronous (§4.6). PPO with 1–2 policy-lag steps is fine. With a lagged actor, V-trace-style truncated importance weights on the GAE are the standard fix.
- **MPO** (Abdolmaleki et al., 2018, https://arxiv.org/abs/1806.06920) [K] and **V-MPO** (Song et al., 2019, https://arxiv.org/abs/1909.12238) [K]: EM-style "improve the policy non-parametrically, then fit it with a KL trust region". V-MPO keeps only the top half of advantages, which is closely related to the Generals.io top-advantage filter below. AlphaStar-era and DeepMind multi-task work used these.
- **Muesli** (Hessel et al., ICML 2021, https://arxiv.org/abs/2104.06159) [K]: a clipped MPO-style regularized policy update plus a learned-model auxiliary loss. It matched MuZero on Atari without search. *For this project:* it is a principled replacement for PPO's clipping and gains from model-learning auxiliary losses. In practice the same benefit is available more cheaply from §1.5 and §3.3.
- **Judgment:** Do not switch algorithm family. Borrow the **advantage filtering and regularization toward a reference policy** ideas.

### 1.5 Recent PPO add-ons with direct game evidence (Generals.io 2026)
- **Paper:** Straka, Lisý, Schmid, *Superhuman AI for Generals.io Using Self-Play Reinforcement Learning*, ICML 2026, https://arxiv.org/abs/2606.23348 [V]. Earlier version: Straka and Schmid, *Artificial Generals Intelligence*, 2025, https://arxiv.org/abs/2507.06825 [V], which used BC pre-training plus potential shaping and reached the top 0.003% after 36 h on one H100.
- **What the 2026 agent did:**
  - PPO (clip 0.2, 1 epoch, GAE λ 0.9, γ=1), sparse ±1 reward, HL-Gauss value.
  - A ViT over 3x3 patches, with extra tokens summarizing 512-step histories of opponent army and land.
  - **Top-advantage filtering:** only the 25% of transitions with the highest critic advantage enter the policy loss. The best seed was +112 Elo over the next setting at 24 h. It was more stable on 4 GPUs.
  - **EMA of parameters (τ=0.999) used for deployment:** ~+30 Elo over the last iterate, averaged over 3 runs.
  - It did *not* need BC, potential shaping (which destabilized late training), or population self-play. Throughput was huge: a JAX env at 50M frames/s and 4 days on 4xH200.
  - It reached #1 on the 1v1 ladder.
- **For this project:**
  - **EMA weights for evaluation and for the "promotion" checkpoint** are free. Do it now.
  - Top-advantage filtering is cheap to try. Note that it filters by advantage, not absolute advantage. It acts like a V-MPO/"advantage-weighted" improvement step and reduces gradient noise in long, noisy FFAs.
  - Their "no shaping, no population" result depends on throughput 4–5 orders of magnitude above yours (2.7k decisions/s) and on 1v1 only. **Do not copy the removal of shaping or population**. Do copy the late-training *anneal* of shaping toward sparse (see §5 and microRTS).

### 1.6 KL / entropy schedules
- The Generals.io paper found that power-law and linear decays of learning rate and entropy reach similar Elo: "range matters more than shape" [V]. The microRTS winner (RAISocketAI) annealed learning rate 1e-4→5e-5, entropy 0.01→0.001, and shaped→sparse reward weight in three phases (https://github.com/sgoodfriend/rl-algo-impls/blob/main/rl_algo_impls/microrts/technical-description.md; paper https://arxiv.org/abs/2402.08112) [V].
- **KL-to-anchor regularization** (human/bot-regularized RL) is the Diplomacy result. Bakhtin et al., *Mastering No-Press Diplomacy via Human-Regularized RL and Planning* (DiL-piKL / RL-DiL-piKL), ICLR 2023, https://arxiv.org/abs/2210.05492 [V], regularize toward an imitation policy. The resulting agent ranked first and third in a 62-human tournament.
- **For this project:** You have a DAgger policy imitating the built-in AI. A **KL(π‖π_imitation) penalty with a slowly decaying coefficient**, applied especially in FFA, keeps the agent near the "convention" equilibrium the bots play in. That is exactly what transferred in Diplomacy.

### 1.7 Plasticity loss and remedies
- **Papers:**
  - Ash and Adams, *On Warm-Starting Neural Network Training* (shrink-and-perturb), NeurIPS 2020, https://arxiv.org/abs/1910.08475 [K].
  - Sokar et al., *The Dormant Neuron Phenomenon in Deep RL* (ReDo), ICML 2023, https://arxiv.org/abs/2302.12902 [K].
  - Nikishin et al., *Deep RL with Plasticity Injection*, NeurIPS 2023, https://arxiv.org/abs/2305.15555 [K].
  - Lyle et al., *Disentangling the Causes of Plasticity Loss in Neural Networks*, CoLLAs 2024, https://arxiv.org/abs/2402.18762 [V].
  - Juliani and Ash, *A Study of Plasticity Loss in On-Policy Deep RL*, NeurIPS 2024, https://arxiv.org/abs/2405.19153 [V].
  - Klein et al., *Plasticity Loss in Deep RL: A Survey*, 2024 (v3 2026), https://arxiv.org/abs/2411.04832 [V].
- **Evidence:**
  - Lyle et al.: **LayerNorm + weight decay** together maintain plasticity robustly, including in ALE RL [V].
  - Juliani and Ash: plasticity loss is pervasive in *on-policy* PPO under distribution shift. Several off-policy remedies do nothing or hurt, while "regenerative" methods help. **Continual shrink-and-perturb** was the most consistent across gridworlds, Procgen and ALE [V].
  - The survey: generic regularization often beats bespoke interventions [V].
- **Cost:** Trivial (a normalization layer, weight decay, a per-update `w ← (1-ε)w + ε·w_init_noise`).
- **For this project:** A league with a moving opponent distribution plus imitation→RL handover is exactly the distribution shift these papers study. A plateau after promotions/league changes is a classic plasticity symptom. Concretely:
  - (a) add GroupNorm/LayerNorm in residual blocks if absent;
  - (b) use AdamW weight decay ~1e-4–1e-5;
  - (c) apply a tiny continual shrink-and-perturb each update (e.g. shrink 1e-4 toward 0, add noise from init scale × 1e-4), or a stronger S&P at each league "generation";
  - (d) log dormant-unit fraction and feature rank to *detect* the problem before treating it.

### 1.8 Scaling insights: BBF, Simba/SimbaV2, BRO, PQN
- **BBF** — Schwarzer et al., *Bigger, Better, Faster: Human-level Atari with human-level efficiency*, ICML 2023, https://arxiv.org/abs/2305.19452 [K]. A 4x-wider ResNet becomes usable only *with* periodic shrink-and-perturb resets, weight decay, self-predictive (SPR) auxiliary loss, and annealed n-step and γ.
- **SimBa** — Lee et al., ICLR 2025, https://arxiv.org/abs/2410.09754 [K]. Running observation normalization + pre-LayerNorm residual MLP blocks + post-LayerNorm induce a simplicity bias and let parameters scale.
- **SimbaV2** — Lee et al., *Hyperspherical Normalization for Scalable Deep RL*, ICML 2025, https://arxiv.org/abs/2502.15280 [V]. ℓ2-normalizes features *and* projects weights to the unit sphere after every step, with a distributional critic and reward scaling. It reaches SOTA on 57 continuous-control tasks and keeps improving with size and update ratio.
- **BRO** — Nauman et al., *Bigger, Regularized, Optimistic*, NeurIPS 2024 spotlight, https://arxiv.org/abs/2405.16158 [V]. "Strong regularization allows effective scaling of the critic". Scaling parameters beat scaling gradient steps in compute efficiency.
- **PQN** — Gallici et al., *Simplifying Deep Temporal Difference Learning*, ICLR 2025, https://arxiv.org/abs/2407.04811 [V]. Online Q(λ) over vectorized envs, no replay and no target nets, stabilized by LayerNorm and ℓ2. It is competitive with PPO on Atari, Craftax and multi-agent benchmarks.
- **Common lesson:** *Bigger networks only help once normalization and regularization prevent feature/weight-norm blow-up and plasticity loss.* That explains "96x6 not clearly better" without implying capacity is useless.
- **For this project:** Before trying width again, add norm and weight decay (§1.7) and an HL-Gauss value (§1.2), then re-run 48x4 vs 96x6.
  - PQN is not a good fit: the pointer action space has 20–300 variable legal actions, PPO already works, and Q-learning over variable action sets with multiplayer non-stationarity adds risk.
  - BRO's finding that **a bigger critic is where size pays** fits well. Value computation can live only at the learner (§1.1), so a large critic costs no acting time.

### 1.9 Search-based policy improvement (SPO, Gumbel MuZero)
- **SPO** — Macfarlane et al., *SPO: Sequential Monte Carlo Policy Optimisation*, NeurIPS 2024, https://arxiv.org/abs/2402.07963 [V]. An EM-style approximate policy iteration in which an SMC planner (parallel particles, unlike sequential MCTS) produces improved policy targets. It reports significant gains over model-free and model-based baselines in discrete and continuous domains.
- **Gumbel MuZero** — Danihelka et al., *Policy improvement by planning with Gumbel*, ICLR 2022 [K]. Gives guaranteed policy improvement with very few simulations (e.g. 2–16).
- **For this project:** You *have* a perfect simulator (the game engine). If it can clone state cheaply, turn-level search is the strongest known lever for 1v1-like tactics. Score K sampled complete-turn plans from the policy by value, then pick or train toward the best. It is expensive, though: every simulated atomic action costs a forward pass, and fog makes it a determinized search. Use it as **a policy-improvement operator for a small fraction of training games or for evaluation-time play**, not in every self-play game. Medium priority.

---

## 2. Multi-agent and population training

### 2.1 Foundations
- **AlphaStar league** — Vinyals et al., *Grandmaster level in StarCraft II using multi-agent RL*, Nature 2019 [K]. Main agents, main exploiters and league exploiters. PFSP weights opponents by f(P[win]), e.g. (1−p)² ("hard") or p(1−p) ("variance"). It used imitation init plus a KL to the supervised policy, and the statistic z.
- **PSRO** — Lanctot et al., NeurIPS 2017, https://arxiv.org/abs/1711.00832 [K]. Iterated best response to a meta-Nash over the population. Variants include α-PSRO, pipeline PSRO and JPSRO for n-player (Marris et al., ICML 2021) [K].
- **NeuPL** — Liu et al., ICLR 2022, https://arxiv.org/abs/2202.07415 [K]. One conditional network represents the whole population (conditioned on a strategy id), so skills transfer across members.
- **Simplex-NeuPL** — Liu, Lanctot, Marris, Heess, ICML 2022, https://arxiv.org/abs/2205.15879 [V]. One network best-responds to *any mixture* over the population, conditioned on the mixture (a Bayes-optimal prior over opponents). Notably, in a partially observed spatiotemporal strategy game, **the Nash mixture performed poorly as a test-time prior while a uniform prior worked well**. Learning responses to all mixtures also acted as an exploration auxiliary.
- **PBT** — Jaderberg et al., 2017, https://arxiv.org/abs/1711.09846. Applied to Quake III CTF in Jaderberg et al., Science 2019 / https://arxiv.org/abs/1807.01281 [K]. Evolves hyperparameters and reward weights across a population of concurrently trained agents. CTF also learned internal reward weights.
- **Fictitious Co-Play** — Strouse et al., NeurIPS 2021, https://arxiv.org/abs/2110.08176 [K]. Trains against a frozen population *including early, weak checkpoints* to generalize to novel partners. The opponent-generalization analogue applies here.
- **R-NaD / DeepNash** — Perolat et al., *Mastering the game of Stratego with model-free multiagent RL*, Science 2022, https://arxiv.org/abs/2206.15378 [K]. Regularized Nash dynamics: reward transformation by a KL to a periodically updated regularization policy, so the population converges rather than cycles. It reached top-3 on Gravon. It is 2-player zero-sum; the KL-to-reference-policy idea is the transferable part.

### 2.2 Evidence from N-player and FFA systems
- **Diplomacy (7-player)** [V]:
  - Self-play from scratch converges to incompatible equilibria (DORA, 2021).
  - Human-regularized RL (piKL) fixes it (2023).
  - Cicero (Meta, Science 2022) [K] used the same idea with language.
  - **Lesson:** regularize toward the population's conventions, here the built-in AI.
- **Suphx (4-player Mahjong)** — Li et al., 2020, https://arxiv.org/abs/2003.13590 [V for headline: above 99.99% of ranked Tenhou players; techniques named in the abstract]. Techniques: **global reward prediction** (a learned predictor maps partial-game state to the final game reward, so per-round credit is assigned), **oracle guiding** (train first with perfect information, then gradually drop it), and run-time policy adaptation. The reward reflected final *rank points* [K: from the paper body, not re-checked]. Directly relevant to both fog and N-player placement objectives.
- **OpenAI Five** — Berner et al., *Dota 2 with Large Scale Deep RL*, 2019, https://arxiv.org/abs/1912.06680 [V abstract; details K]:
  - Rewards were made zero-sum by subtracting the enemy team's average.
  - "Team spirit" τ blended individual and team reward and was annealed.
  - Hand-shaped rewards covered gold, kills, towers and more.
  - **Surgery** transferred weights across architecture and observation changes during 10 months of training. Net2Net-style widening preserved the function.
  - **Lesson for this project:** reward = own score − mean(opponent scores) is a principled N-player generalization (see §5). Surgery is how to grow 48x4 → wider without restarting.
- **Generals.io**: the 1v1 work [V] is above. The 2026 simulator supports N-player FFA, but **no FFA results were published** [V]. That gap exists in the literature too.
- **microRTS (RAISocketAI, first DRL winner of the IEEE microRTS competition)** [V]:
  - Self-play mixed latest + old checkpoints **plus scripted bots** (CoacAI, Mayari).
  - Fine-tuned in stages against the bots.
  - Used **three value heads** (shaped, sparse win/loss, unit-cost difference) and annealed shaped→sparse.
  - Initial self-play gave <20% vs CoacAI; bot-focused fine-tuning reached ~90% vs each bot.
  - **Lesson:** to beat specific scripted opponents, put them in the training mix heavily and fine-tune against them.
- **Neural MMO 2023 competition** — results paper https://arxiv.org/abs/2508.12524 [V]: the best solution scored ~4x the baseline after 8 h on one RTX 4090. Winner code is MIT-licensed. Many-agent, goal-conditioned, generalize to unseen opponents. I did not verify specifics of the winners' tricks.
- **Lux AI S2/S3**: top solutions (e.g. the 4th-place S2 "DoubleCone" net reimplemented for microRTS) used GridNet per-cell action heads with masking and conv U-Net/ResNet trunks [V via microRTS doc]. I could not verify winner write-ups for S3 [U].
- **CivRealm** — Qi et al., ICLR 2024 spotlight, https://arxiv.org/abs/2401.10568 [V]: the closest 4X benchmark (Freeciv, a variable number of players, diplomacy). RL agents manage mini-games, but **both RL and LLM agents fail on the full game**. There is no published superhuman 4X FFA recipe.
- **Polytopia**: there is no published RL agent. Environments exist: `polyterra-env` (PettingZoo; bundles C# engine; macOS ARM only at time of search, https://pypi.org/project/polyterra-env/) and `PolyEnv` (C++ re-implementation, https://polyenv.readthedocs.io/) [V].

### 2.3 Getting FFA robustness: concrete design
1. **Seat-mixture training.** In FFA games, fill seats mostly with the target population. Example: 60% built-in bots across difficulty and persona, 25% frozen past selves (FCP-style, including weaker ones), 15% current policy. Use PFSP weighting *per opponent type* by the agent's win rate in that composition.
2. **Learn the opponent context.** Feed the policy cheap opponent-descriptor features: number and type of opponents (bot vs NN), observed aggression statistics, and running per-opponent histories like Generals.io's 512-step army/land tokens. This is the simplex-NeuPL insight: conditioning on the opponent mixture lets one net be near Bayes-optimal against many mixtures. Use a uniform prior when the mixture is unknown, since that worked better than Nash in their strategy game [V].
3. **KL to the imitation (bot-like) policy** in FFA only, with the piKL-style coefficient decayed slowly (§1.6).
4. **Placement-aware reward** and a **per-seat value vector** (§5.3). The critic predicts the final placement or win distribution of *every* player, max^n-style. That gives the policy a model of who is winning, which is the information needed to avoid kingmaking and to "not be the leader too early".
5. **Kingmaker / coalition issues.** No RL paper I found directly addresses kingmaking in FFA [U: absence of evidence]. The classical game-tree literature (Sturtevant and Korf, max^n vs "paranoid" search, AAAI 2000) [K] shows that assuming all opponents gang up (paranoid) is safer but over-defensive. **Practical proxy:** include bot personas that target the leader in the training mix. A score-share reward penalizes letting one opponent run away.

---

## 3. Architectures for grid strategy games

### 3.1 KataGo-style convnets (the current design) and what to add
- **Paper:** Wu, *Accelerating Self-Play Learning in Go*, 2019, https://arxiv.org/abs/1902.10565 [V for ablation numbers].
- **Ablations** (Table 2): compute multiplier needed without each component.

  | Component removed | Compute multiplier without it |
  |---|---|
  | Ownership + score auxiliary targets | **1.65x** |
  | Global pooling | **1.60x** |
  | Game-specific input features | 1.55x |
  | Playout-cap randomization | 1.37x |
  | Opponent-reply auxiliary policy target | **1.30x** |
  | Forced playouts | 1.25x |

  The product is about 9.1x, which the author says likely underestimates the gain. Later KataGo nets use a "nested bottleneck" residual block (b18c384nbt, 2023) with global-pooling broadcast inside the bottleneck. It matches b40 cost and beats the older b40/b60 nets at equal compute (described in https://arxiv.org/abs/2406.12843; katagotraining.org) [V].
- **For this project:** Global pooling is already present. The largest untried item is **auxiliary targets** (§3.3). The nested-bottleneck block is a cheap speed/quality upgrade at fixed FLOPs: 1x1 down to C/2, two 3x3 residual pairs, then 1x1 up.

### 3.2 Transformers and other alternatives
- **Leela Chess Zero transformers** [V, from the Lc0 blog via search]:
  - BT4 (15 layers, d=1024, 32 heads, 64 tokens) is ~300 Elo stronger in raw policy than the best conv net T78, "with fewer parameters and less computation".
  - "Smolgen" (dynamic attention biases generated from the position) acts like +50% size for −10% throughput.
  - Lc0's *Chessformer* paper (2026, https://arxiv.org/abs/2605.19091) [V title/claim] stresses that position encoding inside attention is the critical element.
- **Generals.io 2026** used a ViT over 3x3 patches (15M parameters) [V].
- **AlphaStar** used an entity transformer for units, a scatter connection to a spatial ResNet, an LSTM core, and an autoregressive action head with a pointer network over entities [K].
- **For this project:** On a laptop CPU, attention over 900 tokens (30x30) is costly. Patching to 2x2 or 3x3 tokens gives 100–225 tokens, which is feasible. The convincing evidence that transformers win (Lc0) comes from 8x8 boards with large networks and huge data. At 2.7k decisions/s the data regime is small, and convnets' locality prior is valuable. **Recommendation:** keep conv. Optionally add **one cheap attention block over a pooled/coarse grid**, or over city/unit entity tokens, after the tower to give global, long-range interaction (cities, distant threats on 30x30). On 30x30 the receptive field of 4 blocks (~17x17) is too small, which is exactly the microRTS lesson below.
- **Receptive field on large maps:** The microRTS winner found its ~48x48 receptive field limited it on 64x64 maps. Its successor design adds strided downsampling to reach 128x128 [V]. **Polytopia 30x30 with 8 3x3 convs has an RF of ~17.** Global pooling bias compensates only partly. A **U-Net-like stride-2 down/up path** (DoubleCone/squnet style) adds RF cheaply and *reduces* FLOPs. That matters both for strength on big maps and for speed (§4).
- **Graph nets:** Polytopia is a regular grid, so conv equals GNN on the lattice. There is no evidence GNNs beat CNNs on regular grids. Skip.

### 3.3 Auxiliary prediction targets: the cheapest sample-efficiency gain
These are evidence-based (KataGo 1.65x for ownership + score; 1.30x for opponent-reply policy; Suphx global reward prediction; BBF/SPR self-prediction) [V/K]. Candidate heads for Polytopia, all trained from game logs at no acting cost:

| Target | Type | Rationale |
|---|---|---|
| Final tile ownership / territory per tile (which player owns each tile at game end, or at T+10 turns) | per-tile softmax over players+none | KataGo ownership analogue; dense spatial signal |
| Final score / placement per player | categorical per seat | KataGo score distribution; Suphx-like |
| Who-wins distribution (N-way softmax) | per-game | gives a per-seat value vector (§5.3) |
| Short-term value: score lead in 3/6/12 turns | regression or categorical | KataGo "short-term value" style. Lower variance than the final outcome |
| Opponent next-turn actions (where enemy units move or attack) | per-tile | KataGo opponent-reply analogue. Teaches threat modelling, which can replace the hand-made threat planes |
| Fogged-tile reconstruction: terrain or units under fog, from the full state at the learner | per-tile | "oracle" supervision for fog (Suphx oracle guiding) |
| City capture within k turns | per-city | dense tactical signal |

Weight the auxiliary losses at ~0.1–1.5 relative, as KataGo does. Train them in the PPG auxiliary phase or jointly. Heads cost nothing at acting time if pruned from the actor export.

### 3.4 Privileged / asymmetric critic for fog
- **Papers:** Pinto et al., *Asymmetric Actor Critic*, 2017, https://arxiv.org/abs/1710.06542 [K]. MAPPO, Yu et al., *The Surprising Effectiveness of PPO in Cooperative MARL*, NeurIPS 2022, https://arxiv.org/abs/2103.01955 [K]: centralized value with global state. Suphx oracle guiding [V named].
- **For this project:** The value network sees the **unfogged state, all players' scalars and the seat composition** during training. The actor stays fogged. This cuts value variance a lot in FFA, where much of the outcome depends on unseen opponents. Because the value is computed only at the learner (§1.1), there is no inference cost and no leakage at play time. **High priority.**

### 3.5 Memory for fog of war
- Generals.io's 2025 agent used hand-built memory features. The 2026 agent used history tokens (512-step windows of opponent army and land) [V]. AlphaStar and OpenAI Five used LSTMs [K].
- **For this project:** Recurrent cores complicate PPO batching and CPU inference. Prefer **explicit memory planes**: last-seen turn per tile, last-seen enemy units or cities with age, and per-opponent running stats (cities, score, unit count as of last observation). It is cheap, stateless at inference and proven.

### 3.6 Action heads (pointer vs. per-cell)
- Your pointer head scores each legal action from embeddings plus origin and target features (AlphaStar-like) [K]. That is a sound design for a variable action set.
- Lux and microRTS winners use **GridNet**: each unit-cell outputs its action simultaneously, with masking [V].
- **For this project:** The pointer head is fine for quality. The *speed* question is how many forward passes a turn needs (§4.5).

---

## 4. Making inference fast

**Hardware facts.** The i9-13900HK (Raptor Lake) has AVX2 and **AVX-VNNI** (int8 dot-product). It has no AVX-512 and no AMX, so **bf16 on CPU is emulated and typically slower than fp32. Do not use bf16 on this CPU** [K for ISA; U for the magnitude]. Int8 via VNNI is the real CPU speed-up path.

### 4.1 Runtimes
- **OpenVINO** generally beats ONNX Runtime on Intel CPUs. A 2026 edge benchmark found it fastest on Intel desktop CPUs across models including CNNs, while ONNX Runtime won on non-Intel (https://arxiv.org/abs/2607.11356) [V]. For small CNNs at batch 1 the evidence is thin and int8 can even lose on tiny models [V smoke test]. **Benchmark your actual network.**
- ONNX Runtime offers the **OpenVINO Execution Provider**, so a single ONNX export can test both.
- **torch.compile on Windows:** the Inductor CPU backend is supported from PyTorch 2.5 (MSVC, clang-cl or Intel compiler; clang recommended for speed). The GPU (Triton) path on Windows is not officially supported (https://pytorch.org/tutorials/prototype/inductor_windows_cpu.html) [V].
- **Expected effect:** 1.3–3x over eager PyTorch at small batch on CPU. Small convnets at batch 1 are overhead-dominated, and fused graph runtimes remove Python and dispatch overhead [U estimate]. Also use channels-last, fold BatchNorm into conv, set `intra_op_num_threads` per process (1–2) with one process per core, and pin the C# engine and Python to separate cores.

### 4.2 Int8 static quantization
- Post-training static quantization (OpenVINO NNCF or ORT `quantize_static`) with ~500 calibration positions. Typical CNN speed-up on VNNI is 1.5–3x with <1% accuracy loss on classification [K general; U for this net].
- **Risk:** small policy-logit differences matter in RL. Validate by measuring KL(fp32‖int8) on held-out states, and win rate vs the fp32 version over 500+ games. Keep the learner in fp32. For PPO the behavior-policy log-probs must come from the network that acted (int8). Store actor log-probs, which you presumably already do, and treat the small mismatch as policy lag.

### 4.3 GPU inference on the RTX 3070 laptop
- **Back-of-envelope [U]:** a 48-channel 3x3 conv on 30x30 is ~19M MACs. Eight of them plus stem and heads is ~0.2–0.3 GMAC/decision on the largest maps and ~10x less on 11x11. A 3070 laptop at realistic fp16 utilization can do on the order of **10–50k decisions/s at 30x30**, *if batch ≥ 256*. That is roughly 5–20x your current CPU rate.
- **Requirement:** run many games per actor process (e.g. 32–128 concurrent games per C# host or process) and a central **inference server** that batches requests from all games, with a timeout of 1–2 ms. This is the Sample Factory / Sebulba pattern (§4.6).
- **Cost:** engineering to make the engine bridge asynchronous and multi-game. The GPU is "optional", but **this is likely the single largest throughput lever**, more than any CPU micro-optimization, because the workload is inference-bound.

### 4.4 Distillation
- Train a small student (e.g. 32x3) on the big teacher's policy and value outputs over self-play states. Use it for cheap actors or bot-filler seats.
- KataGo, Lc0 and OpenAI Five all rely on distillation or net2net-style surgery between sizes [K].
- **For this project:** it is useful mainly for evaluation throughput and for the "past self" seats in the league (cheap opponents). Do not use the student as the learning policy.

### 4.5 Fewer forward passes per turn (incremental and caching)
This is the domain-specific lever with the most leverage, since a turn needs 10–100 passes.
1. **Skip trivial decisions:** run no network when there is one legal action. When the only choices are "end turn" vs. remaining no-op moves, consider a threshold rule. Likely already done.
2. **Exact incremental trunk recomputation:** after an atomic action, only tiles within the receptive field of the changed tiles change. For a 4-block tower that is a radius-8 window. NNUE (Nasu 2018, Stockfish) is the classic incremental-update example for the first layer [K]; the same idea generalizes to "dirty-region" convs.
   - **Obstacle:** global pooling bias at every block makes every tile depend on the whole board. Options:
     - (a) put global pooling **only at the end of the tower**, or once mid-tower, and accept a small quality cost. Then recompute only the dirty window, e.g. a 17x17 or 21x21 crop on a 30x30 map, which is ~2–3x fewer FLOPs.
     - (b) keep per-block pooling but **reuse a stale pooled vector within the turn**. This is approximate but the pooled means change little after one action.
   - Implementation is easiest as "crop the dirty region with RF padding, run the tower on the crop, paste the interior". It is fully compatible with ONNX/OpenVINO because it is just a smaller input.
   - **[U]: no published RL work found** doing this for game convnets. It is an engineering idea, not a cited method.
3. **Per-unit simultaneous heads:** one pass scores actions for *all* units (GridNet-style). The agent then commits several non-interacting actions, e.g. units far apart or city builds, before recomputing. It needs care with PPO log-probs: treat it as a factorized joint action. This could cut passes per turn 2–5x [U].
4. **Downsampled trunk (U-Net):** stride-2 middle blocks cut FLOPs ~2–3x at the same depth *and* enlarge the RF (§3.2) [V for microRTS RF lesson; U for exact speed-up].

### 4.6 Asynchronous actor-learner designs
- **Sample Factory** — Petrenko et al., ICML 2020, https://arxiv.org/abs/2006.11751 [K]: double-buffered rollout workers, a separate batched policy worker and the learner. Over 100k FPS on a single machine.
- **EnvPool** — Weng et al., NeurIPS 2022 D&B, https://arxiv.org/abs/2206.10558 [K]: C++ thread-pool vectorized envs with an async API. A useful pattern for the C# engine: N games in one process, stepping only the subset whose actions arrived.
- **Podracer (Anakin/Sebulba)** — Hessel et al., 2021, https://arxiv.org/abs/2104.06272 [K]. Sebulba is the pattern for non-JAX environments: CPU env threads, batched accelerator inference and a learner on the same device.
- **For this project:** Sebulba-style on one laptop works like this:
  - C# engine processes each host many games;
  - a Python inference process batches requests to the 3070, or to OpenVINO on CPU when there is no GPU;
  - the learner runs on the GPU between inference batches, or on CPU cores.
  - Use V-trace or PPO with ≤1–2 versions of policy lag.

---

## 5. Reward design and credit assignment for long games

### 5.1 Potential-based shaping
- Ng, Harada, Russell, ICML 1999 [K]: F = γΦ(s') − Φ(s) preserves optimal policies. With γ=1 this telescopes to Φ(end) − Φ(start), so it is purely a variance-reduction or credit device.
- Generals.io 2025 used it to speed up early learning [V]. The 2026 version found shaping *destabilized late training* at high throughput and used sparse reward instead [V]. microRTS annealed shaped→sparse [V].
- **For this project:** keep shaping early. **Anneal its weight toward 0 over training**, or keep it only as an auxiliary value head (microRTS used separate value heads per reward component [V]). Then the policy gradient eventually uses the true objective.

### 5.2 Score-lead vs. win objectives
- KataGo trains on win/loss plus a small score-utility term and a score-distribution auxiliary. It found that a pure win objective makes play aimless when far ahead or behind, while score utility helps [K].
- **For this project:** Use win/placement as the primary utility, plus a small (0.1–0.3) **score-share utility**: own score/Σ scores, or own score − mean opponent score as in OpenAI Five's zero-sum transform [K]. The score-share term keeps gradients alive in FFAs the agent will not win. That is about half of FFA games at a 1/N base rate.

### 5.3 Placement (rank) rewards for FFA
- Suphx used final rank-based points [K]. "Ranked Reward" (Laterre et al., 2018) is a different, single-player idea [V; not directly applicable].
- **Design:** the terminal reward is a function of final placement, e.g. 1st=+1, last=−1, linear in between. Survival time can break ties among eliminated players. The critic outputs a **per-seat categorical over placements** (§3.3). The PPO advantage uses the agent's own seat utility.
- **Effect [U]:** denser terminal signal than win/loss. Placement-rewarded agents can learn to "survive for 2nd" rather than win, so tune the 1st vs 2nd gap. If the evaluation metric is win rate, make 1st place dominant (e.g. 1, 0, −0.5, −1).

### 5.4 Learned baselines and global reward prediction
- **Suphx global reward prediction** [V named]: train a predictor of the final outcome from intermediate states and use its *differences* as dense rewards. This is equivalent to potential shaping with a learned Φ. Your value function already plays this role. An HL-Gauss, asymmetric-critic value (§1.2, §3.4) makes it much better.
- **Hindsight / return decomposition:** RUDDER (Arjona-Medina et al., NeurIPS 2019) [K] redistributes return via a learned sequence model. It is costly and gains are unproven in games. Low priority.

### 5.5 Curricula
- The microRTS winner trained on small maps, then fine-tuned per map, and tactical skill transferred [V].
- **For this project:** start each run with a **map-size and player-count curriculum**: 11x11 1v1 → small FFAs → large. Weight sampling toward the configurations where win rate is lowest (PFSP over *settings*, not just opponents). Fully convolutional trunks transfer across sizes automatically. A U-Net trunk transfers less cleanly, so check that strides divide all sizes or pad.

---

## 6. Ranked shortlist for this project

Ranked by expected FFA-strength gain per unit of effort, given the plateau, the CPU-bound budget and the existing code.

### 1. FFA training against the real opponent population, regularized toward the bot-imitation policy
- **Sketch:**
  - Seats in FFA training: ~60% built-in bots (all difficulties and personas, PFSP-weighted per composition), ~25% frozen past selves (including weak ones), ≤15% current self.
  - Add a loss term β·KL(π‖π_DAgger) on FFA samples, with β decaying from ~0.1 to ~0.01 over training.
  - Report win rate per (player count, composition).
- **Why:** Diplomacy shows self-play FFA converges to non-transferable equilibria and that regularizing toward the population's conventions fixes it. The microRTS winner went from <20% to ~90% vs specific bots by training against them.
- **Expected effect:** the largest single FFA gain. My guess is +10–20 percentage points in FFA win rate [U].

### 2. Privileged (asymmetric) categorical critic, value computed only at the learner
- **Sketch:**
  - The value net gets the unfogged state, all seats' scalars and the seat composition.
  - Output: a per-seat placement distribution plus an HL-Gauss head for the shaped return.
  - Drop the value head from the exported actor model.
- **Why:** it cuts advantage variance in fogged, N-player games. HL-Gauss scales better and is used by the 2026 Generals.io agent.
- **Expected effect:** better sample efficiency and more stable PPO. It also removes acting-time value cost.

### 3. KataGo-style auxiliary targets
- **Sketch:** add heads (per-tile final ownership, per-seat final score and placement, score lead at +3/+6/+12 turns, opponents' next-turn moves, fog reconstruction) to the trunk. Loss weights 0.1–1. Train jointly or in a PPG auxiliary phase. Prune from the actor export.
- **Why:** 1.65x (ownership + score) and 1.30x (opponent-reply) compute-efficiency gains in KataGo. It also gives the trunk dense spatial supervision, which helps more than adding width.
- **Expected effect:** ~1.5–2x sample efficiency [U, extrapolated from KataGo]. It may also let you retire the hand-made threat planes.

### 4. Placement plus score-share reward, with shaping annealed
- **Sketch:**
  - Terminal reward = placement utility (1st dominant).
  - Add α·(own score − mean opponent score)/normalizer, with α≈0.2.
  - Anneal the potential-based shaping weight toward 0 over the second half of training. Keep it as an auxiliary value head.
- **Why:** denser, multiplayer-correct signal (OpenAI Five zero-sum transform, Suphx rank points). Late-stage shaping removal follows Generals.io 2026 and microRTS.
- **Expected effect:** better FFA play when not winning, and fewer shaping artifacts.

### 5. Stability package: norms, weight decay, continual shrink-and-perturb, EMA weights, top-advantage filtering
- **Sketch:**
  - GroupNorm or LayerNorm in blocks; AdamW wd 1e-5–1e-4.
  - Each update, apply w ← (1−1e-4)·w + 1e-4·noise_init.
  - Keep an EMA (τ=0.999) copy for evaluation, promotion and acting.
  - Try a policy loss on only the top 25–50% of advantages.
  - Log the dormant-unit fraction.
- **Why:** plasticity loss is pervasive in on-policy RL under league shift and continual S&P fixes it best (Juliani and Ash 2024). LN+WD is robust (Lyle 2024). EMA gives +30 Elo and top-advantage filtering up to +112 Elo (Generals.io 2026).
- **Expected effect:** breaks a plasticity-type plateau. It is also the precondition for #8 (bigger nets) to pay off.

### 6. Batched GPU (or OpenVINO) inference server with many games per process
- **Sketch:**
  - Each C# host runs 32–128 concurrent games.
  - The Python inference server batches pending decisions (deadline 1–2 ms) on the 3070 in fp16 (TensorRT or ORT-CUDA), or on OpenVINO int8 on CPU.
  - The learner shares the GPU.
  - Sebulba / Sample Factory topology; V-trace or stored behavior log-probs for policy lag.
- **Expected effect:** 5–20x decisions/s on GPU [U estimate]; 1.5–4x on CPU via OpenVINO + int8 VNNI [U]. Every other idea benefits.

### 7. Wider receptive field at lower cost: U-Net / nested-bottleneck trunk
- **Sketch:**
  - Stem → 2 full-res blocks → stride-2 → 3–4 blocks at half-res with global-pool bias → upsample + skip → 1 full-res block.
  - Alternatively, KataGo nested-bottleneck blocks.
  - Adopt via **network surgery** (OpenAI Five) or distillation from the current net so you do not restart.
- **Why:** the current RF (~17) is smaller than 30x30 maps. microRTS found RF limits on big maps. Downsampling cuts FLOPs too.
- **Expected effect:** better large-map and FFA play at equal or lower inference cost.

### 8. Fewer passes per turn: dirty-region incremental trunk and skip-trivial decisions
- **Sketch:**
  - Move global pooling to tower-end, or use a stale pooled bias within a turn.
  - After each atomic action, recompute only the receptive-field window around changed tiles, using a cropped input.
  - Verify exactness or approximation error vs. full recomputation.
- **Expected effect:** ~2–3x fewer FLOPs on large maps [U]. This is an engineering idea with no literature precedent found. Lower priority than #6 if a GPU is available.

### 9. Opponent-context conditioning and memory planes
- **Sketch:**
  - Inputs: seat count, opponent types (bot difficulty, persona if known, NN), and per-opponent running statistics.
  - Memory planes: last-seen age, last-seen enemy units and cities per tile.
  - Optionally train against random opponent mixtures, simplex-NeuPL style, with a uniform prior when unknown.
- **Expected effect:** one network adapts across 2–16-player compositions. Supported by simplex-NeuPL and Generals.io history tokens.

### 10. Turn-level search as a policy-improvement operator (later)
- **Sketch:** if the engine can clone state, sample K full-turn plans from π on a fraction of training positions. Evaluate end-of-turn states with the privileged value (determinized). Train π toward the best plan (SPO / Gumbel-style targets). Optionally use it at evaluation time.
- **Expected effect:** potentially large tactical gains (search is the strongest known improvement operator). It is expensive at current throughput, so do it after #6.

**Deprioritized:**
- PQN and other value-based methods: a poor fit to pointer actions.
- A full ViT trunk: the data regime and CPU cost argue against it now; revisit after #6.
- Recurrent cores: memory planes are cheaper.
- bf16 on this CPU: no native support.
- Larger width before #5: SimbaV2, BRO and BBF all show size only pays with normalization and regularization.

---

## Sources (key)
- KataGo — https://arxiv.org/abs/1902.10565; b18 nbt description in https://arxiv.org/abs/2406.12843; https://katagotraining.org
- Generals.io — https://arxiv.org/abs/2507.06825; https://arxiv.org/abs/2606.23348; https://icml.cc/virtual/2026/78760
- microRTS — https://arxiv.org/abs/2402.08112; https://github.com/sgoodfriend/rl-algo-impls/blob/main/rl_algo_impls/microrts/technical-description.md
- Diplomacy — https://arxiv.org/abs/2110.02924; https://arxiv.org/abs/2210.05492
- Multiplayer equal-share — https://arxiv.org/abs/2406.04201
- Simplex-NeuPL — https://arxiv.org/abs/2205.15879
- Suphx — https://arxiv.org/abs/2003.13590
- OpenAI Five — https://arxiv.org/abs/1912.06680
- Neural MMO 2023 — https://arxiv.org/abs/2508.12524
- CivRealm — https://arxiv.org/abs/2401.10568
- HL-Gauss — https://arxiv.org/abs/2403.03950
- PPG — https://arxiv.org/abs/2009.04416
- SimbaV2 — https://arxiv.org/abs/2502.15280
- BRO — https://arxiv.org/abs/2405.16158
- PQN — https://arxiv.org/abs/2407.04811
- SPO — https://arxiv.org/abs/2402.07963
- Plasticity — https://arxiv.org/abs/2402.18762; https://arxiv.org/abs/2405.19153; https://arxiv.org/abs/2411.04832
- Lc0 transformers — talkchess Lc0 blog post; https://arxiv.org/abs/2605.19091
- torch.compile on Windows — https://pytorch.org/tutorials/prototype/inductor_windows_cpu.html
- OpenVINO vs ORT — https://arxiv.org/abs/2607.11356
- Polytopia environments — https://pypi.org/project/polyterra-env/; https://polyenv.readthedocs.io/
- Foundations cited [K]: PopArt, IMPALA, MPO/V-MPO, Muesli, What-Matters, 37 details, BBF, SimBa, ReDo, plasticity injection, shrink-and-perturb, AlphaStar, PSRO, NeuPL, PBT, FCP, DeepNash/R-NaD, MAPPO, asymmetric actor-critic, Sample Factory, EnvPool, Podracer, NNUE, Gumbel MuZero, potential-based shaping (Ng 1999), RUDDER, max^n/paranoid (Sturtevant & Korf 2000).
