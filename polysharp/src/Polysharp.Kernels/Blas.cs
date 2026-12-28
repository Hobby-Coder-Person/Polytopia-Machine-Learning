using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Runtime.Intrinsics;
using System.Runtime.Intrinsics.X86;
namespace Polysharp.Kernels;

/// <summary>A growable, 64-byte aligned float array outside the garbage collector's reach.</summary>
sealed unsafe class Buffer : IDisposable
{
    public float* P;
    nuint capacity;
    /// <summary>At least <paramref name="count"/> floats; the old contents are lost when it grows.</summary>
    public float* Need(long count,bool clear=false)
    {
        if((nuint)count>capacity)
        {
            NativeMemory.AlignedFree(P);capacity=(nuint)(count+count/4+16);P=(float*)NativeMemory.AlignedAlloc(capacity*4,64);
        }
        if(clear) NativeMemory.Clear(P,(nuint)count*4);
        return P;
    }
    public void Dispose() { NativeMemory.AlignedFree(P);P=null;capacity=0; }
}

static unsafe class Blas
{
    public const int Lanes=16;                        // columns a kernel handles at once (two AVX registers)
    public static int Pad(int n) => (n+Lanes-1)/Lanes*Lanes;

    /// <summary>C = A B (or C += A B). A[r,k] is at a[r*rs+k*ks]; B and C are row-major; <paramref name="cols"/> is a multiple of 16.</summary>
    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    public static void Multiply(int rows,int cols,int depth,float* a,nint rs,nint ks,float* b,nint ldb,float* c,nint ldc,bool add)
    {
        const int block=256;
        if(depth==0 && !add) for(var r=0;r<rows;r++) NativeMemory.Clear(c+r*ldc,(nuint)cols*4);
        for(var k=0;k<depth;k+=block)
        {
            var n=Math.Min(block,depth-k);var more=add || k>0;
            for(var j=0;j<cols;j+=Lanes)
            {
                var r=0;
                for(;r+6<=rows;r+=6) Kernel6(n,a+r*rs+k*ks,rs,ks,b+k*ldb+j,ldb,c+r*ldc+j,ldc,more);
                for(;r+4<=rows;r+=4) Kernel4(n,a+r*rs+k*ks,rs,ks,b+k*ldb+j,ldb,c+r*ldc+j,ldc,more);
                for(;r<rows;r++) Kernel1(n,a+r*rs+k*ks,ks,b+k*ldb+j,ldb,c+r*ldc+j,more);
            }
        }
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    static void Kernel6(int depth,float* a,nint rs,nint ks,float* b,nint ldb,float* c,nint ldc,bool add)
    {
        Vector256<float> a0=default,a1=default,b0=default,b1=default,c0=default,c1=default,d0=default,d1=default,e0=default,e1=default,f0=default,f1=default;
        nint r3=3*rs,r5=5*rs;
        for(var k=0;k<depth;k++)
        {
            var x=Avx.LoadVector256(b);var y=Avx.LoadVector256(b+8);
            var v=Avx.BroadcastScalarToVector256(a);a0=Fma.MultiplyAdd(v,x,a0);a1=Fma.MultiplyAdd(v,y,a1);
            v=Avx.BroadcastScalarToVector256(a+rs);b0=Fma.MultiplyAdd(v,x,b0);b1=Fma.MultiplyAdd(v,y,b1);
            v=Avx.BroadcastScalarToVector256(a+2*rs);c0=Fma.MultiplyAdd(v,x,c0);c1=Fma.MultiplyAdd(v,y,c1);
            v=Avx.BroadcastScalarToVector256(a+r3);d0=Fma.MultiplyAdd(v,x,d0);d1=Fma.MultiplyAdd(v,y,d1);
            v=Avx.BroadcastScalarToVector256(a+4*rs);e0=Fma.MultiplyAdd(v,x,e0);e1=Fma.MultiplyAdd(v,y,e1);
            v=Avx.BroadcastScalarToVector256(a+r5);f0=Fma.MultiplyAdd(v,x,f0);f1=Fma.MultiplyAdd(v,y,f1);
            a+=ks;b+=ldb;
        }
        float* q1=c+ldc,q2=q1+ldc,q3=q2+ldc,q4=q3+ldc,q5=q4+ldc;
        if(add)
        {
            a0=Avx.Add(a0,Avx.LoadVector256(c));a1=Avx.Add(a1,Avx.LoadVector256(c+8));
            b0=Avx.Add(b0,Avx.LoadVector256(q1));b1=Avx.Add(b1,Avx.LoadVector256(q1+8));
            c0=Avx.Add(c0,Avx.LoadVector256(q2));c1=Avx.Add(c1,Avx.LoadVector256(q2+8));
            d0=Avx.Add(d0,Avx.LoadVector256(q3));d1=Avx.Add(d1,Avx.LoadVector256(q3+8));
            e0=Avx.Add(e0,Avx.LoadVector256(q4));e1=Avx.Add(e1,Avx.LoadVector256(q4+8));
            f0=Avx.Add(f0,Avx.LoadVector256(q5));f1=Avx.Add(f1,Avx.LoadVector256(q5+8));
        }
        Avx.Store(c,a0);Avx.Store(c+8,a1);
        Avx.Store(q1,b0);Avx.Store(q1+8,b1);
        Avx.Store(q2,c0);Avx.Store(q2+8,c1);
        Avx.Store(q3,d0);Avx.Store(q3+8,d1);
        Avx.Store(q4,e0);Avx.Store(q4+8,e1);
        Avx.Store(q5,f0);Avx.Store(q5+8,f1);
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    static void Kernel4(int depth,float* a,nint rs,nint ks,float* b,nint ldb,float* c,nint ldc,bool add)
    {
        Vector256<float> a0=default,a1=default,b0=default,b1=default,c0=default,c1=default,d0=default,d1=default;
        float* p1=a+rs,p2=p1+rs,p3=p2+rs;
        for(var k=0;k<depth;k++)
        {
            var x=Avx.LoadVector256(b);var y=Avx.LoadVector256(b+8);
            var v=Avx.BroadcastScalarToVector256(a);a0=Fma.MultiplyAdd(v,x,a0);a1=Fma.MultiplyAdd(v,y,a1);
            v=Avx.BroadcastScalarToVector256(p1);b0=Fma.MultiplyAdd(v,x,b0);b1=Fma.MultiplyAdd(v,y,b1);
            v=Avx.BroadcastScalarToVector256(p2);c0=Fma.MultiplyAdd(v,x,c0);c1=Fma.MultiplyAdd(v,y,c1);
            v=Avx.BroadcastScalarToVector256(p3);d0=Fma.MultiplyAdd(v,x,d0);d1=Fma.MultiplyAdd(v,y,d1);
            a+=ks;p1+=ks;p2+=ks;p3+=ks;b+=ldb;
        }
        float* q1=c+ldc,q2=q1+ldc,q3=q2+ldc;
        if(add)
        {
            a0=Avx.Add(a0,Avx.LoadVector256(c));a1=Avx.Add(a1,Avx.LoadVector256(c+8));
            b0=Avx.Add(b0,Avx.LoadVector256(q1));b1=Avx.Add(b1,Avx.LoadVector256(q1+8));
            c0=Avx.Add(c0,Avx.LoadVector256(q2));c1=Avx.Add(c1,Avx.LoadVector256(q2+8));
            d0=Avx.Add(d0,Avx.LoadVector256(q3));d1=Avx.Add(d1,Avx.LoadVector256(q3+8));
        }
        Avx.Store(c,a0);Avx.Store(c+8,a1);Avx.Store(q1,b0);Avx.Store(q1+8,b1);
        Avx.Store(q2,c0);Avx.Store(q2+8,c1);Avx.Store(q3,d0);Avx.Store(q3+8,d1);
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    static void Kernel1(int depth,float* a,nint ks,float* b,nint ldb,float* c,bool add)
    {
        Vector256<float> a0=default,a1=default;
        for(var k=0;k<depth;k++,a+=ks,b+=ldb)
        {
            var v=Avx.BroadcastScalarToVector256(a);
            a0=Fma.MultiplyAdd(v,Avx.LoadVector256(b),a0);a1=Fma.MultiplyAdd(v,Avx.LoadVector256(b+8),a1);
        }
        if(add) { a0=Avx.Add(a0,Avx.LoadVector256(c));a1=Avx.Add(a1,Avx.LoadVector256(c+8)); }
        Avx.Store(c,a0);Avx.Store(c+8,a1);
    }

    // Vectors below have a multiple of 8 floats.
    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    public static void Add(float* y,float* x,int n) { for(var i=0;i<n;i+=8) Avx.Store(y+i,Avx.Add(Avx.LoadVector256(y+i),Avx.LoadVector256(x+i))); }
    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    public static void AddScaled(float* y,float s,float* x,int n)
    {
        var v=Vector256.Create(s);
        for(var i=0;i<n;i+=8) Avx.Store(y+i,Fma.MultiplyAdd(v,Avx.LoadVector256(x+i),Avx.LoadVector256(y+i)));
    }
    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    public static void Relu(float* x,long n)
    {
        for(long i=0;i<n;i+=8) Avx.Store(x+i,Avx.Max(Avx.LoadVector256(x+i),Vector256<float>.Zero));
    }
    /// <summary>g = g where the rectified value x is positive, else 0: the gradient through a ReLU.</summary>
    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    public static void Gate(float* g,float* x,long n)
    {
        for(long i=0;i<n;i+=8) Avx.Store(g+i,Avx.And(Avx.LoadVector256(g+i),Avx.CompareGreaterThan(Avx.LoadVector256(x+i),Vector256<float>.Zero)));
    }
    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    public static float Dot(float* x,float* y,int n)
    {
        var s=Vector256<float>.Zero;
        for(var i=0;i<n;i+=8) s=Fma.MultiplyAdd(Avx.LoadVector256(x+i),Avx.LoadVector256(y+i),s);
        return Vector256.Sum(s);
    }
}

/// <summary>A dense layer y = x W' + b. Weights are kept transposed (input-major) and padded to 16 outputs.</summary>
sealed unsafe class Dense(int inputs,int outputs,int weightAt,int biasAt) : IDisposable
{
    public readonly int In=inputs,Out=outputs,InP=Blas.Pad(inputs),OutP=Blas.Pad(outputs);
    readonly Buffer wt=new(),w=new(),b=new(),dwt=new(),db=new();
    public float* Wt => wt.P;             // [In, OutP]
    public float* W => w.P;               // [OutP, InP], for the backward pass only
    public float* B => b.P;
    public float* DWt => dwt.P;
    public float* DB => db.P;

    public void Load(float* flat,bool train)
    {
        wt.Need((long)In*OutP,true);b.Need(OutP,true);
        if(train) w.Need((long)OutP*InP,true);
        for(var o=0;o<Out;o++)
        {
            var row=flat+weightAt+(long)o*In;
            for(var i=0;i<In;i++) { wt.P[i*OutP+o]=row[i];if(train) w.P[o*InP+i]=row[i]; }
            if(biasAt>=0) b.P[o]=flat[biasAt+o];
        }
    }
    public void Zero() { dwt.Need((long)In*OutP,true);db.Need(OutP,true); }
    public void Forward(int rows,float* x,nint ldx,float* y)
    {
        Blas.Multiply(rows,OutP,In,x,ldx,1,wt.P,OutP,y,OutP,false);
        for(var r=0;r<rows;r++) Blas.Add(y+(long)r*OutP,b.P,OutP);
    }
    /// <summary>Adds the weight gradient; leaves (or adds) the input's gradient in <paramref name="dx"/> [rows, InP].</summary>
    public void Backward(int rows,float* x,nint ldx,float* dy,float* dx,bool add=false)
    {
        Blas.Multiply(In,OutP,rows,x,1,ldx,dy,OutP,dwt.P,OutP,true);
        for(var r=0;r<rows;r++) Blas.Add(db.P,dy+(long)r*OutP,OutP);
        if(dx!=null) Blas.Multiply(rows,InP,OutP,dy,OutP,1,w.P,InP,dx,InP,add);
    }
    public void Export(float* flat)
    {
        for(var o=0;o<Out;o++)
        {
            for(var i=0;i<In;i++) flat[weightAt+(long)o*In+i]+=dwt.P[i*OutP+o];
            if(biasAt>=0) flat[biasAt+o]+=db.P[o];
        }
    }
    public void Dispose() { wt.Dispose();w.Dispose();b.Dispose();dwt.Dispose();db.Dispose(); }
}

/// <summary>An embedding followed by a slice of a dense layer's weights, folded into one lookup table: a lookup is one vector add.</summary>
sealed unsafe class Table(Dense layer,int column,int vocabulary,int size,int embeddingAt) : IDisposable
{
    public readonly int Rows=vocabulary;
    readonly Buffer table=new(),grad=new();
    readonly bool[] used=new bool[vocabulary];
    public float* Row(int v) => table.P+(long)v*layer.OutP;
    /// <summary>The gradient row of entry v.</summary>
    public float* Touch(int v) { used[v]=true;return grad.P+(long)v*layer.OutP; }
    public void Zero() { grad.Need((long)Rows*layer.OutP,true);Array.Clear(used); }
    public void Load(float* flat)
    {
        var width=layer.OutP;var embedding=flat+embeddingAt;table.Need((long)Rows*width,true);
        for(var v=0;v<Rows;v++) for(var i=0;i<size;i++) Blas.AddScaled(Row(v),embedding[v*size+i],layer.Wt+(long)(column+i)*width,width);
    }
    /// <summary>Before the layer's own export: moves the table's gradient into the embedding and the layer's weights.</summary>
    public void Export(float* flat,float* weights)
    {
        var width=layer.OutP;
        for(var v=0;v<Rows;v++)
        {
            if(!used[v]) continue;
            var g=grad.P+(long)v*width;
            for(var i=0;i<size;i++)
            {
                flat[embeddingAt+v*size+i]+=Blas.Dot(g,layer.Wt+(long)(column+i)*width,width);
                Blas.AddScaled(layer.DWt+(long)(column+i)*width,weights[embeddingAt+v*size+i],g,width);
            }
        }
    }
    public void Dispose() { table.Dispose();grad.Dispose(); }
}
