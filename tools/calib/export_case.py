"""Export the observed state immediately before a trace action."""
import argparse
import json
from pathlib import Path
from parity_cases import records

ap = argparse.ArgumentParser(description=__doc__)
ap.add_argument("trace", type=Path)
ap.add_argument("seq", type=int)
ap.add_argument("out", type=Path)
ap.add_argument("--game", type=int, default=0)
a = ap.parse_args()
for record, tiles, players, initial in records(a.trace):
    if record["seq"] == a.seq and record.get("game", 0) == a.game:
        snapshot = {**initial, "map_grid": list(tiles.values()), "players": list(players.values())}
        a.out.write_text(json.dumps(snapshot))
        break
else:
    raise SystemExit("trace action not found")
