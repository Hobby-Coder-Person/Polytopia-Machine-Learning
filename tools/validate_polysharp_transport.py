"""Exercise Python/C# transport, batch stepping, strict errors, saved episodes and vector envs."""
import json
from pathlib import Path
import sys
import time

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from polysharp.client import PolytopiaEnv,Worker  # noqa: E402
from polysharp.gym_env import PolytopiaGymEnv  # noqa: E402
from polysharp.vec_env import AsyncVecPolytopiaEnv,VecPolytopiaEnv  # noqa: E402


def main():
    checks=0
    def check(condition,message):
        nonlocal checks
        checks+=1
        if not condition:raise AssertionError(message)
    with Worker() as worker:
        check(worker.metadata["game_version"]==123,"Engine version")
        check(worker.metadata["protocol"]==2,"Native workers default to binary frames")
        results=worker.batch([dict(op="reset",env=i,seed=85000+i,tribes=[t,4],max_turns=10)
                              for i,t in enumerate((14,15,16,17))])
        for result in results:
            check(result["observation"]["planes"].shape==(24,11,11),"Plane shape")
            check(len(result["action_mask"])==len(result["action_names"])==result["action_count"],"Mask shape")
            check(result["action_features"].shape==(result["action_count"],7),"Feature shape")
            kinds=worker.metadata["action_kinds"]
            check(all(kinds[k]==n for k,n in zip(result["action_features"][:,0],result["action_names"]) if k>=0),"Feature kinds")
        commands=[]
        for i in range(4):
            commands=worker.request(op="commands",env=i)["actions"]
            check(len(commands)==results[i]["action_count"],"Command bytes cover the legal list")
        before=worker.request(op="save",env=0)["state"]
        for invalid in (-1,1000000):
            try:worker.request(op="step",env=0,action=invalid)
            except ValueError:pass
            else:raise AssertionError("Invalid action accepted")
            check(worker.request(op="save",env=0)["state"]==before,"Invalid action mutated state")
        started=time.perf_counter();steps=0
        while True:
            requests=[];indices=[]
            for i,result in enumerate(results):
                if result["terminated"] or result["truncated"]:continue
                names=result["action_names"]
                # End-turn policy includes native opponent gameplay and forced rewards.
                action=names.index("EndTurnCommand") if "EndTurnCommand" in names else 0
                requests.append(dict(op="step",env=i,action=action));indices.append(i)
            if not requests:break
            for i,result in zip(indices,worker.batch(requests)):
                results[i]=result;steps+=1
                check(result["observation"]["planes"].shape==(24,11,11),"Batch result shape")
        elapsed=time.perf_counter()-started
        for result in results:check(result["terminated"] or result["truncated"],"Batch reached episode boundary")
        env=PolytopiaEnv(worker=worker,env_id=20,tribes=[4,5],max_turns=5)
        obs,info=env.reset(seed=1234);check(obs["planes"].shape==(24,11,11),"Gym reset")
        saved=env.save();names=info["action_names"]
        env.step(names.index("EndTurnCommand"));obs,info=env.load(saved)
        check(info["turn"]==0,"Loaded turn")
        check(env.save()==env.save(),"Saved state stable")
        timings=env.timings();check(timings["agent_commands"]>=1 and timings["legal_seconds"]>0,"Stage timings")
        env.close()
        # Auto-reset returns the finished episode and the next one in one exchange.
        worker.request(op="reset",env=30,seed=5,tribes=[4,5],max_turns=1)
        reply=worker.request(op="step",env=30,action=0,reset_seed=6)
        while "final" not in reply:
            reply=worker.request(op="step",env=30,action=reply["action_count"]-1,reset_seed=6)
        check(reply["final"]["truncated"] and reply["reset"]["turn"]<=1 and reply["reset"]["action_count"]>0,"Auto-reset")
    # The JSON protocol stays available and agrees with binary frames.
    with Worker(binary=False) as json_worker,Worker() as binary_worker:
        check(json_worker.metadata["protocol"]==1,"JSON protocol")
        a=json_worker.request(op="reset",env=0,seed=4321,tribes=[6,7],explored_actions_only=True)
        b=binary_worker.request(op="reset",env=0,seed=4321,tribes=[6,7])
        check(np.array_equal(a["observation"]["planes"],b["observation"]["planes"]),"Protocols agree on observations")
        check(np.array_equal(a["action_features"],b["action_features"]),"Protocols agree on action features")
        check(len(a["actions"])==a["action_count"],"JSON protocol keeps command bytes")
    settings=dict(size=11,tribes=[4,5],max_turns=3)
    with VecPolytopiaEnv(6,3,seed=100,**settings) as vec:
        obs,infos=vec.reset()
        check(obs["planes"].shape==(6,24,11,11) and obs["action_mask"].shape[0]==6,"Vector batch shape")
        finished=0
        for _ in range(400):
            counts=obs["action_mask"].sum(1)
            check((counts>0).all(),"Every vector env offers actions after auto-reset")
            obs,rewards,terminated,truncated,infos=vec.step(counts-1)
            for done,info in zip(terminated|truncated,infos):
                if done:
                    finished+=1
                    check("final_observation" in info and info["final_info"]["action_count"]==0,"Final observation on auto-reset")
            if finished>=6:break
        check(finished>=6,"Vector envs finished episodes")
    with AsyncVecPolytopiaEnv(8,4,batch_size=4,seed=200,agents=[1,2],human_players=2,**settings) as pool:
        pool.async_reset();seen=set();async_steps=0
        obs,rewards,terminated,truncated,infos,ids=pool.recv()
        while async_steps<300:
            check(len(ids)==4 and obs["planes"].shape[0]==4,"Async batch size")
            check(all(info["agent"] in (1,2) for info in infos),"Self-play actors")
            seen.update(int(i) for i in ids)
            pool.send(obs["action_mask"].sum(1)-1,ids)
            obs,rewards,terminated,truncated,infos,ids=pool.recv();async_steps+=4
        check(seen==set(range(8)),"Async pool serves every environment")
    gym_env=PolytopiaGymEnv(max_actions=256,tribes=[4,5],max_turns=3)
    obs,info=gym_env.reset(seed=9)
    check(gym_env.observation_space.contains(obs),"Gymnasium observation space")
    check(gym_env.action_masks().sum()==info["action_count"],"Gymnasium mask")
    obs,reward,terminated,truncated,info=gym_env.step(int(np.flatnonzero(gym_env.action_masks())[-1]))
    check(gym_env.observation_space.contains(obs),"Gymnasium step observation")
    gym_env.close()
    report=dict(passed=True,checks=checks,batch_environments=4,agent_steps=steps,seconds=elapsed,
                agent_steps_per_second=steps/elapsed,policy="EndTurn/first forced choice; includes IPC, decoding, observations, legal sets and native opponents. Truncated at ten turns.",
                scope="Binary and JSON protocols, command bytes, invalid actions, save/load, timings, auto-reset, sync and async vector envs, self-play and the Gymnasium adapter.")
    (ROOT/"reports/native_transport_validation.json").write_text(json.dumps(report,indent=2))
    print(json.dumps(report))


if __name__=="__main__":main()
