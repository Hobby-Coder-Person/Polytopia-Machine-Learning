"""One-shot jobs: train a candidate, compare two models, benchmark against the bot.

Every job writes into its own folder: status.json (stage, progress, history,
result), job.log and, for training, candidate.pt. Nothing outside that folder is
modified; a job never replaces another model. Jobs hold logs/loop.lock while
they compute.

  Train-Polytopia.cmd   [--model PATH] [--rounds N] [--games N] [--screen-pairs N] ...
  Playtest-Polytopia.cmd compare A.pt B.pt [--pairs N]
  Playtest-Polytopia.cmd bot MODEL.pt [--games N] [--difficulty 0-3]
"""
import argparse
from datetime import datetime
import json
from pathlib import Path
import secrets
import sys
import time
import traceback

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = 'polylearn'   # noqa: A001

from . import ROOT  # noqa: E402
from .artifact_io import atomic_json  # noqa: E402
from .evidence import evidence, score_interval  # noqa: E402
from .locking import Lock  # noqa: E402
from .recipes import RECIPE, validate  # noqa: E402

DIFFICULTY = {0: 'Easy', 1: 'Normal', 2: 'Hard', 3: 'Crazy'}
JOB = dict(RECIPE, rounds=4, screen_pairs=48, bot_games=48, bot_difficulty=0, search_k=0, seed=None)
MATCH_KEYS = ('modes', 'turns', 'domination_turns', 'glory_turns', 'size', 'tribes', 'match_temperature', 'cores',
              'workers', 'envs_per_worker', 'seed')
JOB_LIMITS = dict(rounds=(1, 10000), screen_pairs=(0, 100000), bot_games=(0, 100000), bot_difficulty=(0, 3), search_k=(0, 64))


class Report:
    def __init__(self, folder, kind, config):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.status = dict(kind=kind, status='running', stage='Starting', progress=None, history=[], result=None,
                           error=None, started=time.time(), config=config)
        self.saved = 0.0
        self.save()

    def log(self, message):
        line = f'[{datetime.now():%H:%M:%S}] {message}'
        print(line, flush=True)
        with (self.folder / 'job.log').open('a', encoding='utf-8') as out:
            out.write(line + '\n')

    def save(self, force=True):
        if force or time.monotonic() - self.saved > 1.5:
            self.status['updated'] = time.time()
            atomic_json(self.folder / 'status.json', self.status)
            self.saved = time.monotonic()

    def stage(self, label, done=None, total=None, force=True):
        self.status['stage'] = label
        self.status['progress'] = dict(label=label, done=done, total=total,
                                       fraction=min(1.0, done / total) if total else None)
        self.save(force)

    def ticker(self, label, noun):
        return lambda done, total, *_: self.stage(f'{label} · {done:,}/{total:,} {noun}', done, total, force=False)


def checked(values, kind):
    defaults = dict(JOB)
    c = validate({k: v for k, v in values.items() if k in defaults}, defaults)
    for key, (low, high) in JOB_LIMITS.items():
        if type(c[key]) is not int or not low <= c[key] <= high:
            raise ValueError(f'{key.replace("_", " ")} must be {low}–{high}')
    for key in ('model', 'opponent'):
        if values.get(key):
            path = Path(values[key])
            path = path if path.is_absolute() else ROOT / path
            if not path.is_file():
                raise ValueError(f'Model not found: {values[key]}')
            c[key] = str(path)
    if kind in ('compare', 'bot') and not c.get('model'):
        raise ValueError('Choose a model')
    if kind == 'compare' and not c.get('opponent'):
        raise ValueError('Choose an opponent model')
    return c


def display(path):
    path = Path(path).resolve()
    return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path)


def describe(scores):
    mean, lo, hi = score_interval(scores)
    verdict = evidence(scores, 0.05) if scores and len(scores) % 2 == 0 else None
    return dict(score=mean, lo=lo, hi=hi, games=len(scores), wins=sum(x == 1 for x in scores),
                draws=sum(x == 0.5 for x in scores), losses=sum(x == 0 for x in scores),
                evidence=verdict)


def run_train(c, report):
    from . import loop, ppo
    from .model import fresh, load, save
    start_name = Path(c['model']).stem if c.get('model') else 'random initialisation'
    if c.get('model'):
        model, meta = load(c['model'])
    else:
        model = fresh(c['seed'], width=c['width'], blocks=c['blocks'])
        save(model, report.folder / 'start.pt', kind='origin', seed=c['seed'])
        c['model'] = str(report.folder / 'start.pt')
    parent = loop.clone(model)
    optimizer = ppo.optimizer_for(model, c['lr'])
    report.log(f'Training from {start_name}: {c["rounds"]} rounds of {c["games"]} games')
    with loop.open_arena(c, c['seed']) as arena:
        for r in range(1, c['rounds'] + 1):
            loop.threads(c, 'selfplay')
            report.stage(f'Round {r}/{c["rounds"]} · self-play', 0, c['games'])
            data, finals, play = loop.selfplay(arena, model, c, c['seed'], r,
                                               progress=report.ticker(f'Round {r}/{c["rounds"]} · self-play', 'games'))
            loop.threads(c, 'train')
            report.stage(f'Round {r}/{c["rounds"]} · training', 0, 1)
            learned = loop.learn(model, optimizer, data, finals, c, seed=c['seed'] + r,
                                 progress=report.ticker(f'Round {r}/{c["rounds"]} · training', 'minibatches'))
            del data
            row = dict(round=r, value_loss=learned['prequential']['value_loss'],
                       value_sign=learned['prequential']['value_sign'], entropy=learned['entropy'],
                       kl=learned['kl'], decisions=play['decisions'], seconds=play['seconds'] + learned['seconds'])
            report.status['history'].append(row)
            report.log(f'Round {r}: value loss {row["value_loss"]:.3f} · entropy {row["entropy"]:.2f} · kl {row["kl"]:.4f}')
        sha = save(model, report.folder / 'candidate.pt', kind='candidate', parent=start_name, rounds=c['rounds'],
                   recipe={k: c[k] for k in RECIPE}, created=time.time())
        result = dict(candidate=display(report.folder / 'candidate.pt'), sha256=sha)
        loop.threads(c, 'selfplay')
        if c['screen_pairs']:
            report.stage('Paired screen against the starting model', 0, 2 * c['screen_pairs'])
            scores, results = loop.match(arena, model, parent, c['screen_pairs'], c, c['seed'], loop.SCREEN, 0,
                                         progress=report.ticker('Paired screen', 'games'))
            result['screen'] = dict(describe(scores), opponent=start_name, modes=loop.by_mode(results, 'a'))
            report.log(f'Screen against {start_name}: {result["screen"]["score"]:.1%} over {len(scores)} games')
        if c['bot_games']:
            label = DIFFICULTY[c['bot_difficulty']]
            report.stage(f'Built-in bot · {label}', 0, c['bot_games'])
            scores, results = loop.bot_match(arena, model, c['bot_games'], c['bot_difficulty'], c, c['seed'], 0,
                                             progress=report.ticker(f'Built-in bot · {label}', 'games'))
            result['bot'] = dict(describe(scores), difficulty=label, modes=loop.by_mode(results))
            report.log(f'Built-in {label} bot: {result["bot"]["score"]:.1%} over {len(scores)} games')
    return result


def run_compare(c, report):
    from . import loop
    from .model import load
    a, _ = load(c['model']); b, _ = load(c['opponent'])
    names = Path(c['model']).stem, Path(c['opponent']).stem
    loop.threads(c, 'selfplay')
    with loop.open_arena(c, c['seed']) as arena:
        report.stage('Paired games', 0, 2 * c['screen_pairs'])
        scores, results = loop.match(arena, a, b, c['screen_pairs'], c, c['seed'], loop.SCREEN, 1,
                                     progress=report.ticker('Paired games', 'games'))
    result = dict(describe(scores), model=names[0], opponent=names[1], modes=loop.by_mode(results, 'a'))
    report.log(f'{names[0]} against {names[1]}: {result["score"]:.1%} over {len(scores)} games')
    return result


def run_bot(c, report):
    from . import loop
    from .model import load
    model, _ = load(c['model'])
    label = DIFFICULTY[c['bot_difficulty']]
    loop.threads(c, 'selfplay')
    with loop.open_arena(c, c['seed']) as arena:
        report.stage(f'Built-in bot · {label}', 0, c['bot_games'])
        scores, results = loop.bot_match(arena, model, c['bot_games'], c['bot_difficulty'], c, c['seed'], 7,
                                         progress=report.ticker(f'Built-in bot · {label}', 'games'))
    result = dict(describe(scores), difficulty=label, model=Path(c['model']).stem, modes=loop.by_mode(results),
                  avg_turns=sum(r.turns for r in results) / len(results) if results else None)
    report.log(f'{Path(c["model"]).stem} against the {label} bot: {result["score"]:.1%} over {len(scores)} games')
    if c['search_k']:
        from .search import TurnSearch, bot_games
        report.stage(f'Built-in bot · {label} · turn search ({c["search_k"]} plans)', 0, c['bot_games'])
        batch = bot_games(c, c['bot_games'], c['bot_difficulty'], c['seed'], block=7, kind=loop.BOT)   # the same games
        with TurnSearch(model, c, k=c['search_k'], workers=c['workers'], size=c['size'], seed=c['seed']) as search:
            searched = search.play(batch, progress=report.ticker(f'Built-in bot · {label} · turn search', 'games'))
        result['search'] = dict(describe([r.score1 for r in searched]), plans=c['search_k'])
        report.log(f'With turn search ({c["search_k"]} plans per turn): {result["search"]["score"]:.1%} over {len(searched)} games')
    return result


RUNNERS = dict(train=run_train, compare=run_compare, bot=run_bot)


def execute(kind, values, folder):
    c = checked(values, kind)
    report = Report(folder, kind, c)
    lock = Lock(Path(folder).name, kind)
    try:
        lock.acquire()
        report.status['result'] = RUNNERS[kind](c, report)
        report.status.update(status='complete', stage='Complete', progress=None, finished=time.time())
        return report.status['result']
    except BaseException as error:  # noqa: BLE001 - recorded, then re-raised
        report.status.update(status='failed', error=f'{type(error).__name__}: {error}', progress=None,
                             stage='Failed', finished=time.time())
        report.log(traceback.format_exc())
        raise
    finally:
        lock.release()
        report.save()


def main(argv=None):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='kind', required=True)
    commands = dict(train=sub.add_parser('train', help='train a separate candidate'),
                    compare=sub.add_parser('compare', help='paired match between two models'),
                    bot=sub.add_parser('bot', help="benchmark a model against the game's bot"))
    commands['compare'].add_argument('model'); commands['compare'].add_argument('opponent')
    commands['compare'].add_argument('--pairs', dest='screen_pairs', type=int)
    commands['bot'].add_argument('model')
    commands['bot'].add_argument('--games', dest='bot_games', type=int)
    commands['bot'].add_argument('--difficulty', dest='bot_difficulty', type=int)
    commands['bot'].add_argument('--search', dest='search_k', type=int, help='also play the games with turn search (plans per turn)')
    commands['train'].add_argument('--model', help='starting model (default: random initialisation)')
    run = sub.add_parser('run', help='run a dashboard job folder (config.json)')
    run.add_argument('folder')
    for name in ('train', 'compare', 'bot'):
        p = commands[name]
        p.add_argument('--out', help='output folder (default logs/manual/<kind>_<time>)')
        for key, value in JOB.items():
            if name != 'train' and key not in MATCH_KEYS:
                continue
            if type(value) is bool:
                p.add_argument('--' + key.replace('_', '-'), dest=key, action=argparse.BooleanOptionalAction, default=None)
                continue
            kind = float if type(value) is float else str if type(value) is str else int
            p.add_argument('--' + key.replace('_', '-'), dest=key, type=kind)
    a = ap.parse_args(argv)
    if a.kind == 'run':
        folder = Path(a.folder)
        config = json.loads((folder / 'config.json').read_text(encoding='utf-8'))
        execute(config['kind'], config['settings'], folder)
        return
    values = {k: v for k, v in vars(a).items() if v is not None and k not in ('kind', 'out')}
    folder = Path(a.out) if a.out else ROOT / 'logs/manual' / f'{a.kind}_{datetime.now():%Y%m%d_%H%M%S}_{secrets.token_hex(2)}'
    result = execute(a.kind, values, folder)
    print(json.dumps(result, indent=2))
    print(f'Outputs: {folder}')


if __name__ == '__main__':
    main()
