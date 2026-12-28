import struct, sys

def exports(path):
    d = open(path,'rb').read()
    pe = struct.unpack_from('<I', d, 0x3c)[0]
    assert d[pe:pe+4] == b'PE\0\0'
    nsec, = struct.unpack_from('<H', d, pe+6)
    optsz, = struct.unpack_from('<H', d, pe+20)
    opt = pe+24
    magic, = struct.unpack_from('<H', d, opt)
    dd = opt + (112 if magic==0x20b else 96)
    edir_rva, edir_sz = struct.unpack_from('<II', d, dd)
    secs=[]
    so = opt+optsz
    for i in range(nsec):
        b = so+40*i
        name = d[b:b+8].rstrip(b'\0').decode('latin1')
        vsz, va, rsz, ra = struct.unpack_from('<IIII', d, b+8)
        secs.append((name,va,vsz,ra,rsz))
    def r2o(rva):
        for name,va,vsz,ra,rsz in secs:
            if va <= rva < va+max(vsz,rsz):
                return ra + (rva-va)
        return None
    if not edir_rva: return [], secs
    e = r2o(edir_rva)
    nnames, = struct.unpack_from('<I', d, e+24)
    anames, = struct.unpack_from('<I', d, e+32)
    ao = r2o(anames)
    out=[]
    for i in range(nnames):
        nr, = struct.unpack_from('<I', d, ao+4*i)
        o = r2o(nr)
        end = d.index(b'\0', o)
        out.append(d[o:end].decode('latin1'))
    return out, secs

names, secs = exports(sys.argv[1])
print(f"total exports: {len(names)}")
il2 = [n for n in names if n.startswith('il2cpp_')]
print(f"il2cpp_* exports: {len(il2)}")
for n in names:
    if not n.startswith('il2cpp_'):
        print("  non-il2cpp export:", n)
print("--- sections ---")
for name,va,vsz,ra,rsz in secs:
    print(f"  {name:<8} va=0x{va:08x} vsz=0x{vsz:08x} raw=0x{ra:08x} rsz=0x{rsz:08x}")
from pathlib import Path
out = Path(__file__).resolve().parents[1] / 'dumps' / 'exports_il2cpp.txt'   # game-derived, kept with the other dumps
out.write_text("\n".join(sorted(il2)))
