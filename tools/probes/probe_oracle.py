import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from polyheadless.game import Engine
from polyheadless.oracle import Oracle
eng = Engine(); orc = Oracle(eng)
m = eng.new_match(opponents=1, map_size=11, seed=42, game_mode=1)
m.start()
for _ in range(200):
    if m.is_over or m.turn >= 3: break
    m.step_ai()
snap = orc.snapshot(m, sequence=0)
print("snapshot keys:", list(snap.keys()))
print("players[0]:", json.dumps(snap["players"][0]))
t = [t for t in snap["map_grid"] if "unit_details" in t][0]
print("tile w/ unit:", json.dumps(t, indent=1))
print()
p = m.current_player()
cmd = m.ai_move(p) or m.ai_end_command(p)
print("command:", cmd.cls.name)
print("command_dict:", json.dumps(orc.command_dict(cmd)))
recs = []
def on_action(k, name, fields):
    recs.append((k, name, fields))
ok, err, names = orc.step_command(m, cmd, on_action)
print("ok=%s err=%r actions=%s" % (ok, err, names))
for k, name, f in recs[:4]:
    print("  action %d %-22s %s" % (k, name, json.dumps(f)[:200]))
