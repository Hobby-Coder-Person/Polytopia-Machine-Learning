"""Snapshot every readable static field in GameLogicAssembly and diff it across
matches -- finds process-global state that leaks between episodes."""
import sys, os, ctypes as C
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from polyheadless.game import Engine, GL
from polyheadless.runtime import Obj, Class, Il2CppError

PRIM = {"System.Boolean": C.c_uint8, "System.Byte": C.c_uint8,
        "System.SByte": C.c_int8, "System.Int16": C.c_int16,
        "System.UInt16": C.c_uint16, "System.Int32": C.c_int32,
        "System.UInt32": C.c_uint32, "System.Int64": C.c_int64,
        "System.UInt64": C.c_uint64, "System.Single": C.c_float,
        "System.Double": C.c_double, "System.Char": C.c_uint16}
F_STATIC = 0x0010

eng = Engine(); rt = eng.rt
img = rt.image(GL)
fields = []
for i in range(rt.image_get_class_count(img)):
    k = rt.image_get_class(img, i)
    if not k:
        continue
    try:
        rt.runtime_class_init(k)
    except Exception:
        pass
    cls = Class(rt, k)
    it = C.c_void_p(0)
    while True:
        f = rt.class_get_fields(k, C.byref(it))
        if not f:
            break
        if not (rt.field_get_flags(f) & F_STATIC):
            continue
        if rt.field_is_literal(f):
            continue
        tn = rt.type_get_name(rt.field_get_type(f)).decode()
        ct = PRIM.get(tn)
        kind = "prim" if ct else "ref"
        fields.append((cls.name, rt.field_get_name(f).decode(), f, ct, kind, tn))
print("readable statics in %s: %d" % (GL, len(fields)))


def snap():
    out = {}
    for cname, fname, f, ct, kind, tn in fields:
        try:
            if ct:
                v = ct()
                rt.field_static_get_value(f, C.byref(v))
                out[(cname, fname)] = ("p", v.value)
            else:
                v = C.c_void_p(0)
                rt.field_static_get_value(f, C.byref(v))
                out[(cname, fname)] = ("r", v.value)
        except Exception:
            pass
    return out


def play(seed, turns=12):
    m = eng.new_match(opponents=1, map_size=11, seed=seed)
    m.start(); k = 0
    while not m.is_over and m.turn < turns:
        m.step_ai(); k += 1
        if k > 20000: break
    return m


snaps = []
hashes = []
for r in range(4):
    m = play(4242)
    hashes.append(m.state_hash())
    del m
    snaps.append(snap())
    print("after match %d: hash=%d" % (r, hashes[-1]))

print("\nstatics that differ between match1-end and match2-end "
      "(i.e. state that does not settle):")
a, b = snaps[1], snaps[2]
n = 0
for key in sorted(set(a) | set(b)):
    va, vb = a.get(key), b.get(key)
    if va != vb:
        n += 1
        if n <= 40:
            print("   %-46s %s -> %s" % (key[0] + "::" + key[1], va, vb))
print("   total differing: %d" % n)

print("\nprimitive statics only:")
for key in sorted(set(a) | set(b)):
    va, vb = a.get(key), b.get(key)
    if va != vb and va and va[0] == "p":
        print("   %-46s %s -> %s" % (key[0] + "::" + key[1], va[1], vb[1]))
