"""Read a method's native instructions from the user's installed IL2CPP engine.

This is a read-only diagnostic. It neither patches nor writes to game binaries.
"""
import ctypes as C
import os
import sys
from pathlib import Path
root=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root))
sys.path.insert(0,str(root/"tools/.deps"))
import capstone
from polyheadless.game import Engine,GL
e=Engine();rt=e.rt
labels={};infos={};classes={}
for asm in (GL,"mscorlib.dll"):
    img=rt.image(asm)
    for i in range(rt.image_get_class_count(img)):
        cls=rt.image_get_class(img,i)
        name=rt.class_get_name(cls).decode()
        classes[cls]=name
        it=C.c_void_p()
        while True:
            method=rt.class_get_methods(cls,C.byref(it))
            if not method:break
            label=f"{name}.{rt.method_get_name(method).decode()}/{rt.method_get_param_count(method)}"
            addr=C.c_void_p.from_address(method).value
            if addr:labels.setdefault(addr,[]).append(label)
            infos[method]=label
if "+" in sys.argv[1]:
    parent,name=sys.argv[1].split("+",1)
    cls=rt.nested(rt.cls(GL,"",parent),name)
else:
    try:cls=rt.cls(GL,"",sys.argv[1])
    except Exception:cls=rt.cls(GL,"Polytopia.Data",sys.argv[1])
method=cls.method_matching(sys.argv[2],int(sys.argv[3]),sys.argv[4:]) if len(sys.argv)>4 else cls.method(sys.argv[2],int(sys.argv[3]))
address=C.c_void_p.from_address(method).value
end=min((v for v in labels if v>address),default=address+8192)
length=min(end-address,8192)
decoder=capstone.Cs(capstone.CS_ARCH_X86,capstone.CS_MODE_64);decoder.detail=True
rows=[]
for ins in decoder.disasm(C.string_at(address,length),address):
    annotation=""
    if (ins.mnemonic=="call" or ins.mnemonic.startswith("j")) and ins.operands[0].type==capstone.CS_OP_IMM:
        target=ins.operands[0].imm
        annotation=" ; "+" | ".join(labels.get(target,[])[:3])
        if address<=target<address+length:annotation+=f" @{target-address:04x}"
    for operand in ins.operands:
        if operand.type==capstone.CS_OP_MEM and operand.mem.base==capstone.x86.X86_REG_RIP:
            ptr=ins.address+ins.size+operand.mem.disp
            value=C.c_void_p.from_address(ptr).value
            if value in infos:annotation+=" ; "+infos[value]
            if value in classes:annotation+=" ; class="+classes[value]
            if ins.mnemonic in ("movss","comiss","ucomiss","mulss","divss","addss","subss"):
                annotation+=f" ; float={C.c_float.from_address(ptr).value}"
    rows.append(f"{ins.address-address:04x} {ins.mnemonic:8s} {ins.op_str}{annotation}")
safe_class=sys.argv[1].replace('<','').replace('>','')
out=Path(os.environ.get("DECODE_OUT",root/"reports"))/f"native_{safe_class}_{sys.argv[2].replace('<','').replace('>','').replace('|','_')}_{sys.argv[3]}{'_'+'_'.join(sys.argv[4:]) if len(sys.argv)>4 else ''}.txt"
out.write_text("\n".join(rows))
print("instructions",len(rows),"bytes",length,"saved",out)
