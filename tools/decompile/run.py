"""Decompile the installed game's logic into readable, per-class C files.

    python tools/decompile/run.py [--ghidra DIR] [--cpp2il EXE] [--assemblies A,B] [--force]

Steps (each cached against the game binary; --force redoes them all):

  1. Cpp2IL       stub assemblies with every method's RVA and every field's offset
  2. Il2CppIndex  those attributes as one JSON index (types, layouts, signatures)
  3. resolve_metadata.py
                  boots the runtime headless and names the metadata slots, inlined
                  generic copies, vtables, static fields and IL2CPP helpers
  4. Ghidra       headless, no auto-analysis: types, labels and signatures applied,
                  then the selected assemblies decompiled in parallel
  5. organize.py  one file per class under decompiled/<Assembly>/<Namespace>/

Output goes to decompiled/ (game-derived, never committed). Nothing in the game folder
is modified; Ghidra works on a copy of GameAssembly.dll.

Tools are found here: Cpp2IL from --cpp2il, $CPP2IL, or MelonLoader's copy in the game
folder; Ghidra from --ghidra or $GHIDRA_INSTALL_DIR. Neither is downloaded.
"""
import argparse
import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from polysharp.locate import game_dir  # noqa: E402

OUT = ROOT / "decompiled"
WORK = OUT / "_work"          # Ghidra refuses project paths with a folder starting with "."


def fingerprint(path):
    st = path.stat()
    return f"{st.st_size}-{int(st.st_mtime)}"


def step(name, done_marker, key, force, fn):
    marker = WORK / f"{done_marker}.done"
    if not force and marker.exists() and marker.read_text() == key:
        print(f"[{name}] up to date")
        return
    print(f"[{name}] running")
    fn()
    marker.write_text(key)


def find_cpp2il(arg, game):
    for c in (arg, os.environ.get("CPP2IL"),
              game / "MelonLoader/Dependencies/Il2CppAssemblyGenerator/Cpp2IL/Cpp2IL.exe"):
        if c and Path(c).is_file():
            return Path(c)
    sys.exit("Cpp2IL not found: pass --cpp2il, set CPP2IL, or install MelonLoader in the game folder "
             "(it ships Cpp2IL 2022.1). This script does not download tools.")


def find_ghidra(arg):
    for c in (arg, os.environ.get("GHIDRA_INSTALL_DIR")):
        if c and (Path(c) / "support/analyzeHeadless.bat").is_file():
            return Path(c)
    sys.exit("Ghidra not found: pass --ghidra <install dir> or set GHIDRA_INSTALL_DIR (Ghidra 11.3+; needs JDK 21).")


def run(cmd, log, **kw):
    with open(log, "w", encoding="utf-8", errors="replace") as f:
        p = subprocess.run([str(c) for c in cmd], stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kw)
    if p.returncode != 0:
        sys.exit(f"failed ({p.returncode}): {cmd[0]}; see {log}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ghidra")
    ap.add_argument("--cpp2il")
    ap.add_argument("--assemblies", default="GameLogicAssembly",
                    help="comma list of assemblies to decompile (default: GameLogicAssembly)")
    ap.add_argument("--only", help="comma list of method label prefixes, for a quick test (e.g. BattleHelpers__)")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()

    game = Path(game_dir()[0] if isinstance(game_dir(), tuple) else game_dir())
    binary = game / "GameAssembly.dll"
    version = (game / "version.txt").read_text(encoding="utf-8").strip() if (game / "version.txt").exists() else "?"
    cpp2il = find_cpp2il(a.cpp2il, game)
    ghidra = find_ghidra(a.ghidra)
    WORK.mkdir(parents=True, exist_ok=True)
    # a step reruns when the binary, the options or the pipeline's own code change
    def code_hash(*paths):
        h = hashlib.sha256()
        for p in paths:
            for f in sorted(Path(p).rglob("*")) if Path(p).is_dir() else [Path(p)]:
                if f.is_file() and f.suffix in (".py", ".cs", ".java", ".csproj"):
                    h.update(f.read_bytes())
        return h.hexdigest()[:12]
    base_key = fingerprint(binary)
    index_key = f"{base_key}|{code_hash(HERE / 'Il2CppIndex' / 'Program.cs')}"
    key = f"{index_key}|{a.assemblies}|{a.only}|{code_hash(HERE / 'resolve_metadata.py', HERE / 'ghidra')}"
    print(f"game {game} (build {version}); Cpp2IL {cpp2il}; Ghidra {ghidra}")

    stubs = WORK / "cpp2il"
    index = WORK / "index.json"
    meta = WORK / "metadata.json"
    jsonl = WORK / "decompiled.jsonl"

    def do_cpp2il():
        shutil.rmtree(stubs, ignore_errors=True)
        # the attribute injector writes [Address]/[FieldOffset]; without it the stubs carry no RVAs
        run([cpp2il, "--game-path", game, "--exe-name", "Polytopia", "--use-processor", "attributeinjector",
             "--output-as", "dll_empty", "--output-to", stubs], WORK / "cpp2il.log", cwd=WORK)
    step("cpp2il", "cpp2il", base_key, a.force, do_cpp2il)

    def do_index():
        bin_dir = WORK / "il2cppindex"
        run(["dotnet", "build", HERE / "Il2CppIndex" / "Il2CppIndex.csproj", "-c", "Release", "-o", bin_dir,
             "--nologo", "-v", "q"], WORK / "il2cppindex_build.log")
        run(["dotnet", bin_dir / "Il2CppIndex.dll", stubs, index], WORK / "il2cppindex.log")
    step("index", "index", index_key, a.force, do_index)

    def do_meta():
        run([sys.executable, HERE / "resolve_metadata.py", index, meta, "--assemblies", a.assemblies],
            WORK / "resolve_metadata.log", cwd=ROOT)
    step("metadata", "metadata", key, a.force, do_meta)

    def do_ghidra():
        copy = WORK / "bin" / "GameAssembly.dll"
        copy.parent.mkdir(exist_ok=True)
        shutil.copy2(binary, copy)
        proj = WORK / "ghidra_project"
        proj.mkdir(exist_ok=True)
        cmd = [ghidra / "support/analyzeHeadless.bat", proj, "poly", "-import", copy, "-overwrite", "-noanalysis",
               "-scriptPath", HERE / "ghidra", "-postScript", "PolyDecompile.java", index, meta, jsonl,
               a.assemblies.replace(",", "+")]          # cmd.exe would split at the commas
        if a.only:
            cmd.append(a.only.replace(",", "+"))
        run(cmd, WORK / "ghidra.log")
        log = (WORK / "ghidra.log").read_text(encoding="utf-8", errors="replace")
        if "DONE decompiled" not in log:
            sys.exit(f"Ghidra script did not finish; see {WORK / 'ghidra.log'}")
    step("ghidra", "ghidra", key, a.force, do_ghidra)

    print("[organize] running")
    for child in OUT.iterdir():
        if child.name != "_work":
            shutil.rmtree(child) if child.is_dir() else child.unlink()
    run([sys.executable, HERE / "organize.py", index, meta, jsonl, OUT], WORK / "organize.log")
    print((WORK / "organize.log").read_text(encoding="utf-8").strip())

    readme = OUT / "README.md"
    readme.write_text(README.format(
        date=datetime.date.today().isoformat(), version=version, game=game,
        sha=hashlib.sha256(binary.read_bytes()).hexdigest()[:16], assemblies=a.assemblies,
        cpp2il=cpp2il.name, ghidra=ghidra.name), encoding="utf-8")
    print(f"done -> {OUT}")


README = """# Decompiled game logic (local, not committed)

Generated {date} by `tools/decompile/run.py` from the installed game
(build {version}, `GameAssembly.dll` sha256 {sha}…, {game}).
Assemblies: {assemblies}. Tools: {cpp2il}, {ghidra}.

This folder is derived from the game binary and stays on this machine
(`.gitignore`). Regenerate it after a game update; the parity docs cite
methods by class and name, so they survive a rebuild even when RVAs move.

- `<Assembly>/<Namespace>/<Class>.c`: the class layout (fields with offsets,
  vtable slots, static fields), then every method with its C# signature, RVA
  and decompiled body. Nested and compiler-generated types (`<>c`,
  `DisplayClass`, iterators) follow their outer class.
- `<Assembly>/enums.cs`: every enum with its values.
- `methods.tsv`: RVA, class, method, file and line, for lookups
  (`python tools/decompile/lookup.py <Class.Method>`).

Reading the C: see "Reading the output" in `docs/engine/decompiling.md`.
"""

if __name__ == "__main__":
    main()
