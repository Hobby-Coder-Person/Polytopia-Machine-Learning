"""Check that the files about to be published hold no personal details, no game files and no broken links.

  python tools/check_release.py            # the files git tracks (or would track)
  python tools/check_release.py FOLDER     # every file of an unpacked release

Looks for home folders, e-mail addresses, private network addresses, keys, and this machine's own
user and host name; for folders that come from the game; and for relative links in the documentation
that lead nowhere. Exits 1 if it finds anything. CI runs it on every push.
"""
import getpass
import os
from pathlib import Path
import re
import socket
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
GAME = re.compile(r'^(gamedata|dumps|decompiled|baseline_v123|traces|logs|polysharp/tests/fixtures|dashboard/web/assets)/'
                  r'|(^|/)(GameAssembly\.dll|global-metadata\.dat|[^/]+\.unity3d|polytopia\.local\.json)$')
PLACEHOLDER = r'(?:USER|YOU|NAME|USERNAME|Public|Default|runneradmin)\b'
PATTERNS = {
    'home folder': re.compile(rf'(?i:\b[a-z]:[\\/]+users[\\/]+)(?!{PLACEHOLDER})[\w.-]+|/(?:home|Users)/(?!{PLACEHOLDER})[a-z][\w.-]+/'),
    'e-mail address': re.compile(r'\b[\w.+-]+@(?!users\.noreply\.github\.com|example\.(?:com|org))[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|edu|io|dev|co|uk|au|de|me)\b'),
    'private address': re.compile(r'\b(?:192\.168|10\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b'),
    'key or token': re.compile(r'\b(?:gh[pousr]_\w{30,}|github_pat_\w{30,}|AKIA[0-9A-Z]{16}|sk-[\w-]{30,})|-----BEGIN [A-Z ]*PRIVATE KEY-----'),
}
LINK = re.compile(r'\]\(([^)#\s]+)(#[^)\s]*)?\)')


def tracked():
    out = subprocess.run(['git', 'ls-files', '-z', '--cached', '--others', '--exclude-standard'], cwd=ROOT, capture_output=True, check=True).stdout
    return sorted(f for f in out.decode('utf-8').split('\0') if f and (ROOT / f).is_file())


def own_names():
    """This machine's user and host name, when they are distinctive enough to search for."""
    names = {getpass.getuser(), socket.gethostname(), Path.home().name}
    common = {'runneradmin', 'runner', 'admin', 'administrator', 'user', 'root', 'desktop', 'laptop'}
    return [n for n in names if len(n) >= 5 and n.lower() not in common]


def anchors(text):
    """The heading anchors GitHub gives a Markdown page."""
    found, fenced = set(), False
    for line in text.splitlines():
        if line.startswith('```'):
            fenced = not fenced
        if fenced or not re.match(r'#{1,6} ', line):
            continue
        title = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', line.lstrip('#').strip()).lower()
        slug = base = re.sub(r'[^\w\- ]', '', title).replace(' ', '-')
        n = 0
        while slug in found:
            n += 1
            slug = f'{base}-{n}'
        found.add(slug)
    return found


def check(root, files):
    problems = []
    known, own = set(files), own_names()
    folders = {p.as_posix() for f in files for p in Path(f).parents}
    ownre = re.compile('|'.join(rf'(?<![A-Za-z0-9]){re.escape(n)}(?![A-Za-z0-9])' for n in own), re.I) if own else None
    pages = {}
    for name in files:
        if GAME.search(name):
            problems.append(f'{name}: comes from the game or this machine')
        raw = (root / name).read_bytes()
        for text in (raw.decode('utf-8', 'replace'), raw.decode('utf-16-le', 'ignore') if b'\0' in raw[:4096] else ''):
            for kind, pattern in PATTERNS.items():
                if b'\0' in raw[:4096] and kind == 'private address':
                    continue
                hit = pattern.search(text)
                if hit:
                    problems.append(f'{name}:{text.count(chr(10), 0, hit.start()) + 1}: {kind} {hit.group(0)!r}')
            hit = ownre.search(text) if ownre else None
            if hit:
                problems.append(f'{name}:{text.count(chr(10), 0, hit.start()) + 1}: this machine\'s user or host name')
        if name.endswith('.md'):
            pages[name] = raw.decode('utf-8')
    marks = {name: anchors(text) for name, text in pages.items()}
    for name, text in pages.items():
        targets = [(m.group(1), m.group(2)) for m in LINK.finditer(text)] + [('', a) for a in re.findall(r'\]\((#[^)\s]+)\)', text)]
        for target, anchor in targets:
            if re.match(r'[a-z]+:', target):
                continue
            path = os.path.normpath(os.path.join(os.path.dirname(name), target)).replace('\\', '/') if target else name
            if path not in known and path not in folders:
                problems.append(f'{name}: broken link {target}')
            elif anchor and path in marks and anchor[1:] not in marks[path]:
                problems.append(f'{name}: no heading {anchor} in {path}')
    return problems


def main():
    root = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT
    files = sorted(p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()) if len(sys.argv) > 1 else tracked()
    problems = check(root, files)
    print('\n'.join(problems) if problems else f'{len(files)} files checked: nothing personal, no game files, no broken links.')
    sys.exit(bool(problems))


if __name__ == '__main__':
    main()
