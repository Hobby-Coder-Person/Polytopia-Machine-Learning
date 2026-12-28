"""Shared helpers for calibrating UpdateRoutesAction against oracle traces."""
import json

ROUTE_TERRAIN = {1, 2, 7}   # water, ocean, wetland (gamedata port.routes)
CITY, PORT = 1, 8


def imp(t):
    return (t.get("improvement_details") or {}).get("type")


def iter_updates(path):
    """Yield (game, record, tiles_after, route_before, W, H) per UpdateRoutesAction."""
    tiles = {}
    for line in open(path):
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            break
        if r["kind"] == "init":
            tiles = {(t["x"], t["y"]): t for t in r["snapshot"]["map_grid"]}
            W, H = r["snapshot"]["map_width"], r["snapshot"]["map_height"]
            game = r["game"]
            continue
        if r["kind"] != "action":
            continue
        before = {k: v["water_route"] for k, v in tiles.items()}
        for d in r["map_delta"]:
            tiles[(d["x"], d["y"])] = d
        if r["action_taken"]["action_type"] == "UpdateRoutesAction":
            yield game, r, tiles, before, W, H


def neighbours(x, y, W, H):
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            if dx or dy:
                nx, ny = x + dx, y + dy
                if 0 <= nx < W and 0 <= ny < H:
                    yield nx, ny


def draw(tiles, W, H, mark=()):
    """C city, P port, ~ water/wetland, O ocean, . land; lowercase/r/R = route; * = marked."""
    for y in range(H):
        row = []
        for x in range(W):
            t = tiles[(x, y)]
            i = imp(t)
            ch = {CITY: 'C', PORT: 'P'}.get(i, '~' if t["terrain"] in (1, 7) else ('O' if t["terrain"] == 2 else '.'))
            if t["water_route"]:
                ch = ch.lower() if ch in 'CP' else ('r' if ch in '~O' else 'R')
            ch = ('*' if (x, y) in mark else ' ') + ch
            row.append(ch + str(t["owner"] if t["owner"] < 10 else 'N'))
        print('   ' + ' '.join(row))
