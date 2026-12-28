"""Inspect the installed runtime's GC-handle export ABI without modifying it."""
import ctypes as C
import sys
from pathlib import Path
root=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root));sys.path.insert(0,str(root/"tools/.deps"))
import capstone
from polyheadless.runtime import Runtime
rt=Runtime();decoder=capstone.Cs(capstone.CS_ARCH_X86,capstone.CS_MODE_64)
for name in ("il2cpp_gchandle_new","il2cpp_gchandle_free"):
    p=C.cast(getattr(rt.lib,name),C.c_void_p).value
    print(name)
    for instruction in decoder.disasm(C.string_at(p,100),p):
        print(instruction.mnemonic,instruction.op_str)
        if instruction.mnemonic=="ret":break
    if name.endswith("new"):
        fn=getattr(rt.lib,name);fn.restype=C.c_uint64
        cls=rt.cls("GameLogicAssembly.dll","","VersionManager")
        obj=cls.call("get_GameVersion")
        handle=fn(obj,0);print("full handle",hex(handle),flush=True)
        rt.lib.il2cpp_gchandle_free.argtypes=[C.c_uint64];rt.lib.il2cpp_gchandle_free(handle)
        print("full-width free works",flush=True)
