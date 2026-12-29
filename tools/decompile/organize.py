"""Lay the Ghidra output out as one readable file per game class.

    python tools/decompile/organize.py index.json metadata.json decompiled.jsonl out_dir

Writes, for each assembly that was decompiled:

    <out>/<Assembly>/<Namespace>/<Class>.c   the class layout as a comment (fields with
                                             offsets, base class, vtable, statics), then each
                                             method: C# signature, RVA and decompiled body;
                                             nested and compiler-generated types follow
                                             their outer class
    <out>/<Assembly>/enums.cs                every enum with its values
    <out>/methods.tsv                        RVA, class, method, file, line (for lookups)
"""
import collections
import json
import re
import sys
from pathlib import Path


def outer_of(full, types):
    """The top-level type a (possibly nested) type belongs to."""
    parts = full.split(".")
    for i in range(1, len(parts) + 1):
        if ".".join(parts[:i]) in types:
            return ".".join(parts[:i])
    return full


def namespace_of(top, types):
    parts = top.split(".")
    for i in range(len(parts) - 1, 0, -1):
        if ".".join(parts[:i]) not in types:
            return ".".join(parts[:i])
    return ""


KEY_NAMES = {"bool": "bool", "i8": "sbyte", "u8": "byte", "i16": "short", "u16": "ushort", "i32": "int",
             "u32": "uint", "i64": "long", "u64": "ulong", "f32": "float", "f64": "double", "char": "char",
             "void": "void", "ptr": "IntPtr"}


def key_name(k, cnames):
    if k == "obj":
        return "object"
    if k.startswith("p:"):
        return KEY_NAMES.get(k[2:], k[2:])
    if k.startswith("a:"):
        return key_name(k[2:], cnames) + "[]"
    if k.startswith("*:"):
        return "ref " + key_name(k[2:], cnames)
    c = k[2:]
    return cnames.get(c, c)


def short(full, ns):
    return full[len(ns) + 1:] if ns and full.startswith(ns + ".") else full


def layout_comment(t, cnames, meta, ns):
    lines = []
    kind = t["kind"]
    name = short(t["name"], ns)
    if kind == "enum":
        return []
    base = cnames.get(t.get("base") or "", t.get("base"))
    head = f"{kind} {name}" + (f" : {base}" if base and base not in ("System.Object", "System.ValueType") else "")
    lines.append(head)
    for f in t.get("fields", []):
        # same field names as the decompiled code: auto-property backing fields lose their wrapper
        name = re.sub(r"^<(.+)>k__BackingField$", r"\1", f[0])
        lines.append(f"    0x{f[1]:03X}  {key_name(f[2], cnames):<28} {name}")
    st = meta["statics"].get(t["name"])
    if st:
        lines.append("  static (klass->static_fields):")
        for n, off, ty in st:
            kind = re.sub(r"(?:[A-Za-z_][A-Za-z0-9_]*\.)+(?=[A-Za-z_])", "", ty)
            lines.append(f"    0x{off:03X}  {kind:<28} {n}")
    vt = meta["vtables"].get(t["name"])
    if vt and not all(n.startswith("System.Object.") for n in vt):
        lines.append(f"  vtable (klass + 0x{meta['layout']['vtable']:X}, 16 bytes per slot):")
        for i, n in enumerate(vt):
            lines.append(f"    [{i:2}] +0x{meta['layout']['vtable'] + 16 * i:03X}  {n}")
    return lines


def main():
    index_p, meta_p, jsonl_p, out_p = map(Path, sys.argv[1:5])
    index = json.loads(index_p.read_text(encoding="utf-8"))
    meta = json.loads(meta_p.read_text(encoding="utf-8"))
    types = {t["name"]: t for t in index["types"] if "generic_of" not in t}
    cnames = {t["c"]: t["name"] for t in index["types"]}
    bodies = {}
    for line in jsonl_p.read_text(encoding="utf-8").splitlines():
        o = json.loads(line)
        bodies[o["rva"]] = o
    aliases = []                                 # folded methods: point their lookup at the shared body

    # declaration order of methods per type, from the index
    methods_by_type = collections.defaultdict(list)
    asms = {o["asm"] for o in bodies.values()}
    for m in index["methods"]:
        if m["asm"] in asms:
            methods_by_type[m["type"]].append(m)
    first_owner = {}
    for m in index["methods"]:
        if m["rva"]:
            first_owner.setdefault(m["rva"], m)

    files = collections.defaultdict(list)       # (asm, top) -> [type names]
    for full, t in types.items():
        if t["asm"] in asms:
            files[(t["asm"], outer_of(full, types))].append(full)

    tsv = ["rva\tclass\tmethod\tfile\tline"]
    enums = collections.defaultdict(list)
    written = 0
    for (asm, top), members in sorted(files.items()):
        ns = namespace_of(top, types)
        rel = Path(asm) / (ns.replace(".", "/") if ns else "_global") / (re.sub(r"[<>`|]", "_", short(top, ns)) + ".c")
        out = [f"// {top}  ({asm})", "// Decompiled from the installed GameAssembly.dll; see decompiled/README.md.", ""]
        members.sort(key=lambda n: (n != top, n))
        has_code = False
        pending = []                             # (index into out, tsv row without its line number)
        for full in members:
            t = types[full]
            if t["kind"] == "enum":
                enums[asm].append(t)
                continue
            lc = layout_comment(t, cnames, meta, ns)
            ms = methods_by_type.get(full, [])
            if not ms and len(lc) <= 1:
                continue
            out.append("/*")
            out.extend(" * " + l for l in lc)
            out.append(" */")
            out.append("")
            for m in ms:
                rva = m["rva"]
                hdr = f"// {short(full, ns)}.{m['name']}  --  {m['cs']}"
                if not rva:
                    out += [hdr, "//   (no native body: abstract, generic definition or stripped)", ""]
                    continue
                owner = first_owner[rva]
                if owner is not m:
                    out += [hdr, f"//   RVA 0x{rva:X}: same machine code as {owner['type']}.{owner['name']} (shared or folded)", ""]
                    aliases.append((rva, full, m["name"]))
                    continue
                b = bodies.get(rva)
                pending.append((len(out), f"{rva:X}\t{full}\t{m['name']}\t{rel.as_posix()}"))
                out.append(hdr)
                out.append(f"//   RVA 0x{rva:X}, {m['len']} bytes")
                if b is None:
                    out += ["//   (not decompiled)", ""]
                    continue
                c = (b.get("c") or f"// DECOMPILE FAILED: {b.get('error')}\n").replace("\r\n", "\n")
                # The overlap warning is about our labels, not the code; the plate comment
                # repeats the signature printed above.
                c = re.sub(r"^\s*/\* WARNING: Globals starting with '_' overlap.*?\*/\s*\n", "", c, flags=re.S)
                c = re.sub(r"^\s*/\* [^\n]*?: (?:public|private|protected|internal).*?\*/\s*\n", "", c, count=1, flags=re.S)
                out.append(c.strip("\n"))
                out.append("")
                has_code = True
        if not has_code and len(out) <= 3:
            continue
        line_of, n = [], 1                       # entries of out can hold many lines
        for entry in out:
            line_of.append(n)
            n += entry.count("\n") + 1
        tsv += [f"{row}\t{line_of[i]}" for i, row in pending]
        path = out_p / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(out) + "\n", encoding="utf-8")
        written += 1

    for asm, es in enums.items():
        lines = [f"// Enums of {asm}, with their values", ""]
        for t in sorted(es, key=lambda t: t["name"]):
            lines.append(f"enum {t['name']} : {key_name(t.get('underlying', 'p:i32'), cnames)}")
            lines.append("{")
            for n, v in t["values"]:
                lines.append(f"    {n} = {v},  // 0x{v & 0xFFFFFFFF:X}")
            lines.append("}")
            lines.append("")
        (out_p / asm).mkdir(parents=True, exist_ok=True)
        (out_p / asm / "enums.cs").write_text("\n".join(lines), encoding="utf-8")
    where = {int(r.split("\t")[0], 16): r.split("\t")[3:] for r in tsv[1:]}
    for rva, cls, name in aliases:
        if rva in where:
            tsv.append(f"{rva:X}\t{cls}\t{name}\t" + "\t".join(where[rva]))
    (out_p / "methods.tsv").write_text("\n".join(tsv) + "\n", encoding="utf-8")
    print(f"{written} class files, {len(tsv) - 1} method bodies, enums for {len(enums)} assemblies -> {out_p}")


if __name__ == "__main__":
    main()
