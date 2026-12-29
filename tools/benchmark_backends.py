"""Comparable seeded native AI benchmarks, with and without legal/observation work.

Python uses its existing 15-plane encoder; C# performs its stricter 24-plane fog
encoder. Report that difference instead of treating the encoders as identical.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def python_run(games,ml):
    from polyheadless.game import Engine
    from polyheadless.env import PolytopiaEnv
    eng=Engine()
    env=PolytopiaEnv(engine=eng)
    steps=0
    started=time.perf_counter()
    for game in range(games):
        m=eng.new_match(seed=80000+game,map_size=11,game_mode=1,tribes=[4,5])
        ok,error=m.start()
        if not ok: raise RuntimeError(error)
        while not m.is_over:
            if ml and m.player_id(m.current_player())!=255:
                m.legal_commands()                       # timed: the agent needs the list
                env.m=m;env.agent_pid=m.player_id(m.current_player())
                env.observe()
            _,ok,error=m.step_ai()
            if not ok: raise RuntimeError(error)
            steps+=1
    elapsed=time.perf_counter()-started
    return dict(backend="native-python",games=games,steps=steps,ml=ml,seconds=elapsed,moves_per_second=steps/elapsed)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--games",type=int,default=20)
    ap.add_argument("--python-child",action="store_true")
    ap.add_argument("--ml",action="store_true")
    a=ap.parse_args()
    if a.python_child:
        print(json.dumps(python_run(a.games,a.ml)));return
    runs=[]
    for ml in (False,True):
        for backend in ("native-csharp","native-python"):
            cmd=(["dotnet",str(ROOT/"polysharp/src/Polysharp.Cli/bin/Release/net9.0/polysharp.dll"),"native-benchmark",str(a.games)]+(["ml"] if ml else [])) if backend=="native-csharp" else [sys.executable,__file__,"--python-child","--games",str(a.games)]+(["--ml"] if ml else [])
            result=subprocess.run(cmd,cwd=ROOT,text=True,capture_output=True,check=True)
            run=json.loads(result.stdout);runs.append(run)
            print(json.dumps(run),flush=True)
    report={"target":{"game_version":123,"data_version":28},"configuration":{"size":11,"tribes":[4,5],"mode":1,"difficulty":1,"first_seed":80000},
        "scope":"Warm runtime; map creation, full native AI decisions and commands included. ML adds legal enumeration and observations every non-nature command; C# 24 fog-aware planes, Python legacy 15 planes. Startup, IPC and policy inference excluded.","runs":runs}
    (ROOT/"reports/backend_benchmarks.json").write_text(json.dumps(report,indent=2))


if __name__=="__main__":main()
