"""Extract empirical pre->post state transitions per action type from an oracle trace.

This is the behavioral spec for the C# engine's action executors: for each
action type it shows what the real engine actually changed, derived from the
recorded map_delta / players / turn fields.

Usage: python tools/calibrate_csharp.py [trace] [action_type ...]
"""
import json
import sys
import collections


def load(trace_path):
    header = None
    inits = {}
    actions = collections.defaultdict(list)
    with open(trace_path) as f:
        for line in f:
            r = json.loads(line)
            if r["kind"] == "header":
                header = r
            elif r["kind"] == "init":
                inits[r["game"]] = r["snapshot"]
            elif r["kind"] == "action":
                actions[r["game"]].append(r)
    return header, inits, actions


class World:
    def __init__(self, snap):
        self.seq = snap["sequence"]
        self.turn = snap["turn"]
        self.active = snap["active_player_id"]
        self.phase = snap["phase"]
        self.players = {p["id"]: json.loads(json.dumps(p)) for p in snap["players"]}
        self.tiles = {}
        for t in snap["map_grid"]:
            self.tiles[(t["x"], t["y"])] = json.loads(json.dumps(t))

    def apply_delta(self, delta, players, turn, active, phase, seq):
        for t in delta:
            cur = self.tiles.setdefault((t["x"], t["y"]), {"x": t["x"], "y": t["y"]})
            cur.update(t)
        for p in players:
            self.players[p["id"]] = json.loads(json.dumps(p))
        self.turn, self.active, self.phase, self.seq = turn, active, phase, seq

    def unit_at(self, x, y):
        return self.tiles.get((x, y), {}).get("unit_details")


def describe_unit(u):
    if not u:
        return "None"
    return f"id={u['unit_id_native']} own={u['owner']} type={u['unit_type']} hp={u['hp']} mv={int(u['moved'])} atk={int(u['attacked'])} pr={u['promotion_level']} vet={int(u['is_veteran'])} xp={u['xp']}"


def describe_tile_key(k):
    return {"terrain": "terrain", "owner": "owner", "road": "road", "water_route": "water_route",
            "resource": "resource", "capital_of": "capital_of", "ruling_city": "ruling_city"}


def tile_changes(pre, post):
    out = []
    if pre is None:
        return ["tile created"]
    for k in ("terrain", "owner", "road", "water_route", "capital_of", "ruling_city", "resource"):
        if pre.get(k) != post.get(k):
            out.append(f"{k}: {pre.get(k)!r}->{post.get(k)!r}")
    pi, po = pre.get("improvement_details"), post.get("improvement_details")
    if pi != po:
        if pi and po:
            d = {k: (pi.get(k), po.get(k)) for k in set(pi) | set(po) if pi.get(k) != po.get(k)}
            out.append(f"impr:{d}")
        elif po:
            out.append(f"impr:new type={po.get('type')} lvl={po.get('level')} prod={po.get('production')} border={po.get('border_size')}")
        else:
            out.append("impr:removed")
    ui, uo = pre.get("unit_details"), post.get("unit_details")
    if ui != uo:
        out.append(f"unit: {describe_unit(ui)} -> {describe_unit(uo)}")
    return out


def player_changes(pre, post):
    out = []
    for k in ("stars", "score", "cities", "kills", "casualties"):
        if pre[k] != post[k]:
            out.append(f"{k}: {pre[k]}->{post[k]}")
    if pre["unlocked_technologies"] != post["unlocked_technologies"]:
        out.append(f"techs: +{set(post['unlocked_technologies']) - set(pre['unlocked_technologies'])}")
    return out


def main():
    trace = sys.argv[1] if len(sys.argv) > 1 else "traces/full_v22.jsonl"
    only = set(sys.argv[2:])
    header, inits, actions = load(trace)
    limits = collections.defaultdict(int)
    LIMIT = 3
    for game in sorted(actions):
        world = World(inits[game])
        for r in actions[game]:
            a = r["action_taken"]
            t = a["action_type"]
            if only and t not in only:
                # still need to apply the delta to keep world current
                world.apply_delta(r.get("map_delta") or [], r["players"], r["turn"], r["active_player_id"], r["phase"], r["seq"])
                continue
            if limits[t] >= LIMIT:
                world.apply_delta(r.get("map_delta") or [], r["players"], r["turn"], r["active_player_id"], r["phase"], r["seq"])
                continue
            limits[t] += 1
            pre_tiles = {k: json.loads(json.dumps(v)) for k, v in world.tiles.items()}
            pre_players = {pid: json.loads(json.dumps(p)) for pid, p in world.players.items()}
            parts = [f"--- {t} game={game} seq={r['seq']} turn={r['turn']} active={r['active_player_id']} player={a.get('PlayerId')}"]
            # apply
            world.apply_delta(r.get("map_delta") or [], r["players"], r["turn"], r["active_player_id"], r["phase"], r["seq"])
            changed = 0
            for tc in r.get("map_delta") or []:
                k = (tc["x"], tc["y"])
                diffs = tile_changes(pre_tiles.get(k), tc)
                if diffs:
                    parts.append(f"  tile {k}: {'; '.join(diffs)}")
                changed += 1
            for pid, p in world.players.items():
                d = player_changes(pre_players[pid], p)
                if d:
                    parts.append(f"  player {pid}: {'; '.join(d)}")
            if r["turn"] != pre_players and False:
                pass
            if t == "EndTurnAction":
                # show flag resets: count units whose moved/attacked flipped
                parts.append(f"  (delta tiles: {changed})")
            print("\n".join(parts))
    print(f"\n[shown up to {LIMIT} samples per type]")


if __name__ == "__main__":
    main()
