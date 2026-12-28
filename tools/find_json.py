import sys, re, struct
d = open(sys.argv[1],'rb').read()
# TextAsset payload is  int32 len  + utf8 bytes; find JSON objects w/ known keys
keys = [b'"unitData"', b'"techData"', b'"tribeData"', b'"improvementData"',
        b'"terrainData"', b'"resourceData"', b'"taskData"', b'"avatarParts"']
hits = {}
for k in keys:
    for m in re.finditer(re.escape(k), d):
        hits.setdefault(k, []).append(m.start())
for k, v in hits.items():
    print(f"{k.decode():>20}: {len(v)} hits, first @0x{v[0]:x}")
# walk back from each first hit to find the '{' that starts the doc + its length prefix
print("\n--- candidate TextAsset payloads ---")
seen=set()
for k,v in hits.items():
    for pos in v[:400]:
        for back in range(0, 4096):
            s = pos - back
            if s < 4: break
            if d[s] == 0x7b:                 # '{'
                ln, = struct.unpack_from('<i', d, s-4)
                if 1000 < ln < 40_000_000 and s+ln <= len(d):
                    if s in seen: break
                    seen.add(s)
                    # name string precedes: int32 len + name + align
                    print(f"  @0x{s:x} len={ln:,}  head={d[s:s+70]!r}")
                    break
