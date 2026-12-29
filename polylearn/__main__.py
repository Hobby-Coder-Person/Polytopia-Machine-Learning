"""One command for everything: python -m polylearn COMMAND [options]

``python -m polylearn COMMAND --help`` explains a command's own options.
"""
from importlib import import_module
import runpy
import sys

from . import ROOT

# name: (what it does, module under polylearn or script under the project, arguments put before the user's)
COMMANDS = {
    'Start': {
        'studio': ('open Polytopia Studio in the browser', 'dashboard/launch.py', ()),
        'doctor': ('check that this PC is ready, and say what is missing', None, ()),
    },
    'Train': {
        'run': ('start, resume or terminate an open-ended self-play run', 'perpetual', ()),
        'train': ('train one separate candidate', 'jobs', ('train',)),
        'imitate': ("learn from the game's own AI", 'imitate', ()),
        'ensemble': ('join models into one that votes on every move', 'tools/ensemble.py', ()),
        'distill': ('teach one network to play like a stronger, slower one', 'tools/distill_ensemble.py', ()),
        'fit-critic': ('give a model a value that predicts the result', 'tools/fit_critic.py', ()),
    },
    'Measure': {
        'compare': ('seat-reversed match between two models', 'jobs', ('compare',)),
        'bot': ("a model against the game's AI", 'jobs', ('bot',)),
        'range': ('models over every map size, player count and mode', 'tools/range_eval.py', ()),
        'search': ("turn search against the game's AI", 'search', ()),
        'watch': ('record one game for the Watch page', 'spectate', ()),
        'capacity': ('is the network too small?', 'capacity', ()),
    },
}


def usage():
    lines = [__doc__.strip()]
    for group, commands in COMMANDS.items():
        lines += ['', group + ':'] + [f'  {name:<11} {text}' for name, (text, _, _) in commands.items()]
    return '\n'.join(lines)


def doctor():
    """The Start page's checklist as text; returns the exit code (0: ready)."""
    sys.path.insert(0, str(ROOT / 'dashboard'))
    import readiness
    import store
    result = readiness.summary(store.catalog())
    for item in result['checks']:
        ok = item['status'] == 'ok'
        print(f'{"ok" if ok else "--" if not item["required"] else "NO":>3}  {item["title"]}: {item["detail"]}')
        if not ok and item['required'] and item.get('command'):
            print(f'       to fix it: {item["command"]}')
    print('\nReady.' if result['ready'] else f'\n{result["done"]} of {result["total"]} done. '
          '"python dashboard/setup_task.py all" does the rest; docs/guides/setup.md explains each step.')
    return 0 if result['ready'] else 1


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    argv = sys.argv[1:] if argv is None else list(argv)
    if not argv or argv[0] in ('-h', '--help', 'help'):
        print(usage())
        return 0
    known = {name: entry for commands in COMMANDS.values() for name, entry in commands.items()}
    if argv[0] not in known:
        print(f'Unknown command: {argv[0]}\n\n{usage()}', file=sys.stderr)
        return 2
    _, where, before = known[argv[0]]
    rest = [*before, *argv[1:]]
    if where is None:
        return doctor()
    if where.endswith('.py'):
        sys.argv = [str(ROOT / where), *rest]
        runpy.run_path(sys.argv[0], run_name='__main__')
    else:
        sys.argv[0] = ' '.join(['python -m polylearn', *argv[:0 if before else 1]])
        import_module('polylearn.' + where).main(rest)
    return 0


if __name__ == '__main__':
    sys.exit(main())
