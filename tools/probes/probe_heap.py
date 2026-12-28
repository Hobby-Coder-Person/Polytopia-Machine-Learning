"""Observe MinHeap tie order through public Push/Pop methods."""
import ctypes as C
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from polyheadless.game import Engine, GL, coords
from polyheadless.runtime import Class, Obj, ret_obj, ret_bool, f32, i32

e = Engine()
rt = e.rt
pf = rt.cls(GL, "", "PathFinder")
step = pf.method("Step", 8)
t = ret_obj(rt, rt.type_get_object(rt.method_get_param(step, 1)))
element = ret_obj(rt, t.call("GetElementType"))
heap_cls = Class(rt, rt.class_from_system_type(element.ptr))
print("heap", heap_cls.name)
push = heap_cls.method("Push", 1)
nt = rt.method_get_param(push, 0)
node_cls = Class(rt, rt.class_from_system_type(rt.type_get_object(nt)))
print("node", node_cls.name)
it = C.c_void_p()
fields = []
while True:
    field = rt.class_get_fields(node_cls.ptr, C.byref(it))
    if not field:
        break
    fields.append((rt.field_get_name(field).decode(), rt.type_get_name(rt.field_get_type(field)).decode(), rt.field_get_offset(field)))
print("fields", fields)
it = C.c_void_p()
while True:
    method = rt.class_get_methods(node_cls.ptr, C.byref(it))
    if not method:
        break
    print(rt.method_get_name(method).decode(),rt.method_get_param_count(method))

for priorities in ([5,5,5,5], [3,5,5,5], [5,3,5,3,5], [7,5,5,5,3,5]):
    heap = heap_cls.new()
    roots = [node_cls.new(coords(i,0), f32(p)) for i,p in enumerate(priorities)]
    for node in roots:
        heap.call("Push", node)
    order = []
    while ret_bool(rt,heap.call("HasNext")):
        node = ret_obj(rt,heap.call("Pop"))
        order.append(C.c_int32.from_address(node.ptr+16).value)
    print("priorities",priorities,"pop",order)
