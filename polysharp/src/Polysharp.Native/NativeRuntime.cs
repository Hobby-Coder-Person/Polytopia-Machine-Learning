using System.Runtime.InteropServices;
using System.Text;
using System.Collections.Concurrent;

namespace Polysharp.Native;

/// <summary>Direct, headless interop with the user's installed IL2CPP rules runtime.</summary>
public sealed unsafe class NativeRuntime
{
    readonly nint library;
    readonly ConcurrentDictionary<string,nint> exports=new();
    readonly Dictionary<string,nint> images=new();
    readonly Dictionary<(string,string,string),NativeClass> classes=new();
    readonly Dictionary<nint,NativeClass> pointerClasses=new();
    readonly int ownerThread=Environment.CurrentManagedThreadId;
    public nint Domain { get; }
    static NativeRuntime? current;
    // Hot exports are resolved once; the rest go through the name cache. GC handles are pointer-sized here.
    readonly delegate* unmanaged[Cdecl]<nint,nint,nint*,nint*,nint> runtimeInvoke;
    readonly delegate* unmanaged[Cdecl]<nint,int,ulong> gchandleNew;
    readonly delegate* unmanaged[Cdecl]<ulong,void> gchandleFree;
    internal readonly delegate* unmanaged[Cdecl]<nint,nint> ObjectGetClass, ObjectUnbox;
    static readonly bool DebugHandles=Environment.GetEnvironmentVariable("POLYSHARP_INTEROP_DEBUG")=="1";

    [DllImport("kernel32",CharSet=CharSet.Unicode,SetLastError=true)]
    static extern bool SetDllDirectory(string path);

    public NativeRuntime(string gameDirectory)
    {
        if (current is not null) throw new InvalidOperationException("IL2CPP can be initialized only once per process");
        if (!OperatingSystem.IsWindows() || !Environment.Is64BitProcess) throw new PlatformNotSupportedException("The installed engine requires Windows x64");
        var directory=Path.GetFullPath(gameDirectory);
        if (!SetDllDirectory(directory)) throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
        library=NativeLibrary.Load(Path.Combine(directory,"GameAssembly.dll"));
        WithUtf8(Path.Combine(directory,"Polytopia_Data","il2cpp_data"),p => ((delegate* unmanaged[Cdecl]<nint,void>)Export("set_data_dir"))(p));
        var initialized=0;
        WithUtf8("polysharp",p => initialized=((delegate* unmanaged[Cdecl]<nint,int>)Export("init"))(p));
        if (initialized==0) throw new InvalidOperationException("il2cpp_init failed");
        Domain=((delegate* unmanaged[Cdecl]<nint>)Export("domain_get"))();
        ((delegate* unmanaged[Cdecl]<nint,nint>)Export("thread_attach"))(Domain);
        nuint count=0;
        var assemblies=((delegate* unmanaged[Cdecl]<nint,nuint*,nint>)Export("domain_get_assemblies"))(Domain,&count);
        for (nuint i=0;i<count;i++)
        {
            var image=((delegate* unmanaged[Cdecl]<nint,nint>)Export("assembly_get_image"))(((nint*)assemblies)[i]);
            images[Utf8(((delegate* unmanaged[Cdecl]<nint,nint>)Export("image_get_name"))(image))]=image;
        }
        runtimeInvoke=(delegate* unmanaged[Cdecl]<nint,nint,nint*,nint*,nint>)Export("runtime_invoke");
        gchandleNew=(delegate* unmanaged[Cdecl]<nint,int,ulong>)Export("gchandle_new");
        gchandleFree=(delegate* unmanaged[Cdecl]<ulong,void>)Export("gchandle_free");
        ObjectGetClass=(delegate* unmanaged[Cdecl]<nint,nint>)Export("object_get_class");
        ObjectUnbox=(delegate* unmanaged[Cdecl]<nint,nint>)Export("object_unbox");
        current=this;
    }

    internal nint Export(string name)
    {
        return exports.GetOrAdd(name,n => NativeLibrary.GetExport(library,"il2cpp_"+n));
    }
    internal static string Utf8(nint p) => Marshal.PtrToStringUTF8(p) ?? "";
    static void WithUtf8(string value,Action<nint> action)
    {
        var p=Marshal.StringToCoTaskMemUTF8(value);
        try { action(p); } finally { Marshal.FreeCoTaskMem(p); }
    }
    public void CheckThread()
    {
        if (Environment.CurrentManagedThreadId!=ownerThread) throw new InvalidOperationException("Use each native engine on its owning thread; run parallel workers in separate processes");
    }
    public NativeClass Class(string name,string ns="",string assembly="GameLogicAssembly.dll")
    {
        CheckThread();
        var key=(assembly,ns,name);
        if (classes.TryGetValue(key,out var known)) return known;
        nint pointer=0;
        WithUtf8(ns,n => WithUtf8(name,c => pointer=((delegate* unmanaged[Cdecl]<nint,nint,nint,nint>)Export("class_from_name"))(images[assembly],n,c)));
        if (pointer==0) throw new ArgumentException($"Native class not found: {assembly}!{ns}.{name}");
        ((delegate* unmanaged[Cdecl]<nint,void>)Export("runtime_class_init"))(pointer);
        return classes[key]=WrapClass(pointer);
    }
    internal NativeClass WrapClass(nint pointer) => pointerClasses.TryGetValue(pointer,out var cls) ? cls:pointerClasses[pointer]=new NativeClass(this,pointer);
    public NativeClass ClassOfType(nint type)
    {
        var systemType=((delegate* unmanaged[Cdecl]<nint,nint>)Export("type_get_object"))(type);
        var cls=((delegate* unmanaged[Cdecl]<nint,nint>)Export("class_from_system_type"))(systemType);
        ((delegate* unmanaged[Cdecl]<nint,void>)Export("runtime_class_init"))(cls);
        return WrapClass(cls);
    }
    public nint ParameterType(nint method,int index) => ((delegate* unmanaged[Cdecl]<nint,uint,nint>)Export("method_get_param"))(method,(uint)index);
    public string TypeName(nint type) => Utf8(((delegate* unmanaged[Cdecl]<nint,nint>)Export("type_get_name"))(type));
    public NativeObject String(string value)
    {
        nint pointer=0;
        WithUtf8(value,p => pointer=((delegate* unmanaged[Cdecl]<nint,nint>)Export("string_new"))(p));
        return new(this,pointer);
    }
    public string? ReadString(nint pointer)
    {
        if (pointer==0) return null;
        var length=((delegate* unmanaged[Cdecl]<nint,int>)Export("string_length"))(pointer);
        var data=((delegate* unmanaged[Cdecl]<nint,nint>)Export("string_chars"))(pointer);
        return new string((char*)data,0,length);
    }
    public NativeObject Invoke(nint method,nint instance,params NativeArg[] arguments) => new(this,InvokeRaw(method,instance,arguments));
    /// <summary>
    /// Returns the result pointer without a GC root. Read a boxed value or root the object before the next
    /// IL2CPP allocation; use <see cref="Invoke"/> for anything kept.
    /// </summary>
    public nint InvokeRaw(nint method,nint instance,params NativeArg[] arguments)
    {
        CheckThread();
        var pointers=stackalloc nint[Math.Max(arguments.Length,1)];
        var storage=stackalloc byte[Math.Max(arguments.Length*16,16)];
        List<NativeObject>? strings=null;
        try
        {
            for (var i=0;i<arguments.Length;i++)
            {
                var arg=arguments[i];
                if (arg.Text is { } text) { var str=String(text);(strings??=[]).Add(str);pointers[i]=str.Pointer; }
                else if (arg.Bytes is { } bytes)
                {
                    if (bytes.Length>16) throw new ArgumentException("Native values may contain at most 16 bytes");
                    bytes.CopyTo(new Span<byte>(storage+i*16,bytes.Length));
                    pointers[i]=(nint)(storage+i*16);
                }
                else pointers[i]=arg.Reference;
            }
            nint exception=0;
            var result=runtimeInvoke(method,instance,pointers,&exception);
            for (var i=0;i<arguments.Length;i++)
                if (arguments[i].Bytes is { } bytes) new ReadOnlySpan<byte>(storage+i*16,bytes.Length).CopyTo(bytes);
            if (exception!=0) ThrowNative(exception);
            return result;
        }
        finally { if (strings is not null) foreach (var str in strings) str.Dispose(); }
    }
    void ThrowNative(nint exception)
    {
        var buffer=stackalloc byte[8192];
        ((delegate* unmanaged[Cdecl]<nint,byte*,int,void>)Export("format_exception"))(exception,buffer,8192);
        throw new InvalidOperationException(Marshal.PtrToStringUTF8((nint)buffer));
    }
    /// <summary>Invokes a method returning a boxed bool, without rooting the box.</summary>
    public bool InvokeBool(nint method,nint instance,params NativeArg[] arguments)
    {
        var box=InvokeRaw(method,instance,arguments);
        return box!=0 && *(byte*)ObjectUnbox(box)!=0;
    }
    /// <summary>Invokes a method returning a boxed 32-bit value, without rooting the box.</summary>
    public int InvokeInt(nint method,nint instance,params NativeArg[] arguments)
    {
        var box=InvokeRaw(method,instance,arguments);
        return box==0 ? 0:*(int*)ObjectUnbox(box);
    }
    public NativeObject Array(NativeClass element,byte[] bytes)
    {
        var array=((delegate* unmanaged[Cdecl]<nint,nuint,nint>)Export("array_new"))(element.Pointer,(nuint)bytes.Length);
        var result=new NativeObject(this,array);
        bytes.CopyTo(new Span<byte>((void*)(array+32),bytes.Length));
        return result;
    }
    public int ArrayLength(nint array) => checked((int)((delegate* unmanaged[Cdecl]<nint,nuint>)Export("array_length"))(array));
    public byte[] ReadBytes(nint array) => new ReadOnlySpan<byte>((void*)(array+32),ArrayLength(array)).ToArray();
    public void Collect()
    {
        CheckThread();
        ((delegate* unmanaged[Cdecl]<int,void>)Export("gc_collect"))(0);
    }
    internal ulong Root(nint p)
    {
        var handle=p==0 ? 0:gchandleNew(p,0);
        if(DebugHandles) Console.Error.WriteLine($"root {p:x} -> {handle:x}");
        return handle;
    }
    internal void Release(ulong handle)
    {
        if(DebugHandles) Console.Error.WriteLine($"free {handle:x}");
        if (handle!=0) gchandleFree(handle);
    }
}

public sealed class NativeArg
{
    internal nint Reference;
    internal byte[]? Bytes;
    internal string? Text;
    public static NativeArg Int(int value) => new() { Bytes=BitConverter.GetBytes(value) };
    public static NativeArg UInt(uint value) => new() { Bytes=BitConverter.GetBytes(value) };
    public static NativeArg Byte(byte value) => new() { Bytes=[value] };
    public static NativeArg Bool(bool value) => Byte(value ? (byte)1:(byte)0);
    public static NativeArg Coordinate(int x,int y) => new() { Bytes=BitConverter.GetBytes(x).Concat(BitConverter.GetBytes(y)).ToArray() };
    public static NativeArg Out(int size=8) => new() { Bytes=new byte[size] };
    public static NativeArg Ref(nint value) => new() { Reference=value };
    public static NativeArg String(string value) => new() { Text=value };
    public nint PointerValue => Bytes is null ? Reference:(nint)BitConverter.ToInt64(Bytes);
    public int IntValue(int offset=0) => BitConverter.ToInt32(Bytes!,offset);
    public byte ByteValue(int offset=0) => Bytes![offset];
    public static implicit operator NativeArg(NativeObject value) => Ref(value.Pointer);
}

public sealed unsafe class NativeClass
{
    public NativeRuntime Runtime { get; }
    public nint Pointer { get; }
    readonly Dictionary<(string,int,string),nint> methods=new();
    readonly Dictionary<(string,int),nint> untypedMethods=new();
    readonly Dictionary<string,nint> fields=new();
    string? name;
    internal NativeClass(NativeRuntime rt,nint pointer) { Runtime=rt;Pointer=pointer; }
    public string Name => name ??=NativeRuntime.Utf8(((delegate* unmanaged[Cdecl]<nint,nint>)Runtime.Export("class_get_name"))(Pointer));
    public nint Method(string name,int count,params string?[] parameterTypes)
    {
        if (parameterTypes.Length==0)
        {
            if (untypedMethods.TryGetValue((name,count),out var found)) return found;
            return untypedMethods[(name,count)]=FindMethod(name,count,parameterTypes);
        }
        var key=(name,count,string.Join("|",parameterTypes));
        if (methods.TryGetValue(key,out var cached)) return cached;
        return methods[key]=FindMethod(name,count,parameterTypes);
    }
    nint FindMethod(string name,int count,string?[] parameterTypes)
    {
        nint iterator=0;
        while (true)
        {
            var method=((delegate* unmanaged[Cdecl]<nint,nint*,nint>)Runtime.Export("class_get_methods"))(Pointer,&iterator);
            if (method==0) break;
            if (NativeRuntime.Utf8(((delegate* unmanaged[Cdecl]<nint,nint>)Runtime.Export("method_get_name"))(method))!=name) continue;
            if (((delegate* unmanaged[Cdecl]<nint,uint>)Runtime.Export("method_get_param_count"))(method)!=count) continue;
            if (parameterTypes.Length!=0 && parameterTypes.Where((t,i) => t is not null && !Runtime.TypeName(Runtime.ParameterType(method,i)).Contains(t)).Any()) continue;
            return method;
        }
        throw new ArgumentException($"Native method not found: {Name}.{name}/{count}");
    }
    public nint Field(string name)
    {
        if (fields.TryGetValue(name,out var field)) return field;
        var text=Marshal.StringToCoTaskMemUTF8(name);
        try { field=((delegate* unmanaged[Cdecl]<nint,nint,nint>)Runtime.Export("class_get_field_from_name"))(Pointer,text); }
        finally { Marshal.FreeCoTaskMem(text); }
        if (field==0) throw new ArgumentException($"Native field not found: {Name}.{name}");
        return fields[name]=field;
    }
    public int InstanceSize => checked((int)((delegate* unmanaged[Cdecl]<nint,uint>)Runtime.Export("class_instance_size"))(Pointer));
    /// <summary>Field offset, or -1 when this class (including its parents) has no such field.</summary>
    public int TryOffset(string name)
    {
        var text=Marshal.StringToCoTaskMemUTF8(name);
        try
        {
            var field=((delegate* unmanaged[Cdecl]<nint,nint,nint>)Runtime.Export("class_get_field_from_name"))(Pointer,text);
            return field==0 ? -1:checked((int)((delegate* unmanaged[Cdecl]<nint,uint>)Runtime.Export("field_get_offset"))(field));
        }
        finally { Marshal.FreeCoTaskMem(text); }
    }
    public int Offset(string name) => checked((int)((delegate* unmanaged[Cdecl]<nint,uint>)Runtime.Export("field_get_offset"))(Field(name)));
    public NativeObject Call(string name,params NativeArg[] args) => Runtime.Invoke(Method(name,args.Length),0,args);
    public NativeObject Allocate() => new(Runtime,((delegate* unmanaged[Cdecl]<nint,nint>)Runtime.Export("object_new"))(Pointer));
    public NativeObject New(params NativeArg[] args)
    {
        var obj=Allocate();
        try { using var result=obj.Call(".ctor",args);return obj; }
        catch { obj.Dispose();throw; }
    }
    public NativeObject StaticObject(string name)
    {
        nint value=0;
        ((delegate* unmanaged[Cdecl]<nint,nint,void>)Runtime.Export("field_static_get_value"))(Field(name),(nint)(&value));
        return new(Runtime,value);
    }
    public void SetStatic(string name,NativeArg value)
    {
        var bytes=value.Bytes ?? BitConverter.GetBytes((long)value.Reference);
        fixed(byte* p=bytes) ((delegate* unmanaged[Cdecl]<nint,nint,void>)Runtime.Export("field_static_set_value"))(Field(name),(nint)p);
    }
}

public sealed unsafe class NativeObject : IDisposable
{
    readonly NativeRuntime runtime;
    readonly ulong handle;
    bool disposed;
    NativeClass? cls;
    readonly nint pointer;
    public nint Pointer { get { ObjectDisposedException.ThrowIf(disposed,this);return pointer; } }
    public NativeClass Class
    {
        get
        {
            runtime.CheckThread();
            if(Pointer==0) throw new InvalidOperationException("Native null has no class");
            return cls ??=runtime.WrapClass(runtime.ObjectGetClass(Pointer));
        }
    }
    internal NativeObject(NativeRuntime rt,nint pointer) { runtime=rt;this.pointer=pointer;handle=rt.Root(pointer); }
    public NativeObject Call(string name,params NativeArg[] args) => runtime.Invoke(Class.Method(name,args.Length),Pointer,args);
    public NativeObject Call(nint method,params NativeArg[] args) => runtime.Invoke(method,Pointer,args);
    public nint Unbox() => runtime.ObjectUnbox(Pointer);
    public int Int32 => Pointer==0 ? 0:*(int*)Unbox();
    public byte Byte => Pointer==0 ? (byte)0:*(byte*)Unbox();
    public bool Bool => Byte!=0;
    public nint Address(string field) => Pointer+Class.Offset(field);
    public int GetInt(string field) => *(int*)Address(field);
    public byte GetByte(string field) => *(byte*)Address(field);
    public NativeObject GetObject(string field) => new(runtime,*(nint*)Address(field));
    public void Set(string field,NativeArg value)
    {
        if (value.Bytes is { } bytes) bytes.CopyTo(new Span<byte>((void*)Address(field),bytes.Length));
        else *(nint*)Address(field)=value.Reference;
    }
    public void Dispose() { if (!disposed) { disposed=true;runtime.Release(handle);GC.SuppressFinalize(this); } }
    ~NativeObject() { if (!disposed) runtime.Release(handle); }
}
