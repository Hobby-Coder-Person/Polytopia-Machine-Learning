"""Train a generation on another machine (a GPU over SSH) and bring the result back.

The game engine only runs on Windows, so self-play stays here; the PPO epochs,
about half of every generation on the CPU, can run on a CUDA machine. A job is
a folder of plain files:

  data.npz.z      the generation's decisions (zlib; planes as uint8 when exact, else float16)
  finals.json     per-(game, seat) results, the potential/city leads at the end
  model.pt        the network before training (model.save format)
  optimizer.pt    Adam state (optional)
  teacher.pt      the teacher network (optional)
  job.json        recipe, seed, teacher coefficient

It is copied to ``host`` with scp, ``python -m polylearn.remote JOB`` trains it
there (``serve``), and model.out.pt, optimizer.out.pt and learned.json come back.
The remote side needs this package (``sync`` copies it) and torch with CUDA.

Recipe key ``train_host`` (``user@host``) turns this on for a perpetual run;
``train_python`` names the remote interpreter. Any failure falls back to
training locally, so a sleeping machine never stops a run.
"""
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import time
import zlib

import numpy as np

REMOTE_DIR = 'polytopia_remote'
# Host, user, key and known host come from ~/.ssh/config (an alias such as ``gpu-box`` for the GPU machine).
SSH_OPTS = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=30']


def ssh_args():
    return list(SSH_OPTS)


def ssh(host, command, timeout=3600, capture=True):
    return subprocess.run(['ssh', *ssh_args(), host, command], capture_output=capture, text=True, timeout=timeout)


def scp(sources, target, timeout=3600):
    result = subprocess.run(['scp', '-q', *ssh_args(), *map(str, sources), target], capture_output=True, text=True,
                            timeout=timeout)
    if result.returncode:
        raise RuntimeError(f'scp failed: {result.stderr.strip()}')


def sync(host):
    """Copy the polylearn and polysharp packages (Python files only) to ``host:~/polytopia_remote``."""
    root = Path(__file__).resolve().parent
    buffer = io.BytesIO()
    import tarfile
    with tarfile.open(fileobj=buffer, mode='w:gz') as tar:
        for package in ('polylearn', 'polysharp'):
            for path in (root.parent / package).glob('*.py'):
                tar.add(path, arcname=f'{package}/{path.name}')
        for name in ('process_control.py', 'shared_io.py'):         # imported by polylearn.locking
            tar.add(root.parent / 'dashboard' / name, arcname=f'dashboard/{name}')
    result = subprocess.run(['ssh', *ssh_args(), host, f'mkdir -p {REMOTE_DIR} && tar xzf - -C {REMOTE_DIR}'],
                            input=buffer.getvalue(), capture_output=True, timeout=120)
    if result.returncode:
        raise RuntimeError(f'code sync failed: {result.stderr.decode(errors="replace").strip()}')


def pack(data, finals, folder):
    """Write a generation's decisions compactly: planes whose values are all small whole numbers as
    uint8, the rest (unit health) as float16; ``unpack`` restores the float16 planes exactly."""
    planes = data['planes']
    exact = np.array([np.array_equal(planes[:, c], np.clip(np.rint(planes[:, c]), 0, 255)) for c in range(planes.shape[1])])
    arrays = {k: v for k, v in data.items() if k != 'planes'}
    arrays['planes_u8'] = planes[:, exact].astype(np.uint8)
    arrays['planes_f16'] = planes[:, ~exact]
    arrays['planes_exact'] = exact
    buffer = io.BytesIO()
    np.savez(buffer, **arrays)
    (folder / 'data.npz.z').write_bytes(zlib.compress(buffer.getbuffer(), 1))     # ~7x smaller, ~4 s per generation
    (folder / 'finals.json').write_text(json.dumps([[g, s, *map(float, v)] for (g, s), v in finals.items()]))


def unpack(folder):
    with np.load(io.BytesIO(zlib.decompress((folder / 'data.npz.z').read_bytes()))) as z:
        data = {k: z[k] for k in z.files}
    exact = data.pop('planes_exact')
    u8, f16 = data.pop('planes_u8'), data.pop('planes_f16')
    planes = np.empty((len(u8), len(exact)) + u8.shape[2:], np.float16)
    planes[:, exact] = u8
    planes[:, ~exact] = f16
    data['planes'] = planes
    finals = {(int(g), int(s)): (r, p, c) for g, s, r, p, c in json.loads((folder / 'finals.json').read_text())}
    return data, finals


def train_remote(host, model, optimizer, data, finals, cfg, seed, teacher=None, teacher_coef=0.0, python='venv/bin/python', log=print):
    """Train ``model`` (in place) on ``host``; returns the ``loop.learn`` summary. Raises on any failure."""
    import torch
    from .model import load, save
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='polyjob_') as tmp:
        folder = Path(tmp)
        pack(data, finals, folder)
        save(model, folder / 'model.pt')
        files = ['data.npz.z', 'finals.json', 'model.pt', 'job.json']
        if optimizer is not None:
            torch.save(optimizer.state_dict(), folder / 'optimizer.pt'); files.append('optimizer.pt')
        if teacher is not None and teacher_coef > 0:
            save(teacher, folder / 'teacher.pt'); files.append('teacher.pt')
        (folder / 'job.json').write_text(json.dumps(dict(cfg=cfg, seed=seed, teacher_coef=teacher_coef)))
        job = f'{REMOTE_DIR}/jobs/{os.getpid()}_{int(time.time())}'
        sync(host)
        result = ssh(host, f'mkdir -p {job}')
        if result.returncode:
            raise RuntimeError(f'ssh failed: {result.stderr.strip()}')
        size = sum((folder / f).stat().st_size for f in files)
        t = time.monotonic()
        scp([folder / f for f in files], f'{host}:{job}/')
        upload = time.monotonic() - t
        result = ssh(host, f'cd {REMOTE_DIR} && {python} -m polylearn.remote {shlex.quote(job.rsplit("/", 1)[1])}', timeout=7200)
        if result.returncode:
            raise RuntimeError(f'remote training failed: {(result.stderr or result.stdout).strip()[-2000:]}')
        scp([f'{host}:{job}/{f}' for f in ('model.out.pt', 'optimizer.out.pt', 'learned.json')], str(folder))
        ssh(host, f'rm -rf {job}')
        trained, _ = load(folder / 'model.out.pt')
        model.load_state_dict(trained.state_dict())
        if optimizer is not None:
            optimizer.load_state_dict(torch.load(folder / 'optimizer.out.pt', weights_only=True))
        learned = json.loads((folder / 'learned.json').read_text())
    learned['remote'] = dict(host=host.split('@')[-1], bytes=size, upload_s=upload, total_s=time.monotonic() - started)
    log(f'Trained on {host.split("@")[-1]}: {size / 1e9:.2f} GB up in {upload:.0f}s, {learned["seconds"]:.0f}s training, '
        f'{time.monotonic() - started:.0f}s in all')
    return learned


def serve(job):
    """Remote side: train the job folder ``jobs/JOB`` on the best device and write the outputs."""
    import torch
    from . import loop, ppo
    from .model import load, save
    folder = Path('jobs') / job
    spec = json.loads((folder / 'job.json').read_text())
    cfg = spec['cfg']
    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    data, finals = unpack(folder)
    model, _ = load(folder / 'model.pt')
    model.to(device)
    optimizer = ppo.optimizer_for(model, cfg['lr'])
    if (folder / 'optimizer.pt').exists():
        optimizer.load_state_dict(torch.load(folder / 'optimizer.pt', weights_only=True, map_location=device))
        for group in optimizer.param_groups:
            group['lr'] = cfg['lr']
    teacher = None
    if (folder / 'teacher.pt').exists():
        teacher = load(folder / 'teacher.pt')[0].to(device)
    learned = loop.learn(model, optimizer, data, finals, cfg, seed=spec['seed'], teacher=teacher,
                         teacher_coef=spec['teacher_coef'], device=device)
    learned['device'] = torch.cuda.get_device_name(0) if device == 'cuda' else 'cpu'
    model.to('cpu')
    save(model, folder / 'model.out.pt')
    state = optimizer.state_dict()
    for s in state['state'].values():
        for k, v in s.items():
            if torch.is_tensor(v):
                s[k] = v.cpu()
    torch.save(state, folder / 'optimizer.out.pt')
    (folder / 'learned.json').write_text(json.dumps(learned, default=float))




# ---------------------------------------------------------------- remote self-play
# The second machine also plays games: the engine runs there under Wine (a self-contained win-x64
# build in ~/polytopia_remote/engine, the game's GameAssembly.dll and il2cpp data in
# ~/polytopia_remote/game) and the network on its GPU. ``play_remote`` sends a list of games
# and the models they need, and returns the recorded decisions and results, as if the local
# arena had played them.
WINE_ENV = ''          # kept for older callers; serve_play sets the Wine environment itself


def wine_environment():
    """Point the engine client at the Wine build under ~/polytopia_remote (remote side)."""
    base = Path.home() / REMOTE_DIR
    os.environ.setdefault('WINEPREFIX', str(base / 'wineprefix'))
    os.environ.setdefault('WINEDEBUG', '-all')
    os.environ.setdefault('POLYTOPIA_DIR', 'Z:' + str(base / 'game').replace('/', '\\'))
    os.environ.setdefault('POLYSHARP_WINE_EXE', str(base / 'engine/polysharp.exe'))


def _game_json(game):
    from dataclasses import asdict
    out = asdict(game)
    out['seats'] = {str(k): v for k, v in game.seats.items()}
    out['strategy'] = {str(k): (v if isinstance(v, str) else np.asarray(v).tolist()) for k, v in game.strategy.items()}
    out['persona'] = {str(k): dict(p, units=sorted(p['units']), techs=sorted(p['techs']), avoid=sorted(p['avoid']))
                      for k, p in game.persona.items()}
    return out


def _game_from(d):
    from .arena import Game
    d = dict(d)
    d['seats'] = {int(k): v for k, v in d['seats'].items()}
    d['record'] = tuple(d['record'])
    d['strategy'] = {int(k): (v if isinstance(v, str) else np.asarray(v, np.float32)) for k, v in d['strategy'].items()}
    d['persona'] = {int(k): dict(p, units=set(p['units']), techs=set(p['techs']), avoid=set(p['avoid'])) for k, p in d['persona'].items()}
    return Game(**d)


def merge_rollouts(parts):
    """Concatenate finished rollouts (Rollout.finish dicts); boards of different sizes are padded."""
    from .encoding import merge
    return merge(parts)


def play_remote(host, games, policies, cfg, record=True, python='venv/bin/python', workers=10, envs_per_worker=16):
    """Play ``games`` on ``host``. ``policies``: name -> arena.Policy (models are shipped; temperature kept).
    Returns (rollout dict or None, list of arena.Result, seconds)."""
    from .arena import Result
    from .model import save
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='polyplay_') as tmp:
        folder = Path(tmp)
        needed = {name for g in games for name in g.seats.values() if name not in ('bot', 'expert')}
        spec = dict(games=[_game_json(g) for g in games], record=record, policies={}, size=cfg['size'],
                    workers=workers, envs_per_worker=envs_per_worker, seed=int(games[0].seed) if games else 0)
        files = ['play.json']
        for k, name in enumerate(sorted(needed)):
            policy = policies[name]
            save(getattr(policy.model, 'local', policy.model), folder / f'p{k}.pt')     # unwrap a served model
            files.append(f'p{k}.pt')
            spec['policies'][name] = dict(file=f'p{k}.pt', temperature=policy.temperature)
        (folder / 'play.json').write_text(json.dumps(spec))
        sync(host)
        job = f'{REMOTE_DIR}/jobs/play_{os.getpid()}_{int(time.time() * 1000)}'
        result = ssh(host, f'mkdir -p {job}')
        if result.returncode:
            raise RuntimeError(f'ssh failed: {result.stderr.strip()}')
        scp([folder / f for f in files], f'{host}:{job}/')
        result = ssh(host, f'cd {REMOTE_DIR} && {python} -m polylearn.remote play {shlex.quote(job.rsplit("/", 1)[1])}',
                     timeout=7200)
        if result.returncode:
            raise RuntimeError(f'remote play failed: {(result.stderr or result.stdout).strip()[-2000:]}')
        names = ['results.json'] + (['data.npz.z', 'finals.json'] if record else [])
        scp([f'{host}:{job}/{f}' for f in names], str(folder))
        ssh(host, f'rm -rf {job}')
        results = []
        for r in json.loads((folder / 'results.json').read_text()):
            r['seats'] = {int(k): v for k, v in r['seats'].items()}
            for key in ('scores', 'final_potential', 'final_cities', 'outcome'):
                r[key] = {int(k): v for k, v in r.get(key, {}).items()}
            results.append(Result(**r))
        data = unpack(folder)[0] if record and (folder / 'data.npz.z').exists() else None
    return data, results, time.monotonic() - started


def serve_play(job):
    """Remote side of ``play_remote``: play the job's games here and write the outputs."""
    from dataclasses import asdict
    import torch
    from .arena import Arena, Policy
    from .encoding import Rollout
    from .model import load
    wine_environment()
    folder = Path('jobs') / job
    spec = json.loads((folder / 'play.json').read_text())
    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    torch.set_num_threads(2)
    policies = {name: Policy(load(folder / p['file'])[0].to(device), p['temperature'], name) for name, p in spec['policies'].items()}
    games = [_game_from(g) for g in spec['games']]
    rollout = Rollout() if spec['record'] else None
    with Arena(workers=spec['workers'], envs_per_worker=spec['envs_per_worker'], size=spec['size'], seed=spec['seed']) as arena:
        results = arena.play(games, policies, rollout=rollout)
    out = []
    for r in results:
        d = asdict(r)
        for key in ('seats', 'scores', 'final_potential', 'final_cities', 'outcome'):
            d[key] = {str(k): v for k, v in d[key].items()}
        out.append(d)
    (folder / 'results.json').write_text(json.dumps(out, default=float))
    if rollout is not None and len(rollout):
        pack(rollout.finish(), {}, folder)


def fit_remote(host, model, data, cfg, epochs, seed, python='venv/bin/python', log=print):
    """Supervised epochs (imitate.fit: cross-entropy on ``data['action']`` + value on ``data['target']``) on
    ``host``'s GPU; ``model`` is updated in place. Returns the per-epoch history."""
    from .model import load, save
    with tempfile.TemporaryDirectory(prefix='polyfit_') as tmp:
        folder = Path(tmp)
        pack(data, {}, folder)
        save(model, folder / 'model.pt')
        (folder / 'fit.json').write_text(json.dumps(dict(cfg=cfg, epochs=epochs, seed=seed)))
        files = ['data.npz.z', 'finals.json', 'model.pt', 'fit.json']
        sync(host)
        job = f'{REMOTE_DIR}/jobs/fit_{os.getpid()}_{int(time.time() * 1000)}'
        ssh(host, f'mkdir -p {job}')
        scp([folder / f for f in files], f'{host}:{job}/')
        result = ssh(host, f'cd {REMOTE_DIR} && {python} -m polylearn.remote fit {shlex.quote(job.rsplit("/", 1)[1])}', timeout=7200)
        if result.returncode:
            raise RuntimeError(f'remote fit failed: {(result.stderr or result.stdout).strip()[-2000:]}')
        scp([f'{host}:{job}/{f}' for f in ('model.out.pt', 'history.json')], str(folder))
        ssh(host, f'rm -rf {job}')
        model.load_state_dict(load(folder / 'model.out.pt')[0].state_dict())
        history = json.loads((folder / 'history.json').read_text())
    log(f'Fitted on {host}: ' + '; '.join(f'epoch {h["epoch"]} CE {h["policy"]:.3f} value {h["value"]:.3f} acc {h["accuracy"]:.1%}' for h in history))
    return history


def serve_fit(job):
    import torch
    from . import ppo
    from .imitate import fit
    from .model import load, save
    folder = Path('jobs') / job
    spec = json.loads((folder / 'fit.json').read_text())
    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    data, _ = unpack(folder)
    model = load(folder / 'model.pt')[0].to(device)
    optimizer = ppo.optimizer_for(model, spec['cfg']['lr'])
    history = fit(model, optimizer, data, spec['cfg'], spec['epochs'], spec['seed'], device=device)
    save(model.to('cpu'), folder / 'model.out.pt')
    (folder / 'history.json').write_text(json.dumps(history))


def teach_remote(host, student, teacher, data, cfg, epochs, seed, python='venv/bin/python', log=print):
    """Policy distillation on ``host``'s GPU: ``student`` learns KL(teacher || student) over the legal
    actions and the teacher's value, on every decision of ``data``. ``student`` is updated in place."""
    from .model import load, save
    with tempfile.TemporaryDirectory(prefix='polyteach_') as tmp:
        folder = Path(tmp)
        pack(data, {}, folder)
        save(student, folder / 'model.pt')
        save(teacher, folder / 'teacher.pt')
        (folder / 'teach.json').write_text(json.dumps(dict(cfg=cfg, epochs=epochs, seed=seed)))
        files = ['data.npz.z', 'finals.json', 'model.pt', 'teacher.pt', 'teach.json']
        sync(host)
        job = f'{REMOTE_DIR}/jobs/teach_{os.getpid()}_{int(time.time() * 1000)}'
        ssh(host, f'mkdir -p {job}')
        scp([folder / f for f in files], f'{host}:{job}/')
        result = ssh(host, f'cd {REMOTE_DIR} && {python} -m polylearn.remote teach {shlex.quote(job.rsplit("/", 1)[1])}', timeout=14400)
        if result.returncode:
            raise RuntimeError(f'remote teach failed: {(result.stderr or result.stdout).strip()[-2000:]}')
        scp([f'{host}:{job}/{f}' for f in ('model.out.pt', 'history.json')], str(folder))
        ssh(host, f'rm -rf {job}')
        student.load_state_dict(load(folder / 'model.out.pt')[0].state_dict())
        history = json.loads((folder / 'history.json').read_text())
    for h in history:
        log(f'Teach epoch {h["epoch"]}: KL {h["kl"]:.4f}, agreement {h["agreement"]:.1%}, value {h["value"]:.4f}')
    return history


def serve_teach(job):
    import math
    import torch
    from . import ppo
    from .model import load, masked_log_softmax, save
    folder = Path('jobs') / job
    spec = json.loads((folder / 'teach.json').read_text())
    cfg = spec['cfg']
    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    data, _ = unpack(folder)
    student = load(folder / 'model.pt')[0].to(device)
    teacher = load(folder / 'teacher.pt')[0].to(device).eval()
    optimizer = ppo.optimizer_for(student, cfg['lr'])
    n = len(data['action'])
    total = spec['epochs'] * math.ceil(n / cfg['minibatch'])
    schedule = torch.optim.lr_scheduler.OneCycleLR(optimizer, max_lr=cfg['lr'], total_steps=max(1, total), pct_start=0.05)
    rng = np.random.default_rng(spec['seed'])
    history = []
    for epoch in range(spec['epochs']):
        student.train()
        sums = dict(kl=0.0, value=0.0, agreement=0.0, batches=0)
        perm = rng.permutation(n)
        for start in range(0, n, cfg['minibatch']):
            index = np.sort(perm[start:start + cfg['minibatch']])
            planes, scalars, features, mask = (t.to(device) for t in ppo.batch(data, index))
            with torch.no_grad():
                t_logits, t_value = teacher(planes, scalars, features, mask)
                t_logp = masked_log_softmax(t_logits, mask)
            logits, value = student(planes, scalars, features, mask)
            logp = masked_log_softmax(logits, mask)
            kl = (t_logp.exp() * (t_logp - logp)).masked_fill(~mask, 0).sum(-1).mean()
            value_loss = (value - t_value).pow(2).mean()
            loss = kl + cfg.get('value_coef', 0.5) * value_loss
            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(student.parameters(), 1.0)
            optimizer.step()
            schedule.step()
            sums['kl'] += kl.item(); sums['value'] += value_loss.item(); sums['batches'] += 1
            sums['agreement'] += (logits.argmax(-1) == t_logits.argmax(-1)).float().mean().item()
        b = max(1, sums.pop('batches'))
        history.append(dict(epoch=epoch + 1, **{k: v / b for k, v in sums.items()}))
    save(student.to('cpu'), folder / 'model.out.pt')
    (folder / 'history.json').write_text(json.dumps(history))


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    if sys.argv[1] == 'play':
        serve_play(sys.argv[2])
    elif sys.argv[1] == 'fit':
        serve_fit(sys.argv[2])
    elif sys.argv[1] == 'teach':
        serve_teach(sys.argv[2])
    else:
        serve(sys.argv[1])
