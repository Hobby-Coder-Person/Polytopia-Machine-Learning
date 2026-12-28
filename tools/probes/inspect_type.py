"""Print native metadata signatures and fields for rule diagnostics."""
import ctypes as C
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from polyheadless.game import Engine,GL
e=Engine();rt=e.rt
for name in sys.argv[1:]:
    cls=rt.cls(GL,"",name)
    print(name)
    for m in cls.methods():
        print(rt.method_get_name(m).decode(),[rt.type_get_name(rt.method_get_param(m,i)).decode() for i in range(rt.method_get_param_count(m))])
    it=C.c_void_p()
    while True:
        field=rt.class_get_fields(cls.ptr,C.byref(it))
        if not field:break
        print("field",rt.field_get_name(field).decode(),rt.field_get_offset(field),rt.type_get_name(rt.field_get_type(field)).decode())
