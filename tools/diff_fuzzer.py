"""
Differential fuzzer: live Polytopia engine (oracle) vs. the Python port.

Replays an action-level oracle trace through the port one ActionBase at a time
and compares the resulting world against ground truth after *every* action.

Unlike a replay-parity test that stops at the first desync, this resyncs the
port from ground truth whenever it diverges, so a single run measures a
per-action-type error rate across the whole trace instead of reporting one
failure and stopping.

    python tools/oracle_trace.py --games 10 --out traces/run.jsonl
    python tools/diff_fuzzer.py --trace traces/run.jsonl \
        --port "PATH/TO/YOUR/PORT"

Outcomes per action:
    ok             port matched ground truth on every compared field
    diverged       port ran but produced a different world
    no_module      port has no src/actions/<name>.py
    construct_fail port module exists but the action could not be built
    exec_error     port raised while executing
"""
import argparse
import collections
import importlib
import inspect
import json
import os
import re
import sys
import traceback

# ---- field comparison ------------------------------------------------
TILE_FIELDS = ("owner", "terrain")
UNIT_FIELDS = ("unit_type", "hp", "owner")
IMP_FIELDS = ("type", "level", "growth")
PLAYER_FIELDS = ("stars", "score", "cities", "kills")


def camel_to_snake(name):
    s1 = re.sub("(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub("([a-z0-9])([A-Z])", r"\1_\2", s1).lower()


class Diff(object):
    __slots__ = ("kind", "where", "expected", "got")

    def __init__(self, kind, where, expected, got):
        self.kind, self.where = kind, where
        self.expected, self.got = expected, got

    def as_dict(self):
        return {"kind": self.kind, "where": self.where,
                "expected": self.expected, "got": self.got}

    def __str__(self):
        return "%s @%s expected=%r got=%r" % (
            self.kind, self.where, self.expected, self.got)


class PortAdapter(object):
    """Drives ml_environment/src as the system under test."""

    def __init__(self, port_path):
        self.port_path = os.path.abspath(port_path)
        if self.port_path not in sys.path:
            sys.path.insert(0, self.port_path)
        self.GameState = importlib.import_module("src.core.game_state").GameState
        self.PlayerState = importlib.import_module("src.core.player_state").PlayerState
        self.TileData = importlib.import_module("src.core.tile_data").TileData
        self.UnitState = importlib.import_module("src.core.unit_state").UnitState
        self.ImprovementState = importlib.import_module(
            "src.core.improvement_state").ImprovementState
        self.WorldCoordinates = importlib.import_module(
            "src.core.world_coordinates").WorldCoordinates
        self._action_cache = {}

    # ---- state construction ------------------------------------------
    def build_state(self, snap):
        WC = self.WorldCoordinates
        st = self.GameState(num_players=0, seed=snap["world_seed"])
        st.current_turn = snap["turn"]
        st.players = []
        for p in snap["players"]:
            ps = self.PlayerState(player_id=p["id"])
            ps.stars = p["stars"]
            ps.tech_tree = set(p.get("unlocked_technologies", []))
            sp = p.get("start_pos")
            if sp:
                ps.capital_pos = WC(sp["x"], sp["y"])
            st.players.append(ps)
        st.map.tiles = []
        for t in snap["map_grid"]:
            st.map.tiles.append(self._make_tile(t, st))
        return st

    def _make_tile(self, t, st):
        WC = self.WorldCoordinates
        tile = self.TileData()
        tile.coords = WC(t["x"], t["y"])
        tile.terrain = t["terrain"]
        tile.owner_id = t["owner"]
        tile.climate = t.get("climate", 0)
        tile.altitude = t.get("altitude", 0)
        tile.has_road_flag = bool(t.get("road"))
        tile.has_water_route = bool(t.get("water_route"))
        rc = t.get("ruling_city")
        tile.ruling_city = WC(rc["x"], rc["y"]) if rc else None
        imp = t.get("improvement_details")
        if imp:
            istate = self.ImprovementState(imp["type"])
            istate.level = imp["level"] if imp["level"] > 0 else 1
            istate.growth = imp.get("growth", 0)
            for attr, key in (("production", "production"),
                              ("border_size", "border_size"),
                              ("founder", "founder"), ("owner", "owner")):
                if hasattr(istate, attr) and key in imp:
                    setattr(istate, attr, imp[key])
            tile.improvement_state = istate
            if t.get("capital_of"):
                tile._is_capital = True
                for ps in st.players:
                    if ps.player_id == t["capital_of"]:
                        ps.capital_pos = tile.coords
        u = t.get("unit_details")
        if u:
            # oracle hp is RAW (full = 100); the port stores DISPLAY (full = 10)
            disp = max(1, int(u["hp"]) // 10)
            us = self.UnitState(owner_id=u["owner"], unit_type=u["unit_type"],
                                position=tile.coords, max_health=disp,
                                unit_id=u["unit_id_native"])
            us.health = disp
            us.current_health = disp
            for attr, key in (("moved", "moved"), ("attacked", "attacked"),
                              ("promotion_level", "promotion_level")):
                if hasattr(us, attr) and key in u:
                    setattr(us, attr, u[key])
            tile.unit_state = us
        return tile

    def sync_players(self, st, players):
        for p in players:
            for ps in st.players:
                if ps.player_id == p["id"]:
                    ps.stars = p["stars"]
                    ps.tech_tree = set(p.get("unlocked_technologies", []))
                    break

    # ---- action construction -----------------------------------------
    def action_class(self, action_type):
        if action_type in self._action_cache:
            return self._action_cache[action_type]
        mod_name = "src.actions." + camel_to_snake(action_type)
        try:
            mod = importlib.import_module(mod_name)
            cls = getattr(mod, action_type)
        except Exception:
            cls = None
        self._action_cache[action_type] = cls
        return cls

    def make_action(self, taken):
        """Oracle action fields -> a constructed port Action, or (None, reason)."""
        cls = self.action_class(taken["action_type"])
        if cls is None:
            return None, "no_module"
        WC = self.WorldCoordinates
        sig = inspect.signature(cls.__init__)
        params = set(sig.parameters.keys())
        kw = {}
        leftover_coords = []

        def put(names, value):
            for n in names:
                if n in params and n not in kw:
                    kw[n] = value
                    return True
            return False

        def put_coord(names_pos, names_xy, val):
            c = WC(val["x"], val["y"])
            put(names_pos, c)
            if names_xy:
                put((names_xy[0],), val["x"])
                put((names_xy[1],), val["y"])

        for key, val in taken.items():
            if key in ("action_type", "player_id_native"):
                continue
            # engine-internal bookkeeping the port does not model
            if key in ("subActions", "Delay", "ShouldAnimate",
                       "trainActionAborted"):
                continue
            snake = camel_to_snake(key)
            if key == "PlayerId":
                continue                                   # forced below
            if isinstance(val, dict) and "x" in val:
                if val["x"] < 0 or val["y"] < 0:           # NULL_COORDINATES
                    continue
                if key in ("From", "Origin", "Source", "PreviousHomeTown"):
                    if not put_coord(("origin_pos", "from_pos", "start_pos",
                                      "source_pos", snake), ("x", "y"), val):
                        leftover_coords.append(val)
                elif key in ("To", "Target"):
                    if not put_coord(("target_pos", snake),
                                     ("target_x", "target_y"), val):
                        leftover_coords.append(val)
                else:   # Coordinates, Position, CityPosition, ...
                    put_coord(("target_pos", "pos", "city_pos", "coordinates",
                               snake), ("x", "y"), val)
                    put(("city_x",), val["x"])
                    put(("city_y",), val["y"])
                continue
            if key == "Path" and isinstance(val, list) and val:
                if isinstance(val[0], dict) and "x" in val[0]:
                    # MoveAction.Path is stored DESTINATION-FIRST: Path[0] is
                    # where the unit ends up, Path[-1] is where it started.
                    dest, src = val[0], val[-1]
                    put(("origin_pos", "from_pos", "start_pos"),
                        WC(src["x"], src["y"]))
                    put(("target_pos",), WC(dest["x"], dest["y"]))
                    put(("target_x",), dest["x"])
                    put(("target_y",), dest["y"])
                    put(("path",), [WC(c["x"], c["y"]) for c in reversed(val)])
                continue
            if key == "UnitId":
                put(("unit_id",), val)
                continue
            if key == "Type":
                # oracle emits the symbolic enum name here; the port's data
                # tables are keyed by name, not by the numeric value
                put(("unit_type", "improvement_type", "tech_id", "type_id"), val)
                continue
            if key == "Reward":
                put(("reward", "reward_name"), val)
                continue
            if key.endswith("_Native"):
                base = camel_to_snake(key[:-len("_Native")])
                put((base + "_id", base + "_seed", base + "_native", base), val)
                continue
            put((key, snake, key.lower()), val)

        # second pass: an unconsumed coordinate fills any coord-ish param left
        for val in leftover_coords:
            put_coord(("target_pos", "origin_pos", "pos", "city_pos"),
                      ("x", "y"), val)

        if "player_id" in params:
            kw["player_id"] = (taken.get("player_id_native")
                               or taken.get("PlayerId") or 0)

        # Fill required params the oracle has no field for, rather than failing
        # to construct -- the point is to test the port's RULES, not our mapping.
        defaulted = []
        for pname, p in sig.parameters.items():
            if pname == "self" or pname in kw:
                continue
            if p.default is not inspect.Parameter.empty:
                continue
            ann = p.annotation
            kw[pname] = 0 if ann is int else (1 if pname == "amount" else None)
            defaulted.append(pname)
        try:
            return cls(**kw), ("defaulted:" + ",".join(defaulted)
                               if defaulted else None)
        except Exception as e:
            return None, "construct_fail:%s:%s" % (type(e).__name__, e)

    def execute(self, st, action):
        action.execute(st)


# ---- comparison ------------------------------------------------------
def compare(port_state, expected_tiles, expected_players, limit=12):
    diffs = []
    for key, t in expected_tiles.items():
        x, y = key
        pt = port_state.map.try_get_tile(x, y)
        if pt is None:
            diffs.append(Diff("tile_missing", "%d,%d" % (x, y), "tile", None))
            continue
        if pt.owner_id != t["owner"]:
            diffs.append(Diff("tile_owner", "%d,%d" % (x, y), t["owner"], pt.owner_id))
        if pt.terrain != t["terrain"]:
            diffs.append(Diff("tile_terrain", "%d,%d" % (x, y), t["terrain"], pt.terrain))

        exp_u, got_u = t.get("unit_details"), pt.unit_state
        if bool(exp_u) != bool(got_u):
            diffs.append(Diff("unit_missing" if exp_u else "unit_extra",
                              "%d,%d" % (x, y),
                              exp_u.get("unit_type") if exp_u else None,
                              getattr(got_u, "unit_type", None)))
        elif exp_u and got_u:
            if got_u.unit_type != exp_u["unit_type"]:
                diffs.append(Diff("unit_type", "%d,%d" % (x, y),
                                  exp_u["unit_type"], got_u.unit_type))
            got_hp = getattr(got_u, "current_health", None)
            if got_hp is not None and got_hp * 10 != exp_u["hp"]:
                diffs.append(Diff("unit_hp", "%d,%d" % (x, y),
                                  exp_u["hp"], got_hp * 10))
            if getattr(got_u, "owner", None) != exp_u["owner"]:
                diffs.append(Diff("unit_owner", "%d,%d" % (x, y),
                                  exp_u["owner"], getattr(got_u, "owner", None)))

        exp_i, got_i = t.get("improvement_details"), pt.improvement_state
        if bool(exp_i) != bool(got_i):
            diffs.append(Diff("improvement_missing" if exp_i else "improvement_extra",
                              "%d,%d" % (x, y),
                              exp_i.get("type") if exp_i else None,
                              getattr(got_i, "type_id", None)))
        elif exp_i and got_i:
            if getattr(got_i, "type_id", None) != exp_i["type"]:
                diffs.append(Diff("improvement_type", "%d,%d" % (x, y),
                                  exp_i["type"], getattr(got_i, "type_id", None)))
            elif exp_i["type"] == 1:
                if exp_i["level"] and got_i.level != exp_i["level"]:
                    diffs.append(Diff("city_level", "%d,%d" % (x, y),
                                      exp_i["level"], got_i.level))
                if getattr(got_i, "growth", None) != exp_i.get("growth"):
                    diffs.append(Diff("city_growth", "%d,%d" % (x, y),
                                      exp_i.get("growth"),
                                      getattr(got_i, "growth", None)))
        if len(diffs) >= limit:
            return diffs

    by_id = {p.player_id: p for p in port_state.players}
    for p in expected_players:
        pp = by_id.get(p["id"])
        if pp is None:
            diffs.append(Diff("player_missing", str(p["id"]), p["id"], None))
            continue
        if getattr(pp, "stars", None) != p["stars"]:
            diffs.append(Diff("player_stars", str(p["id"]), p["stars"],
                              getattr(pp, "stars", None)))
    return diffs[:limit]


# ---- main ------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trace", required=True)
    ap.add_argument("--port", required=True,
                    help="path to ml_environment (the directory containing src/)")
    ap.add_argument("--report", default="reports/diff_report.json")
    ap.add_argument("--max-actions", type=int, default=0)
    ap.add_argument("--examples", type=int, default=2,
                    help="worked examples to keep per (action, diff kind)")
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()

    a.trace = os.path.abspath(a.trace)
    a.report = os.path.abspath(a.report)
    os.makedirs(os.path.dirname(a.report), exist_ok=True)

    port = PortAdapter(a.port)
    outcomes = collections.Counter()
    per_action = collections.defaultdict(collections.Counter)
    kinds = collections.defaultdict(collections.Counter)
    examples = collections.defaultdict(list)
    reasons = collections.defaultdict(collections.Counter)

    st = None
    expected = {}
    header = None
    n = 0
    resyncs = 0

    with open(a.trace, encoding="utf-8") as fh:
        for line in fh:
            rec = json.loads(line)
            kind = rec.get("kind")
            if kind == "header":
                header = rec
                continue
            if kind == "init":
                snap = rec["snapshot"]
                expected = {(t["x"], t["y"]): t for t in snap["map_grid"]}
                st = port.build_state(snap)
                continue
            if kind != "action" or st is None:
                continue

            for t in rec["map_delta"]:
                expected[(t["x"], t["y"])] = t

            taken = rec["action_taken"]
            atype = taken["action_type"]
            n += 1
            if a.max_actions and n > a.max_actions:
                break

            action, reason = port.make_action(taken)
            if reason:
                reasons[atype][reason.split(":")[0] if action else reason] += 1
            if action is None:
                bucket = "no_module" if reason == "no_module" else "construct_fail"
                outcomes[bucket] += 1
                per_action[atype][bucket] += 1
                port.sync_players(st, rec["players"])
                continue

            try:
                port.execute(st, action)
            except Exception as e:
                outcomes["exec_error"] += 1
                per_action[atype]["exec_error"] += 1
                reasons[atype]["exec:%s: %s" % (type(e).__name__,
                                                str(e)[:90])] += 1
                if a.verbose:
                    traceback.print_exc()
                st = resync(port, st, expected, rec)
                resyncs += 1
                continue

            diffs = compare(st, expected, rec["players"])
            if diffs:
                outcomes["diverged"] += 1
                per_action[atype]["diverged"] += 1
                for d in diffs:
                    kinds[atype][d.kind] += 1
                key = (atype, diffs[0].kind)
                if len(examples[key]) < a.examples:
                    examples[key].append({
                        "seq": rec["seq"], "game": rec["game"],
                        "turn": rec["turn"],
                        "action": {k: v for k, v in taken.items()
                                   if k != "action_type"},
                        "diffs": [d.as_dict() for d in diffs[:5]],
                    })
                st = resync(port, st, expected, rec)
                resyncs += 1
            else:
                outcomes["ok"] += 1
                per_action[atype]["ok"] += 1
                port.sync_players(st, rec["players"])

    report(header, outcomes, per_action, kinds, examples, reasons, n, resyncs,
           a.report)


def resync(port, st, expected, rec):
    """Restore ground truth so the next action is judged from a correct world."""
    snap = {
        "world_seed": getattr(st, "seed", 0) or 0,
        "turn": rec["turn"],
        "players": rec["players"],
        "map_grid": list(expected.values()),
    }
    return port.build_state(snap)


def report(header, outcomes, per_action, kinds, examples, reasons, n, resyncs,
           path):
    total = max(n, 1)
    print("=" * 78)
    print("DIFFERENTIAL FUZZ REPORT")
    if header:
        print("oracle: game_version=%s data=v%s  %s games, mode=%s, %s turns"
              % (header.get("game_version"), header.get("data_version"),
                 header.get("games"), header.get("game_mode"),
                 header.get("max_turns")))
    print("=" * 78)
    print("actions replayed : %d   (resyncs: %d)" % (n, resyncs))
    for k in ("ok", "diverged", "exec_error", "construct_fail", "no_module"):
        print("  %-15s %6d  %5.1f%%" % (k, outcomes[k], 100.0 * outcomes[k] / total))

    print("\nper action type (worst first):")
    print("  %-28s %6s %6s %6s %6s %6s %6s  %s"
          % ("action", "n", "ok", "diverg", "err", "cfail", "nomod",
             "top diff kinds"))
    rows = []
    for atype, c in per_action.items():
        tot = sum(c.values())
        bad = tot - c["ok"]
        rows.append((bad, tot, atype, c))
    for bad, tot, atype, c in sorted(rows, reverse=True):
        top = ", ".join("%s×%d" % (k, v) for k, v in kinds[atype].most_common(3))
        print("  %-28s %6d %6d %6d %6d %6d %6d  %s"
              % (atype, tot, c["ok"], c["diverged"], c["exec_error"],
                 c["construct_fail"], c["no_module"], top))

    print("\nworked examples (first divergence per action/kind):")
    for (atype, kind), exs in list(examples.items())[:10]:
        e = exs[0]
        print("  %s / %s  (game %s seq %s, turn %s)"
              % (atype, kind, e["game"], e["seq"], e["turn"]))
        print("      action: %s" % json.dumps(e["action"])[:150])
        for d in e["diffs"][:3]:
            print("      %s @%s expected=%r got=%r"
                  % (d["kind"], d["where"], d["expected"], d["got"]))

    out = {
        "header": header,
        "actions_replayed": n, "resyncs": resyncs,
        "outcomes": dict(outcomes),
        "per_action": {k: dict(v) for k, v in per_action.items()},
        "diff_kinds": {k: dict(v) for k, v in kinds.items()},
        "failure_reasons": {k: dict(v) for k, v in reasons.items()},
        "examples": {"%s|%s" % k: v for k, v in examples.items()},
    }
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1)
    print("\nwrote %s" % path)


if __name__ == "__main__":
    main()
