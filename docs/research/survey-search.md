# Search, planning and policy improvement: a survey for the Polytopia agent

Date: 2026-10-23. Scope: methods from 2017 to 2026, weighted toward 2023 to 2026, judged against this project's constraints:

- Turns contain 10 to 100 atomic actions, with a pointer-style legal list of 20 to 300 actions per decision.
- The forward model is cheap. Engine save/load takes under 2 ms, the native engine runs about 12k commands/s per core, and the C# re-implementation clones state in 10 to 20 ms.
- CPU network inference is the bottleneck, at about 2.7k decisions/s on 6 cores.
- The game is multiplayer FFA with fog of war.
- The agent plateaus: about 90% in 1v1 against the hardest bot, but only 33 to 54% in FFA.
- Whole-turn plan search (k=8, argmax on value) adds little, and distilling plans failed.

Verification legend:
- **[V]** I checked the abstract or page during this survey.
- **[M]** The citation comes from memory and is well known, but I did not re-fetch the link in this session. Check before quoting numbers.
- **[U]** I could not verify it.

---

## 0. Diagnosis first: why the current turn search adds little

Every point below is backed by a cited result later in the document.

1. **Winner's curse / max-bias.** Picking the argmax of k=8 noisy value estimates selects the plan with the largest positive error, not the best plan. With k=8 and value noise of standard deviation σ, the expected max of pure noise is about 1.4σ. If the true spread between plans is smaller than σ, the "best" plan is near random, and the margin-over-greedy rule only partly protects you. The literature has three remedies:
   - Regularize the improvement step instead of taking an argmax: π'(a) ∝ π(a)·exp(Q(a)/η), as in Grill et al. 2020, Gumbel completed-Q, Stratego MMD search, and Oren et al. 2026.
   - Spend more evaluation on the leading candidates: sequential halving and Gumbel-top-k.
   - Estimate per-candidate uncertainty and shrink accordingly: η grows with variance (Oren et al. 2026), or use double / independent estimators.
2. **Wrong evaluation point.** You score the state at the end of your own turn, before any opponent replies. The value head is trained mostly on states where *you* are to move. End-of-own-turn states sit off that distribution, and they hide the opponent's immediate tactical punishment (captures, city steals). Every strong multi-agent search (DeepMind Diplomacy SBR, DORA, Cicero, Stratego) evaluates candidates *after sampled opponent responses*, or with rollouts that include them.
3. **Distillation failure follows from (1).** Training on argmax plans trains on noise-selected targets, which are biased toward value-model errors. Expert-iteration methods that work (AlphaZero, Gumbel MuZero, SPO, Muesli) distill a *distribution* (visit counts, completed-Q softmax, or particle weights). That distribution is regularized toward the prior and includes many actions, and it is applied per *atomic* decision, not per whole-turn sequence.
4. **Information leakage risk.** If search uses the engine's true state (save/load) under fog, the planner cheats. At play time this inflates apparent gains. At training time, distilled targets depend on information the policy cannot see. Search must determinize from a belief, or at least from the information set.

---

## 1. Few-simulation policy improvement: the MuZero/AlphaZero family

### 1.1 Gumbel AlphaZero / Gumbel MuZero **[M]**
- **One line:** Root action selection uses Gumbel-Top-k sampling without replacement plus Sequential Halving. Non-root nodes use deterministic selection. The policy target is softmax(logits + σ(completedQ)). Together these *guarantee policy improvement* when the visited actions are evaluated correctly, even with 2 to 16 simulations.
- **Paper:** Danihelka, Guez, Schrittwieser, Silver, "Policy improvement by planning with Gumbel", ICLR 2022. https://openreview.net/forum?id=bERaNdoegnO
- **Evidence:** It matches or beats MuZero/AlphaZero on Go, chess and Atari at low simulation counts. In 9x9 Go with only 2 simulations, Gumbel AlphaZero keeps learning where PUCT AlphaZero fails. EfficientZero V2 (2024) adopted it for sample efficiency. Danihelka's UCL thesis "Planning and Policy Improvement" expands on it [V: link found].
- **Cost:** n network evaluations per decision, with n = 4 to 32 typical.
- **Applicability here:** This is the single best fit for *training-target generation at the atomic-action level*.
  - Each atomic decision has m = 20 to 300 legal actions. Sample k = 8 to 16 candidates with Gumbel-top-k from the pointer logits.
  - Evaluate each candidate by applying the action on the engine (save/load under 2 ms), then calling the value head. That is one batched network call for all k children.
  - Run Sequential Halving with a depth-1 or depth-2 tree.
  - Use completed Q, with unvisited actions getting v_mix.
  - With n = 16 simulations the cost is about 16x greedy inference. Apply it to only 10 to 25% of training decisions, or batch all children of many games together, and the overall slowdown is 2 to 4x.
  - The completed-Q softmax target is the antidote to winner's curse in distillation. It is a soft, prior-regularized improvement, not an argmax.
- **Atomic vs. whole turn:**
  - At the atomic level, Q(a) = V(state after a, still my turn). Within a turn the next state is deterministic, apart from fog reveals and combat details, which the request says are deterministic. So the search is single-agent and exact. The value head must be good at mid-turn states, and it is, because those states are exactly the training distribution.
  - At the whole-turn level, Gumbel/SH can be applied with "actions" = sampled plans. That gives a principled replacement for "k=8 + argmax + margin".
- **Risks:**
  - Mid-turn value differences between sibling actions can be tiny relative to noise. Mitigate with value ensembles, or a 2-step lookahead using the greedy continuation.
  - CPU cost.
  - The hidden-information leak (Section 0.4).

### 1.2 Sampled MuZero **[V]**
- **One line:** Search and policy improvement run over a *sampled subset* of K actions drawn from a proposal (the policy). The prior is corrected by β̂/β, which keeps the improvement operator unbiased for arbitrarily large or complex action spaces.
- **Paper:** Hubert, Schrittwieser, Antonoglou, Barekatain, Schmitt, Silver, "Learning and Planning in Complex Action Spaces", ICML 2021. https://arxiv.org/abs/2104.06303 and http://proceedings.mlr.press/v139/hubert21a/hubert21a.pdf
- **Evidence:** It reaches near full-MuZero strength in Go using a small K. It also works in DM Control and Real-World RL Suite, including high-dimensional continuous actions.
- **Cost:** It is the same as MuZero, with K children instead of |A|.
- **Applicability:**
  - This is the theoretical justification for planning over sampled *whole-turn plans*. A turn is a combinatorial action, and sampled plans are a sample from π(turn).
  - The lesson: if you search over sampled plans, the improved policy should be expressed as a *reweighting of the sampled set*, π̂(plan) ∝ β̂·f(Q), not as an argmax. It should also be distilled per atomic step along the chosen plans, via the autoregressive factorization.
  - At the atomic level, Gumbel-top-k already achieves the same effect.
- **Risk:** Duplicate plans. Sample without replacement or deduplicate by end-state hash.

### 1.3 Stochastic MuZero **[M]**
- **One line:** Adds afterstates and chance nodes with a learned discrete codebook for chance outcomes.
- **Paper:** Antonoglou, Schrittwieser, Ozair, Hubert, Silver, "Planning in Stochastic Environments with a Learned Model", ICLR 2022. https://openreview.net/forum?id=X6D9bAHhBQ1
- **Evidence:** Matches or exceeds the state of the art in 2048 and backgammon, and matches MuZero in Go.
- **Applicability: low.** Polytopia combat is deterministic, and you have the exact simulator, so there is no need to learn a model. The *afterstate* idea does matter for fog reveals, since "what is behind the cloud" is a chance node from the agent's point of view. If you ever want leak-free search without a belief sampler, a chance-node treatment of reveals is the formal fit.

### 1.4 EfficientZero V2 **[V]**
- **One line:** Sample-efficient MuZero-family agent. It uses Gumbel search, a sampling-based search for continuous actions, and search-based value estimation.
- **Paper:** Wang, Liu, Ye, You, Gao, "EfficientZero V2: Mastering Discrete and Continuous Control with Limited Data", ICML 2024. https://arxiv.org/abs/2403.00564
- **Evidence:** Beats DreamerV3 on 50 of 66 tasks across Atari 100k, Proprio Control and Vision Control.
- **Applicability: low-medium.** You are not sample-limited; you are compute/inference-limited. Learned latent models are unnecessary when an exact simulator exists. Two transferable pieces:
  - Gumbel search at low simulation counts.
  - "Search-based value estimation": using the search's mixed value as the value target, which reduces off-policy bias in replayed data.

### 1.5 2023 to 2026 successors and infrastructure
- **LightZero** (Niu, Pu et al., NeurIPS 2023 Datasets & Benchmarks) **[V]**. A unified library of MuZero/EfficientZero/Gumbel/Sampled/Stochastic MuZero implementations. https://arxiv.org/abs/2310.08348. It is a useful reference implementation for Gumbel/SH and completed-Q targets, written in Python/PyTorch.
- **"Towards Optimal Policy Improvement"** (Oren, Vadocz, Zabka, Evers, Robine, Böhmer, Spaan, White, Baier, Yu; arXiv 2610.01566, Oct 2026) **[V, very recent preprint]**. https://arxiv.org/html/2610.01566v1
  - It treats greedification under *noisy evaluation* as a Bayesian decision problem. The result is π'(a) ∝ π(a)·exp(Â(a)/η(a)), where the temperature η(a) grows with that action's evaluation variance.
  - It generalizes the Gumbel/regularized operator, which uses one per-node temperature based on max visit count.
  - Reported gains over Gumbel AlphaZero: +108 Elo in 9x9 Go, and +277 Elo with a Q-critic. The Gumbel baseline gets *worse* when the Q-critic is added, while the new operator benefits from it.
  - **This addresses your winner's-curse problem exactly.** Plans or actions with uncertain values get shrunk toward the prior.
- **Trust-Region Twisted SMC (TRT-SMC)**: de Vries, He, Oren, Spaan, ICML 2025 **[V]**. See Section 4.
- **State-conditioned action abstraction for MuZero** (arXiv 2406.00614, 2024) **[V, abstract only]**. https://arxiv.org/html/2406.00614. MCTS considers only the sub-actions relevant to the current state in factored action spaces, and reports better sample efficiency than MuZero on large combinatorial spaces. It is relevant as an idea, prune to "units that matter now", but it is a learned-model method.
- **Gumbel search for LLMs** ("Revisiting Tree Search for LLMs: Gumbel and Sequential Halving", arXiv 2603.21162, 2026) **[V: title only]**. Further evidence that Gumbel/SH transfers to settings with long autoregressive action sequences, which is structurally like a turn of atomic actions.

---

## 2. Imperfect-information and multiplayer search

### 2.1 ReBeL **[M]**
- **One line:** Self-play RL plus search in public belief states (PBS). It is sound for 2-player zero-sum imperfect-information games.
- **Paper:** Brown, Bakhtin, Lerer, Gong, "Combining Deep Reinforcement Learning and Search for Imperfect-Information Games", NeurIPS 2020. https://arxiv.org/abs/2007.13544
- **Evidence:** Superhuman heads-up no-limit hold'em, and Liar's Dice.
- **Applicability: none in practice.** PBS for a 30x30 fog-of-war map with multiple opponents is intractable, and soundness guarantees do not hold for more than 2 players anyway.

### 2.2 Student of Games **[V]**
- **One line:** Unifies AlphaZero-style guided search with CFR-based growing-tree search (GT-CFR) and sound self-play for perfect and imperfect information.
- **Paper:** Schmid et al., "Student of Games: A unified learning algorithm for both perfect and imperfect information games", Science Advances 9(46), 2023. https://arxiv.org/abs/2112.03178
- **Evidence:** Strong chess and Go play. Beats the strongest openly available heads-up no-limit poker agent and the state of the art in Scotland Yard.
- **Applicability: low.** It relies on public-state subgame decomposition, and it is 2-player zero-sum. Its conceptual takeaway is useful: search should be regularized and seeded by the learned policy.

### 2.3 DeepNash / R-NaD **[V]**
- **One line:** Model-free, search-free self-play that converges toward Nash equilibrium. Regularized Nash Dynamics adds a reward transform with a KL to a "magnet" (regularization) policy that is periodically reset.
- **Paper:** Perolat et al., "Mastering the Game of Stratego with Model-Free Multiagent Reinforcement Learning", Science 2022. https://arxiv.org/abs/2206.15378
- **Evidence:** Top-3 all-time on Gravon, and beats prior Stratego bots.
- **Applicability: medium as a training-stability idea**, low as a search idea. It is relevant to your plateau: regularizing self-play toward a periodically updated magnet reduces cycling. This is close to your anchor scheme but on principled footing.

### 2.4 Ataraxos: Stratego superhuman with cheap test-time search, 2025 **[V]**
- **One line:** Self-play PG plus a belief network that samples hidden opponent pieces, plus test-time search.
- **Paper:** Sokota, Vinitsky, Hu, Kolter, Farina, "Superhuman AI for Stratego Using Self-Play Reinforcement Learning and Test-Time Search", arXiv 2511.07312, 2025; press reports a Nature version. https://arxiv.org/abs/2511.07312
- **How the search works:**
  - About 1000/|A| belief samples.
  - For every legal move and sampled configuration, depth-40 rollouts with the network playing *both* sides.
  - Each move's value = mean of value predictions at rollout leaves.
  - The move is chosen by a *tabular magnetic-mirror-descent step*: maximize E[Q] − KL(·‖network policy) − KL(·‖magnet), then sample. It does not take an argmax.
  - About 1.26 s per move.
- **Training ("dynamically damped self-play"):** Near on-policy PG with reverse-KL toward a uniform magnet. Regularization strength, KL to the behavior policy, clipping and learning rate are all annealed on power-law schedules. Strong regularization goes with aggressive updates early, weak regularization with small updates late, to avoid entropy collapse and stalling.
- **Evidence:** 15-1-4 against the most decorated human player. Training cost about $8k: 16 H100s for one week. Search strength rises with rollouts and depth.
- **Applicability: high, as a template.** It is the closest published recipe to what you have: a policy network, a cheap simulator, imperfect information, and decision-time search that must not break the trained policy. Concretely:
  - Evaluate candidate turn plans by rolling out opponents' turns with the network and reading the value at *your next turn start*.
  - Average over several opponent samples and over fog determinizations.
  - Pick the plan with a KL-regularized soft update, not an argmax.
  - Their training schedule is also a concrete, published antidote to PPO self-play plateaus.

### 2.5 Update-equivalence framework / MMD decision-time planning **[V]**
- **One line:** Decision-time planning that replicates the updates of a global learner (mirror descent or magnetic mirror descent) instead of solving public subgames. It works when there is too much hidden information for PBS-style methods.
- **Paper:** Sokota, Farina, Wu, Hu, Wang, Kolter, Brown, "The Update-Equivalence Framework for Decision-Time Planning", ICLR 2024. https://arxiv.org/abs/2304.13138
- **Evidence:** In Hanabi it matches or beats public-belief search using about 100x less search time. It also shows gains in Abrupt Dark Hex and Phantom Tic-Tac-Toe.
- **Applicability: high (theory).** It justifies "sample histories consistent with my observations, estimate Q per action by rollouts, apply one regularized mirror-descent step to the blueprint policy" as sound-ish search under fog. That is exactly the computation you can afford.

### 2.6 Look-ahead search on top of policy networks in imperfect-information games **[V]**
- **Paper:** Kubíček, Burch, Lisý, IJCAI 2024. https://arxiv.org/abs/2312.15220
- **One line:** No search at train time. A separate critic estimates values of *transformations* of the policy network, such as "play the policy but deviate here", and these feed a depth-limited search at test time. It was trained with R-NaD.
- **Applicability: medium.** This is probably the "learning to search in large imperfect-information games" line you had in mind; I found no paper with that exact title [U]. The idea of training a critic specifically for search-time queries maps onto your problem: train a value head on *end-of-own-turn / after-opponent-reply* states so the planner's leaf evaluations are on-distribution.

### 2.7 Information-Set MCTS and determinization **[M]**
- **One line:** Search a tree of information sets, re-determinizing hidden state each iteration. Single-observer and multi-observer variants exist.
- **Paper:** Cowling, Powley, Whitehouse, "Information Set Monte Carlo Tree Search", IEEE TCIAIG 2012.
- **Evidence:** It beats Perfect Information Monte Carlo (PIMC) in Lord of the Rings: The Confrontation and in Dou Di Zhu-like games.
- **Applicability: medium-low** at full scale. The cheap version is enough for you: for each search, sample N determinizations of unseen tiles, units and cities, then average values across them. Known pathologies are strategy fusion and non-locality. They matter mainly for bluffing, which Polytopia has little of; scouting value is the main casualty.
- **Simplest leak-free option:** Build the search state from the *agent's observation*. Fill unseen tiles with a prior sample, ideally from a small belief head that predicts terrain, enemy cities and units in fogged tiles (as Ataraxos does). Never use the true engine state.

### 2.8 Multiplayer search: max-n, paranoid, Best-Reply Search **[V]**
- **Papers:**
  - Schadd & Winands, "Best Reply Search for Multiplayer Games", IEEE TCIAIG 2011.
  - Esser et al., "Improving Best-Reply Search" (BRS+), 2013.
  - Nijssen & Winands, "Search Policies in Multi-Player Games", ICGA Journal 2013.
  - Overview: https://dke.maastrichtuniversity.nl/m.winands/documents/Multi_Overview.pdf
- **Evidence:** In alpha-beta search, BRS (only the single strongest opponent reply is considered) beats max-n and usually paranoid in Chinese Checkers and Focus. In MCTS, the max-n backup policy performs best overall.
- **Applicability:**
  - **Search:** For FFA turn planning, use max-n semantics with *sampled* opponent policies, so each opponent maximizes its own value head entry. Evaluate the root player's plan against a BRS-like "most dangerous neighbour reply". Concretely, simulate only the opponents adjacent to your territory, sampled from the policy, and treat far-away players as passive. That is cheap and focused.
  - **Training:** Vector value heads (Section 5) are the prerequisite.

### 2.9 Diplomacy: SBR/BRPI, SearchBot, DORA, piKL/Diplodocus, Cicero
Diplomacy is the closest published analogue to your FFA problem. It has 7 players, combinatorial joint actions per turn, and turn-level search with a learned value.

- **Sampled Best Response and BRPI** **[V]**: Anthony, Eccles et al. (DeepMind), "Learning to Play No-Press Diplomacy with Best Response Policy Iteration", NeurIPS 2020. https://arxiv.org/abs/2006.04635
  - Sample B opponent action profiles from the policy and C candidate own-turn actions from the policy. Score each candidate by the mean value over the B profiles and pick the best.
  - Training on these best responses in a fictitious-play-style loop improves over imitation.
  - **This is your turn search, plus the opponent reply, plus averaging over B samples.** Their success, and your lack of it, is mostly explained by the averaging and the post-reply evaluation. Their value net is trained on states at turn boundaries, which matches the evaluation point.
- **SearchBot** **[M]**: Gray, Lerer, Bakhtin, Brown, "Human-Level Performance in No-Press Diplomacy via Equilibrium Search", ICLR 2021. https://arxiv.org/abs/2010.02923
  - Takes a one-ply regret-matching equilibrium over the top-k sampled actions per player, with value-net leaves. The search gave large gains over the blueprint.
- **DORA** **[V]**: Bakhtin, Wu, Lerer, Brown, "No-Press Diplomacy from Scratch", NeurIPS 2021. https://arxiv.org/abs/2110.02924
  - Self-play with a double-oracle search at each turn, and no human data.
  - A key finding *directly relevant to your FFA weakness*: in 7-player Diplomacy, self-play converged to conventions/equilibria that do badly when mixed with agents playing differently, such as human-trained bots. Pure self-play in multiplayer general-sum games does not give robust strength against a population. **This is a likely contributor to your 33 to 54% FFA results.**
- **piKL / DiL-piKL / Diplodocus** **[V]**: Bakhtin, Wu, Lerer, Gray, Jacob, Farina, Miller, Brown, "Mastering the Game of No-Press Diplomacy via Human-Regularized Reinforcement Learning and Planning", ICLR 2023. https://arxiv.org/abs/2210.05492
  - Search and RL are regularized toward an imitation ("anchor") policy with a KL term λ. RL-DiL-piKL trains Diplodocus.
  - In a 200-game tournament with 62 humans, two Diplodocus agents ranked 1st and 3rd.
  - "BRBot" appears there as a best-response-to-BC baseline that does badly in mixed populations [U: role of BRBot recalled from memory; I could not verify it in this session].
- **Cicero** **[M]**: Meta FAIR Diplomacy team, "Human-level play in the game of Diplomacy by combining language models with strategic reasoning", Science 2022. It uses the piKL planning core.
- **Applicability: high.**
  - (a) Turn search = SBR with opponent samples and post-reply evaluation.
  - (b) Regularize planning and RL toward an *anchor* policy with KL. Your built-in-AI imitation net is the natural anchor for FFA against built-in bots.
  - (c) Train against a *mixture* of the opponent types you will face. In FFA, best-responding to "everyone is me" is a known failure mode.

### 2.10 Other relevant recent strategy-game agents
- **Generals.io** (fog of war, combinatorial moves, has an FFA mode) **[V]**:
  - Straka & Schmid, "Artificial Generals Intelligence: Mastering Generals.io with Reinforcement Learning", arXiv 2507.06825, 2025. Behavior-cloning pretraining plus self-play with potential-based shaping reached the top 0.003% of the 1v1 ladder in 36 h on one H100.
  - Follow-up: Straka & Schmid, "Superhuman AI for Generals.io Using Self-Play Reinforcement Learning", ICML 2026. https://icml.cc/virtual/2026/78760. It reached **#1 on the 1v1 human leaderboard** after *dropping* BC, potential shaping and population-based self-play in favour of a generic policy-gradient loop. It also releases a JAX simulator with FFA support.
  - **Applicability:** This is a strong data point that your plateau may come from the training recipe (shaping, league, anchors) rather than missing search. It also suggests an FFA-capable fast simulator design.
- **CivRealm** (Qi et al., ICLR 2024) **[V]**: https://arxiv.org/abs/2401.10568. Civilization (Freeciv) environment. Both RL and LLM agents make little progress in the full game. This is evidence that no published method "solves" 4X FFA. Your agent is already past what is published for Civ-like FFA.

---

## 3. Multi-action turns: combinatorial turn planning

### 3.1 Tribes, the academic Polytopia clone **[V]**
- **Papers:**
  - Perez-Liebana, Hsu, Chatzikyriakidis, Lucas et al., "Tribes: A New Turn-Based Strategy Game for AI Research", AIIDE 2020. https://ojs.aaai.org/index.php/AIIDE/article/view/7438. Code: https://github.com/GAIGResearch/Tribes
  - Hsu & Perez-Liebana, "MCTS Pruning in Turn-Based Strategy Games", AIIDE-20 Workshop on AI for Strategy Games. https://ceur-ws.org/Vol-2862/paper27.pdf
  - Perez-Liebana, Guerrero-Romero, Dockhorn, Xu, Hurtado, Jeurissen, "Generating Diverse and Competitive Play-Styles for Strategy Games", IEEE CoG 2021. https://arxiv.org/abs/2104.08641
- **Content:**
  - Tribes is multi-player, stochastic and partially observable, and it ships a forward model.
  - Benchmarked agents: rule-based, one-step lookahead (OSLA), flat Monte Carlo, MCTS and RHEA. All were "far from human strength".
  - MCTS with action pruning plus domain knowledge beat rule-based agents and RHEA.
  - Portfolio MCTS with Progressive Unpruning, tuned by MAP-Elites, gave diverse and competitive styles.
  - Note the motivation in the Hsu paper: OEP and evolutionary MCTS assume a *fixed* number of actions per turn, which does not hold in Tribes/Polytopia.
- **Competitions:** I found no Tribes competition with a published winning agent [U]; the README lists only internal round-robin tournaments. I found no deep-RL Tribes agent and no peer-reviewed Polytopia RL paper. The only trace is a Stanford AA228 (Fall 2025) course project titled "Planning and Learning in Polytopia" with no accessible details [U]. **Your agent is very likely beyond the published state of the art for this game.**
- **Applicability:** These are non-neural SFP baselines. Their usable lessons:
  - Unit- and action-type pruning.
  - "Portfolio" scripts as macro-actions.
  - Progressive unpruning: widen the candidate set as the budget grows. This is analogous to Gumbel-top-k with sequential halving.

### 3.2 Online Evolutionary Planning (OEP) and successors **[V]**
- **Papers:**
  - Justesen, Mahlmann, Togelius, "Online Evolution for Multi-Action Adversarial Games", EvoApps 2016.
  - Justesen, Mahlmann, Risi, Togelius, "Playing Multi-Action Adversarial Games: Online Evolutionary Planning versus Tree Search", IEEE TCIAIG 2017.
  - Baier & Cowling, "Evolutionary MCTS for Multi-Action Adversarial Games" (CIG 2018) and "Evolutionary MCTS with Flexible Search Horizon", AIIDE 2018. https://ojs.aaai.org/index.php/AIIDE/article/view/13023
  - N-Tuple Bandit Online Evolution (CEUR Vol-3305, 2022).
- **One line:** Evolve the genome = the sequence of atomic actions in one turn, with fitness = heuristic evaluation at the end of the turn. Crossover and mutation are repaired for legality.
- **Evidence:** In Hero Academy (5 actions per turn), OEP beat vanilla MCTS and greedy search, and its relative advantage grew with actions per turn. FH-EMCTS beat OEP and EMCTS.
- **Applicability: medium as a plan-improvement operator.**
  - Your k=8 sampled plans are a population. Crossover between plans, splicing per-unit subsequences, is a cheap way to construct plans better than any sample.
  - Risk: OEP's fitness is exactly the noisy end-of-turn evaluation that causes your winner's curse. Even more selection pressure makes it worse unless evaluation is de-noised (Section 0).
  - Use it only together with post-reply evaluation and a regularized choice.

### 3.3 Portfolio greedy search, NaïveMCTS and script-based search (RTS) **[M]**
- **Papers:**
  - Churchill & Buro, "Portfolio Greedy Search and Simulation for Large-Scale Combat in StarCraft", IEEE CIG 2013.
  - Ontañón, "The Combinatorial Multi-Armed Bandit Problem and its Application to Real-Time Strategy Games" (NaïveMCTS), AIIDE 2013, with a JAIR 2017 extension.
  - Barriga, Stanescu, Buro, "Puppet Search" (2017).
  - Lelis, "Stratified Strategy Selection for Unit Control in RTS Games", IJCAI 2017.
- **One line:**
  - Portfolio greedy: per unit, choose among a few scripts, improving one unit at a time against a fixed opponent assignment.
  - NaïveMCTS: treat the joint action as a combinatorial bandit under an independence assumption across units (local MABs plus a global MAB).
- **Evidence:** These were the strongest microRTS/StarCraft-combat planners before deep RL. Since 2023, deep RL wins microRTS: Goodfriend, "A Competition Winning Deep Reinforcement Learning Agent in microRTS", arXiv 2402.08112 **[V]**. RAISocketAI won IEEE CoG 2023 using PPO, iterative fine-tuning and per-map transfer.
- **Applicability: medium.** The per-unit factorization ("coordinate ascent over units") is a cheap way to improve a sampled plan:
  - Take the best sampled plan.
  - For each unit in turn, try the top-3 alternative action subsequences from the policy while holding the others fixed.
  - Keep a change only if it is significant under de-noised evaluation.
  The NaïveMCTS independence assumption is close to what your pointer policy already does autoregressively.

### 3.4 Elastic MCTS / size-constrained state abstraction (Stratega, 2022 to 2024) **[V]**
- **Papers:**
  - Xu, Hurtado-Grueso, Jeurissen, Perez-Liebana, Dockhorn, "Elastic MCTS with State Abstraction for Strategy Game Playing", CoG 2022; journal version in IEEE ToG 2023. https://arxiv.org/abs/2205.15126
  - Xu, Perez-Liebana, Dockhorn, "Strategy Game-Playing with Size-Constrained State Abstraction", 2024. https://arxiv.org/abs/2408.06202
- **Evidence:** Large margins over MCTS in Stratega (TBS games) with about 10x smaller trees.
- **Applicability: low** given the neural policy. The useful idea is transposition: different action orders reaching the same end-of-turn state. Hash end states and merge duplicate plans before evaluation; the policy often samples permutations of the same turn.

### 3.5 Hero Academy, Blood Bowl, Hearthstone, Lux AI (brief) **[M]**
- **Bot Bowl / Blood Bowl:** Justesen et al., "Blood Bowl: A New Board Game Challenge and Competition for AI", CoG 2019. This is a multi-action turn game. Competition winners were mostly scripted plus MCTS on macro-actions; the action abstraction was "move-to / block / pass" pathed macros.
- **Hearthstone:** Search-based agents such as Dockhorn et al.'s "Dynamic Lookahead / Portfolio" and many MCTS entries. Turn-level determinization matters because of hidden hands.
- **Lux AI S2/S3 (NeurIPS 2023/2024):** I could not verify the winning solutions [U]. Organizers noted that top entries were often rule-based.
- **Common lesson:** In multi-action turns, winning systems search over *macro-actions or scripts* (which unit does what), not raw atomic orders, or they use RL policies with little or no search.

### 3.6 Atomic vs. whole-turn granularity: synthesis

| Granularity | Pros | Cons | Best use here |
|---|---|---|---|
| Atomic action, depth 1 to 2 (Gumbel/SH) | Exact local improvement; on-distribution values; distills cleanly (per-step targets); cheap per node | Myopic within a turn; sibling value gaps can be tiny | Training targets (expert iteration) and modest play-time gains |
| Atomic action, depth to end of turn (SMC/SPO particles) | Captures intra-turn combos (move then attack then capture) | Value only at the end of the turn unless bootstrapped mid-turn | Play-time planner; also gives targets |
| Whole-turn plans (sampled, SBR-style) | Natural for opponent-reply evaluation; matches Diplomacy | Combinatorial space; winner's curse; hard to distill | Play-time, with post-reply evaluation and regularized choice; distill per-step soft targets |
| Macro / per-unit factorization | Shrinks the space massively | Needs abstraction design; cross-unit interactions | Plan refinement (coordinate ascent) |

---

## 4. Search as a training target: policy-improvement operators

### 4.1 Expert Iteration and AlphaZero targets **[M]**
- **Papers:**
  - Anthony, Tian, Barber, "Thinking Fast and Slow with Deep Learning and Tree Search", NeurIPS 2017 (ExIt). https://arxiv.org/abs/1705.08439
  - Silver et al., AlphaZero, Science 2018.
- **Key point:** The targets are *visit distributions* from many simulations, not argmax plans. With few simulations, visit counts become poor targets; Gumbel completed-Q fixes this.

### 4.2 MCTS as regularized policy optimization **[V: title]**
- **Paper:** Grill, Altché, Tang, Hubert, Valko, Antonoglou, Munos, "Monte-Carlo Tree Search as Regularized Policy Optimization", ICML 2020. https://arxiv.org/abs/2007.12509
- **One line:** AlphaZero's visit distribution approximates π̄ = argmax_y [qᵀy − λ_N KL(π_θ ‖ y)]. Using π̄ directly as the target, with no counts, is better at low simulation counts.
- **Applicability: high.** It gives the closed-form "soft" target to replace your argmax-plan distillation.

### 4.3 MPO / V-MPO / Muesli / CMPO **[M]**
- **Papers:**
  - Abdolmaleki et al., "Maximum a Posteriori Policy Optimisation", ICLR 2018.
  - Song et al., "V-MPO: On-Policy Maximum a Posteriori Policy Optimization for Discrete and Continuous Control", ICLR 2020.
  - Hessel et al., "Muesli: Combining Improvements in Policy Optimization", ICML 2021. https://arxiv.org/abs/2104.06159
- **One line:** EM-style improvement. The E-step builds a nonparametric target π̃ ∝ π·exp(Â/η) under a KL trust region. The M-step fits the network to π̃ with KL constraints.
  - Muesli's CMPO clips advantages (exp(clip(Â, −c, c))), which bounds how far a noisy advantage can move the target. It matches MuZero on Atari without search.
- **Applicability: high, and cheap.** Add a CMPO-style auxiliary loss to PPO: KL(π̃ ‖ π_θ), with π̃ ∝ π_old·exp(clip(Q̂ − V̂)/η) over the sampled candidate actions at each atomic step. Q̂ comes from one-step lookahead using the engine and the value head. This is "search-lite" expert iteration that stays robust to value noise because of the clipping.

### 4.4 SPO and SMX: Sequential Monte Carlo policy optimisation (2024) **[V]**
- **Paper:** Macfarlane, Toledo, Byrne, Duckworth, Laterre, "SPO: Sequential Monte Carlo Policy Optimisation", NeurIPS 2024. https://arxiv.org/abs/2402.07963. Earlier workshop version: SMX, ICML 2024 workshop.
- **One line:** An EM / control-as-inference planner. N particles roll forward under the policy for h steps, weighted by exp(advantage/η) and periodically resampled. The root action distribution of the surviving particles is the improved policy target. A KL trust region is solved per state, as in MPO.
- **Evidence:** It beats AlphaZero and strong model-free baselines on discrete (Rubik's cube, Sokoban-like) and continuous (Brax) benchmarks. It is embarrassingly parallel, with better wall-clock scaling than MCTS.
- **Applicability: high. This is the best structural fit for whole-turn planning on CPU with batched inference.**
  - N = 16 to 64 particles, each a partial turn plan from the current state (each a save/load clone).
  - At each atomic step, *all particles get one batched network forward*. This matches your inference bottleneck: it costs N decisions of throughput but only one batched call per step.
  - Resample by exp(ΔV/η) every few atomic actions. Particles converge on good intra-turn combos.
  - At end of turn, optionally roll the opponents' turns with the policy, then evaluate.
  - The output is a *distribution* over first actions (or over whole plans) that is already trust-region regularized, so it distills well.
- **TRT-SMC** (de Vries, He, Oren, Spaan, ICML 2025) **[V]**: https://arxiv.org/abs/2504.06048. It fixes SMC-planner design choices: constrained action sampling (no duplicate particles), terminal handling, and better policy/value targets. It reports better runtime and sample efficiency than MCTS and SMC baselines. Use its tricks if you build SPO.

### 4.5 Why naive plan distillation fails and how to fix it

| Problem | Mechanism | Fix (source) |
|---|---|---|
| Winner's curse / max-bias | argmax over noisy V picks positive noise | Soft target π ∝ π·exp(Q/η) (Grill 2020; MPO); clipped advantages (Muesli CMPO); per-action uncertainty temperature (Oren et al. 2026) |
| Same estimator for selection and evaluation | Selection-induced bias | Double estimator: choose the plan with value-net ensemble member A, then *report and train* with member B or with real rollout returns (van Hasselt's double-Q logic) [principle, M] |
| Few samples, high variance | k=8 with a single evaluation each | Sequential halving: spend evaluations on the top half and re-evaluate with different opponent and fog samples (Gumbel) |
| Whole-plan target is a sequence | Behaviour-cloning a 50-step sequence compounds errors and has no negatives | Distill *per atomic step* along chosen plans; target = soft distribution over children, from completed-Q or particle weights, not one-hot |
| Off-distribution leaf states | V at end of own turn rarely trained | Evaluate after the opponent reply (SBR), or train a dedicated "end-of-turn" value head |
| Target depends on hidden info | Search on the true state | Determinize from belief; or accept as "oracle guidance" only with annealing (Suphx) [M] |
| Policy collapse from self-generated targets | Over-sharp targets reduce exploration | KL to anchor/magnet (piKL, R-NaD, Stratego damping) |

---

## 5. Value estimation for multiplayer FFA

- **Vector value heads.**
  - Petosa & Balch, "Multiplayer AlphaZero", NeurIPS 2019 Deep RL Workshop **[V]**: https://arxiv.org/abs/1910.13012. The value head outputs one value per player, and MCTS backs up max-n style, with each player maximizing its own entry. It outperformed MCTS in 3-player games.
  - The same pattern appears in 5x5 multiplayer Go (arXiv 2405.14265) **[V: title]**.
- **Placement/rank outcomes.** Model V as a categorical distribution over final placements per player, or as P(win) per player with a softmax across players so the entries sum to 1.
  - The softmax-coupled "who wins" head is well calibrated for FFA and lets search compute both "my win probability" and "who is the threat".
  - Suphx (Mahjong, Li et al. 2020, arXiv 2003.13590) **[M]** used a *global reward predictor* for 4-player rank-based final rewards. It predicts the final game reward from the current state so that per-round RL rewards align with final placement; this shows rank-aware value targets matter in 4-player games.
- **Why this matters for your FFA weakness.** A scalar "my win" value conflates "I am safe" with "nobody is winning yet". It cannot model kingmaking or threat. With a per-player head:
  - Turn search can do max-n or BRS-like reasoning: sample replies for opponents who are likely to attack you, based on their policy, adjacency and their value gain from attacking you.
  - Shaping can include "reduce the leader's win probability" without hand-tuning.
- **Training detail.** Use n-step or TD(λ) targets per player. Use one shared trunk and per-player heads indexed by *relative seat*: self, then others ordered by threat or turn order. Put padding masks on absent players, since there are 2 to 16 players.
- **Evaluation statistic.** For FFA, track mean placement and win rate against fixed-opponent pools as well as self-play Elo. A pairwise rating that decomposes FFA into 1v1s misleads (see the CUNY 2024 note on FFA rating systems) **[U]**.

---

## 6. Cost model for this project, rough figures

These are rough figures to rank ideas, not measurements:
- Greedy play: 1 network call per atomic action, so a turn of about 50 actions is about 50 calls.
- Whole-turn sampling, k=8: about 400 calls per turn. Engine cost is negligible next to that, with the native engine and save/load.
- Adding one sampled opponent reply per candidate (one neighbour turn of about 50 actions) is about 2x the calls. B=4 samples is about 5x.
- Gumbel n=16 at every atomic step: about 16x calls, mitigated by batching all children into one call per step. Since the cost is per *batch*, effective CPU cost is lower than 16x if the network is batch-efficient: measure throughput at batch 16 to 64 versus batch 1.
- SPO with N=32 particles: 32 decisions' worth of compute per atomic step, but one batched call per step. It suits a CPU ONNX/TorchScript runtime with batching.
- **Implication:** At training time, apply search only on a subset of decisions or games (for example 20%), and train with mixed targets. At play time, spend the budget on the decisions that matter: turns with contact, combat or city capture. Use an "uncertainty or contact gate".

---

## 7. Ranked shortlist for this project

### 1. Repair the turn search estimator: post-reply evaluation, sequential halving, regularized choice
- **What:** Keep sampling turn plans, but change four things:
  1. Deduplicate plans by end-state hash. Sample without replacement where possible, using Gumbel-top-k per atomic step or low temperature for later samples.
  2. Evaluate each plan *after simulating the opponents' replies*. Sample each opponent's turn from the policy (or from the built-in AI persona if that is the opponent), B = 2 to 4 samples, and read *your* value at the start of your next turn. In large FFA, simulate only opponents adjacent to your border (BRS-flavoured), and fold in the vector value from idea 2.
  3. Run Sequential Halving: 8 plans get 1 evaluation each, the top 4 get 2 more, the top 2 get 4 more.
  4. Choose with π'(plan) ∝ exp(Q̂/η), restricted to the sampled set, and sample or take the mode of π'. Set η from the empirical standard error of each plan's Q̂, per Oren et al. 2026. Drop the hand margin.
- **Evidence:** SBR/BRPI, SearchBot, Ataraxos, Gumbel SH, Oren et al. 2026.
- **Expected:** Search becomes actually positive. Plausibly a few to 10 points of win rate in 1v1 tactics-heavy positions, and more in FFA, where unmodelled punishment is likely the main search failure. This is unmeasured; treat it as a hypothesis.
- **Risks:** About 3 to 6x play-time cost. The opponent model can be wrong; mitigate with a mixture of self and built-in-style policies. Fog leakage: determinize from observation only.

### 2. Per-player (vector) value head with placement outcomes, plus max-n semantics in search and training
- **What:**
  - Add a value head with one output per seat (relative ordering, with masks), trained to a softmax "who wins" target or a placement distribution.
  - Use your own entry for PPO advantages. Use all entries for opponent modelling in search: each opponent's sampled reply is reranked or filtered by *its* value entry.
  - Optionally shape with Δ(own P(win)) − α·Δ(leader P(win)).
- **Evidence:** Multiplayer AlphaZero; Nijssen & Winands (max-n best inside MCTS); Suphx global reward prediction.
- **Expected:** Better FFA calibration, threat awareness and kingmaking avoidance. This is the most direct attack on the 33 to 54% FFA results.
- **Risks:** Value-head capacity at 48 wide by 4 blocks; may need a slightly wider head. Credit assignment over 2 to 16 seats.

### 3. Gumbel expert iteration at the atomic level, mixed with PPO
- **What:**
  - For a fraction p of training decisions, run Gumbel-top-k (k = 8 to 16) plus Sequential Halving on the legal-action pointer list.
  - Children are evaluated by applying the action on the engine and calling the value head. For n > k, allow depth 2 with the greedy continuation.
  - Target: softmax(logits + σ(completedQ)), the Gumbel MuZero formula.
  - Add the loss λ·KL(target ‖ π_θ) to PPO. Equivalently, use a CMPO-style regularized target (Muesli/MPO), which needs only one-step Q estimates and gets advantage clipping for robustness.
  - Value target: optionally the search's v_mix.
- **Evidence:** Gumbel MuZero's improvement guarantee at 2 to 16 simulations; Grill 2020; Muesli CMPO matching MuZero without deep search.
- **Expected:** A training-time policy-improvement signal that is local, low-variance and distills cleanly. This is the fix for "distilling plans failed". It may break the PPO plateau, because it provides improvement beyond the on-policy gradient.
- **Risks:** Throughput cost (control it with p and batching). Tiny sibling Q gaps; use value ensembles or depth-2 evaluation. Leakage under fog.

### 4. SPO / TRT-SMC turn planner with batched particles: the play-time and training planner of choice
- **What:**
  - N = 16 to 64 particles, each a clone of the current state.
  - Each particle advances one atomic action per step, sampled from π. All particles share one batched forward pass.
  - Every m = 5 to 10 atomic steps, reweight by exp((V_t − V_{t−m})/η) and resample. Use TRT-SMC constrained sampling to avoid duplicate particles.
  - At end of turn, evaluate with idea 1's opponent-reply rollout on the top survivors.
  - The play action is the first action or plan sampled from the particle-weight distribution. The training target is the per-step weighted action distribution.
- **Evidence:** SPO (NeurIPS 2024) beats AlphaZero and parallelizes; TRT-SMC (ICML 2025) improves it further.
- **Expected:** Finds intra-turn combos that k=8 independent samples miss, such as clearing a path, then attacking, then capturing. It is batch-friendly for the CPU inference bottleneck.
- **Risks:** Implementation complexity. Mid-turn value increments are noisy; use a tempered η and fewer resampling points. It needs clone/save-load per particle, which the native engine handles cheaply (under 2 ms).

### 5. Anchor-regularized RL and search (piKL / R-NaD / dynamic damping) to fix FFA robustness and the plateau
- **What:**
  - Replace or augment league anchors with an explicit KL penalty toward (a) the built-in-AI imitation policy (piKL-style, λ annealed) and (b) a periodically refreshed "magnet" copy of the agent (R-NaD).
  - Adopt Ataraxos-style damping: anneal the KL to the behaviour policy, the clip range and the learning rate together on power-law schedules, using strong regularization with big updates early and weak regularization with small updates late.
  - For FFA training, sample tables with a *mixture* of the agent, past snapshots and built-in personas. Diplomacy's DORA result is the warning: pure self-play equilibria transfer poorly to other populations.
  - Note the counter-evidence: Generals.io went superhuman with a *simpler* recipe (no BC, no shaping, no population). Run an ablation that removes potential shaping and the league in 1v1 to see whether they now limit you.
- **Expected:** Steadier improvement and better performance against the built-in AI in FFA.
- **Risks:** Over-regularization toward bot style caps strength. Anneal λ.

### 6. Leak-free determinized search with a cheap belief head
- **What:**
  - Add an auxiliary head predicting fogged-tile contents: terrain class, city or village presence, enemy unit type, and owner. It is trained with teacher forcing from the true state the engine provides during training.
  - At search time, sample K = 2 to 4 determinizations of unseen tiles from that head, consistent with what has been observed. Write them into a cloned engine state and average plan values across them.
  - Until this exists, at minimum blank out or randomize unseen enemy units in search clones.
- **Evidence:** Ataraxos's belief network; IS-MCTS/PIMC determinization; update-equivalence soundness arguments.
- **Expected:** Honest search gains that hold up in real play. It also adds an auxiliary representation-learning signal that may help scouting.
- **Risks:** Constructing a legal engine state from samples is engineering-heavy. Start with only enemy units and cities near the frontier.

### 7. Plan refinement by per-unit coordinate ascent / OEP crossover (optional, after 1 and 2)
- **What:**
  - Take the best two or three plans under de-noised evaluation.
  - Build hybrid plans by swapping per-unit action subsequences (OEP crossover), or by trying top-2 policy alternatives one unit at a time (portfolio greedy).
  - Evaluate with idea 1's evaluator.
- **Evidence:** OEP/FH-EMCTS on Hero Academy; Portfolio Greedy Search; Tribes Portfolio MCTS.
- **Expected:** Small extra play-time gain in large mid-game turns with 10+ units.
- **Risks:** Amplifies winner's curse if the evaluator is not de-noised. Legality repair is needed when unit orders interact (blocking tiles).

### 8. Dedicated end-of-turn / after-reply value head
- **What:** Train a second value head, or condition the value head on "phase", on states sampled at turn boundaries from *both* perspectives: after my End Turn, and at the start of my next turn. Use it only for plan evaluation.
- **Evidence:** Kubíček et al. 2024 (critics trained for search-time queries); Diplomacy value nets trained at turn boundaries.
- **Expected:** Cheap, and it directly reduces the off-distribution part of the evaluation noise.
- **Risks:** Minimal.

**Suggested order:**
1. Ideas 8 and 2 (value heads; cheap, and they unlock everything else).
2. Idea 1 (fix the search; measure the gain in FFA versus 1v1).
3. Idea 3 (Gumbel/CMPO targets at training time).
4. Idea 5 (regularization and opponent mixture).
5. Idea 4 (SPO planner) if 1 and 3 work.
6. Ideas 6 and 7 as polish.

---

## Sources

Primary links verified in this session:
- Tribes AIIDE 2020: https://ojs.aaai.org/index.php/AIIDE/article/view/7438 ; https://github.com/GAIGResearch/Tribes
- MCTS Pruning in TBS (Hsu & Perez-Liebana): https://ceur-ws.org/Vol-2862/paper27.pdf
- Play-styles in Tribes (CoG 2021): https://arxiv.org/abs/2104.08641
- Elastic MCTS: https://arxiv.org/abs/2205.15126 ; size-constrained abstraction: https://arxiv.org/abs/2408.06202
- OEP / EMCTS: https://pure.itu.dk/en/publications/playing-multi-action-adversarial-games-online-evolutionary-planni/ ; https://ojs.aaai.org/index.php/AIIDE/article/view/13023
- SPO / SMX: https://arxiv.org/abs/2402.07963
- TRT-SMC: https://arxiv.org/abs/2504.06048
- Towards Optimal Policy Improvement: https://arxiv.org/html/2610.01566v1
- Sampled MuZero: https://arxiv.org/abs/2104.06303
- EfficientZero V2: https://arxiv.org/abs/2403.00564
- LightZero: https://arxiv.org/abs/2310.08348
- MCTS as regularized PO: https://arxiv.org/abs/2007.12509
- State-conditioned action abstraction: https://arxiv.org/html/2406.00614
- Student of Games: https://arxiv.org/abs/2112.03178
- DeepNash: https://arxiv.org/abs/2206.15378
- Ataraxos (Stratego 2025): https://arxiv.org/abs/2511.07312
- Update-equivalence DTP: https://arxiv.org/abs/2304.13138
- Look-ahead search on policy networks: https://arxiv.org/abs/2312.15220
- BRPI / SBR Diplomacy: https://arxiv.org/abs/2006.04635
- DORA: https://neurips.cc/virtual/2021/poster/26758
- Diplodocus / piKL: https://neurips.cc/virtual/2022/64182
- Best Reply Search overview: https://dke.maastrichtuniversity.nl/m.winands/documents/Multi_Overview.pdf
- Multiplayer AlphaZero: https://arxiv.org/abs/1910.13012
- microRTS RAISocketAI: https://arxiv.org/abs/2402.08112
- Generals.io: https://arxiv.org/abs/2507.06825 ; https://icml.cc/virtual/2026/78760
- CivRealm: https://arxiv.org/abs/2401.10568

From memory, not re-fetched **[M]**:
- Gumbel MuZero (ICLR 2022)
- Stochastic MuZero (ICLR 2022)
- ReBeL (arXiv 2007.13544)
- IS-MCTS (Cowling et al. 2012)
- SearchBot (arXiv 2010.02923)
- Cicero (Science 2022)
- Expert Iteration (arXiv 1705.08439)
- MPO, V-MPO, Muesli (arXiv 2104.06159)
- Portfolio Greedy Search, NaïveMCTS, Puppet Search
- Bot Bowl
- Suphx (arXiv 2003.13590)

Unverified **[U]**:
- Any Tribes competition winner
- Lux AI S3 winning methods
- The exact role of "BRBot"
- A paper titled exactly "Learning to search in large imperfect-information games"
- Stanford AA228 Polytopia project details
