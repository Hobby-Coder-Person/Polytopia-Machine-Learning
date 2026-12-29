# Imitation pretraining and turn search (5 October 2026)

Two additions that change how strong a Polytopia model can get on six CPU
cores: learning the built-in **Crazy** AI's moves before self-play, and a
**turn-level search** that plays on the real engine. Copying the bot was
allowed for this project on 5 October 2026: until then it learned
with no outside help.

## 1. Imitation pretraining

`polylearn/imitate.py` (CLI below) pretrains a network on the Crazy AI's own
choices.

**Recording.** The engine plays both seats with its own AI through the
caller-controlled interface. At every decision `Polysharp.Native` asks the AI
which command it would play (`AI.GetMove`, or the pending trigger command) and
reports that command's index in the legal list (`expert: true` on reset;
`expert_action` in every reply). The AI's choice was found in the network's
legal list in **all** decisions except two kinds that are not real choices:
`StayCommand` (a unit deliberately idles) and `EndMatchCommand`. Those are
played with `op: expert_step` and not recorded. The arena treats a seat named
`expert` as such a seat; `Game.label` labels the network's own decisions with
the AI's choice (DAgger).

**Handicap.** `difficulty` sets the AI's skill *and* the star handicap of
every seat: all players of a match are created with the same handicap
(Easy 0, Normal 1, Hard 2, Crazy 4). A match against the bot is therefore even
on economy. The new recipe key `difficulty` (default 1, as before) sets the
handicap of self-play and model-vs-model games. A run started from a Crazy
imitation model should use `difficulty 3`, so it plays in the economy it learned.

**Training.** Each round records Crazy AI games (both seats). From round 2 on it
also records DAgger games, where the network plays one seat against the AI and
the AI labels the states the network reaches. The network learns
cross-entropy on the AI's choice, plus the value of the same shaped return PPO
uses (result ± shaping). A one-cycle learning-rate schedule runs per round.
Held-out AI games measure agreement (top-1 accuracy) and value loss, and each
round ends with games against the bot at all four difficulties.

```
python polylearn/imitate.py --rounds 3 --expert-games 800 --dagger-games 400 --epochs 2 \
    --out models/imitation_crazy_48x4.pt
```

The model appears in Studio's **Models** list (saved models) and can start a
perpetual run (`--init`).

**From imitation to self-play.** `teacher_coef` adds KL(teacher ‖ policy) on
every PPO minibatch, with the run's origin g0 (the imitation model) as the
teacher. It fades by `teacher_decay` per generation and stops below 0.001.
This is the AlphaStar remedy for the copied skill washing out in early
self-play. Both keys are in Studio's Learning settings.

## 2. Turn search

`polylearn/search.py`. A Polytopia turn is a sequence of 10–100 actions
before the opponent moves, so move-by-move alpha-beta never reaches the
opponent's reply. The search plans whole turns instead.

1. At the first decision of the searching player's turn, the real engine's
   state is saved. Native `save`/`load` take 0.3 ms and 0.5–1.9 ms on 11×11,
   so search needs neither the custom engine nor its parity.
2. The state is loaded into `k` candidate episodes. Candidate 0 plays the turn
   greedily; the others sample at `temperature`.
3. A candidate stops where it chooses End turn. It is scored by what PPO
   optimises from the root: the change in shaping potential plus the
   network's value at that point. If the game ended during the turn, it scores
   the real result.
4. The best candidate's actions are replayed on the live episode. Its End turn
   then lets the opponent move.

The opponent's reply is never simulated, and observations respect fog, so the
search uses only what the player could know. (Not quite, it turned out: until
version 0.4 a sampled plan went on after an action that lifted the fog, and could
be chosen for what it had found. Plans now stop there:
[fair turn search](strength.md#turn-search-made-fair).)

Commands:

```
python polylearn/search.py MODEL.pt --games 48 --difficulty 3 --k 8 --baseline
Playtest-Polytopia.cmd bot MODEL.pt --difficulty 3 --search 8
```

In Studio, the Training page's bot benchmark has a **Turn search** field. It
replays the same games with search and reports both scores.

## 3. Search distillation (expert iteration), ready but not yet run at scale

`imitate.py --search-games N --search-k K` (from round `--dagger-from`) adds
games in which the network plays the AI with turn search. The decisions of the
plans the search chose are recorded with the chosen action as the label, and
the game's outcome as the value target. The network then learns what its own
search would play: AlphaZero's policy-improvement step, applied at the turn
level, and the next step after imitation. `TurnSearch.play(..., rollout=)`
records the plans; an engine test covers it.

## Results

Recorded as the night progressed. Every bot game is 11×11 Domination with a
50-turn cap and regular tribes.

| Model | Easy | Normal | Hard | Crazy |
|---|---:|---:|---:|---:|
| "Regular tribes 11x11" g26 (pure self-play, PPO) | — | 0% | — | — |
| Imitation round 1 (658k AI decisions; 38.7% held-out agreement) | 10% | 4% | 10% | 2% |
| Round 2 (+652k AI and 162k DAgger decisions; 49.6%) | 25% | 15% | 12% | 12% |
| Round 3 (from round 2, +644k AI and 346k DAgger decisions; 52.4%) → `models/imitation_crazy_48x4_r3.pt` | 40% | 27% | 15% | 6% |

Each cell is 48 games, so ±7 points is noise; round 3 is clearly stronger overall.
The first round 3 attempt was killed during training by the launching
session's 2-hour limit for background commands. It was rerun detached from
the saved round 2 model, with DAgger from its first round (`--dagger-from 1`).

The perpetual run **"Crazy imitation → self-play"**
(`perpetual_20261005_034320_a981d4`) starts from round 3 with:
- `difficulty 3`, so self-play uses the Crazy economy;
- `bot_difficulty 3`, so the yardstick is the Crazy bot;
- `teacher_coef 0.3`, fading by `teacher_decay 0.9` per generation;
- Domination, 11×11, regular tribes, a 50-turn cap.

| Model | Crazy, plain | Crazy, turn search k=6 |
|---|---:|---:|
| Imitation round 1 (32 games) | 0% | 9.4% |

The first self-play generations, at the default PPO settings (learning rate 3e-4,
entropy bonus 0.01), wore the copied play down: 35–40% against the start, and
two automatic rollbacks. From generation 7 the run used learning rate 1e-4,
entropy bonus 0.003 and teacher pull 1.0 fading ×0.93. After that it held its
start, then beat it: g10 and then g18 were promoted by the lifetime-α test. By
g23 it reached +164 internal Elo over the imitation start.

### Final comparison, 5 October 06:40

`tools/strength_eval.py` played the same 48 seeded Domination games against the
**Crazy** bot (11×11, 50-turn cap, regular tribes, equal handicap), plain and
with turn search (k = 8). Report: `reports/strength_eval_2026-10-05.json`.

| Model | Plain | Turn search k=8 |
|---|---:|---:|
| Pure self-play, "Regular tribes 11x11" anchor g24 | 0/48 (0%) | 0/48 (0%) |
| Imitation round 3 | 11/48 (23%, 13–37%) | 9/48 (19%, 10–32%) |
| Imitation + self-play, anchor g18 | 15/48 (31%, 20–45%) | 23/48 (48%, 34–62%) |
| Imitation + self-play, g23 | **21/48 (44%, 31–58%)** | **29/48 (60%, 46–73%)** |

Ranges are 95% Wilson intervals. The search helps the self-play models a lot
(+17 points for both), but not the pure imitation model, whose value head was
trained only on AI games. Turn search costs about 3–4× the play time. A Watch
recording of g23 with search beating the Crazy bot by conquest (turn 47) is in
Studio's Recent games.

