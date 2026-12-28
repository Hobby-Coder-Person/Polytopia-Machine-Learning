import struct, sys
d = open(sys.argv[1],'rb').read()
pe = struct.unpack_from('<I', d, 0x3c)[0]
nsec, = struct.unpack_from('<H', d, pe+6)
optsz, = struct.unpack_from('<H', d, pe+20)
opt = pe+24
magic, = struct.unpack_from('<H', d, opt)
dd = opt + (112 if magic==0x20b else 96)
idir, isz = struct.unpack_from('<II', d, dd+8)
secs=[]
so = opt+optsz
for i in range(nsec):
    b = so+40*i
    vsz, va, rsz, ra = struct.unpack_from('<IIII', d, b+8)
    secs.append((va,vsz,ra,rsz))
def r2o(rva):
    for va,vsz,ra,rsz in secs:
        if va <= rva < va+max(vsz,rsz): return ra+(rva-va)
    return None
o = r2o(idir)
i=0
while True:
    ent = o+20*i
    ilt, ts, fc, nameRva, iat = struct.unpack_from('<IIIII', d, ent)
    if nameRva == 0: break
    no = r2o(nameRva)
    name = d[no:d.index(b'\0',no)].decode('latin1')
    print(" import:", name)
    i+=1
