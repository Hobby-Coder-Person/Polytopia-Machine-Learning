"""
polyheadless.runtime -- reflection/interop layer over the Polytopia IL2CPP runtime.

Boots GameAssembly.dll standalone (no UnityPlayer, no window, no GPU) and
exposes C# classes, methods and fields as Python objects.
"""
import ctypes as C
import os

_P = C.c_void_p
_S = C.c_char_p

try:                                        # environment, saved setting or Steam library
    from polysharp.locate import apply as _locate
    GAME_DIR = str(_locate())
except ImportError:
    GAME_DIR = os.environ.get(
        "POLYTOPIA_DIR", r"C:\Program Files (x86)\Steam\steamapps\common\The Battle of Polytopia")


# ---- primitive argument helpers ---------------------------------------
def i8(v):   return C.c_int8(v)
def u8(v):   return C.c_uint8(v)
def i16(v):  return C.c_int16(v)
def u16(v):  return C.c_uint16(v)
def i32(v):  return C.c_int32(v)
def u32(v):  return C.c_uint32(v)
def i64(v):  return C.c_int64(v)
def u64(v):  return C.c_uint64(v)
def f32(v):  return C.c_float(v)
def f64(v):  return C.c_double(v)
def boolean(v): return C.c_uint8(1 if v else 0)
def enum(v): return C.c_int32(v)          # C# enums default to int32
def out():   return _P(0)                 # storage for an out/ref parameter


class Il2CppError(RuntimeError):
    pass


_SIGS = [
    ("il2cpp_set_data_dir", None, [_S]),
    ("il2cpp_init", C.c_int, [_S]),
    ("il2cpp_domain_get", _P, []),
    ("il2cpp_thread_attach", _P, [_P]),
    ("il2cpp_domain_get_assemblies", _P, [_P, C.POINTER(C.c_size_t)]),
    ("il2cpp_assembly_get_image", _P, [_P]),
    ("il2cpp_image_get_name", _S, [_P]),
    ("il2cpp_image_get_class_count", C.c_size_t, [_P]),
    ("il2cpp_image_get_class", _P, [_P, C.c_size_t]),
    ("il2cpp_class_from_name", _P, [_P, _S, _S]),
    ("il2cpp_class_get_name", _S, [_P]),
    ("il2cpp_class_get_namespace", _S, [_P]),
    ("il2cpp_class_get_declaring_type", _P, [_P]),
    ("il2cpp_class_get_parent", _P, [_P]),
    ("il2cpp_class_get_method_from_name", _P, [_P, _S, C.c_int]),
    ("il2cpp_class_get_methods", _P, [_P, C.POINTER(_P)]),
    ("il2cpp_class_get_field_from_name", _P, [_P, _S]),
    ("il2cpp_class_get_fields", _P, [_P, C.POINTER(_P)]),
    ("il2cpp_class_get_nested_types", _P, [_P, C.POINTER(_P)]),
    ("il2cpp_class_get_type", _P, [_P]),
    ("il2cpp_class_is_valuetype", C.c_int, [_P]),
    ("il2cpp_class_is_enum", C.c_int, [_P]),
    ("il2cpp_class_instance_size", C.c_int, [_P]),
    ("il2cpp_class_from_system_type", _P, [_P]),
    ("il2cpp_type_get_object", _P, [_P]),
    ("il2cpp_type_get_name", _S, [_P]),
    ("il2cpp_runtime_class_init", None, [_P]),
    ("il2cpp_method_get_name", _S, [_P]),
    ("il2cpp_method_get_param_count", C.c_uint32, [_P]),
    ("il2cpp_method_get_param", _P, [_P, C.c_uint32]),
    ("il2cpp_method_get_param_name", _S, [_P, C.c_uint32]),
    ("il2cpp_method_get_return_type", _P, [_P]),
    ("il2cpp_method_get_flags", C.c_uint32, [_P, C.POINTER(C.c_uint32)]),
    ("il2cpp_field_get_name", _S, [_P]),
    ("il2cpp_field_get_type", _P, [_P]),
    ("il2cpp_field_get_offset", C.c_uint32, [_P]),
    ("il2cpp_field_get_flags", C.c_int, [_P]),
    ("il2cpp_field_is_literal", C.c_int, [_P]),
    ("il2cpp_field_static_get_value", None, [_P, _P]),
    ("il2cpp_field_static_set_value", None, [_P, _P]),
    ("il2cpp_runtime_invoke", _P, [_P, _P, C.POINTER(_P), C.POINTER(_P)]),
    ("il2cpp_object_new", _P, [_P]),
    ("il2cpp_object_get_class", _P, [_P]),
    ("il2cpp_object_unbox", _P, [_P]),
    ("il2cpp_value_box", _P, [_P, _P]),
    ("il2cpp_string_new", _P, [_S]),
    ("il2cpp_string_chars", _P, [_P]),
    ("il2cpp_string_length", C.c_int32, [_P]),
    ("il2cpp_array_new", _P, [_P, C.c_size_t]),
    ("il2cpp_array_length", C.c_size_t, [_P]),
    ("il2cpp_array_get_byte_length", C.c_uint32, [_P]),
    ("il2cpp_format_exception", None, [_P, _S, C.c_int]),
    # Unity 6 uses pointer-sized GC handles. Truncating these to uint32 leaks
    # roots and can pass an invalid address back to the native runtime.
    ("il2cpp_gchandle_new", C.c_uint64, [_P, C.c_int]),
    ("il2cpp_gchandle_get_target", _P, [C.c_uint64]),
    ("il2cpp_gchandle_free", None, [C.c_uint64]),
    ("il2cpp_gc_disable", None, []),
    ("il2cpp_gc_enable", None, []),
    ("il2cpp_gc_collect", None, [C.c_int]),
    ("il2cpp_gc_get_used_size", C.c_int64, []),
    ("il2cpp_add_internal_call", None, [_S, _P]),
]

METHOD_STATIC = 0x0010
ARRAY_DATA_OFFSET = 0x20          # Il2CppArray header on win64


class Runtime:
    _inst = None

    def __init__(self, game_dir=GAME_DIR):
        self.game_dir = game_dir
        os.add_dll_directory(game_dir)
        os.chdir(game_dir)
        self.lib = C.CDLL(os.path.join(game_dir, "GameAssembly.dll"))
        for name, res, args in _SIGS:
            fn = getattr(self.lib, name)
            fn.restype, fn.argtypes = res, args
            setattr(self, name[7:], fn)
        self.set_data_dir(os.path.join(
            game_dir, "Polytopia_Data", "il2cpp_data").encode())
        if self.init(b"polyheadless") == 0:
            raise Il2CppError("il2cpp_init failed")
        self.domain = self.domain_get()
        self.thread_attach(self.domain)
        self._images = {}
        n = C.c_size_t(0)
        arr = C.cast(self.domain_get_assemblies(self.domain, C.byref(n)),
                     C.POINTER(_P))
        for k in range(n.value):
            img = self.assembly_get_image(arr[k])
            self._images[self.image_get_name(img).decode()] = img
        self._cls_cache = {}
        Runtime._inst = self

    @classmethod
    def get(cls):
        return cls._inst or cls()

    # ---- lookup -------------------------------------------------------
    def image(self, asm):
        return self._images[asm]

    def cls(self, asm, ns, name):
        key = (asm, ns, name)
        if key in self._cls_cache:
            return self._cls_cache[key]
        p = self.class_from_name(self.image(asm), ns.encode(), name.encode())
        if not p:
            raise Il2CppError(f"class not found: {asm}!{ns}.{name}")
        self.runtime_class_init(p)
        c = Class(self, p)
        self._cls_cache[key] = c
        return c

    def nested(self, cls, name):
        """Find a nested type, e.g. nested(TechData, 'Type')."""
        it = _P(0)
        while True:
            k = self.class_get_nested_types(cls.ptr, C.byref(it))
            if not k:
                raise Il2CppError("nested type not found: %s+%s" % (cls.name, name))
            if self.class_get_name(k).decode() == name:
                self.runtime_class_init(k)
                return Class(self, k)

    def system_type(self, cls):
        """Class -> System.Type object (for reflection calls)."""
        return Obj(self, self.type_get_object(self.class_get_type(cls.ptr)))

    def enum_values(self, cls):
        """Return {name: int} for a C# enum Class."""
        en = self.cls("mscorlib.dll", "System", "Enum")
        ty = self.system_type(cls)
        names = Obj(self, self.invoke(en.method("GetNames", 1), None, [ty]))
        vals = Obj(self, self.invoke(en.method("GetValues", 1), None, [ty]))
        n = self.array_length(names.ptr)
        nptr = C.cast(names.ptr + ARRAY_DATA_OFFSET, C.POINTER(_P))
        esz = self.array_get_byte_length(vals.ptr) // max(n, 1)
        ctype = {1: C.c_uint8, 2: C.c_int16, 4: C.c_int32, 8: C.c_int64}[esz]
        varr = (ctype * n).from_address(vals.ptr + ARRAY_DATA_OFFSET)
        return {self.to_str(nptr[i]): int(varr[i]) for i in range(n)}

    def class_of_type(self, il2cpp_type):
        """Il2CppType* -> Class (works for inflated generics like List<T>)."""
        k = self.class_from_system_type(self.type_get_object(il2cpp_type))
        self.runtime_class_init(k)
        return Class(self, k)

    # ---- strings ------------------------------------------------------
    def new_string(self, s):
        return self.string_new(s.encode("utf-8"))

    def to_str(self, ptr):
        if not ptr:
            return None
        ln = self.string_length(ptr)
        buf = C.cast(self.string_chars(ptr), C.POINTER(C.c_uint16))
        return "".join(chr(buf[i]) for i in range(ln))

    # ---- invocation ---------------------------------------------------
    def _arg(self, v):
        if v is None:
            return _P(0)
        if isinstance(v, Obj):
            return _P(v.ptr)
        if isinstance(v, Class):
            return _P(v.ptr)
        if isinstance(v, str):
            return _P(self.new_string(v))
        if isinstance(v, (C._SimpleCData, C.Array, C.Structure)):
            return C.cast(C.byref(v), _P)
        if isinstance(v, bool) or isinstance(v, int):
            raise TypeError("wrap ints explicitly: i32(x)/u8(x)/enum(x)/...")
        raise TypeError("cannot marshal " + str(type(v)))

    def invoke(self, method, this, args):
        n = len(args)
        arr = (_P * max(n, 1))()
        keep = []
        for k, a in enumerate(args):
            p = self._arg(a)
            keep.append(p)
            arr[k] = p
        exc = _P(0)
        this_p = _P(0)
        if this is not None:
            this_p = _P(this.ptr) if isinstance(this, Obj) else _P(this)
        ret = self.runtime_invoke(method, this_p, arr, C.byref(exc))
        if exc:
            buf = C.create_string_buffer(8192)
            self.format_exception(exc, buf, 8192)
            raise Il2CppError(buf.value.decode("utf-8", "replace"))
        return ret


class Class:
    def __init__(self, rt, ptr):
        self.rt, self.ptr = rt, ptr

    @property
    def name(self):
        ns = (self.rt.class_get_namespace(self.ptr) or b"").decode()
        n = (self.rt.class_get_name(self.ptr) or b"").decode()
        return (ns + "." + n) if ns else n

    def method(self, name, argc=-1):
        m = self.rt.class_get_method_from_name(self.ptr, name.encode(), argc)
        if not m:
            raise Il2CppError("method not found: %s::%s/%d" % (self.name, name, argc))
        return m

    def method_matching(self, name, argc, want_param_types=None):
        """Disambiguate overloads by parameter type-name substrings."""
        it = _P(0)
        cands = []
        while True:
            m = self.rt.class_get_methods(self.ptr, C.byref(it))
            if not m:
                break
            if self.rt.method_get_name(m).decode() != name:
                continue
            if self.rt.method_get_param_count(m) != argc:
                continue
            cands.append(m)
        if want_param_types:
            for m in cands:
                names = [self.rt.type_get_name(
                    self.rt.method_get_param(m, i)).decode() for i in range(argc)]
                if all(w is None or w in names[i]
                       for i, w in enumerate(want_param_types)):
                    return m
        if not cands:
            raise Il2CppError("no overload %s::%s/%d" % (self.name, name, argc))
        return cands[0]

    def methods(self):
        it, res = _P(0), []
        while True:
            m = self.rt.class_get_methods(self.ptr, C.byref(it))
            if not m:
                return res
            res.append(m)

    def field(self, name):
        f = self.rt.class_get_field_from_name(self.ptr, name.encode())
        if not f:
            raise Il2CppError("field not found: %s::%s" % (self.name, name))
        return f

    def field_type_class(self, name):
        return self.rt.class_of_type(self.rt.field_get_type(self.field(name)))

    def ret_type_class(self, method_name, argc=-1):
        m = self.method(method_name, argc)
        return self.rt.class_of_type(self.rt.method_get_return_type(m))

    # ---- static members ----------------------------------------------
    def call(self, name, *args, **kw):
        argc = kw.get("argc")
        m = kw.get("method") or self.method(
            name, len(args) if argc is None else argc)
        return self.rt.invoke(m, None, args)

    def sget_obj(self, name):
        v = _P(0)
        self.rt.field_static_get_value(self.field(name), C.byref(v))
        return Obj(self.rt, v.value) if v.value else None

    def sget_raw(self, name, ctype=C.c_int32):
        v = ctype()
        self.rt.field_static_get_value(self.field(name), C.byref(v))
        return v.value

    def sset(self, name, value):
        self.rt.field_static_set_value(self.field(name), self.rt._arg(value))

    # ---- construction -------------------------------------------------
    def new(self, *ctor_args, **kw):
        p = self.rt.object_new(self.ptr)
        o = Obj(self.rt, p, self)
        o.call(".ctor", *ctor_args, **kw)
        return o

    def alloc(self):
        """Allocate without running a constructor."""
        return Obj(self.rt, self.rt.object_new(self.ptr), self)

    def __repr__(self):
        return "<Class %s>" % self.name


class Obj:
    """Wrapper around an Il2CppObject*.

    IL2CPP's GC is conservative over native stacks but knows nothing about the
    Python heap, so any managed object we hold across another managed call must
    be rooted with a GC handle or it can be collected underneath us.
    """
    __slots__ = ("rt", "ptr", "_cls", "_h")

    def __init__(self, rt, ptr, cls=None, root=True):
        self.rt, self.ptr, self._cls = rt, ptr, cls
        self._h = rt.gchandle_new(ptr, 0) if (root and ptr) else 0

    def __del__(self):
        try:
            if self._h:
                self.rt.gchandle_free(self._h)
                self._h = 0
        except Exception:
            pass

    def __bool__(self):
        return bool(self.ptr)

    @property
    def cls(self):
        if self._cls is None:
            self._cls = Class(self.rt, self.rt.object_get_class(self.ptr))
        return self._cls

    def call(self, name, *args, **kw):
        argc = kw.get("argc")
        m = kw.get("method") or self.cls.method(
            name, len(args) if argc is None else argc)
        return self.rt.invoke(m, self, args)

    # ---- instance fields (direct memory at object + offset) -----------
    def _faddr(self, name):
        return self.ptr + self.rt.field_get_offset(self.cls.field(name))

    def get(self, name, ctype=C.c_void_p):
        return ctype.from_address(self._faddr(name)).value

    def set(self, name, value):
        addr = self._faddr(name)
        if isinstance(value, Obj):
            C.c_void_p.from_address(addr).value = value.ptr
        elif isinstance(value, C._SimpleCData):
            C.memmove(addr, C.byref(value), C.sizeof(value))
        else:
            raise TypeError("cannot assign " + str(type(value)))

    def get_obj(self, name):
        v = self.get(name, C.c_void_p)
        return Obj(self.rt, v) if v else None

    def as_str(self):
        return self.rt.to_str(self.ptr)

    def unbox(self, ctype=C.c_int32):
        return ctype.from_address(self.rt.object_unbox(self.ptr)).value

    # ---- array helpers ------------------------------------------------
    def arr_len(self):
        return self.rt.array_length(self.ptr)

    def arr_bytes(self):
        n = self.rt.array_length(self.ptr)
        return bytes((C.c_uint8 * n).from_address(self.ptr + ARRAY_DATA_OFFSET))

    def __repr__(self):
        return "<Obj %s @0x%x>" % (self.cls.name, self.ptr)


# ---- return-value decoders (il2cpp_runtime_invoke boxes value types) ---
def ret_obj(rt, p, cls=None):  return Obj(rt, p, cls) if p else None
def ret_i32(rt, p):  return C.c_int32.from_address(rt.object_unbox(p)).value
def ret_u32(rt, p):  return C.c_uint32.from_address(rt.object_unbox(p)).value
def ret_u16(rt, p):  return C.c_uint16.from_address(rt.object_unbox(p)).value
def ret_u8(rt, p):   return C.c_uint8.from_address(rt.object_unbox(p)).value
def ret_bool(rt, p): return bool(C.c_uint8.from_address(rt.object_unbox(p)).value)
def ret_f32(rt, p):  return C.c_float.from_address(rt.object_unbox(p)).value
def ret_str(rt, p):  return rt.to_str(p)
