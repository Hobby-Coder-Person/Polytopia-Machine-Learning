import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from polyheadless.game import Engine
from polyheadless.runtime import ret_i32, ret_bool, ret_obj
eng = Engine(); rt = eng.rt
for mode, name in {1:"Perfection",2:"Domination",3:"Glory",4:"Might",6:"Sandbox"}.items():
    m = eng.new_match(opponents=1, map_size=11, seed=31337, game_mode=mode)
    st = ret_obj(rt, m.state.call("get_Settings"))
    r = st.get_obj("rules")
    if not r:
        print("%-11s rules=None" % name); continue
    print("%-11s TurnLimit=%-6d ScoreLimit=%-8d WinByCapital=%-5s WinByExtermination=%s" % (
        name, ret_i32(rt, r.call("get_TurnLimit")), ret_i32(rt, r.call("get_ScoreLimit")),
        ret_bool(rt, r.call("get_WinByCapital")), ret_bool(rt, r.call("get_WinByExtermination"))))
