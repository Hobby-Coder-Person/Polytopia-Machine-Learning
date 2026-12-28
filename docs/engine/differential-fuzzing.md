# Differential fuzzer — live engine as an oracle for the Python port

Turns desync hunting from replay archaeology into an automated test that names
the failing action and the failing field.

Two tools:

| | |
|---|---|
| `tools/oracle_trace.py` | Drives the real engine one `ActionBase` at a time and records ground truth. |
| `tools/diff_fuzzer.py` | Replays that trace through `ml_environment/src`, diffing after **every** action. |

```bash
python tools/oracle_trace.py --games 12 --max-turns 25 --out traces/run12.jsonl
python tools/diff_fuzzer.py --trace traces/run12.jsonl \
    --port "PATH/TO/YOUR/PORT" \
    --report reports/run12.json
```

---

## Why this beats replaying a client log

The existing `test_transitions.py` compares against `replay_log.json` captured
from a modded client. That has four structural limits, all of which this
removes:

**1. It stops at the first desync.** One divergence at sequence 1570 tells you
nothing about the other 84 action types. The fuzzer **resyncs the port from
ground truth after every divergence**, so a single run measures a per-action
error rate across the whole trace.

**2. RNG outcomes have to be guessed.** `test_transitions.py` deduces what a
ruins reward was by diffing snapshots — checking whether stars went up by 10,
whether capital growth rose by 3, whether the spawned unit is type 10 or 11.
That heuristic is why the Scoutship case (type 42) fell through to
`force_reward = "explorer"`.

The engine does not roll dice inside the action; **it resolves the outcome
first and stores it on the action object**, which the oracle reads directly:

```json
{"action_type": "ExamineRuinsAction", "PlayerId": 1,
 "Reward": "Resources", "Reward_Native": 1, "Coordinates": {"x": 3, "y": 8}}

{"action_type": "AttackAction", "Origin": {"x":9,"y":5},
 "Target": {"x":9,"y":4}, "Damage": 50, "ShouldMoveToTarget": false}
```

No deduction. `Damage` and `Reward` are the engine's own answers.

**3. Client telemetry is scrubbed.** The log's `unit_type` is zeroed for
initial units and HP is scrubbed, which is why `resolve_starting_units()` has
to re-derive unit types from tribe `startingUnit`. The oracle reads the live
objects, so nothing is anonymised.

**4. It is per-command, not per-action.** One `CaptureCommand` expands to 14
actions; a per-command snapshot cannot tell you which one went wrong. The
oracle snapshots after each `SimulateAction`.

Bonus: the engine contains **every historical rule branch**
(`PerformAttackV94` / `V104` / `V116` / `Default`), so traces can be generated
for whichever `GameState.Version` the port targets, not just the installed one:

```bash
python tools/oracle_trace.py --game-version 120 --out traces/v120.jsonl
```

Verified playable at game versions 108, 110, 115, 120 and 123 on a 2.17.3
install. `Engine.ensure_data_version()` registers the older `GameLogicData`
database each ruleset needs (without it the engine raises *"Missing data
provider"*). This matters here: `ENGINE_KNOWLEDGE.md` targets version **120**
while the installed client is **123**, so a trace taken at the default version
would flag version drift as port bugs.

---

## How the oracle drives the engine

`ActionManager.ExecuteCommand` runs a whole command atomically. To get
action-level granularity the oracle drives the pipeline manually:

```python
cmd.IsValid(state, out error)
cmd.Execute(state)                       # pushes ActionBase objects on the stack
while state.ActionStack.Count > 0:
    top = state.ActionStack[Count - 1]   # LIFO
    record(top.class_name, reflect(top)) # fields BEFORE it runs
    ActionManagerUtils.SimulateAction(state)
    snapshot()                           # world AFTER it ran
state.CommandStack.Add(cmd)              # bookkeeping ExecuteCommand would do
state.CurrentCommand = CommandStack.Count
```

**This is verified byte-identical to `ActionManager.ExecuteCommand`** — same
serialized `GameState`, same length, zero differing bytes across commands of
every kind (`tools/probes/probe_fixup.py`). Without the CommandStack fixup the
states differ by exactly 28 bytes of bookkeeping.

Action fields are read by generic IL2CPP reflection walking the full class
chain, so all 85 `ActionType`s work with no per-action mapping code. Enums are
emitted twice — `"Type": "Warrior"` and `"Type_Native": 2` — because the port's
data tables are keyed by name.

### Trace format

JSON Lines, tile state delta-encoded:

```
{"kind":"header", "game_version":123, "data_version":28, ...}
{"kind":"init",   "game":0, "seed":31000, "snapshot":{...full world...}}
{"kind":"action", "game":0, "seq":1, "command":{...}, "action_index":0,
                  "action_taken":{...}, "turn":0, "players":[...],
                  "map_delta":[...changed tiles only...]}
```

Actions that change nothing observable are dropped (`--no-drop-noop` keeps
them). `EnableTaskAction` alone is ~half the raw stream; dropping no-ops takes
a 3-game trace from 40 MB to 1.7 MB. This is sound: an action that changed
nothing cannot make the port diverge by being skipped.

Throughput: **~1,900 actions/sec**, ~40 bytes/action on disk.

---

## Reading the report

```
actions replayed : 13774   (resyncs: 2914)
  ok               10860   78.8%
  diverged          2769   20.1%
  exec_error         145    1.1%
  construct_fail       0    0.0%
  no_module            0    0.0%

  action                       n     ok diverg    err  cfail  nomod  top diff kinds
  AttackAction               691     40    651      0      0      0  unit_hp×471, unit_missing×381
  EndTurnAction              594      0    594      0      0      0  player_stars×594
  IncreasePopulationAction   495      0    495      0      0      0  city_growth×495
  TrainAction                439     76    363      0      0      0  player_stars×363
  MoveAction                2922   2750    172      0      0      0  unit_type×168
```

Outcome buckets are deliberately separate, because they mean different things:

| Bucket | Meaning |
|---|---|
| `ok` | Port matched ground truth on every compared field. |
| `diverged` | Port ran and produced a different world — **a rules bug**. |
| `exec_error` | Port raised. |
| `construct_fail` | Action could not be built from the oracle's fields — usually an *adapter* gap, not a port bug. |
| `no_module` | No `src/actions/<name>.py`. |

Compared fields: tile owner and terrain; unit presence, type, owner and HP;
improvement presence, type, city level and growth; player stars. HP is
converted between the engine's raw scale (full = 100) and the port's display
scale (full = 10).

`reports/*.json` carries the same data plus worked examples and exception
messages per action type.

---

## Findings from the first run

12 games x 25 turns -- 5,732 commands, 637,206 actions (13,774 after
dropping no-ops) -- against `Polytopia_ML_Gym/ml_environment`. Each is a
concrete, reproducible defect rather than a single stack trace.

### The port recomputes values the engine hands it

This is the single biggest theme, and it explains both halves of the
`desync_1360` failure.

* **`AttackAction` carries `Damage`, and retaliation is a *separate* action.**
  One `AttackCommand` pushes two `AttackAction`s, each with its own precomputed
  damage — the engine resolves combat before pushing them:

  ```
  AttackAction {"Origin":{"x":9,"y":5}, "Target":{"x":9,"y":4}, "Damage":50}
  AttackAction {"Origin":{"x":9,"y":4}, "Target":{"x":9,"y":5}, "Damage":20}
  ```

  The port resolves retaliation *inside* the first action, so the counter-attack
  lands twice: the attacker at (9,5) ends on 80 HP where ground truth is 100,
  before the second `AttackAction` has even run. This is the
  `COMBAT HP DESYNC: C# expected 150 HP, Python calculated 100 HP` in the
  existing log.
* **`ExamineRuinsAction` carries `Reward`.** No deduction needed, and no
  `force_reward` heuristics. The port spawned an improvement where ground truth
  had none, 37/37.

The fix is structural, not per-rule: **when replaying actions, trust the
action's own fields.** Recomputation belongs in the planning/AI layer, not in
`execute()`.

### Star bookkeeping sits at a different layer than the engine's

`IncreaseCurrencyAction` is perfect (1947/1947), so this is not arithmetic —
it is *where* the port applies costs and income.

* **`ResearchAction` and `TrainAction` do not deduct.** The action carries the
  real price and the engine charges it inside the action; the port leaves stars
  untouched (presumably charging in `ResearchCommand` / `TrainCommand`, which
  action-level replay never runs).

  ```
  ResearchAction {"Type": "Fishing", "Cost": 5}   stars: expected 0, got 5
  TrainAction    {"Type": "Warrior", "Cost": 2}   stars: expected 0, got 2
  ```

  157/170 and 363/439 respectively.

* **`EndTurnAction` over-credits.** 594/594 diverge on stars — expected 5, got
  9. The engine emits income as separate `IncreaseCurrencyAction` records; the
  port adds it again inside `EndTurnAction`.

Either move both to the action layer, or have the fuzzer replay commands
instead of actions — but the two layers have to agree.

### Naval unit transformation is missing

`EmbarkAction` should turn the unit into a **Transportship** (`UnitData.Type`
43); the port leaves it a Warrior (2), 168/168. `DisembarkAction` doesn't
convert back, 111/111. Downstream, 168 of the 2922 `MoveAction`s diverge purely
because the moving unit has the wrong type — `MoveAction` itself is otherwise
94% correct. Same family as the `Scoutship` (42) ghost in the existing desync
log.

### Straightforward bugs

* `CaptureCityAction` — `AttributeError: 'TileData' object has no attribute 'city_id'`, 12/12.
* `IncreasePopulationAction` — city growth stays 0 where truth is 1, 32/32.
  **Check this one first:** the engine's action has no `Amount` field but the
  port's constructor requires `amount`, so the fuzzer defaults it to 1 (it shows
  up as `defaulted:amount` in `failure_reasons`). Either the port shouldn't take
  an amount, or the fuzzer needs the right one — confirm before treating it as a
  port bug.

### Version drift is *not* the problem

Worth settling early, since the port targets game version 120 and the installed
client is 123. Same seeds, same turns, traces generated at each version:

| ruleset | actions | ok | diverged |
|---|---:|---:|---:|
| game version 120 | 1158 | 82.5% | 16.6% |
| game version 123 | 1186 | 83.0% | 16.0% |

Statistically identical. The divergences are genuine port bugs, not rule
changes between builds — so retargeting the port to 123 is a housekeeping
decision, not a correctness fix.

### What is already correct

Worth stating plainly -- **17 action types are perfect over 13,774 replays**:
`IncreaseScoreAction` (3980/3980), `IncreaseCurrencyAction` (1947/1947),
`BuildAction` (386/386), `DecreaseScoreAction` (390/390), `RunDeferredAction`
(316/316), `KillUnitAction` (251/251), `DestroyResourceAction` (187/187),
`CityLevelUpAction` (151/151), `ImprovementLevelUpAction` (83/83),
`UpdateRoutesAction` (79/79), `RecoverAction` (71/71), `ModifyProductionAction`
(42/42), `UpgradeAction` (38/38), `ExpandCityAction` (22/22), `CityRewardAction`
(22/22), `WipePlayerAction`, `DisconnectCityAction` -- plus 2750/2922
`MoveAction`s.

The port is close. The failures are concentrated in **six** identifiable
patterns, not spread thinly across the rules.

---

## Caveats

* The adapter that maps oracle field names to the port's constructor kwargs
  mirrors the conventions in `test_transitions.py`. A `construct_fail` or a
  `defaulted:` reason in the report is a *fuzzer* gap, not a port bug — check
  those before filing anything.
* Required port parameters with no oracle counterpart (e.g.
  `IncreaseCurrencyAction.source_id`, which the engine models as a coordinate)
  are filled with defaults and flagged as `defaulted:` in `failure_reasons`.
* Resync restores tiles and players only. State the port keeps elsewhere (e.g.
  `pending_city_rewards`) is not restored, so a long run after many divergences
  is less trustworthy than the per-action verdicts.
* The oracle defaults to the installed build (game version 123). Pass
  `--game-version 120` to match the port's target — though measurements show
  that makes no material difference to the results (see above).
* `exec_error` counts are a floor, not a ceiling: once an action raises, the
  fuzzer resyncs, so a single root cause can hide behind it.
