"""Print each route update of one game: trigger, added/removed tiles, map."""
import sys
from routelib import iter_updates, draw

path, game_want, limit = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
n = 0
for game, r, tiles, before, W, H in iter_updates(path):
    if game != game_want:
        continue
    now = {k for k, v in tiles.items() if v["water_route"]}
    was = {k for k, v in before.items() if v}
    cmd = r["command"]
    print("seq", r["seq"], "pid", r["action_taken"]["PlayerId"], cmd["action_type"], cmd.get("Coordinates"),
          cmd.get("Type"), "added", sorted(now - was), "removed", sorted(was - now),
          "newRoutePathTiles", r["action_taken"].get("newRoutePathTiles"))
    draw(tiles, W, H, now ^ was)
    n += 1
    if n >= limit:
        break
