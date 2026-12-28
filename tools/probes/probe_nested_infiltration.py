from pathlib import Path
import sys,ctypes as C
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from polyheadless.game import Engine,GL
from polyheadless.runtime import Class
rt=Engine().rt;parent=rt.cls(GL,'','InfiltrationRewardAction');it=C.c_void_p()
while True:
 p=rt.class_get_nested_types(parent.ptr,C.byref(it))
 if not p:break
 cls=Class(rt,p);print(cls.name)
 for m in cls.methods():print(rt.method_get_name(m).decode(),rt.method_get_param_count(m))
