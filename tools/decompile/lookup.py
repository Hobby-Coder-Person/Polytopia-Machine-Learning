"""Print the game's decompiled code for a method, and the Core code that ports it.

    python tools/decompile/lookup.py BattleHelpers.GetBattleResults
    python tools/decompile/lookup.py GetDefenceBonus             # every method of that name
    python tools/decompile/lookup.py "MoveAction.Execute*"       # a method and its version branches
    python tools/decompile/lookup.py --core Combat.AttackDamage  # the engine side of a Core function
    python tools/decompile/lookup.py --list Movement             # map entries for one area
    python tools/decompile/lookup.py --check                     # does every map entry still resolve?

Reads decompiled/ (made by tools/decompile/run.py) and tools/decompile/core_map.json.
"""
import argparse
import fnmatch
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "decompiled"
MAP = Path(__file__).resolve().parent / "core_map.json"
CORE = ROOT / "polysharp/src/Polysharp.Core"
HEADER = re.compile(r"^// \S+  --  ")


def load_methods():
    tsv = OUT / "methods.tsv"
    if not tsv.exists():
        sys.exit("decompiled/methods.tsv is missing: run python tools/decompile/run.py first")
    rows = []
    for line in tsv.read_text(encoding="utf-8").splitlines()[1:]:
        rva, cls, method, file, ln = line.split("\t")
        rows.append({"rva": int(rva, 16), "class": cls, "method": method, "file": file, "line": int(ln)})
    return rows


def body(row):
    lines = (OUT / row["file"]).read_text(encoding="utf-8").splitlines()
    start = row["line"] - 1
    end = start + 1
    while end < len(lines) and not HEADER.match(lines[end]) and lines[end] != "/*":
        end += 1
    return "\n".join(lines[start:end]).rstrip()


def find(rows, query):
    """Class.Method (namespace optional, * wildcards), or a bare method name, or a substring."""
    if "." in query:
        cls, _, m = query.rpartition(".")
        def cls_ok(c):
            return fnmatch.fnmatchcase(c, cls) or fnmatch.fnmatchcase(c, "*." + cls)
        hits = [r for r in rows if fnmatch.fnmatchcase(r["method"], m) and cls_ok(r["class"])]
        if hits or "*" in query:
            return hits
    else:
        hits = [r for r in rows if fnmatch.fnmatchcase(r["method"], query)]
        if hits:
            return hits
    q = query.lower().replace("*", "")
    return [r for r in rows if q in f'{r["class"]}.{r["method"]}'.lower()]


def core_names():
    """Type and member names declared in Polysharp.Core."""
    names = set()
    for f in CORE.rglob("*.cs"):
        if "obj" in f.parts or "bin" in f.parts:
            continue
        src = f.read_text(encoding="utf-8")
        names.update(re.findall(r"\b(?:class|record|struct)\s+([A-Z]\w*)", src))
        names.update(re.findall(r"\b([A-Z]\w*)\s*\(", src))
        names.update(re.findall(r"case ([A-Z]\w*) \w+:", src))
        names.update(re.findall(r'case "([A-Z]\w*)"', src))
    return names


def check(cmap, rows):
    names = core_names()
    bad = 0
    for area in cmap["areas"]:
        for e in area["entries"]:
            member = e["core"].split(".")[-1]
            if member not in names:
                print(f'core   missing: {e["core"]}  ({area["area"]})')
                bad += 1
            for x in e["engine"]:
                if not find(rows, x) or ("*" not in x and "." in x and not any(
                        r["method"] == x.rpartition(".")[2] for r in find(rows, x))):
                    print(f'engine missing: {x}  <- {e["core"]}')
                    bad += 1
    total = sum(len(a["entries"]) for a in cmap["areas"])
    print(f"{total} entries, {bad} problems")
    return 1 if bad else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("query", nargs="?")
    ap.add_argument("--core", help="a Core function (File.Method or Method) to show the engine side of")
    ap.add_argument("--list", metavar="AREA", nargs="?", const="", help="list map entries (optionally one area)")
    ap.add_argument("--check", action="store_true", help="verify every map entry against Core and decompiled/")
    ap.add_argument("--max", type=int, default=6, help="most method bodies to print (default 6)")
    a = ap.parse_args()
    cmap = json.loads(MAP.read_text(encoding="utf-8"))

    if a.list is not None:
        for area in cmap["areas"]:
            if a.list.lower() in area["area"].lower():
                print(f'## {area["area"]}  ({", ".join(area["core"])})')
                for e in area["entries"]:
                    print(f'  {e["core"]:<44} <- {", ".join(e["engine"])}')
        return 0

    rows = load_methods()
    if a.check:
        return check(cmap, rows)

    if a.core:
        queries = []
        for area in cmap["areas"]:
            for e in area["entries"]:
                if e["core"] == a.core or e["core"].endswith("." + a.core):
                    print(f'# {e["core"]}  ({area["area"]})' + (f' -- {e["note"]}' if e.get("note") else ""))
                    queries += e["engine"]
        if not queries:
            sys.exit(f"{a.core} is not in core_map.json")
    elif a.query:
        queries = [a.query]
    else:
        ap.print_help()
        return 0

    shown, seen = 0, set()
    for q in queries:
        hits = [r for r in find(rows, q) if (r["file"], r["line"]) not in seen]
        if not hits:
            print(f"// {q}: not in decompiled/ (not decompiled, inlined, or another assembly)\n")
        for r in hits:
            if shown >= a.max:
                print(f"// ... more matches; raise --max")
                return 0
            seen.add((r["file"], r["line"]))
            print(f'// decompiled/{r["file"]}:{r["line"]}')
            print(body(r))
            print()
            shown += 1
        if not a.core and hits:
            full = f'{hits[0]["class"]}.{hits[0]["method"]}'
            for area in cmap["areas"]:
                for e in area["entries"]:
                    if any(find([hits[0]], x) and fnmatch.fnmatchcase(hits[0]["method"], x.rpartition(".")[2] or x)
                           for x in e["engine"]):
                        print(f'// {full} is ported by Core {e["core"]}' + (f' -- {e["note"]}' if e.get("note") else ""))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BrokenPipeError:      # piped into head
        pass
