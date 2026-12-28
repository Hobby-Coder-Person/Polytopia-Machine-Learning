using System.Runtime.InteropServices;
using System.Runtime.Intrinsics.X86;
using System.Text;
namespace Polysharp.Kernels;

/// <summary>What Python calls (polylearn/kernel.py). Functions return a negative number on failure; <c>Error</c> tells why.</summary>
public static unsafe class Exports
{
    [ThreadStatic] static string? error;
    static int Fail(Exception e) { error=e.Message;return -1; }
    static Net Of(nint handle) => (Net)GCHandle.FromIntPtr(handle).Target!;

    [UnmanagedCallersOnly] public static int Supported() => Avx2.IsSupported && Fma.IsSupported ? 1:0;
    [UnmanagedCallersOnly] public static nint Create(int* layout,float* constants)
    {
        try { return GCHandle.ToIntPtr(GCHandle.Alloc(new Net(layout,constants))); }
        catch(Exception e) { Fail(e);return 0; }
    }
    [UnmanagedCallersOnly] public static int Load(nint net,float* weights,int train)
    {
        try { Of(net).Load(weights,train!=0);return 0; } catch(Exception e) { return Fail(e); }
    }
    [UnmanagedCallersOnly] public static int Forward(nint net,int count,float** planes,int* h,int* w,int* rows,int* plane,float* inputs,int* counts,
        int* features,float* logits,float* value,float* tiles,int auxH,int auxW,float* finals,int keep)
    {
        try { return Of(net).Forward(count,planes,h,w,rows,plane,inputs,counts,features,logits,value,tiles,auxH,auxW,finals,keep!=0); }
        catch(Exception e) { return Fail(e); }
    }
    [UnmanagedCallersOnly] public static int Backward(nint net,float* logits,float* value,float* tiles,int auxH,int auxW,float* finals,float* gradient)
    {
        try { return Of(net).Backward(logits,value,tiles,auxH,auxW,finals,gradient); } catch(Exception e) { return Fail(e); }
    }
    [UnmanagedCallersOnly] public static void Destroy(nint net)
    {
        try { var handle=GCHandle.FromIntPtr(net);((Net)handle.Target!).Dispose();handle.Free(); } catch { }
    }
    [UnmanagedCallersOnly] public static int Error(byte* text,int size)
    {
        var bytes=Encoding.UTF8.GetBytes(error ?? "");var n=Math.Min(bytes.Length,size);
        bytes.AsSpan(0,n).CopyTo(new(text,n));return n;
    }
}
