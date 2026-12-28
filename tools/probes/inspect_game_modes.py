"""Read installed-engine mode constants and their native rule presets."""
import ctypes as C
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from polyheadless.game import Engine
from polyheadless.runtime import enum
e=Engine();rt=e.rt
for name in ('GameMode','GameType'):
    cls=rt.cls('PolytopiaBackendBase.dll','PolytopiaBackendBase.Game',name)
    it=C.c_void_p()
    while True:
        field=rt.class_get_fields(cls.ptr,C.byref(it))
        if not field:break
        if rt.field_get_name(field)==b'value__':continue
        value=C.c_int32();rt.field_static_get_value(field,C.byref(value))
        print(name,rt.field_get_name(field).decode(),value.value)
