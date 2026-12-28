"""Dependency-free UnityFS bundle reader (pure-Python LZ4 block decoder)."""
import struct, sys, io, os


def lz4_decompress(src: bytes, out_size: int) -> bytes:
    dst = bytearray(out_size)
    s = 0; d = 0; n = len(src)
    while s < n:
        tok = src[s]; s += 1
        ll = tok >> 4
        if ll == 15:
            while True:
                b = src[s]; s += 1; ll += b
                if b != 255: break
        if ll:
            dst[d:d+ll] = src[s:s+ll]; s += ll; d += ll
        if s >= n: break
        off = src[s] | (src[s+1] << 8); s += 2
        ml = tok & 15
        if ml == 15:
            while True:
                b = src[s]; s += 1; ml += b
                if b != 255: break
        ml += 4
        p = d - off
        if off >= ml:
            dst[d:d+ml] = dst[p:p+ml]; d += ml
        else:                                    # overlapping copy
            for i in range(ml):
                dst[d+i] = dst[p+i]
            d += ml
    return bytes(dst)


class Reader:
    def __init__(self, data, pos=0): self.d, self.p = data, pos
    def u8(self):  v = self.d[self.p]; self.p += 1; return v
    def i32(self): v, = struct.unpack_from('>i', self.d, self.p); self.p += 4; return v
    def u32(self): v, = struct.unpack_from('>I', self.d, self.p); self.p += 4; return v
    def i64(self): v, = struct.unpack_from('>q', self.d, self.p); self.p += 8; return v
    def cstr(self):
        e = self.d.index(b'\0', self.p)
        v = self.d[self.p:e].decode('utf-8', 'replace'); self.p = e + 1; return v
    def raw(self, n): v = self.d[self.p:self.p+n]; self.p += n; return v
    def align(self, a=16):
        m = self.p % a
        if m: self.p += a - m


def read_bundle(path):
    data = open(path, 'rb').read()
    r = Reader(data)
    sig = r.cstr()
    assert sig == 'UnityFS', sig
    ver = r.u32(); unity_ver = r.cstr(); unity_rev = r.cstr()
    size = r.i64()
    cinfo = r.u32(); uinfo = r.u32(); flags = r.u32()
    if ver >= 7: r.align(16)
    meta = {'signature': sig, 'format': ver, 'unity': unity_ver,
            'revision': unity_rev, 'size': size, 'flags': hex(flags)}

    if flags & 0x80:                         # blocks info at end of file
        blk = data[size - cinfo: size]
    else:
        blk = r.raw(cinfo)
    if flags & 0x200:                        # BlockInfoNeedPaddingAtStart (2.18+ builds)
        r.align(16)
    ctype = flags & 0x3f
    if ctype in (2, 3):   blk = lz4_decompress(blk, uinfo)
    elif ctype == 0:      pass
    else: raise NotImplementedError(f'blocksInfo compression {ctype}')

    br = Reader(blk)
    br.raw(16)                                # uncompressed data hash
    nblocks = br.i32()
    blocks = [(br.u32(), br.u32(), struct.unpack_from('>H', br.d, br.p)[0])
              for _ in range(nblocks) for br.p in [br.p + 0]]
    # re-read properly (the comprehension above cannot advance p safely)
    br = Reader(blk); br.raw(16); nblocks = br.i32()
    blocks = []
    for _ in range(nblocks):
        u = br.u32(); c = br.u32()
        f, = struct.unpack_from('>H', br.d, br.p); br.p += 2
        blocks.append((u, c, f))
    nnodes = br.i32()
    nodes = []
    for _ in range(nnodes):
        off = br.i64(); sz = br.i64(); fl = br.u32(); name = br.cstr()
        nodes.append({'offset': off, 'size': sz, 'flags': fl, 'name': name})

    out = bytearray()
    pos = r.p if not (flags & 0x80) else r.p
    for u, c, f in blocks:
        chunk = data[pos:pos+c]; pos += c
        ct = f & 0x3f
        if ct in (2, 3):  out += lz4_decompress(chunk, u)
        elif ct == 0:     out += chunk
        else: raise NotImplementedError(f'block compression {ct}')
    return meta, blocks, nodes, bytes(out)


if __name__ == '__main__':
    meta, blocks, nodes, blob = read_bundle(sys.argv[1])
    for k, v in meta.items(): print(f'{k:>10}: {v}')
    print(f'    blocks: {len(blocks)}  decompressed: {len(blob):,} bytes')
    print(f'     nodes: {len(nodes)}')
    for nd in nodes:
        print(f"      {nd['size']:>12,}  @{nd['offset']:>12,}  {nd['name']}")
    if len(sys.argv) > 2:
        open(sys.argv[2], 'wb').write(blob)
        print('wrote', sys.argv[2])
