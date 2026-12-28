import sys, re, struct, os, json
src, outdir = sys.argv[1], sys.argv[2]
d = open(src,'rb').read()
os.makedirs(outdir, exist_ok=True)
found=[]
for m in re.finditer(re.escape(b'{\r\n\t"tribeData"'), d):
    s = m.start()
    ln, = struct.unpack_from('<i', d, s-4)
    if not (1000 < ln < 40_000_000 and s+ln <= len(d)): continue
    # m_Name lies before: [int32 nlen][name][align4 pad][int32 scriptLen][json]
    name=None
    for back in range(8, 80):
        p = s-4-back
        if p < 4: break
        nl, = struct.unpack_from('<i', d, p)
        if 3 <= nl <= 64 and p+4+nl <= s-4:
            cand = d[p+4:p+4+nl]
            if re.fullmatch(rb'[A-Za-z0-9_.\-]+', cand):
                pad = (-(4+nl)) % 4
                if p+4+nl+pad == s-4:
                    name = cand.decode(); break
    found.append((s, ln, name))
print(f"{len(found)} GameLogicData TextAssets")
seen = {}
for s, ln, name in found:
    payload = d[s:s+ln]
    nm = name or f"unnamed_{s:x}"
    path = os.path.join(outdir, nm + ".json")
    open(path,'wb').write(payload)
    try:
        j = json.loads(payload.decode('utf-8'))
        keys = len(j)
        tribes = len(j.get('tribeData',{})); units = len(j.get('unitData',{}))
        techs = len(j.get('techData',{})); imps = len(j.get('improvementData',{}))
        print(f"  {nm:<28} {ln:>8,}B  roots={keys:<3} tribes={tribes:<3} units={units:<3} tech={techs:<3} improv={imps}")
    except Exception as e:
        print(f"  {nm:<28} {ln:>8,}B  JSON PARSE FAIL: {e}")
