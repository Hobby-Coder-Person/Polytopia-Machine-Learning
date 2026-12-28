"""
Generate action-level ground-truth traces from the live Polytopia engine.

Each record is one executed ActionBase: the action's real field values (including
RNG outcomes) plus the exact world state immediately after it ran. Tile state is
delta-encoded against the previous record to keep traces small.

    python tools/oracle_trace.py --games 20 --out traces/run1.jsonl

Output (JSON Lines):
    {"kind":"header", ...}
    {"kind":"init",   "snapshot":{...full replay-log-schema snapshot...}}
    {"kind":"action", "seq":N, "command":{...}, "action_index":K,
     "action_taken":{"action_type":"MoveAction","PlayerId":1,...},
     "turn":T, "active_player_id":P, "players":[...], "map_delta":[...tiles...]}
"""
import argparse
import random
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from polyheadless.game import Engine, NATURE_PLAYER_ID, _arr_ptr
from polyheadless.oracle import Oracle
from polyheadless.runtime import Il2CppError, i32, u8, ret_i32, ret_obj

ap = argparse.ArgumentParser()
ap.add_argument("--games", type=int, default=5)
ap.add_argument("--seed", type=int, default=20000)
ap.add_argument("--opponents", type=int, default=1)
ap.add_argument("--map-size", type=int, default=11)
ap.add_argument("--game-mode", type=int, default=1)
ap.add_argument("--map-preset", type=int, default=3,
                help="MapPreset: 1 Dryland, 2 Lakes, 3 Continents, 4 Archipelago, 5 WaterWorld, 6 Pangea")
ap.add_argument("--difficulty", type=int, default=1, help="BotDifficulty: 0 Easy .. 3 Crazy")
ap.add_argument("--tribes", default=None,
                help="comma-separated TribeType ids for players 1..N (default: engine spread)")
ap.add_argument("--all-tribes", action="store_true",
                help="16-player match with every tribe (TribeType 2..17); implies --opponents 15")
ap.add_argument("--max-turns", type=int, default=30)
ap.add_argument("--turn-limit", type=int, default=None,
                help="override the mode's turn limit (e.g. 100 for a long Perfection game)")
ap.add_argument("--score-limit", type=int, default=None, help="override the mode's score limit (Glory)")
ap.add_argument("--human-players", type=int, default=1,
                help="players flagged human (AI-driven anyway); the engine ends a match once no human is alive, "
                     "so use the player count for games that outlive player 1")
ap.add_argument("--game-version", type=int, default=None,
                help="target an older ruleset (e.g. 120); the engine keeps every branch")
ap.add_argument("--policy", choices=("ai", "random", "mixed"), default="ai",
                help="who chooses commands: the shipped AI, uniformly random legal commands "
                     "(the client's own enumeration, triggers included), or per game a random mix of the two per player")
ap.add_argument("--hidden", action="store_true",
                help="schema 2.5: a full scheduler snapshot at init (settings, rules, tasks, triggers) and, before "
                     "every command, a 'hidden' record with the state deltas leave out (tasks, messages, pending "
                     "triggers, command counter), for forward-simulator checks (polysharp replay --forward)")
ap.add_argument("--out", default="traces/oracle.jsonl")
ap.add_argument("--drop-noop", action=argparse.BooleanOptionalAction, default=True,
                help="omit actions with no observable state change")
ap.add_argument("--fast", action=argparse.BooleanOptionalAction, default=True,
                help="skip tile scans for action types that never change tiles "
                     "(EnableTaskAction: nothing; score/currency/research: players only)")
ap.add_argument("--verify-fast", action="store_true",
                help="scan tiles after every action anyway and report any action "
                     "the fast path would have mis-recorded")
ap.add_argument("--lists", action=argparse.BooleanOptionalAction, default=True,
                help="include explored_by / tile_effects (cheap raw reads)")
ap.add_argument("--directions", action="store_true",
                help="record each unit's facing (GridDirection), which centipede eating depends on")
a = ap.parse_args()
if a.all_tribes:
    a.tribes = ",".join(str(t) for t in range(2, 18))
    a.opponents = 15
tribe_list = [int(t) for t in a.tribes.split(",")] if a.tribes else None

# Engine() chdir()s into the game directory, so pin the output path first.
a.out = os.path.abspath(a.out)
os.makedirs(os.path.dirname(a.out), exist_ok=True)
eng = Engine()
orc = Oracle(eng)
orc.include_lists = a.lists
orc.include_direction = a.directions or a.hidden

rt = eng.rt
t0 = time.time()
# Fast path, justified by every schema-2 corpus (70k recorded actions, >1M raw):
# EnableTaskAction was never recorded (never changes anything), and these
# types never produced a tile delta. --verify-fast re-checks this.
def installed_build():
    """The game build that records this trace (version.txt in the game folder), e.g. '2.18.0.16751'."""
    import os
    from polyheadless.runtime import GAME_DIR
    try:
        return open(os.path.join(GAME_DIR, "version.txt"), encoding="utf-8").read().strip()
    except OSError:
        return None


FAST_KINDS = {
              "IncreaseScoreAction": "players", "DecreaseScoreAction": "players",
              "IncreaseCurrencyAction": "players", "ResearchAction": "players"}
fast_violations = {}
n_actions = n_cmds = n_dropped = 0

with open(a.out, "w", encoding="utf-8") as fh:
    fh.write(json.dumps({
        "kind": "header",
        "game_version": a.game_version or eng.game_version,
        "build": installed_build(),
        "data_version": eng.data_version,
        "games": a.games, "seed0": a.seed, "opponents": a.opponents,
        "map_size": a.map_size, "game_mode": a.game_mode,
        "max_turns": a.max_turns, "map_preset": a.map_preset,
        "turn_limit": a.turn_limit, "score_limit": a.score_limit, "human_players": a.human_players,
        "difficulty": a.difficulty, "tribes": tribe_list,
        "generated_by": "polyheadless.oracle",
        # v2: current_unit_id on every record; unit home/passenger/effects;
        # tile had_route/explored_by/tile_effects; improvement rewards/effects;
        # extra player fields. Id-consuming actions are never dropped.
        "schema": 2.5 if a.hidden else 2.4, "policy": a.policy, "command_records": True, "hidden_records": a.hidden,
    }) + "\n")

    for g in range(a.games):
        seed = a.seed + g
        m = eng.new_match(opponents=a.opponents, map_size=a.map_size,
                          seed=seed, game_mode=a.game_mode,
                          map_preset=a.map_preset, difficulty=a.difficulty,
                          tribes=tribe_list, game_version=a.game_version,
                          turn_limit=a.turn_limit, score_limit=a.score_limit,
                          human_players=a.human_players)
        ok, err = m.start()
        if not ok:
            print("game %d: start failed: %s" % (g, err))
            continue

        orc.include_scheduler = a.hidden          # settings, rules, tasks and triggers in the init snapshot
        snap = orc.snapshot(m, sequence=0)
        orc.include_scheduler = False
        snap["game_index"] = g
        fh.write(json.dumps({"kind": "init", "game": g, "seed": seed,
                             "snapshot": snap}) + "\n")
        orc.prime_tiles(m, snap["map_grid"])
        prev_players = [snap["players"]]
        prev_uid = [snap["current_unit_id"]]
        prev_turn = [(snap["turn"], snap["active_player_id"])]

        rng = random.Random(seed * 7919 + 17)
        ids = sorted(p_["id"] for p_ in snap["players"] if p_["id"] != NATURE_PLAYER_ID)
        if a.policy == "random":
            random_ids = set(ids)
        elif a.policy == "mixed":
            random_ids = {i for i in ids if rng.random() < 0.5} or {rng.choice(ids)}
        else:
            random_ids = set()
        seq = 0
        stall = 0
        while not m.is_over and m.turn < a.max_turns:
            p = m.current_player()
            pid = m.player_id(p)
            cmd = None
            if pid != NATURE_PLAYER_ID and pid in random_ids:
                legal = m.legal_commands(p)          # triggers resolve to their own choices
                cmd = rng.choice(legal) if legal else None
            elif pid != NATURE_PLAYER_ID:
                if m.pending_trigger(pid) is not None:
                    cmd = m.trigger_command()
                if cmd is None:
                    cmd = m.ai_move(p) or m.ai_end_command(p)
            if cmd is None:
                cmd = eng.cmd_class("EndTurnCommand").new(u8(pid))

            cmd_dict = orc.command_dict(cmd)
            # Every command is recorded, even one whose actions are all dropped as no-ops, so a
            # replay can re-issue the exact command sequence (needed for random-policy games).
            fh.write(json.dumps({"kind": "command", "game": g, "turn": int(m.turn), "player": int(pid),
                                 "command": cmd_dict}) + chr(10))
            if a.hidden:
                fh.write(json.dumps(dict(orc.hidden(m), kind="hidden", game=g)) + chr(10))
            counters = {"seq": seq}

            def after_action(k, name, fields):
                """Runs once the action has been applied -- snapshot here."""
                fast_kind = FAST_KINDS.get(name) if a.fast else None
                if name == "CommandExecute":
                    fast_kind = None
                if fast_kind == "skip" and not a.verify_fast:
                    counters["dropped"] = counters.get("dropped", 0) + 1
                    return
                post = orc.meta(m)
                if fast_kind == "players" and not a.verify_fast:
                    delta = []
                else:
                    delta = orc.changed_tiles(m)
                    if a.verify_fast and fast_kind and (
                            delta or (fast_kind == "skip" and (
                                post["players"] != prev_players[0]
                                or post["current_unit_id"] != prev_uid[0]))):
                        fast_violations[name] = fast_violations.get(name, 0) + 1
                # Actions that change nothing observable (EnableTaskAction and
                # friends are ~half the stream) are dropped: a port that never
                # runs them cannot diverge because of them.
                # ...but an action that only advanced CurrentUnitId (e.g. a
                # temporary explorer that spawned and vanished) is NOT a no-op:
                # dropping it is what made v1 unit ids unreproducible.
                # Likewise an EndTurn that only passes play on (nature's) changes
                # turn/active player and must be kept (schema 2.1).
                turn_key = (post["turn"], post["active_player_id"])
                if (a.drop_noop and not delta and post["players"] == prev_players[0]
                        and post["current_unit_id"] == prev_uid[0]
                        and turn_key == prev_turn[0]):
                    counters["dropped"] = counters.get("dropped", 0) + 1
                    return
                prev_players[0] = post["players"]
                prev_uid[0] = post["current_unit_id"]
                prev_turn[0] = turn_key
                counters["seq"] += 1
                fh.write(json.dumps({
                    "kind": "action", "game": g, "seq": counters["seq"],
                    "command": cmd_dict, "action_index": k,
                    "action_taken": orc.action_dict(name, fields),
                    "turn": post["turn"],
                    "active_player_id": post["active_player_id"],
                    "phase": post["phase"],
                    "current_unit_id": post["current_unit_id"],
                    "players": post["players"],
                    "map_delta": delta,
                }) + "\n")

            try:
                ok, err, names = orc.step_command(
                    m, cmd, after=after_action,
                    # schema 2.2: state changed by the command's own Execute()
                    # is recorded as a pseudo-action "CommandExecute" (k = -1)
                    after_execute=lambda: after_action(-1, "CommandExecute", {"PlayerId": cmd_dict.get("PlayerId")}))
            except Il2CppError as ex:
                # An engine exception mid-command leaves the state half-applied;
                # record it and stop this game rather than trace garbage.
                fh.write(json.dumps({"kind": "error", "game": g, "seq": counters["seq"],
                                     "turn": int(m.turn), "command": cmd_dict,
                                     "error": str(ex)[:2000]}) + "\n")
                print("game %d: engine exception at turn %d: %s" % (g, m.turn, str(ex)[:200]))
                break
            seq = counters["seq"]
            if not ok:
                stall += 1
                if stall > 20:
                    break
                m.end_turn(pid)
                continue
            stall = 0
            n_cmds += 1
            n_actions += len(names)
            n_dropped += counters.pop("dropped", 0)

        winner = m.player_id(m.winner()) if m.is_over else None
        if a.hidden:      # the state after the last command, for the forward check of that command
            fh.write(json.dumps(dict(orc.hidden(m), kind="hidden", game=g, final=True)) + chr(10))
        fh.write(json.dumps({"kind": "end", "game": g, "turn": int(m.turn),
                             "is_over": bool(m.is_over), "winner": winner,
                             "records": seq}) + "\n")
        fh.flush()
        print("game %d seed %d: turn=%d actions=%d over=%s winner=%s"
              % (g, seed, m.turn, seq, m.is_over, winner), flush=True)

if a.verify_fast:
    print("fast-path violations:", fast_violations or "none")
dt = time.time() - t0
size = os.path.getsize(a.out)
print("\n%d commands, %d actions (%d no-op dropped) in %.1fs -> %.0f actions/sec"
      % (n_cmds, n_actions, n_dropped, dt, n_actions / max(dt, 1e-9)))
print("wrote %s (%.1f MB, %.0f bytes/action)"
      % (a.out, size / 1e6, size / max(n_actions, 1)))
