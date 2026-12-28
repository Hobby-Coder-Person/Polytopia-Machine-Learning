import sys, os, ctypes as C
from pathlib import Path
PROJECT = str(Path(__file__).resolve().parents[1])   # the project root
sys.path.insert(0, PROJECT)
from polyheadless.il2cpp import Il2Cpp

OUT = str(Path(PROJECT) / "dumps")
TARGETS = sys.argv[1:] or ["GameLogicAssembly.dll"]

il = Il2Cpp(); il.boot()
_P = C.c_void_p

M_STATIC=0x0010; M_PUBLIC=0x0006; M_ABSTRACT=0x0400; M_VIRTUAL=0x0040
F_STATIC=0x0010

def acc(fl):
    return {1:"private",2:"privprot",3:"internal",4:"protected",
            5:"protinternal",6:"public"}.get(fl & 7, "?")

def dump_class(k):
    L=[]
    ns = (il.class_get_namespace(k) or b"").decode()
    nm = il.cname(k)
    flags = il.class_get_flags(k)
    kind = "enum" if il.class_is_enum(k) else ("struct" if il.class_is_valuetype(k) else
           ("interface" if flags & 0x20 else "class"))
    parent = il.class_get_parent(k)
    pn = il.cname(parent) if parent else None
    ifs=[]
    it=_P(0)
    while True:
        i = il.class_get_interfaces(k, C.byref(it))
        if not i: break
        ifs.append(il.cname(i))
    hdr = f"{kind} {nm}"
    if pn and pn not in ("System.Object","System.ValueType","System.Enum"):
        hdr += f" : {pn}"
    if ifs: hdr += (", " if pn and pn not in ("System.Object","System.ValueType","System.Enum") else " : ") + ", ".join(ifs)
    L.append(hdr + f"   // size={il.class_instance_size(k)}")
    # fields
    it=_P(0)
    while True:
        f = il.class_get_fields(k, C.byref(it))
        if not f: break
        ft = il.type_get_name(il.field_get_type(f)).decode()
        fn = il.field_get_name(f).decode()
        ff = il.field_get_flags(f)
        st = "static " if ff & F_STATIC else ""
        off = il.field_get_offset(f)
        L.append(f"    [{acc(ff):>12}] {st}{ft} {fn};  // @0x{off:x}")
    # methods
    it=_P(0)
    while True:
        m = il.class_get_methods(k, C.byref(it))
        if not m: break
        mn = il.method_get_name(m).decode()
        rt = il.type_get_name(il.method_get_return_type(m)).decode()
        mf = il.method_get_flags(m, None)
        st = "static " if mf & M_STATIC else ""
        ps=[]
        for i in range(il.method_get_param_count(m)):
            pt = il.type_get_name(il.method_get_param(m,i)).decode()
            pn2 = il.method_get_param_name(m,i)
            ps.append(f"{pt} {pn2.decode() if pn2 else 'a'+str(i)}")
        L.append(f"    [{acc(mf):>12}] {st}{rt} {mn}({', '.join(ps)});")
    return nm, "\n".join(L)

for target in TARGETS:
    img = dict(il.assemblies())[target]
    entries = []
    for k in il.classes(img):
        if il.class_get_declaring_type(k):
            continue  # nested rendered via its own entry name anyway
        entries.append(dump_class(k))
    entries.sort()
    path = os.path.join(OUT, target.replace(".dll","") + ".api.txt")
    with open(path,"w",encoding="utf-8") as fh:
        fh.write(f"// Runtime-reflected API dump of {target}\n")
        fh.write(f"// Polytopia 2.17.3.16375  (il2cpp metadata v39)\n")
        fh.write(f"// {len(entries)} top-level types\n\n")
        for _, body in entries:
            fh.write(body + "\n\n")
    print(f"{target}: {len(entries)} types -> {path}")
