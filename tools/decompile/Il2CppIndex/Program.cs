// Il2CppIndex: turn Cpp2IL's stub assemblies (dll_il_recovery / dummydll output) into the
// symbol map and type layouts Ghidra needs to decompile GameAssembly.dll with names.
//
// Cpp2IL writes one stub assembly per IL2CPP image. Every method carries
// [Address(RVA = "0x..", Length = "0x..", Slot = "..")] and every instance field
// [FieldOffset(Offset = "0x..")]; the bodies are empty. This tool reads those
// attributes with System.Reflection.Metadata and writes one JSON file:
//
//   types   : name, C name, kind (class/struct/enum/interface), size, base, fields
//             (name, offset, type key), enum values
//   methods : RVA, length, vtable slot, declaring type, C label, static flag,
//             return and parameter type keys, and the C# signature
//
// Type keys are small strings the Ghidra script maps to data types:
//   p:<prim>     primitive (bool i8 u8 i16 u16 i32 u32 i64 u64 f32 f64 char void ptr)
//   r:<cname>    reference type (pointer to its object struct)
//   v:<cname>    value type by value          e:<cname>  enum
//   a:<key>      managed array of <key>       *:<key>    pointer / ref / out
//   obj          any object (generic parameter, unknown reference)
//
// Read-only: it never touches the game files, only Cpp2IL's output folder.
//
// Usage: Il2CppIndex <cpp2il-dll-folder> <out.json>

using System.Collections.Immutable;
using System.Reflection;
using System.Reflection.Metadata;
using System.Reflection.PortableExecutable;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;

if (args.Length < 2)
{
    Console.Error.WriteLine("usage: Il2CppIndex <cpp2il-dll-folder> <out.json>");
    return 2;
}

var index = new Indexer();
foreach (var path in Directory.GetFiles(args[0], "*.dll").OrderBy(p => p, StringComparer.Ordinal))
    index.Load(path);
index.Build();
index.Write(args[1]);
return 0;

sealed record Sig(string Kind, string Name = "", Sig? Elem = null, ImmutableArray<Sig> Args = default, bool ValueType = false)
{
    // Kind: prim, named, array, ptr, byref, ginst, gparam, mparam
    public override string ToString() => Kind switch
    {
        "prim" or "named" or "gparam" or "mparam" => Name,
        "array" => Elem + "[]",
        "ptr" => Elem + "*",
        "byref" => "ref " + Elem,
        "ginst" => Elem!.Name + "<" + string.Join(", ", Args) + ">",
        _ => Name,
    };
}

sealed class SigProvider : ISignatureTypeProvider<Sig, object?>, ICustomAttributeTypeProvider<Sig>
{
    readonly Indexer ix;
    public SigProvider(Indexer ix) => this.ix = ix;

    public Sig GetPrimitiveType(PrimitiveTypeCode c) => new("prim", c switch
    {
        PrimitiveTypeCode.Boolean => "bool", PrimitiveTypeCode.SByte => "sbyte", PrimitiveTypeCode.Byte => "byte",
        PrimitiveTypeCode.Int16 => "short", PrimitiveTypeCode.UInt16 => "ushort", PrimitiveTypeCode.Int32 => "int",
        PrimitiveTypeCode.UInt32 => "uint", PrimitiveTypeCode.Int64 => "long", PrimitiveTypeCode.UInt64 => "ulong",
        PrimitiveTypeCode.Single => "float", PrimitiveTypeCode.Double => "double", PrimitiveTypeCode.Char => "char",
        PrimitiveTypeCode.String => "string", PrimitiveTypeCode.Object => "object", PrimitiveTypeCode.Void => "void",
        PrimitiveTypeCode.IntPtr => "IntPtr", PrimitiveTypeCode.UIntPtr => "UIntPtr",
        PrimitiveTypeCode.TypedReference => "TypedReference", _ => c.ToString(),
    });
    public Sig GetTypeFromDefinition(MetadataReader r, TypeDefinitionHandle h, byte kind) =>
        new("named", Indexer.FullName(r, h), ValueType: kind == (byte)SignatureTypeKind.ValueType);
    public Sig GetTypeFromReference(MetadataReader r, TypeReferenceHandle h, byte kind) =>
        new("named", Indexer.FullName(r, h), ValueType: kind == (byte)SignatureTypeKind.ValueType);
    public Sig GetTypeFromSpecification(MetadataReader r, object? ctx, TypeSpecificationHandle h, byte kind) =>
        r.GetTypeSpecification(h).DecodeSignature(this, ctx);
    public Sig GetSZArrayType(Sig e) => new("array", Elem: e);
    public Sig GetArrayType(Sig e, ArrayShape s) => new("array", Elem: e);
    public Sig GetByReferenceType(Sig e) => new("byref", Elem: e);
    public Sig GetPointerType(Sig e) => new("ptr", Elem: e);
    public Sig GetGenericInstantiation(Sig g, ImmutableArray<Sig> a) => new("ginst", Elem: g, Args: a, ValueType: g.ValueType);
    public Sig GetGenericTypeParameter(object? ctx, int i) => new("gparam", "T" + i);
    public Sig GetGenericMethodParameter(object? ctx, int i) => new("mparam", "M" + i);
    public Sig GetFunctionPointerType(MethodSignature<Sig> s) => new("prim", "IntPtr");
    public Sig GetModifiedType(Sig m, Sig u, bool req) => u;
    public Sig GetPinnedType(Sig e) => e;
    // custom attributes
    public Sig GetSystemType() => new("named", "System.Type");
    public Sig GetTypeFromSerializedName(string n) => new("named", n);
    public PrimitiveTypeCode GetUnderlyingEnumType(Sig t) => PrimitiveTypeCode.Int32;
    public bool IsSystemType(Sig t) => t.Name == "System.Type";
}

sealed class TypeInfo
{
    public required string Assembly, Name, Namespace;
    public required MetadataReader Reader;
    public required TypeDefinitionHandle Handle;
    public string CName = "";
    public string Kind = "class";
    public string? Base;
    public Sig? BaseSig;
    public string? Underlying;
    public List<string> GenericParams = new();
    public List<(string name, int offset, Sig type)> Fields = new();
    public List<(string name, int offset, Sig type)> Statics = new();
    public List<(string name, long value)> Values = new();
    public int Size = -1;
}

sealed class Indexer
{
    readonly List<(string asm, PEReader pe, MetadataReader r)> modules = new();
    readonly Dictionary<string, TypeInfo> types = new(StringComparer.Ordinal);
    readonly List<Dictionary<string, object?>> methods = new();
    readonly Dictionary<string, Dictionary<string, object?>> extraTypes = new(StringComparer.Ordinal);
    readonly SigProvider sp;

    public Indexer() => sp = new SigProvider(this);

    public void Load(string path)
    {
        var pe = new PEReader(File.OpenRead(path));
        if (!pe.HasMetadata) return;
        modules.Add((Path.GetFileNameWithoutExtension(path), pe, pe.GetMetadataReader()));
    }

    public static string FullName(MetadataReader r, TypeDefinitionHandle h)
    {
        var t = r.GetTypeDefinition(h);
        var name = r.GetString(t.Name);
        if (t.IsNested) return FullName(r, t.GetDeclaringType()) + "." + name;
        var ns = r.GetString(t.Namespace);
        return ns.Length == 0 ? name : ns + "." + name;
    }

    public static string FullName(MetadataReader r, TypeReferenceHandle h)
    {
        var t = r.GetTypeReference(h);
        var name = r.GetString(t.Name);
        if (t.ResolutionScope.Kind == HandleKind.TypeReference)
            return FullName(r, (TypeReferenceHandle)t.ResolutionScope) + "." + name;
        var ns = r.GetString(t.Namespace);
        return ns.Length == 0 ? name : ns + "." + name;
    }

    static Dictionary<string, string> AttrArgs(MetadataReader r, CustomAttribute a, SigProvider sp)
    {
        var d = new Dictionary<string, string>();
        try
        {
            var v = a.DecodeValue(sp);
            foreach (var n in v.NamedArguments)
                if (n.Name != null && n.Value is string s) d[n.Name] = s;
        }
        catch { }
        return d;
    }

    static string AttrName(MetadataReader r, CustomAttribute a)
    {
        EntityHandle parent = a.Constructor.Kind switch
        {
            HandleKind.MemberReference => r.GetMemberReference((MemberReferenceHandle)a.Constructor).Parent,
            HandleKind.MethodDefinition => r.GetMethodDefinition((MethodDefinitionHandle)a.Constructor).GetDeclaringType(),
            _ => default,
        };
        return parent.Kind switch
        {
            HandleKind.TypeReference => r.GetString(r.GetTypeReference((TypeReferenceHandle)parent).Name),
            HandleKind.TypeDefinition => r.GetString(r.GetTypeDefinition((TypeDefinitionHandle)parent).Name),
            _ => "",
        };
    }

    static int Hex(string s) => (int)Convert.ToInt64(s.StartsWith("0x") ? s[2..] : s, 16);

    public void Build()
    {
        // pass 1: every type definition
        foreach (var (asm, _, r) in modules)
        {
            foreach (var h in r.TypeDefinitions)
            {
                var t = r.GetTypeDefinition(h);
                var full = FullName(r, h);
                if (full == "<Module>" || full.StartsWith("Cpp2ILInjected", StringComparison.Ordinal)) continue;
                if (types.ContainsKey(full)) continue;
                var outer = t;
                while (outer.IsNested) outer = r.GetTypeDefinition(outer.GetDeclaringType());
                var ti = new TypeInfo { Assembly = asm, Name = full, Namespace = r.GetString(outer.Namespace), Reader = r, Handle = h };
                foreach (var gp in t.GetGenericParameters()) ti.GenericParams.Add(r.GetString(r.GetGenericParameter(gp).Name));
                if (!t.BaseType.IsNil)
                {
                    ti.BaseSig = t.BaseType.Kind switch
                    {
                        HandleKind.TypeDefinition => new Sig("named", FullName(r, (TypeDefinitionHandle)t.BaseType)),
                        HandleKind.TypeReference => new Sig("named", FullName(r, (TypeReferenceHandle)t.BaseType)),
                        HandleKind.TypeSpecification => r.GetTypeSpecification((TypeSpecificationHandle)t.BaseType).DecodeSignature(sp, null),
                        _ => null,
                    };
                    ti.Base = ti.BaseSig?.Kind == "ginst" ? ti.BaseSig.Elem!.Name : ti.BaseSig?.Name;
                }
                if ((t.Attributes & TypeAttributes.Interface) != 0) ti.Kind = "interface";
                else if (ti.Base == "System.Enum") ti.Kind = "enum";
                else if (ti.Base == "System.ValueType" && full != "System.Enum") ti.Kind = "struct";
                types[full] = ti;
            }
        }

        // C names: nested path without namespace; namespace prefix only on collision
        var byShort = new Dictionary<string, List<TypeInfo>>();
        foreach (var ti in types.Values)
        {
            var shortName = ti.Namespace.Length > 0 && ti.Name.StartsWith(ti.Namespace + ".") ? ti.Name[(ti.Namespace.Length + 1)..] : ti.Name;
            var c = San(shortName);
            if (!byShort.TryGetValue(c, out var l)) byShort[c] = l = new();
            l.Add(ti);
        }
        foreach (var (c, list) in byShort)
        {
            if (list.Count == 1) { list[0].CName = c; continue; }
            // the game's own assemblies keep the short name; framework copies get prefixed
            var keep = list.FirstOrDefault(t => t.Assembly is "GameLogicAssembly") ?? list[0];
            foreach (var t in list) t.CName = ReferenceEquals(t, keep) ? c : San(t.Name);
        }
        var seen = new HashSet<string>();
        foreach (var t in types.Values.OrderBy(t => t.Name, StringComparer.Ordinal))
        {
            var c = t.CName; int n = 2;
            while (!seen.Add(t.CName)) t.CName = c + "_" + n++;
        }

        // pass 2: fields, enums
        foreach (var ti in types.Values)
        {
            var r = ti.Reader;
            var t = r.GetTypeDefinition(ti.Handle);
            foreach (var fh in t.GetFields())
            {
                var f = r.GetFieldDefinition(fh);
                var name = r.GetString(f.Name);
                Sig sig;
                try { sig = f.DecodeSignature(sp, null); } catch { continue; }
                if (ti.Kind == "enum")
                {
                    if ((f.Attributes & FieldAttributes.Static) == 0) { ti.Underlying = sig.Name; continue; }
                    var cv = f.GetDefaultValue();
                    if (!cv.IsNil) ti.Values.Add((name, ReadConst(r, r.GetConstant(cv))));
                    continue;
                }
                int offset = -1;
                foreach (var ah in f.GetCustomAttributes())
                {
                    var a = r.GetCustomAttribute(ah);
                    if (AttrName(r, a) == "FieldOffsetAttribute" && AttrArgs(r, a, sp).TryGetValue("Offset", out var o)) offset = Hex(o);
                }
                if ((f.Attributes & FieldAttributes.Static) != 0) { ti.Statics.Add((name, offset, sig)); continue; }
                if ((f.Attributes & FieldAttributes.Literal) != 0) continue;
                if (offset >= 0) ti.Fields.Add((name, offset, sig));
            }
        }

        // pass 3: methods
        foreach (var ti in types.Values.OrderBy(t => t.Assembly, StringComparer.Ordinal).ThenBy(t => t.Name, StringComparer.Ordinal))
        {
            var r = ti.Reader;
            var t = r.GetTypeDefinition(ti.Handle);
            var defs = t.GetMethods().Select(r.GetMethodDefinition).ToList();
            var nameCount = defs.GroupBy(m => r.GetString(m.Name)).ToDictionary(g => g.Key, g => g.Count());
            var used = new HashSet<string>();
            foreach (var m in defs)
            {
                var name = r.GetString(m.Name);
                int rva = 0, len = 0, slot = -1;
                foreach (var ah in m.GetCustomAttributes())
                {
                    var a = r.GetCustomAttribute(ah);
                    if (AttrName(r, a) != "AddressAttribute") continue;
                    var d = AttrArgs(r, a, sp);
                    if (d.TryGetValue("RVA", out var s)) rva = Hex(s);
                    if (d.TryGetValue("Length", out s)) len = Hex(s);
                    if (d.TryGetValue("Slot", out s) && int.TryParse(s, out var sl)) slot = sl;
                }
                MethodSignature<Sig> ms;
                try { ms = m.DecodeSignature(sp, null); } catch { continue; }
                var pnames = new string[ms.ParameterTypes.Length];
                foreach (var ph in m.GetParameters())
                {
                    var p = r.GetParameter(ph);
                    if (p.SequenceNumber > 0 && p.SequenceNumber <= pnames.Length) pnames[p.SequenceNumber - 1] = r.GetString(p.Name);
                }
                for (int i = 0; i < pnames.Length; i++) if (string.IsNullOrEmpty(pnames[i])) pnames[i] = "arg" + i;
                bool isStatic = (m.Attributes & MethodAttributes.Static) != 0;
                var gparams = m.GetGenericParameters().Count;
                var label = ti.CName + "__" + San(name);
                if (nameCount[name] > 1) label += "_" + ms.ParameterTypes.Length;
                var baseLabel = label; int k = 2;
                while (!used.Add(label)) label = baseLabel + "_" + k++;

                var cs = new StringBuilder();
                cs.Append(Access(m.Attributes)).Append(isStatic ? " static " : " ");
                if ((m.Attributes & MethodAttributes.Virtual) != 0 && !isStatic) cs.Append((m.Attributes & MethodAttributes.Abstract) != 0 ? "abstract " : "virtual ");
                cs.Append(CsName(ms.ReturnType)).Append(' ').Append(name);
                if (gparams > 0) cs.Append('<').Append(string.Join(", ", m.GetGenericParameters().Select(g => r.GetString(r.GetGenericParameter(g).Name)))).Append('>');
                cs.Append('(').Append(string.Join(", ", ms.ParameterTypes.Select((p, i) => CsName(p) + " " + pnames[i]))).Append(')');

                methods.Add(new()
                {
                    ["rva"] = rva, ["len"] = len, ["slot"] = slot < 0 ? null : slot,
                    ["asm"] = ti.Assembly, ["type"] = ti.Name, ["typeC"] = ti.CName, ["name"] = name, ["label"] = label,
                    ["static"] = isStatic, ["generic"] = gparams > 0 || ti.GenericParams.Count > 0,
                    ["this"] = isStatic ? null : (ti.Kind == "struct" || ti.Kind == "enum" ? "*:" + Key(new Sig("named", ti.Name, ValueType: true)) : Key(new Sig("named", ti.Name))),
                    ["ret"] = Key(ms.ReturnType),
                    ["params"] = ms.ParameterTypes.Select((p, i) => new object[] { pnames[i], Key(p) }).ToList(),
                    ["cs"] = cs.ToString(),
                });
            }
        }
    }

    static string Access(MethodAttributes a) => (a & MethodAttributes.MemberAccessMask) switch
    {
        MethodAttributes.Public => "public", MethodAttributes.Private => "private", MethodAttributes.Family => "protected",
        MethodAttributes.Assembly => "internal", MethodAttributes.FamORAssem => "protected internal", _ => "private protected",
    };

    static long ReadConst(MetadataReader r, Constant c)
    {
        var b = r.GetBlobReader(c.Value);
        return c.TypeCode switch
        {
            ConstantTypeCode.Byte => b.ReadByte(), ConstantTypeCode.SByte => b.ReadSByte(),
            ConstantTypeCode.Int16 => b.ReadInt16(), ConstantTypeCode.UInt16 => b.ReadUInt16(),
            ConstantTypeCode.Int32 => b.ReadInt32(), ConstantTypeCode.UInt32 => b.ReadUInt32(),
            ConstantTypeCode.Int64 => b.ReadInt64(), ConstantTypeCode.UInt64 => (long)b.ReadUInt64(),
            _ => 0,
        };
    }

    public static string San(string s)
    {
        var sb = new StringBuilder(s.Length);
        foreach (var ch in s) sb.Append(char.IsAsciiLetterOrDigit(ch) || ch == '_' ? ch : '_');
        var o = Regex.Replace(sb.ToString(), "_{3,}", "__");
        return o.Length > 0 && char.IsAsciiDigit(o[0]) ? "_" + o : o;
    }

    string CsName(Sig s) => s.Kind switch
    {
        "named" => types.TryGetValue(s.Name, out var t) && t.Namespace.Length > 0 && s.Name.StartsWith(t.Namespace + ".") ? s.Name[(t.Namespace.Length + 1)..] : s.Name,
        "array" => CsName(s.Elem!) + "[]",
        "ptr" => CsName(s.Elem!) + "*",
        "byref" => "ref " + CsName(s.Elem!),
        "ginst" => Regex.Replace(CsName(s.Elem!), "`\\d+$", "") + "<" + string.Join(", ", s.Args.Select(CsName)) + ">",
        _ => s.Name,
    };

    static readonly Dictionary<string, string> Prim = new()
    {
        ["bool"] = "bool", ["sbyte"] = "i8", ["byte"] = "u8", ["short"] = "i16", ["ushort"] = "u16", ["int"] = "i32",
        ["uint"] = "u32", ["long"] = "i64", ["ulong"] = "u64", ["float"] = "f32", ["double"] = "f64", ["char"] = "char",
        ["void"] = "void", ["IntPtr"] = "ptr", ["UIntPtr"] = "ptr",
        ["System.Boolean"] = "bool", ["System.SByte"] = "i8", ["System.Byte"] = "u8", ["System.Int16"] = "i16",
        ["System.UInt16"] = "u16", ["System.Int32"] = "i32", ["System.UInt32"] = "u32", ["System.Int64"] = "i64",
        ["System.UInt64"] = "u64", ["System.Single"] = "f32", ["System.Double"] = "f64", ["System.Char"] = "char",
        ["System.IntPtr"] = "ptr", ["System.UIntPtr"] = "ptr",
    };

    // Map a signature to a type key, registering generic instances as extra types.
    public string Key(Sig s)
    {
        switch (s.Kind)
        {
            case "prim":
                if (s.Name == "string") return "r:" + (types.TryGetValue("System.String", out var str) ? str.CName : "String");
                if (s.Name == "object") return "obj";
                return Prim.TryGetValue(s.Name, out var p) ? "p:" + p : "p:ptr";
            case "named":
                if (Prim.TryGetValue(s.Name, out var pp)) return "p:" + pp;
                if (s.Name == "System.String") return Key(new Sig("prim", "string"));
                if (!types.TryGetValue(s.Name, out var t)) return s.ValueType ? "p:ptr" : "obj";
                return t.Kind switch { "enum" => "e:" + t.CName, "struct" => "v:" + t.CName, "interface" => "obj", _ => "r:" + t.CName };
            case "array": return "a:" + Key(s.Elem!);
            case "ptr": case "byref": return "*:" + Key(s.Elem!);
            case "ginst": return GenericInstance(s);
            default: return "obj"; // generic parameters: shared code sees an object
        }
    }

    string GenericInstance(Sig s)
    {
        if (!types.TryGetValue(s.Elem!.Name, out var def)) return s.ValueType ? "p:ptr" : "obj";
        if (def.Kind == "interface") return "obj";
        var argKeys = s.Args.Select(Key).ToList();
        var cname = San(Regex.Replace(def.CName, "_\\d+$", "") + "_" + string.Join("_", argKeys.Select(KeyShort)));
        if (cname.Length > 120) cname = cname[..100] + "_" + (uint)cname.GetHashCode();
        var kind = def.Kind == "struct" ? "struct" : "class";
        var prefix = kind == "struct" ? "v:" : "r:";
        if (extraTypes.ContainsKey(cname)) return prefix + cname;
        // substitute generic parameters in the definition's fields
        var entry = new Dictionary<string, object?> { ["name"] = s.ToString(), ["c"] = cname, ["kind"] = kind, ["asm"] = def.Assembly, ["generic_of"] = def.CName };
        extraTypes[cname] = entry; // placeholder against recursion
        var fields = new List<object[]>();
        // Cpp2IL gives open generic definitions no usable offsets, so lay the instance out
        // the way IL2CPP does: declaration order, natural alignment, after the object header.
        int off = kind == "class" ? 0x10 : 0;
        foreach (var (name, _, type) in AllFields(def))
        {
            var key = Key(Subst(type, s.Args));
            int size = SizeOf(key), align = Math.Min(8, Math.Max(1, size));
            off = Align(off, align);
            fields.Add(new object[] { name, off, key });
            off += size;
        }
        entry["fields"] = fields;
        entry["size"] = kind == "struct" ? Align(fields.Count == 0 ? 1 : fields.Max(f => (int)f[1] + SizeOf((string)f[2])), fields.Count == 0 ? 1 : fields.Max(f => Math.Min(8, SizeOf((string)f[2])))) : -1;
        return prefix + cname;
    }

    static string KeyShort(string k) => k.Contains(':') ? k[(k.IndexOf(':') + 1)..].Replace(":", "") + (k.StartsWith("a:") ? "_arr" : "") : k;

    Sig Subst(Sig s, ImmutableArray<Sig> args) => s.Kind switch
    {
        "gparam" => int.TryParse(s.Name[1..], out var i) && i < args.Length ? args[i] : s,
        "array" or "ptr" or "byref" => s with { Elem = Subst(s.Elem!, args) },
        "ginst" => s with { Args = s.Args.Select(a => Subst(a, args)).ToImmutableArray() },
        _ => s,
    };

    IEnumerable<(string name, int offset, Sig type)> AllFields(TypeInfo t)
    {
        var chain = new List<TypeInfo>();
        for (var c = t; c != null; c = c.Base != null && types.TryGetValue(c.Base, out var b) ? b : null) chain.Add(c);
        chain.Reverse();
        foreach (var c in chain) foreach (var f in c.Fields) yield return f;
    }

    static int Align(int v, int a) => (v + a - 1) / a * a;

    readonly Dictionary<string, int> sizeCache = new();
    public int SizeOf(string key)
    {
        if (key.StartsWith("p:")) return key[2..] switch { "bool" or "i8" or "u8" => 1, "i16" or "u16" or "char" => 2, "i32" or "u32" or "f32" => 4, "void" => 0, _ => 8 };
        if (key.StartsWith("e:"))
        {
            var t = types.Values.FirstOrDefault(x => x.CName == key[2..]);
            return t?.Underlying == null ? 4 : SizeOf("p:" + Prim.GetValueOrDefault(t.Underlying, "i32"));
        }
        if (key.StartsWith("v:"))
        {
            var c = key[2..];
            if (sizeCache.TryGetValue(c, out var cached)) return cached;
            sizeCache[c] = 8; // recursion guard
            int size = 8;
            if (extraTypes.TryGetValue(c, out var et) && et.TryGetValue("size", out var es) && es is int esi && esi > 0) size = esi;
            else if (typesByC.TryGetValue(c, out var t)) size = StructSize(t);
            return sizeCache[c] = size;
        }
        return 8;
    }

    Dictionary<string, TypeInfo>? _typesByC;
    Dictionary<string, TypeInfo> typesByC => _typesByC ??= types.Values.ToDictionary(t => t.CName);

    int StructSize(TypeInfo t)
    {
        if (t.Size >= 0) return t.Size;
        t.Size = 1;
        int end = 0, al = 1;
        foreach (var f in t.Fields)
        {
            var s = SizeOf(Key(f.type));
            end = Math.Max(end, f.offset + s);
            al = Math.Max(al, Math.Min(8, s == 0 ? 1 : s));
        }
        return t.Size = Math.Max(1, Align(end, al));
    }

    public void Write(string path)
    {
        var outTypes = new List<Dictionary<string, object?>>();
        foreach (var t in types.Values.OrderBy(t => t.Name, StringComparer.Ordinal))
        {
            var d = new Dictionary<string, object?> { ["name"] = t.Name, ["c"] = t.CName, ["kind"] = t.Kind, ["asm"] = t.Assembly };
            if (t.Base != null) d["base"] = types.TryGetValue(t.Base, out var b) ? b.CName : null;
            if (t.Kind == "enum")
            {
                d["underlying"] = "p:" + Prim.GetValueOrDefault(t.Underlying ?? "int", "i32");
                d["values"] = t.Values.Select(v => new object[] { v.name, v.value }).ToList();
            }
            else
            {
                d["fields"] = AllFields(t).Select(f => new object[] { f.name, f.offset, Key(f.type) }).ToList();
                if (t.Kind == "struct") d["size"] = StructSize(t);
                if (t.Statics.Count > 0) d["statics"] = t.Statics.Select(f => new object[] { f.name, f.offset, Key(f.type) }).ToList();
            }
            outTypes.Add(d);
        }
        // generic instances registered while keying fields and methods
        outTypes.AddRange(extraTypes.Values);
        var json = new Dictionary<string, object?>
        {
            ["source"] = "Cpp2IL stub assemblies",
            ["types"] = outTypes,
            ["methods"] = methods,
        };
        File.WriteAllText(path, JsonSerializer.Serialize(json, new JsonSerializerOptions { WriteIndented = false }));
        Console.WriteLine($"types {types.Count} (+{extraTypes.Count} generic instances), methods {methods.Count} " +
                          $"({methods.Count(m => (int)m["rva"]! != 0)} with code) -> {path}");
    }
}
