"""Build the release download: every tracked file plus the compiled engine driver.

  python tools/package_release.py v0.2.0

Writes dist/Polytopia-ML-<version>.zip, its SHA-256, and dist-notes.md (the version's part of CHANGELOG.md).
Stops if the version does not match pyproject.toml or tools/check_release.py finds a problem in the package.
"""
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
BIN = 'polysharp/src/Polysharp.Cli/bin/Release/net9.0'
REPO = 'https://github.com/Hobby-Coder-Person/Polytopia-Machine-Learning'


def notes(version):
    text = (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
    part = re.search(rf'^## {re.escape(version)}\b.*?\n(.*?)(?=^## |\Z)', text, re.S | re.M)
    if not part:
        sys.exit(f'CHANGELOG.md has no section for {version}')
    body = re.sub(r'\]\((?!https?:|#)([^)]+)\)', rf']({REPO}/blob/v{version}/\1)', part.group(1).strip())
    return (f'**Download `Polytopia-ML-{version}.zip`**, unzip it and double-click `Dashboard-Polytopia.cmd`. You need The Battle of Polytopia '
            f'(Steam, Windows), 64-bit Python 3.10+ and the .NET 9 runtime.\n\n{body}\n')


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    version = sys.argv[1].removeprefix('v')
    declared = re.search(r'^version = "(.+)"', (ROOT / 'pyproject.toml').read_text(encoding='utf-8'), re.M).group(1)
    if version != declared:
        sys.exit(f'pyproject.toml says {declared}, not {version}')
    text = notes(version)
    tracked = subprocess.run(['git', 'ls-files', '-z'], cwd=ROOT, capture_output=True, check=True).stdout.decode('utf-8').split('\0')
    dist = ROOT / 'dist'
    dist.mkdir(exist_ok=True)
    name = f'Polytopia-ML-{version}'
    with tempfile.TemporaryDirectory() as scratch:
        folder = Path(scratch) / name
        for file in filter(None, tracked):
            (folder / file).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / file, folder / file)
        subprocess.run(['dotnet', 'build', folder / 'polysharp/src/Polysharp.Cli', '-c', 'Release', '--nologo'], check=True)
        for path in folder.glob('polysharp/src/*/obj'):
            shutil.rmtree(path)
        for path in folder.glob('polysharp/src/*/bin'):
            if path.parent.name != 'Polysharp.Cli':
                shutil.rmtree(path)
        for path in (folder / BIN).glob('*.pdb'):
            path.unlink()
        if not (folder / BIN / 'polysharp.dll').is_file():
            sys.exit('The build left no polysharp.dll')
        subprocess.run([sys.executable, ROOT / 'tools/check_release.py', folder], check=True)
        archive = dist / f'{name}.zip'
        with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as out:
            for path in sorted(p for p in folder.rglob('*') if p.is_file()):
                out.write(path, f'{name}/{path.relative_to(folder).as_posix()}')
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    (dist / f'{name}.zip.sha256').write_text(f'{digest}  {archive.name}\n', encoding='utf-8', newline='\n')
    (ROOT / 'dist-notes.md').write_text(text, encoding='utf-8')
    print(f'{archive} · {archive.stat().st_size / 1e6:.1f} MB · {digest}')


if __name__ == '__main__':
    main()
