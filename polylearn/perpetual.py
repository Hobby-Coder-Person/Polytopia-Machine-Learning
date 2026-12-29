"""Perpetual-Polytopia: open-ended self-play generations with a separate anchor line.

Each generation: fresh self-play (a fraction against older anchors), capped PPO
epochs with persistent Adam moments, then constant-cost telemetry: seat-reversed
pairs against the frozen anchor, a few pairs against one older panel member, and
games against the game's built-in bot as an external yardstick. When telemetry
crosses the trigger the candidate spends one rung of the lifetime alpha ladder
(``evidence.rung_alpha``) on fresh pairs; a PASS makes it the new anchor. A
working line that falls clearly below the anchor is rolled back to it.

Generations commit atomically: the model file is written first, then the ledger,
then state.json. A crash leaves the previous generation intact; ``--resume``
discards the uncommitted one. Marker files PAUSE and STOP in the run folder are
honoured at generation boundaries; pausing releases logs/loop.lock.

Changing a run. ``--resume RUN_ID --<key> VALUE ...`` continues a run with
changed settings (bot difficulty, map size, modes, budgets ...); a live run picks
up recipe.patch.json (written by the dashboard) at its next generation boundary.
Every change is recorded in state.json ``recipe_changes`` and shown on the
dashboard. The seed, network width and lifetime alpha cannot change inside a
run; depth may grow (new residual blocks start as the identity).

Run:  Perpetual-Polytopia.cmd [--name NAME] [--init MODEL.pt] [--smoke] [--<recipe key> VALUE ...]
      Perpetual-Polytopia.cmd --resume RUN_ID [--<recipe key> VALUE ...]
      Perpetual-Polytopia.cmd --terminate RUN_ID     (now, not at the boundary)
"""
import argparse
from datetime import datetime
import json
import math
import os
from pathlib import Path
import secrets
import shutil
import sys
import time
import traceback

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = 'polylearn'   # noqa: A001 - allow running this file directly

from . import ROOT  # noqa: E402
from .artifact_io import atomic_json, unlink  # noqa: E402
from .locking import Lock, identity  # noqa: E402
from .evidence import bradley_terry, evidence, rung_alpha, score_interval  # noqa: E402
from .recipes import PERPETUAL, PRESETS, SMOKE, changes, validate  # noqa: E402

RUNS = ROOT / 'logs/perpetual'
STEPS = ('selfplay', 'train', 'telemetry', 'panel', 'bot', 'promotion', 'commit')
DIFFICULTY = {0: 'Easy', 1: 'Normal', 2: 'Hard', 3: 'Crazy'}
PAIR_SD = 0.3
LEAGUE_DECAY = 0.8     # per generation, on the learner's score record against each league opponent
PATCH = 'recipe.patch.json'
# Settings of runs whose config predates a key: runs created before game modes existed were
# Perfection-only and unshaped by cities; runs created before the range keys (October 2026) had
# no free for alls, one map size per generation, fixed turn caps and the polynet-v3 network.
LEGACY = dict(modes='1', city_shaping=0.0, cap_reward=1.0, ffa_fraction=0.0, size_mix=False, scale_turns=False, vision=False,
              aux_coef=0.0, ffa_bots=0.0, ffa_league=0.0, value_lambda=0.0, value_share=1.0, symmetry=False)


def relative(path):
    return Path(path).resolve().relative_to(ROOT).as_posix()


class NoLock:
    held = False

    def acquire(self, wait=False):
        return True

    def release(self):
        pass


class Run:
    def __init__(self, path, config, name=None, companion=False):
        self.path, self.config = Path(path), config
        self.state_path, self.ledger_path = self.path / 'state.json', self.path / 'ledger.json'
        self.models = self.path / 'models'
        self.models.mkdir(parents=True, exist_ok=True)
        if self.state_path.exists():
            self.state = json.loads(self.state_path.read_text(encoding='utf-8'))
            self.ledger = json.loads(self.ledger_path.read_text(encoding='utf-8')) if self.ledger_path.exists() else []
        else:
            self.state = dict(schema=1, id=self.path.name, name=name or 'Perpetual self-play', created=time.time(),
                              status='starting', stage='Starting', progress=None, generation=0,
                              active_generation=None, origin=None, anchor=None, working=None, panel=[],
                              ratings=[], promotions=[], rollbacks=[], rungs=[], recipe_changes=[], wall_s=0.0,
                              totals=dict(games=0, decisions=0), last={}, error=None)
            self.ledger = []
        self.state['config'] = config
        # A companion (a league's exploiter) runs beside the lock holder instead of taking the lock.
        self.lock = Lock(self.path.name, 'perpetual') if not companion else NoLock()
        self.state['companion'] = bool(companion)
        self.saved = 0.0
        self.cache = {}
        self.arena = None

    # ------------------------------------------------------------ bookkeeping
    def log(self, message):
        line = f'[{datetime.now():%Y-%m-%d %H:%M:%S}] {message}'
        print(line, flush=True)
        with (self.path / 'run.log').open('a', encoding='utf-8') as out:
            out.write(line + '\n')

    def save(self, force=True):
        if not force and time.monotonic() - self.saved < 2.0:
            return
        self.state['updated'] = time.time()
        self.state['owner'] = dict(pid=os.getpid(), identity=identity(os.getpid()))
        atomic_json(self.state_path, self.state)
        self.saved = time.monotonic()

    def stage(self, step, label, done=None, total=None, force=True):
        progress = self.state.get('progress') or {}
        if progress.get('step') != step:
            progress = dict(step=step, started=time.time())
        progress.update(index=STEPS.index(step), label=label, done=done, total=total,
                        fraction=None if not total else min(1.0, done / total))
        self.state['progress'], self.state['stage'] = progress, label
        self.save(force)

    def ticker(self, step, noun):
        def tick(done, total, *_):
            self.stage(step, f'{STEPS_LABEL[step]} · {done:,}/{total:,} {noun}', done, total, force=False)
        return tick

    def ref(self, generation, path, sha):
        return dict(name=f'g{generation}', generation=generation, path=relative(path), sha256=sha)

    def model_path(self, generation):
        return self.models / f'g{generation:05d}.pt'

    def model(self, generation):
        from .model import load
        if generation not in self.cache:
            self.cache[generation] = load(self.model_path(generation))[0]
        return self.cache[generation]

    # ------------------------------------------------------------ recipe changes
    def apply_changes(self, values, source):
        """Validate and record a recipe change; returns {key: [old, new]}. A key this code does not know
        (a patch written for newer code than the running process) is refused, never silently dropped."""
        unknown = sorted(set(values) - set(PERPETUAL))
        if unknown:
            raise ValueError(f'unknown recipe key {", ".join(unknown)} (restart the run with code that has it)')
        new = dict(validate(dict(self.config, **values), PERPETUAL), smoke=bool(self.config.get('smoke')))
        diff = changes(self.config, new)
        if not diff:
            return diff
        self.state.setdefault('recipe_changes', []).append(
            dict(generation=self.state['generation'], at=time.time(), source=source, changes=diff))
        self.config = self.state['config'] = new
        atomic_json(self.path / 'config.json', new)
        if self.arena and set(diff) & {'workers', 'envs_per_worker', 'size', 'players', 'player_envs', 'infer_host'}:
            self.arena.close()
            self.arena = None
        self.log(f'Recipe changed after generation {self.state["generation"]} ({source}): '
                 + ', '.join(f'{k} {a} -> {b}' for k, (a, b) in diff.items()))
        self.save()
        return diff

    def pending_changes(self):
        """Apply recipe.patch.json written by the dashboard, if any."""
        path = self.path / PATCH
        if not path.exists():
            return
        try:
            values = json.loads(path.read_text(encoding='utf-8'))
            unlink(path)
            self.apply_changes(values, 'dashboard')
        except (OSError, ValueError) as error:
            unlink(path)
            self.state['error'] = f'Recipe change refused: {error}'
            self.log(self.state['error'])

    # ------------------------------------------------------------ lifecycle
    def bootstrap(self, init=None):
        from .model import FEATURES, fresh, grow, load, save, upgrade
        c = self.config
        if init:
            model, meta = load(init)
            source = relative(init) if Path(init).resolve().is_relative_to(ROOT) else str(init)
            if model.config['width'] != c['width'] or model.config['blocks'] > c['blocks']:
                self.log(f'Network shape taken from {source}: width {model.config["width"]}, '
                         f'{max(c["blocks"], model.config["blocks"])} blocks')
                self.config.update(width=model.config['width'], blocks=max(c['blocks'], model.config['blocks']))
                atomic_json(self.path / 'config.json', self.config)
            grow(model, self.config['blocks'])
            description = f'started from {source}'
            if c.get('vision') and not set(FEATURES) <= set(model.config['features']):
                upgrade(model)
                description += ' (vision parts added; outputs unchanged)'
            if c.get('aux_coef') and 'aux' not in model.config['features']:
                upgrade(model, ('aux',))
                description += ' (auxiliary heads added)'
        else:
            model, source = fresh(c['seed'], width=c['width'], blocks=c['blocks'],
                                  features=(FEATURES if c.get('vision', True) else ())
                                  + (('aux',) if c.get('aux_coef') else ())), None
            description = 'random initialisation'
        sha = save(model, self.model_path(0), generation=0, run=self.path.name, parent=source, kind='origin', **getattr(model, 'shaping', {}))
        origin = dict(self.ref(0, self.model_path(0), sha), source=source)
        self.state.update(origin=origin, anchor=origin, working=origin, panel=[0], status='running')
        self.log(f'Origin g0: {description}, {sum(p.numel() for p in model.parameters()):,} parameters')
        self.save()

    def recover(self):
        s = self.state
        if s.get('active_generation'):
            g = s['active_generation']
            self.log(f'Discarding uncommitted generation {g}')
            named = {ref['generation'] for ref in (s['origin'], s['anchor'], s['working']) if ref} | set(s['panel'])
            if g > s['generation'] and g not in named:
                unlink(self.model_path(g))
            s['active_generation'] = None
        for rung in s['rungs']:
            if rung['status'] == 'open':
                rung['status'] = 'ABANDONED'   # its alpha stays spent
        self.ledger = [e for e in self.ledger if e['generation'] <= s['generation']]
        for marker in ('PAUSE', 'STOP'):
            unlink(self.path / marker)

    def markers(self):
        """Honour STOP/PAUSE and recipe patches at a generation boundary. Returns True to exit."""
        self.pending_changes()
        if (self.path / 'STOP').exists():
            return True
        reason = self.space_problem()
        if reason:
            (self.path / 'PAUSE').touch()
            self.state['error'] = reason
            self.log(reason)
        if (self.path / 'PAUSE').exists():
            self.state.update(status='paused', stage='Paused at generation boundary', progress=None)
            if self.arena:
                self.arena.close(); self.arena = None
            self.lock.release()
            self.save()
            self.log('Paused; compute lock released')
            while (self.path / 'PAUSE').exists():
                if (self.path / 'STOP').exists():
                    return True
                time.sleep(2)
                self.pending_changes()
                self.save(force=False)
            self.state.update(status='running', stage='Waiting for the compute lock', error=None)
            self.save()
            self.lock.acquire(wait=True)
            self.log('Continuing')
        return False

    def space_problem(self):
        c = self.config
        free = shutil.disk_usage(self.path).free
        used = sum(p.stat().st_size for p in self.path.rglob('*') if p.is_file())
        self.state['last'].update(free_bytes=free, run_bytes=used)
        if free < c['min_free_gb'] * 1024 ** 3:
            return f'Paused: free disk below {c["min_free_gb"]} GB'
        if used > c['run_budget_gb'] * 1024 ** 3:
            return f'Paused: run folder exceeds its {c["run_budget_gb"]} GB budget'
        return None

    def run(self, init=None):
        self.lock.acquire()
        self.state.update(status='running', error=None)
        try:
            if not self.state.get('origin'):
                self.bootstrap(init)
            else:
                self.recover()
                self.log(f'Resuming at generation {self.state["generation"]}')
            while True:
                limit = self.config['generations']
                if limit and self.state['generation'] >= limit:
                    self.state.update(status='complete', stage=f'Completed {limit} generations', progress=None)
                    self.log(self.state['stage'])
                    break
                if self.markers():
                    self.state.update(status='stopped', stage='Stopped at generation boundary', progress=None)
                    self.log('Stopped')
                    break
                self.generation()
        except BaseException as error:  # noqa: BLE001 - recorded, then re-raised
            self.state.update(status='failed', error=f'{type(error).__name__}: {error}', progress=None,
                              stage='Failed')
            self.log(traceback.format_exc())
            raise
        finally:
            if self.arena:
                self.arena.close()
            for marker in ('PAUSE', 'STOP'):
                unlink(self.path / marker)
            self.lock.release()
            self.save()

    def league(self, working):
        """Opponents for league games, with prioritised-fictitious-self-play weights.

        The pool is the panel (older anchors) when ``league_self`` is on, plus every model
        in ``league_models`` (exploiters, other runs). With ``pfsp`` > 0 an opponent is drawn
        in proportion to (1 - p)^pfsp, p being the learner's decayed score against it, so
        opponents that still beat the learner are played most."""
        from .model import load
        from .recipes import league_paths
        c, s = self.config, self.state
        opponents = []
        if c.get('league_self', True):
            opponents += [(f'g{p}', self.model(p)) for p in s['panel'] if p != s['working']['generation']]
        for path in league_paths(c.get('league_models', '')):
            if path not in self.cache:
                self.cache[path] = load(ROOT / path)[0]
            opponents.append(('ext:' + Path(path).stem, self.cache[path]))
        weights = None
        if opponents and c.get('pfsp', 0.0) > 0:
            stats = s.get('league_stats', {})
            weights = []
            for name, _ in opponents:
                total, n = stats.get(name, [0.0, 0.0])
                p = (total + 1.0) / (n + 2.0)
                weights.append(max(1e-3, 1.0 - p) ** c['pfsp'])
        return opponents, weights

    # ------------------------------------------------------------ one generation
    def prepare(self, working):
        """(a trainable copy of the working model in the recipe's shape, its optimizer with the carried-over moments)"""
        from . import loop, ppo
        from .model import FEATURES, grow, upgrade
        import torch
        c, optimizer_file = self.config, self.path / 'working/optimizer.pt'
        candidate = loop.clone(working)
        if len(candidate.tower) < c['blocks']:
            self.log(f'Growing the network from {len(candidate.tower)} to {c["blocks"]} blocks (outputs unchanged)')
            grow(candidate, c['blocks'])
        if c.get('vision') and not set(FEATURES) <= set(candidate.config['features']):
            self.log('Adding the network vision parts: global pooling, threat planes, action distance, empire (outputs unchanged)')
            upgrade(candidate)
        if c.get('aux_coef') and 'aux' not in candidate.config['features']:
            self.log('Adding the auxiliary heads: future territory and final leads (play is unchanged)')
            upgrade(candidate, ('aux',))
        optimizer = ppo.optimizer_for(candidate, c['lr'])
        if not c['persist_optimizer'] or not optimizer_file.exists():
            return candidate, optimizer
        saved = torch.load(optimizer_file, weights_only=True)
        made = saved.pop('generation', None)              # files from before December 2026 do not say
        params = list(candidate.parameters())
        moments = saved.get('state', {})
        for i, p in enumerate(params):          # a migrated v1 network gained input columns: pad with zero moments
            m = moments.get(i)
            if m is not None and m['exp_avg'].dim() == 2 and m['exp_avg'].shape[0] == p.shape[0] \
                    and m['exp_avg'].shape[1] < p.shape[1]:
                for key in ('exp_avg', 'exp_avg_sq'):
                    m[key] = torch.cat([m[key], m[key].new_zeros(p.shape[0], p.shape[1] - m[key].shape[1])], 1)
        same = len(saved['param_groups'][0]['params']) == len(params) and all(
            moments[i]['exp_avg'].shape == p.shape for i, p in enumerate(params) if i in moments)
        if made is not None and made != self.state['generation']:
            self.log(f'Adam moments restarted: the saved ones belong to g{made}, which was not committed')
        elif same:
            optimizer.load_state_dict(saved)
        else:
            self.log('Adam moments restarted: the network shape changed')
        for group in optimizer.param_groups:
            group['lr'] = c['lr']
        return candidate, optimizer

    def generation(self):
        from . import loop
        from .model import save
        import torch
        c, s = self.config, self.state
        g = s['generation'] + 1
        s['active_generation'] = g
        started, times = time.monotonic(), {}
        working = self.model(s['working']['generation'])
        anchor_gen = s['anchor']['generation']
        if self.arena is None:
            self.stage('selfplay', 'Starting game workers')
            self.arena = loop.open_arena(c, seed=c['seed'] + g)
        optimizer_file = self.path / 'working/optimizer.pt'

        # 1. Self-play
        self.stage('selfplay', f'Self-play · generation {g}', 0, c['games'])
        loop.threads(c, 'selfplay')
        if c.get('infer_host') and (c.get('play_host') or c.get('train_host')):
            from .inference import ensure
            ensure(c['infer_host'], c.get('play_host') or c.get('train_host'), log=self.log)
        opponents, weights = self.league(working)
        t = time.monotonic()
        data, finals, play = loop.selfplay(self.arena, working, c, c['seed'], g, opponents,
                                           progress=self.ticker('selfplay', 'games'), weights=weights)
        stats = s.setdefault('league_stats', {})
        for name in stats:
            stats[name] = [v * LEAGUE_DECAY for v in stats[name]]
        for name, (total, n) in play['league_by_opponent'].items():
            old = stats.get(name, [0.0, 0.0])
            stats[name] = [old[0] + total, old[1] + n]
        times['selfplay'] = time.monotonic() - t

        # 2. Training (a copy, so the parent stays available as working's file)
        self.stage('train', 'Training', 0, 1)
        loop.threads(c, 'train')
        candidate, optimizer = self.prepare(working)
        # Imitation-started runs: KL to the origin model, fading by teacher_decay each generation.
        teacher_coef = c.get('teacher_coef', 0.0) * c.get('teacher_decay', 0.0) ** (g - 1)
        teacher = self.model(0) if teacher_coef >= 1e-3 else None
        t = time.monotonic()
        learned = None
        if c.get('train_host'):
            from .remote import train_remote
            try:
                self.stage('train', f'Training on {c["train_host"].split("@")[-1]}', 0, 1)
                learned = train_remote(c['train_host'], candidate, optimizer, data, finals, c, c['seed'] + g, teacher,
                                       teacher_coef if teacher is not None else 0.0, python=c['train_python'], log=self.log)
            except Exception as error:  # noqa: BLE001 - a missing or sleeping trainer must not stop the run
                self.log(f'Remote training failed, training here instead: {type(error).__name__}: {str(error)[:300]}')
                candidate, optimizer = self.prepare(working)
        from .parallel import short_of_memory
        trainers = c.get('trainers', 0)
        while learned is None:
            try:
                learned = loop.learn(candidate, optimizer, data, finals, dict(c, trainers=trainers), seed=c['seed'] + g,
                                     progress=self.ticker('train', 'minibatches'), teacher=teacher,
                                     teacher_coef=teacher_coef if teacher is not None else 0.0)
            except (RuntimeError, OSError, MemoryError) as error:
                if not trainers or not short_of_memory(error):
                    raise
                trainers //= 2                       # slower, but the run goes on
                self.log(f'Too little memory to train; again with {trainers or "no"} training processes')
                candidate, optimizer = self.prepare(working)
        times['train'] = time.monotonic() - t
        del data
        sha = save(candidate, self.model_path(g), generation=g, run=self.path.name, parent=s['working']['name'],
                   kind='generation', created=time.time(), shaping=c['shaping'], city_shaping=c['city_shaping'])
        self.cache[g] = candidate
        cand_ref = self.ref(g, self.model_path(g), sha)
        ema = self.update_ema(g, candidate) if c.get('ema_decay') else None
        loop.threads(c, 'selfplay')

        # 3. Telemetry against the anchor
        entries = []
        t = time.monotonic()
        self.stage('telemetry', 'Anchor telemetry', 0, c['telemetry_games'])
        scores, tresults = loop.match(self.arena, candidate, self.model(anchor_gen), c['telemetry_games'] // 2, c,
                                      c['seed'], loop.TELEMETRY, g, progress=self.ticker('telemetry', 'games'))
        times['telemetry'] = time.monotonic() - t
        entries.append(dict(generation=g, kind='telemetry', a=f'g{g}', b=f'g{anchor_gen}', score_a=sum(scores), games=len(scores)))
        anchor_score, anchor_lo, anchor_hi = score_interval(scores)

        # 4. One older panel member
        panel = None
        others = [p for p in s['panel'] if p != anchor_gen]
        if others and c['panel_games'] and g % c.get('panel_every', 1) == 0:
            t = time.monotonic()
            member = others[(c['seed'] + g) % len(others)]
            self.stage('panel', f'Panel · against g{member}', 0, c['panel_games'])
            pscores, _ = loop.match(self.arena, candidate, self.model(member), c['panel_games'] // 2, c,
                                    c['seed'], loop.PANEL, g, progress=self.ticker('panel', 'games'))
            times['panel'] = time.monotonic() - t
            entries.append(dict(generation=g, kind='panel', a=f'g{g}', b=f'g{member}', score_a=sum(pscores), games=len(pscores)))
            panel = dict(opponent=f'g{member}', score=sum(pscores) / len(pscores) if pscores else None, games=len(pscores))

        # 5. External yardstick: the game's own bot
        bot = None
        if c['bot_games'] and g % c.get('bot_every', 1) == 0:     # the external yardstick need not run every generation
            t = time.monotonic()
            label = DIFFICULTY[c['bot_difficulty']]
            self.stage('bot', f'Built-in bot · {label}', 0, c['bot_games'])
            bscores, bresults = loop.bot_match(self.arena, candidate, c['bot_games'], c['bot_difficulty'], c,
                                               c['seed'], g, progress=self.ticker('bot', 'games'))
            times['bot'] = time.monotonic() - t
            modes = loop.by_mode(bresults)
            for mode, summary in modes.items():     # the bot is a different opponent in each mode
                entries.append(dict(generation=g, kind='bot', a=f'g{g}', b=f'bot:{label}:{mode}',
                                    score_a=summary['score'] * summary['games'], games=summary['games']))
            bot = dict(difficulty=label, score=sum(bscores) / len(bscores) if bscores else None, games=len(bscores),
                       wins=int(sum(x == 1 for x in bscores)),
                       avg_turns=sum(r.turns for r in bresults) / len(bresults) if bresults else None,
                       conquest=sum(r.ending == 'conquest' for r in bresults) / len(bresults) if bresults else None,
                       modes=modes)
            if ema is not None:              # the same games for the averaged weights
                self.stage('bot', f'Built-in bot · {label} · weight average', 0, c['bot_games'])
                escores, _ = loop.bot_match(self.arena, ema, c['bot_games'], c['bot_difficulty'], c, c['seed'], g,
                                            progress=self.ticker('bot', 'games'))
                bot['ema_score'] = sum(escores) / len(escores) if escores else None

        # 6. Promotion attempt
        promotion = None
        new_anchor = None
        if anchor_score is not None and anchor_score >= c['trigger_score']:
            t = time.monotonic()
            promotion, rung_entries = self.rung(g, candidate, cand_ref, anchor_gen)
            entries += rung_entries
            times['promotion'] = time.monotonic() - t
            if promotion['verdict']['status'] == 'PASS':
                new_anchor = cand_ref

        # 7. Rollback check (pooled telemetry against the same anchor)
        rollback = None
        window = recent_ratings(s, anchor_gen, c['rollback_window'] - 1)
        pooled_n = len(scores) + sum(r['anchor_games'] for r in window)
        pooled_mean = (sum(scores) + sum(r['anchor_score'] * r['anchor_games'] for r in window)) / max(1, pooled_n)
        # Descriptive upper 95% bound with a pair-score SD of 0.3.
        upper = pooled_mean + 1.96 * PAIR_SD / math.sqrt(max(1, pooled_n // 2))
        if not new_anchor and len(window) + 1 >= c['rollback_window'] and pooled_mean < c['rollback_score'] and upper < 0.5:
            rollback = dict(generation=g, restored=f'g{anchor_gen}', from_model=f'g{g}',
                            reason=f'{pooled_mean:.1%} against g{anchor_gen} over {pooled_n} games '
                                   f'(rollback below {c["rollback_score"]:.0%})')

        # 8. Commit
        self.stage('commit', 'Committing generation')
        ledger = self.ledger + entries
        fit = bradley_terry(ledger, 'g0')
        elo, se = fit.get(f'g{g}', (None, None))
        rating = dict(generation=g, anchor=f'g{anchor_gen}', anchor_score=anchor_score, anchor_lo=anchor_lo,
                      anchor_hi=anchor_hi, anchor_games=len(scores), panel=panel, bot=bot,
                      bot_score=bot['score'] if bot else None, elo=elo, elo_se=se,
                      value_loss=learned['prequential']['value_loss'], value_constant=learned['prequential'].get('value_constant'),
                      value_sign=learned['prequential']['value_sign'],
                      entropy=learned['entropy'], kl=learned['kl'], clipfrac=learned['clipfrac'],
                      policy_loss=learned['policy_loss'], train_value_loss=learned['value_loss'], aux_loss=learned.get('aux_loss'),
                      explored=learned.get('explored'), sil_loss=learned.get('sil_loss'),
                      ema_bot_score=bot.get('ema_score') if bot else None,
                      epochs=len(learned['epochs']), games=play['games'], league_games=play['league_games'],
                      league_score=play['league_score'], league_by_opponent=play['league_by_opponent'],
                      bot_train_games=play['bot_train_games'], bot_train_score=play['bot_train_score'],
                      persona_games=play['persona_games'], persona_score=play['persona_score'],
                      decisions=play['decisions'], avg_turns=play['avg_turns'],
                      seat1_score=play['seat1_score'], conquest=play['conquest'], play_modes=play['modes'],
                      telemetry_modes=loop.by_mode(tresults, 'a'), modes=c['modes'],
                      decisions_per_s=play['decisions_per_s'], times=times,
                      seconds=time.monotonic() - started, finished=time.time())
        # Everything that can fail (a full disk, a locked file) comes before the state changes, so that a failed
        # commit leaves the previous generation in charge.
        atomic_json(self.ledger_path, ledger)
        if c['persist_optimizer'] and not rollback:
            (self.path / 'working').mkdir(exist_ok=True)
            from .artifact_io import atomic_binary_writer
            import io
            buffer = io.BytesIO()
            torch.save(dict(optimizer.state_dict(), generation=g), buffer)
            with atomic_binary_writer(optimizer_file) as out:
                out.write(buffer.getvalue())
        self.ledger = ledger
        for r in s['ratings']:
            r['elo'], r['elo_se'] = fit.get(f'g{r["generation"]}', (r.get('elo'), r.get('elo_se')))
        s['ratings'].append(rating)
        s['working'] = cand_ref
        if promotion:
            s['promotions'].append(promotion)
        if new_anchor:
            s['anchor'] = new_anchor
            s['panel'].append(g)
            self.log(f'Promoted g{g} to anchor (rung {promotion["rung"]})')
        if rollback:
            s['rollbacks'].append(rollback)
            s['working'] = dict(s['anchor'])
            unlink(optimizer_file)
            unlink(self.path / 'working/ema.pt')          # the average restarts from the restored anchor
            self.log(f'Rolled back to {rollback["restored"]}: {rollback["reason"]}')
        s['generation'], s['active_generation'] = g, None
        s['wall_s'] += time.monotonic() - started
        s['totals']['games'] += play['games'] + len(scores) + (panel['games'] if panel else 0) + (bot['games'] if bot else 0)
        s['totals']['decisions'] += play['decisions']
        s['last'].update(generation=g, play=play, train=dict(epochs=learned['epochs'], seconds=learned['seconds'],
                                                             teacher_coef=learned['teacher_coef']),
                         timings=dict(self.arena.timings))
        self.prune(g)
        s['progress'] = None
        s['stage'] = f'Generation {g} committed'
        self.save()
        bot_text = f' · bot {bot["score"]:.0%}' if bot and bot['score'] is not None else ''
        if play['league_by_opponent']:
            bot_text += ' · league ' + ', '.join(f'{k} {t / n:.0%}/{n}' for k, (t, n) in sorted(play['league_by_opponent'].items()))
        if play.get('remote'):
            r = play['remote']
            bot_text += (f' · second machine failed ({r["error"][:80]}), {r["games"]} games replayed here' if r.get('error')
                         else f' · second machine {r["games"]} games in {r["seconds"]:.0f}s')
        if play['persona_games']:
            bot_text += f' · personas {play["persona_score"]:.0%}/{play["persona_games"]}'
        if play['bot_train_games']:
            bot_text += f' · bot in training {play["bot_train_score"]:.0%}/{play["bot_train_games"]}'
        if bot and bot.get('ema_score') is not None:
            bot_text += f' · weight average vs bot {bot["ema_score"]:.0%}'
        if learned.get('explored'):
            bot_text += f' · explored decisions {learned["explored"]:,}'
        self.log(f'g{g}: anchor score {anchor_score:.1%} vs g{anchor_gen}{bot_text} · Elo {elo:+.0f} '
                 f'· value loss {rating["value_loss"]:.3f} · entropy {rating["entropy"]:.2f} '
                 + (f'· teacher KL {learned["teacher_kl"]:.3f} (×{learned["teacher_coef"]:.2f}) ' if learned['teacher_coef'] else '')
                 + f'· {rating["seconds"]:.0f}s')

    def update_ema(self, g, candidate):
        """Exponential moving average of the working line's weights (``ema_decay``), kept beside it:
        working/ema.pt, and a copy ema_gNNNNN.pt in models/ every fifth generation and for the newest.
        Self-play PPO iterates oscillate; their average is usually the stronger player (Generals.io,
        Straka & Schmid 2026). It never plays training games; it is measured against the bot and can be
        tested or promoted from its file. Returns the averaged model."""
        import torch
        from .loop import clone
        from .model import load, save
        path = self.path / 'working/ema.pt'
        decay = self.config['ema_decay']
        average = clone(candidate)
        # The newest committed average: a generation that was never committed left its own behind.
        earlier = [p for p in self.models.glob('ema_g*.pt') if int(p.stem[5:]) == self.state['generation']]
        if path.exists() or earlier:
            previous, meta = load(path if path.exists() else earlier[0])
            if meta.get('generation', 0) >= g and earlier:
                previous, meta = load(earlier[0])
            if meta.get('generation', 0) < g and previous.state_dict().keys() == candidate.state_dict().keys():
                with torch.no_grad():
                    for (k, a), b in zip(average.state_dict().items(), previous.state_dict().values()):
                        if a.dtype.is_floating_point and a.shape == b.shape:
                            a.copy_(decay * b + (1 - decay) * a)
        path.parent.mkdir(exist_ok=True)
        scale = {k: self.config[k] for k in ('shaping', 'city_shaping')}         # what TurnSearch adds to the value
        save(average, path, generation=g, run=self.path.name, kind='ema', decay=decay, created=time.time(), **scale)
        save(average, self.models / f'ema_g{g:05d}.pt', generation=g, run=self.path.name, kind='ema', decay=decay,
             created=time.time(), **scale)
        for old in self.models.glob('ema_g*.pt'):
            n = int(old.stem[5:])
            if n not in (g, self.state['generation']) and n % 5:
                unlink(old)
        return average

    def rung(self, g, candidate, cand_ref, anchor_gen):
        from . import loop
        c, s = self.config, self.state
        k = len(s['rungs']) + 1
        alpha = rung_alpha(k, c['alpha'])
        rung = dict(rung=k, alpha=alpha, generation=g, candidate=f'g{g}', anchor=f'g{anchor_gen}',
                    candidate_sha256=cand_ref['sha256'], anchor_sha256=s['anchor']['sha256'], status='open',
                    opened=time.time())
        s['rungs'].append(rung)
        self.save()                              # the rung's alpha is spent even if this process dies
        self.log(f'Rung {k}: g{g} against g{anchor_gen} at alpha {alpha:.3g}')
        results, verdict = [], None
        while len(results) // 2 < c['rung_max_pairs']:
            pairs = min(c['rung_batch_pairs'], c['rung_max_pairs'] - len(results) // 2)
            self.stage('promotion', f'Promotion rung {k} · {len(results) // 2:,}/{c["rung_max_pairs"]:,} pairs',
                       len(results) // 2, c['rung_max_pairs'])
            more, _ = loop.match(self.arena, candidate, self.model(anchor_gen), pairs, c, c['seed'], loop.LADDER, k,
                                 start=len(results) // 2)
            results += more
            verdict = evidence(results, alpha)
            if verdict['status'] == 'PASS':
                break
            if len(results) // 2 >= FUTILE_PAIRS and sum(results) <= len(results) / 2:
                self.log(f'Rung {k} given up after {len(results) // 2} pairs: the candidate is not ahead')
                break                            # stopping early can only lose a promotion, never cause a false one
        rung.update(status=verdict['status'], verdict=verdict, closed=time.time())
        self.save()
        entry = dict(generation=g, kind='rung', a=f'g{g}', b=f'g{anchor_gen}', score_a=sum(results), games=len(results))
        return dict(generation=g, rung=k, alpha=alpha, candidate=f'g{g}', anchor=f'g{anchor_gen}', verdict=verdict), [entry]

    def prune(self, g):
        """Keep the origin, every anchor, every tenth generation and the newest ones."""
        keep = set(self.state['panel']) | {0, g, self.state['working']['generation']}
        for path in self.models.glob('g*.pt'):
            n = int(path.stem[1:])
            if n in keep or n % 10 == 0 or n > g - self.config['keep_generations']:
                continue
            unlink(path)
            self.cache.pop(n, None)


def recent_ratings(state, anchor_gen, n):
    """The last ``n`` ratings that say how the current line does against the anchor. Those from before the
    latest rollback belong to a line that was already discarded."""
    since = max((r['generation'] for r in state['rollbacks']), default=0)
    return [r for r in state['ratings'][max(0, len(state['ratings']) - n):]
            if r['generation'] > since and r.get('anchor') == f'g{anchor_gen}' and r.get('anchor_score') is not None]


def terminate(run_id, reason='Terminated by the user'):
    """Kill a live run now (worker and engine processes), without waiting for the generation
    boundary. The uncommitted generation is discarded on resume; an open promotion rung is
    marked abandoned with its alpha still spent. Returns the generation that was lost, if any."""
    import subprocess
    from .locking import LOCK, owner as lock_owner
    path = RUNS / run_id
    state = json.loads((path / 'state.json').read_text(encoding='utf-8'))
    worker = state.get('owner') or {}
    if not worker.get('identity') or identity(worker.get('pid', 0)) != worker['identity']:
        raise ValueError('This run has no live worker to terminate')
    if os.name == 'nt':
        subprocess.run(['taskkill', '/PID', str(worker['pid']), '/T', '/F'], capture_output=True, timeout=30)
    else:
        os.killpg(os.getpgid(worker['pid']), 9)
    deadline = time.monotonic() + 20
    while identity(worker['pid']) == worker['identity']:
        if time.monotonic() > deadline:
            raise RuntimeError('The worker did not exit')
        time.sleep(.2)
    held = lock_owner()
    if held and held.get('run') == run_id:
        shutil.rmtree(LOCK, ignore_errors=True)
    for marker in ('PAUSE', 'STOP', PATCH):
        unlink(path / marker)
    state = json.loads((path / 'state.json').read_text(encoding='utf-8'))   # the worker's last write
    lost = state.get('active_generation')
    stage = f'Terminated during generation {lost}; its unfinished work is discarded on resume' if lost \
        else 'Terminated at a generation boundary'
    state.update(status='terminated', stage=stage, progress=None, error=None, terminated=time.time(),
                 owner=None, updated=time.time())
    atomic_json(path / 'state.json', state)
    with (path / 'run.log').open('a', encoding='utf-8') as out:
        out.write(f'[{datetime.now():%Y-%m-%d %H:%M:%S}] {reason}: {stage}\n')
    return lost


FUTILE_PAIRS = 240       # a rung whose candidate is not ahead after this many pairs ends without a verdict
STEPS_LABEL = dict(selfplay='Self-play', train='Training', telemetry='Anchor telemetry', panel='Panel',
                   bot='Built-in bot', promotion='Promotion', commit='Commit')


def parse(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument('--run-id', help='folder name for a new run under logs/perpetual')
    mode.add_argument('--resume', help='continue an existing run; any recipe flags given are recorded changes')
    mode.add_argument('--terminate', metavar='RUN_ID', help='kill a live run now; its unfinished generation is discarded')
    ap.add_argument('--init', help='start a new run from this saved model instead of a random network')
    ap.add_argument('--name', help='display name for a new run')
    ap.add_argument('--smoke', action='store_true', help='tiny budgets that exercise every stage')
    ap.add_argument('--preset', choices=sorted(PRESETS), help='settings of a new run; flags given besides it win. '
                    '"continue": train on from the recommended model')
    ap.add_argument('--companion', action='store_true',
                    help="run beside the compute lock's holder without taking the lock (a league's exploiter)")
    for key, value in PERPETUAL.items():
        flag = '--' + key.replace('_', '-')
        if type(value) is bool:
            ap.add_argument(flag, dest=key, action=argparse.BooleanOptionalAction, default=None)
        else:
            kind = float if type(value) is float else str if type(value) is str else int
            ap.add_argument(flag, dest=key, type=kind, default=None)
    return ap.parse_args(argv)


def main(argv=None):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    a = parse(argv)
    if a.terminate:
        lost = terminate(a.terminate)
        print(f'Terminated {a.terminate}' + (f'; generation {lost} discarded' if lost else ''))
        return
    given = {k: v for k, v in vars(a).items() if k in PERPETUAL and v is not None}
    if a.resume:
        path = RUNS / a.resume
        if not (path / 'config.json').is_file():
            raise SystemExit(f'No run named {a.resume} under {relative(RUNS)}')
        saved = json.loads((path / 'config.json').read_text(encoding='utf-8'))
        config = dict(validate(dict(LEGACY, **saved), PERPETUAL), smoke=bool(saved.get('smoke')))
        name = None
    else:
        base = {**PERPETUAL, **PRESETS.get(a.preset, {}), **(SMOKE if a.smoke else {})}
        if a.preset:
            base['players'] = base['trainers'] = given.get('cores', base['cores'])
        config = validate(given, base)
        config['smoke'] = bool(a.smoke)
        run_id = a.run_id or 'perpetual_' + datetime.now().strftime('%Y%m%d_%H%M%S_') + secrets.token_hex(3)
        path = RUNS / run_id
        if (path / 'state.json').exists():
            raise SystemExit(f'{relative(path)} already exists; use --resume')
        name = a.name
        if a.init and not Path(a.init).is_file():
            raise SystemExit(f'No model at {a.init}')
    path.mkdir(parents=True, exist_ok=True)
    atomic_json(path / 'config.json', config)
    run = Run(path, config, name, companion=a.companion)
    if name:
        run.state['name'] = name
    run.log(f'Run {path.name} · {"resume" if a.resume else "new"} · recipe {json.dumps(config, sort_keys=True)}')
    if a.resume:
        try:
            run.apply_changes(given, 'command line')
        except ValueError as error:
            raise SystemExit(f'Recipe change refused: {error}')
    run.run(None if a.resume else a.init)


if __name__ == '__main__':
    main()
