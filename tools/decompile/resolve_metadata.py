"""Name the metadata slots and generic-instance code that the game-logic methods use.

IL2CPP code reaches types, generic method instances, fields and string literals
through global slots in `.data`. In the file each slot holds an encoded token;
on first use the method passes the slot to the runtime's metadata initialiser
(`lea rcx,[slot]; call init`), which overwrites it with the real pointer. A
decompiler only sees `DAT_1838c3628`.

This script boots the installed runtime headless (polyheadless), finds every
such `lea rcx,[slot]; call init` pair in the selected methods, makes the same
initialiser call the method itself would make, and reads back what the slot
now points at. It also reads, from live class objects, the Il2CppClass layout
offsets the decompiler needs for static fields and virtual calls.

Nothing is written to the game folder; the slots are only initialised in this
process's copy of GameAssembly.dll.

    python tools/decompile/resolve_metadata.py index.json metadata.json [--assemblies GameLogicAssembly,...]
"""
import argparse
import collections
import ctypes as C
import json
import re
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools/.deps"))
import capstone  # noqa: E402
from capstone import x86  # noqa: E402

from polyheadless.runtime import Runtime  # noqa: E402

# IL2CPP codegen helpers in game version 123, identified from their bodies and call sites.
# Each is kept only if the target methods still call it often enough (a game update moves them).
#   rva: (name, noreturn, return key, [parameter keys], minimum call sites)
HELPERS_V123 = {
    0x3542E0: ("il2cpp_codegen_object_new", False, "obj", ["*:p:void"], 200),
    0x3534F0: ("il2cpp_codegen_array_new", False, "obj", ["*:p:void", "p:u64"], 50),
    0x354330: ("ThrowNullReferenceException", True, "p:void", [], 500),
    0x354320: ("ThrowIndexOutOfRangeException", True, "p:void", [], 100),
    0x3542F0: ("il2cpp_codegen_raise_exception", True, "p:void", ["obj", "*:p:void"], 100),
    0x352C60: ("il2cpp_codegen_no_return", True, "p:void", [], 50),
    0x353480: ("il2cpp_codegen_isinst", False, "obj", ["obj", "*:p:void"], 50),
    0x353D30: ("il2cpp_codegen_get_array_type_mismatch_exception", False, "obj", [], 50),
    0x354110: ("il2cpp_codegen_resolve_metadata", False, "*:p:void", ["*:p:void"], 50),
    0x35A460: ("il2cpp_codegen_initialize_class", False, "*:p:void", ["*:p:void"], 20),
    0x359DB0: ("il2cpp_codegen_get_interface_invoke_data", False, "*:p:void", ["obj", "*:p:void", "p:i32"], 10),
}

KINDS = {1: "TypeInfo", 2: "Il2CppType", 3: "MethodDef", 4: "FieldInfo", 5: "StringLiteral", 6: "MethodRef", 7: "FieldRva"}
P = C.c_void_p
ARG_REGS = {x86.X86_REG_RDX, x86.X86_REG_R8, x86.X86_REG_R9}   # where a MethodInfo* argument travels


def extra_exports(rt):
    sigs = [("il2cpp_method_get_class", P, [P]), ("il2cpp_field_get_parent", P, [P]),
            ("il2cpp_class_get_static_field_data", P, [P]), ("il2cpp_method_is_inflated", C.c_int, [P]),
            ("il2cpp_method_is_generic", C.c_int, [P])]
    for name, res, args in sigs:
        fn = getattr(rt.lib, name)
        fn.restype, fn.argtypes = res, args
        setattr(rt, name[7:], fn)


def sections(base):
    pe = struct.unpack_from("<I", C.string_at(base + 0x3C, 4))[0]
    hdr = C.string_at(base + pe, 0x200)
    count = struct.unpack_from("<H", hdr, 6)[0]
    opt = struct.unpack_from("<H", hdr, 20)[0]
    out = {}
    raw = C.string_at(base + pe + 24 + opt, 40 * count)
    for i in range(count):
        name = raw[i * 40:i * 40 + 8].rstrip(b"\0").decode()
        vsize, va = struct.unpack_from("<II", raw, i * 40 + 8)
        out[name] = (va, vsize)
    return out


def type_name(rt, il2cpp_type):
    name = rt.type_get_name(il2cpp_type)
    return name.decode("utf-8", "replace") if name else "?"


def class_name(rt, klass):
    return type_name(rt, rt.class_get_type(klass))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("index")
    ap.add_argument("out")
    ap.add_argument("--assemblies", default="GameLogicAssembly")
    a = ap.parse_args()

    index = json.loads(Path(a.index).read_text(encoding="utf-8"))
    wanted = set(a.assemblies.split(","))
    targets = [m for m in index["methods"] if m["asm"] in wanted and m["rva"]]
    by_rva = collections.defaultdict(list)
    for m in index["methods"]:
        if m["rva"]:
            by_rva[m["rva"]].append(m)

    rt = Runtime.get()
    extra_exports(rt)
    base = rt.lib._handle
    secs = sections(base)
    data_lo, data_size = secs[".data"]
    data_lo += base
    data_hi = data_lo + data_size

    cs = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    cs.detail = True

    # 1. collect `lea rcx,[rip+slot]` immediately followed by a direct call, and every other
    #    RIP-relative reference into .data
    call_sites = collections.Counter()
    lea_then_call = collections.defaultdict(set)   # call target -> slots
    refs = set()
    call_slot_loads = []                           # (callee rva, [slots loaded just before the call])
    init_flags = collections.defaultdict(set)      # flag rva -> methods testing it in their prologue
    for m in targets:
        addr = base + m["rva"]
        code = C.string_at(addr, m["len"] or 64)
        prev = None
        recent = {}                                # argument register -> slot loaded into it
        for n_ins, ins in enumerate(cs.disasm(code, addr)):
            if (n_ins < 16 and ins.mnemonic == "cmp" and len(ins.operands) == 2 and ins.operands[0].type == capstone.CS_OP_MEM
                    and ins.operands[0].mem.base == x86.X86_REG_RIP and ins.operands[0].size == 1
                    and ins.operands[1].type == capstone.CS_OP_IMM and ins.operands[1].imm == 0):
                init_flags[ins.address + ins.size + ins.operands[0].mem.disp - base].add(m["label"])
            try:
                written = set(ins.regs_access()[1])
            except capstone.CsError:
                written = set()
            for reg in [r for r in recent if r in written]:
                del recent[reg]
            if (ins.mnemonic == "mov" and len(ins.operands) == 2 and ins.operands[0].type == capstone.CS_OP_REG
                    and ins.operands[0].reg in ARG_REGS and ins.operands[1].type == capstone.CS_OP_MEM
                    and ins.operands[1].mem.base == x86.X86_REG_RIP):
                recent[ins.operands[0].reg] = ins.address + ins.size + ins.operands[1].mem.disp
            for op in ins.operands:
                if op.type == capstone.CS_OP_MEM and op.mem.base == x86.X86_REG_RIP:
                    t = ins.address + ins.size + op.mem.disp
                    if data_lo <= t < data_hi:
                        refs.add(t)
            if ins.mnemonic == "call" and ins.operands and ins.operands[0].type == capstone.CS_OP_IMM:
                call_sites[ins.operands[0].imm - base] += 1
                call_slot_loads.append((ins.operands[0].imm - base, list(recent.values())))
                recent.clear()
                if prev is not None:
                    lea_then_call[ins.operands[0].imm].add(prev)
            prev = None
            if (ins.mnemonic == "lea" and ins.operands[0].type == capstone.CS_OP_REG
                    and ins.operands[0].reg == x86.X86_REG_RCX and ins.operands[1].type == capstone.CS_OP_MEM
                    and ins.operands[1].mem.base == x86.X86_REG_RIP):
                t = ins.address + ins.size + ins.operands[1].mem.disp
                if data_lo <= t < data_hi:
                    prev = t

    # The initialiser is the callee whose `lea rcx` arguments are encoded tokens far more often than not.
    def encoded(slot):
        v = C.c_uint64.from_address(slot).value
        return v & 1 and 1 <= (v >> 29) & 7 <= 7 and v >> 32 == 0
    init, best = None, 0
    for target, slots in lea_then_call.items():
        score = sum(1 for s in slots if encoded(s) or not (C.c_uint64.from_address(s).value & 1))
        enc = sum(1 for s in slots if encoded(s))
        if enc > best and score == len(slots):
            init, best = target, enc
    if init is None:
        sys.exit("could not identify the metadata initialiser")
    print(f"metadata initialiser at RVA 0x{init - base:X} ({best} encoded slots)")
    init_fn = C.CFUNCTYPE(None, P)(init)

    slots = set(lea_then_call[init])
    lo_slot, hi_slot = min(slots), max(slots)
    for r in refs:   # read here, initialised by some other method
        if lo_slot <= r <= hi_slot and r not in slots and encoded(r):
            slots.add(r)
    slots = sorted(slots)
    encoded_before = {s: C.c_uint64.from_address(s).value for s in slots}
    for s in slots:
        if encoded_before[s] & 1:
            init_fn(s)

    out_slots, code_labels = [], {}
    for s in slots:
        raw = encoded_before[s]
        kind = KINDS.get((raw >> 29) & 7, "?") if raw & 1 else "initialised"
        ptr = C.c_void_p.from_address(s).value
        entry = {"va": s - base, "kind": kind}
        try:
            if not ptr:
                continue
            if kind == "TypeInfo":
                entry["name"] = class_name(rt, ptr)
            elif kind == "Il2CppType":
                entry["name"] = type_name(rt, ptr)
            elif kind in ("MethodDef", "MethodRef"):
                klass = rt.method_get_class(ptr)
                mname = rt.method_get_name(ptr).decode("utf-8", "replace")
                entry["name"] = class_name(rt, klass) + "." + mname
                code = C.c_void_p.from_address(ptr).value
                if code and code - base not in by_rva:
                    entry["code"] = code - base
                    # shared generic code serves every instantiation: name it after the definition
                    open_name = re.sub(r"<[^<>]*>", "", re.sub(r"<[^<>]*>", "", entry["name"]))
                    code_labels.setdefault(code - base, open_name)
            elif kind == "FieldInfo":
                entry["name"] = class_name(rt, rt.field_get_parent(ptr)) + "." + rt.field_get_name(ptr).decode()
            elif kind == "StringLiteral":
                n = rt.string_length(ptr)
                entry["name"] = C.wstring_at(rt.string_chars(ptr), n) if n else ""
            else:
                continue
        except Exception as e:  # never stop on one odd slot
            entry["error"] = str(e)
        out_slots.append(entry)

    # References to class pointers the runtime filled in itself (il2cpp_defaults and the like)
    all_classes = {}
    for img in rt._images.values():
        for i in range(rt.image_get_class_count(img)):
            k = rt.image_get_class(img, i)
            all_classes[k] = None
    named = {e["va"] for e in out_slots}
    for r in sorted(refs):
        if r - base in named or r in encoded_before:
            continue
        v = C.c_void_p.from_address(r).value
        if v in all_classes:
            out_slots.append({"va": r - base, "kind": "TypeInfo", "name": class_name(rt, v)})

    # Inlined generic copies (IL2CPP's *_gshared_inline functions) are not any MethodInfo's
    # code pointer, but every call passes the MethodInfo last: name each callee after the
    # method its call sites pass, when they agree.
    method_slot = {base + e["va"]: e["name"] for e in out_slots if e["kind"] in ("MethodRef", "MethodDef") and "name" in e}
    votes = collections.defaultdict(collections.Counter)
    for callee, loads in call_slot_loads:
        if callee in by_rva or callee in code_labels:
            continue
        names = {re.sub(r"<[^<>]*>", "", re.sub(r"<[^<>]*>", "", method_slot[x])) for x in loads if x in method_slot}
        if len(names) == 1:
            votes[callee][names.pop()] += 1
        else:
            votes[callee]["?"] += 1
    inlined = 0
    for callee, c in votes.items():
        name, n = c.most_common(1)[0]
        if name != "?" and n * 2 > sum(c.values()) and callee not in HELPERS_V123:
            code_labels[callee] = name + "_inline"
            inlined += 1
    print(f"named {inlined} inlined generic copies from their MethodInfo arguments")

    # 2. Il2CppClass layout and per-class vtables. IL2CPP fills a class's vtable when the
    #    class is first instantiated, so each class gets one allocation (no constructor runs).
    kinds_by_name = {t["name"]: t for t in index["types"]}
    gl = rt.image("GameLogicAssembly.dll")
    classes = []
    for i in range(rt.image_get_class_count(gl)):
        klass = rt.image_get_class(gl, i)
        name = class_name(rt, klass)
        t = kinds_by_name.get(name)
        if not t or t["kind"] != "class" or "`" in name or "<" in name.split(".")[-1][:1]:
            continue
        classes.append((name, klass))

    def known_methods(klass):
        known = {}
        k = klass
        while k:
            it = C.c_void_p()
            while True:
                m = rt.class_get_methods(k, C.byref(it))
                if not m:
                    break
                known[m] = k
            k = rt.class_get_parent(k)
        return known

    lo_code, hi_code = base + secs[".text"][0], base + secs["il2cpp"][0] + secs["il2cpp"][1]
    layout, starts = {}, collections.Counter()
    instantiated = []
    for name, klass in classes:
        try:
            rt.object_new(klass)
        except Exception:
            continue
        instantiated.append((name, klass))
    for name, klass in instantiated[:200]:
        known = known_methods(klass)
        for off in range(0x40, 0x400, 8):
            code = C.c_void_p.from_address(klass + off).value or 0
            if lo_code <= code < hi_code and C.c_void_p.from_address(klass + off + 8).value in known:
                starts[off] += 1
                break
    if not starts:
        sys.exit("could not find the vtable in Il2CppClass")
    vt = starts.most_common(1)[0][0]
    layout["vtable"], layout["vtable_entry"] = vt, 16
    sf_offsets = collections.Counter()
    for name, klass in instantiated:
        sf = rt.class_get_static_field_data(klass)
        if sf:
            for off in range(0, vt, 8):
                if C.c_void_p.from_address(klass + off).value == sf:
                    sf_offsets[off] += 1
                    break
    if sf_offsets:
        layout["static_fields"] = sf_offsets.most_common(1)[0][0]

    vtables, statics = {}, {}
    for name, klass in instantiated:
        known = known_methods(klass)
        slots = []
        off = klass + vt
        while True:
            mi = C.c_void_p.from_address(off + 8).value
            if mi not in known:
                break
            slots.append(class_name(rt, rt.method_get_class(mi)) + "." + rt.method_get_name(mi).decode("utf-8", "replace"))
            off += 16
        if slots:
            vtables[name] = slots
        fields, it = [], C.c_void_p()
        while True:
            f = rt.class_get_fields(klass, C.byref(it))
            if not f:
                break
            flags = rt.field_get_flags(f)
            if flags & 0x10 and not flags & 0x40:   # static, not a literal constant
                fields.append([rt.field_get_name(f).decode(), rt.field_get_offset(f), type_name(rt, rt.field_get_type(f))])
        if fields:
            statics[name] = fields

    helpers = []
    for rva, (name, noreturn, ret, params, minimum) in sorted(HELPERS_V123.items()):
        if rva == init - base:
            continue
        if call_sites[rva] >= minimum:
            helpers.append({"rva": rva, "name": name, "noreturn": noreturn, "ret": ret, "params": params, "calls": call_sites[rva]})
        else:
            print(f"warning: helper {name} at 0x{rva:X} has {call_sites[rva]} call sites (< {minimum}); not labelled")
    helpers.append({"rva": init - base, "name": "il2cpp_codegen_initialize_runtime_metadata", "noreturn": False,
                    "ret": "p:void", "params": ["*:p:void"], "calls": call_sites[init - base]})

    Path(a.out).write_text(json.dumps({
        "helpers": helpers,
        # IL2CPP's per-function lazy-init guard; inlined copies share it, so no method name
        "init_flags": [{"va": k, "label": f"s_Il2CppMethodInitialized_{k:X}", "tested_by": sorted(v)[:4]}
                       for k, v in sorted(init_flags.items())],
        "init_rva": init - base, "layout": layout, "slots": out_slots,
        "code_labels": [{"rva": k, "name": v} for k, v in sorted(code_labels.items())],
        "statics": statics, "vtables": vtables, "data_refs": len(refs),
    }), encoding="utf-8")
    kinds = collections.Counter(s["kind"] for s in out_slots)
    print(f"{len(out_slots)} slots {dict(kinds)}; {len(code_labels)} generic-instance code labels; "
          f"{len(vtables)} vtables, {len(statics)} classes with statics; layout {layout}")


if __name__ == "__main__":
    main()
