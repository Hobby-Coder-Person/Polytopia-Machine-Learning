"""Compare two decompiles of the game logic method by method, after a game update.

    python tools/decompile/diff_builds.py OLD_DIR NEW_DIR [--assembly GameLogicAssembly] [--show N]

OLD_DIR and NEW_DIR are decompiled/ folders (run.py output). Bodies are compared
after removing what moves between builds without changing behaviour: RVAs, code and
data addresses, Ghidra's address-derived labels and the per-method init-flag names.
Prints added, removed and changed methods (and changed class layouts), most
interesting first; --show N prints a unified diff of the first N changed bodies.
"""
import argparse
import difflib
import re
from pathlib import Path

HEADER = re.compile(r'^// (\S+)  --  (.*)$')
NOISE = [
    (re.compile(r'^//\s+RVA 0x[0-9A-Fa-f]+, \d+ bytes$', re.M), '// RVA'),
    (re.compile(r'\b(FUN|LAB|DAT|PTR|switchD|caseD|code_r0x|joined_r0x|thunk_FUN|s_Il2CppMethodInitialized|UNK|SUB|BYTE|_DAT)_[0-9A-Fa-f_]+'), r'\1_X'),
    (re.compile(r'0x18[0-9a-fA-F]{7}\b'), '0xADDR'),
    (re.compile(r'\b(param|local|uStack|lStack|iStack|pcStack|puStack|auStack|pUStack|pPStack|pLStack|pGStack|bStack|cStack|sStack|fStack|dStack|uStackX|lStackX|pPStackX|pUStackX)_[0-9a-fA-F]+\b'), r'\1_N'),
]


def split_methods(text):
    """{label: (signature, body)} and the leading class-layout comment."""
    out, layout = {}, []
    cur, sig, buf = None, None, []
    for line in text.splitlines():
        m = HEADER.match(line)
        if m:
            if cur:
                out[cur] = (sig, '\n'.join(buf))
            cur, sig, buf = m.group(1), m.group(2), []
            # overloads share a name: key by the signature too
            cur = f'{cur} :: {sig}'
            continue
        (buf if cur else layout).append(line)
    if cur:
        out[cur] = (sig, '\n'.join(buf))
    return out, '\n'.join(layout)


CALL = re.compile(r'\b([A-Za-z_][A-Za-z0-9_]*__[A-Za-z0-9_]+)\s*\(')
FIELD = re.compile(r'->([A-Za-z_][A-Za-z0-9_]*)')
LITERAL = re.compile(r'(?<![\w.])(-?\d+|0x[0-9a-fA-F]{1,4})(?![\w.])')
STRLIT = re.compile(r'\bStringLiteral_[A-Za-z0-9_]+')
ENUMISH = re.compile(r'[=!<>]=\s*([A-Z][A-Za-z0-9]+)\b|\(\s*\w+\s*,\s*([A-Z][A-Za-z0-9]+)\s*,')


def fingerprint(body):
    """What a body does, independent of the compiler's register and stack layout:
    the callees, fields read or written, string literals, small constants and
    enum-named arguments, as a sorted multiset."""
    toks = []
    toks += ['call:' + m for m in CALL.findall(body)]
    toks += ['field:' + m for m in FIELD.findall(body) if not m.startswith('field_0x')]
    toks += ['str:' + m for m in STRLIT.findall(body)]
    toks += ['lit:' + m for m in LITERAL.findall(body) if not m.startswith('0x') or len(m) <= 6]
    for a, b in ENUMISH.findall(body):
        toks.append('enum:' + (a or b))
    return '\n'.join(sorted(toks))


def normalise(body):
    for rx, rep in NOISE:
        body = rx.sub(rep, body)
    return fingerprint(body) if SEMANTIC else body


SEMANTIC = True


def load(root, assembly):
    methods, layouts = {}, {}
    base = Path(root) / assembly
    for f in sorted(base.rglob('*.c')):
        rel = str(f.relative_to(base))
        ms, lay = split_methods(f.read_text(encoding='utf-8', errors='replace'))
        layouts[rel] = normalise(lay)
        for k, (sig, body) in ms.items():
            methods[k] = (rel, normalise(body))
    return methods, layouts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('old')
    ap.add_argument('new')
    ap.add_argument('--assembly', default='GameLogicAssembly')
    ap.add_argument('--show', type=int, default=0)
    ap.add_argument('--filter', default='', help='regex on method labels')
    args = ap.parse_args()
    om, ol = load(args.old, args.assembly)
    nm, nl = load(args.new, args.assembly)
    flt = re.compile(args.filter) if args.filter else None
    keep = (lambda k: flt.search(k)) if flt else (lambda k: True)
    added = sorted(k for k in nm.keys() - om.keys() if keep(k))
    removed = sorted(k for k in om.keys() - nm.keys() if keep(k))
    changed = sorted((k for k in om.keys() & nm.keys() if om[k][1] != nm[k][1] and keep(k)),
                     key=lambda k: -abs(len(nm[k][1]) - len(om[k][1])))
    lay = sorted(k for k in ol.keys() & nl.keys() if ol[k] != nl[k])
    print(f'methods: old {len(om)}, new {len(nm)}; added {len(added)}, removed {len(removed)}, '
          f'changed {len(changed)}; class layouts changed {len(lay)}; '
          f'class files added {len(nl.keys() - ol.keys())}, removed {len(ol.keys() - nl.keys())}')
    for title, keys in (('ADDED', added), ('REMOVED', removed)):
        print(f'\n== {title} ({len(keys)})')
        for k in keys:
            print('  ', k)
    print(f'\n== CHANGED ({len(changed)})')
    for k in changed:
        d = sum(1 for l in difflib.unified_diff(om[k][1].splitlines(), nm[k][1].splitlines(), n=0)
                if l[:1] in '+-' and l[:3] not in ('+++', '---'))
        print(f'   {d:5d} lines  {k}')
    print(f'\n== CLASS FILES ADDED: {sorted(nl.keys() - ol.keys())}')
    print(f'== CLASS FILES REMOVED: {sorted(ol.keys() - nl.keys())}')
    print(f'== LAYOUTS CHANGED ({len(lay)})')
    for k in lay:
        print('  ', k)
        for l in difflib.unified_diff(ol[k].splitlines(), nl[k].splitlines(), n=0, lineterm=''):
            if l[:1] in '+-' and l[:3] not in ('+++', '---'):
                print('      ', l)
    for k in changed[:args.show]:
        print(f'\n######## {k}')
        for l in difflib.unified_diff(om[k][1].splitlines(), nm[k][1].splitlines(), 'old', 'new', n=2, lineterm=''):
            print(l)


if __name__ == '__main__':
    main()
