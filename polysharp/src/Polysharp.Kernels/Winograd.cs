using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Runtime.Intrinsics;
using System.Runtime.Intrinsics.X86;
using V=System.Runtime.Intrinsics.Vector256<float>;
namespace Polysharp.Kernels;

/// <summary>The boards of one batch: each of its own size, their tiles stored one after the other.</summary>
sealed unsafe class Boards
{
    public int Count,Tiles,Cells;
    public int[] H=[],W=[],Start=[],CellBoard=[],CellY=[],CellX=[];
    public void Set(int count,int* h,int* w)
    {
        Count=count;Tiles=Cells=0;
        if(H.Length<count) { H=new int[count];W=new int[count];Start=new int[count]; }
        for(var b=0;b<count;b++) { H[b]=h[b];W[b]=w[b];Start[b]=Tiles;Tiles+=h[b]*w[b];Cells+=((h[b]+3)/4)*((w[b]+3)/4); }
        if(CellBoard.Length<Cells) { CellBoard=new int[Cells];CellY=new int[Cells];CellX=new int[Cells]; }
        var n=0;
        for(var b=0;b<count;b++) for(var y=0;y<h[b];y+=4) for(var x=0;x<w[b];x+=4) { CellBoard[n]=b;CellY[n]=y;CellX[n++]=x; }
    }
}

/// <summary>
/// A 3x3 convolution with zero padding, computed as Winograd F(4x4, 3x3): every 4x4 cell of the output needs 36
/// products per channel pair instead of 144. Cells of all boards in a batch share the 36 matrix products, so the
/// transformed weights (four times the plain ones) are read once for many cells. The backward pass is the exact
/// transpose of the same algorithm.
/// </summary>
sealed unsafe class Conv(int channels,int weightAt,int biasAt) : IDisposable
{
    const int Chunk=48;                                 // cells per matrix product: both operands stay in the L2 cache
    readonly int C=channels;
    readonly Buffer wh=new(),wht=new(),dwh=new(),bias=new(),dbias=new();
    static readonly double[,] G={ {.25,0,0},{-1/6.0,-1/6.0,-1/6.0},{-1/6.0,1/6.0,-1/6.0},{1/24.0,1/12.0,1/6.0},{1/24.0,-1/12.0,1/6.0},{0,0,1} };

    public void Load(float* flat,bool train)
    {
        var size=36L*C*C;wh.Need(size);bias.Need(C);
        if(train) wht.Need(size);
        for(var c=0;c<C;c++) bias.P[c]=flat[biasAt+c];
        var half=stackalloc float[18];var g=stackalloc float[18];
        for(var i=0;i<18;i++) g[i]=(float)G[i/3,i%3];
        for(var o=0;o<C;o++) for(var i=0;i<C;i++)
        {
            var w=flat+weightAt+((long)o*C+i)*9;
            for(var u=0;u<6;u++) for(var x=0;x<3;x++) half[u*3+x]=g[u*3]*w[x]+g[u*3+1]*w[3+x]+g[u*3+2]*w[6+x];
            for(var u=0;u<6;u++) for(var v=0;v<6;v++)
            {
                var value=half[u*3]*g[v*3]+half[u*3+1]*g[v*3+1]+half[u*3+2]*g[v*3+2];
                long at=(long)(u*6+v)*C*C;
                wh.P[at+i*C+o]=value;if(train) wht.P[at+o*C+i]=value;
            }
        }
    }

    public void Zero() { dwh.Need(36L*C*C,true);dbias.Need(C,true); }
    public void Export(float* flat)
    {
        var half=stackalloc double[18];
        for(var o=0;o<C;o++)
        {
            flat[biasAt+o]+=dbias.P[o];
            for(var i=0;i<C;i++)
            {
                for(var x=0;x<3;x++) for(var v=0;v<6;v++)
                {
                    double s=0;for(var u=0;u<6;u++) s+=G[u,x]*dwh.P[(long)(u*6+v)*C*C+i*C+o];
                    half[x*6+v]=s;
                }
                for(var y=0;y<3;y++) for(var x=0;x<3;x++)
                {
                    double s=0;for(var v=0;v<6;v++) s+=half[y*6+v]*G[v,x];
                    flat[weightAt+((long)o*C+i)*9+y*3+x]+=(float)s;
                }
            }
        }
    }

    // Addresses of the 6x6 input window (from one tile up and left of the cell) and 4x4 output of a cell; null outside the board.
    void Window(Boards boards,int cell,float* tiles,float** at,int size,int shift)
    {
        int b=boards.CellBoard[cell],h=boards.H[b],w=boards.W[b],y0=boards.CellY[cell]-shift,x0=boards.CellX[cell]-shift;
        var origin=tiles+(long)boards.Start[b]*C;
        for(var r=0;r<size;r++) for(var c=0;c<size;c++)
        {
            int y=y0+r,x=x0+c;
            at[r*size+c]=(uint)y<(uint)h && (uint)x<(uint)w ? origin+((long)y*w+x)*C:null;
        }
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    void TransformInput(float** p,float* xh,nint stride)
    {
        var t=stackalloc V[36];var four=Vector256.Create(4f);var five=Vector256.Create(5f);var two=Vector256.Create(2f);
        for(var c=0;c<C;c+=8)
        {
            for(var i=0;i<36;i++) t[i]=p[i]==null ? V.Zero:Avx.Max(Avx.LoadVector256(p[i]+c),V.Zero);
            for(var pass=0;pass<2;pass++)
            {
                int step=pass==0 ? 6:1,next=pass==0 ? 1:6;
                for(var k=0;k<6;k++)
                {
                    var q=t+k*next;V a0=q[0],a1=q[step],a2=q[2*step],a3=q[3*step],a4=q[4*step],a5=q[5*step];
                    var e=Fma.MultiplyAddNegated(four,a2,a4);var f=Fma.MultiplyAddNegated(four,a1,a3);
                    var g=Avx.Subtract(a4,a2);var h=Avx.Multiply(two,Avx.Subtract(a3,a1));
                    q[0]=Fma.MultiplyAdd(four,a0,Fma.MultiplyAddNegated(five,a2,a4));
                    q[step]=Avx.Add(e,f);q[2*step]=Avx.Subtract(e,f);q[3*step]=Avx.Add(g,h);q[4*step]=Avx.Subtract(g,h);
                    q[5*step]=Fma.MultiplyAdd(four,a1,Fma.MultiplyAddNegated(five,a3,a5));
                }
            }
            for(var i=0;i<36;i++) Avx.Store(xh+i*stride+c,t[i]);
        }
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    void TransformOutput(float* yh,nint stride,float** from,float** to)
    {
        var t=stackalloc V[36];var two=Vector256.Create(2f);var four=Vector256.Create(4f);var eight=Vector256.Create(8f);
        for(var c=0;c<C;c+=8)
        {
            for(var i=0;i<36;i++) t[i]=Avx.LoadVector256(yh+i*stride+c);
            for(var pass=0;pass<2;pass++)
            {
                int step=pass==0 ? 6:1,next=pass==0 ? 1:6,lines=pass==0 ? 6:4;
                for(var k=0;k<lines;k++)
                {
                    var q=t+k*next;V a0=q[0],a5=q[5*step];
                    var s=Avx.Add(q[step],q[2*step]);var d=Avx.Subtract(q[step],q[2*step]);
                    var m=Avx.Add(q[3*step],q[4*step]);var n=Avx.Subtract(q[3*step],q[4*step]);
                    q[0]=Avx.Add(a0,Avx.Add(s,m));q[step]=Fma.MultiplyAdd(two,n,d);
                    q[2*step]=Fma.MultiplyAdd(four,m,s);q[3*step]=Avx.Add(a5,Fma.MultiplyAdd(eight,n,d));
                }
            }
            var b=Avx.LoadVector256(bias.P+c);
            for(var r=0;r<4;r++) for(var x=0;x<4;x++)
            {
                var o=to[r*4+x];if(o==null) continue;
                var v=Avx.Add(t[r*6+x],b);
                if(from!=null) v=Avx.Add(v,Avx.LoadVector256(from[r*4+x]+c));
                Avx.Store(o+c,v);
            }
        }
    }

    /// <summary>y = conv(relu(x)) + bias, plus <paramref name="residual"/> where given (it may be y itself).</summary>
    public void Forward(Boards boards,float* x,float* residual,float* y,Buffer work)
    {
        var p=stackalloc float*[36];var q=stackalloc float*[16];var s=stackalloc float*[16];
        nint stride=Chunk*C;var xh=work.Need(72L*stride);var yh=xh+36*stride;
        for(var start=0;start<boards.Cells;start+=Chunk)
        {
            var n=Math.Min(Chunk,boards.Cells-start);var rows=(n+5)/6*6;        // whole groups of six rows: no slow remainder
            for(var k=0;k<n;k++) { Window(boards,start+k,x,p,6,1);TransformInput(p,xh+k*C,stride); }
            for(var f=0;f<36;f++)
            {
                if(rows>n) NativeMemory.Clear(xh+f*stride+n*C,(nuint)((rows-n)*C*4));
                Blas.Multiply(rows,C,C,xh+f*stride,C,1,wh.P+(long)f*C*C,C,yh+f*stride,C,false);
            }
            for(var k=0;k<n;k++)
            {
                Window(boards,start+k,y,q,4,0);
                if(residual!=null) Window(boards,start+k,residual,s,4,0);
                TransformOutput(yh+k*C,stride,residual!=null ? s:null,q);
            }
        }
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    void TransformGradient(float** p,float* yh,nint stride)
    {
        var t=stackalloc V[36];var two=Vector256.Create(2f);var four=Vector256.Create(4f);var eight=Vector256.Create(8f);
        for(var c=0;c<C;c+=8)
        {
            var sum=Avx.LoadVector256(dbias.P+c);
            for(var r=0;r<4;r++) for(var x=0;x<4;x++)
            {
                var v=p[r*4+x]==null ? V.Zero:Avx.LoadVector256(p[r*4+x]+c);
                t[r*6+x]=v;sum=Avx.Add(sum,v);
            }
            Avx.Store(dbias.P+c,sum);
            for(var pass=0;pass<2;pass++)
            {
                int step=pass==0 ? 6:1,next=pass==0 ? 1:6,lines=pass==0 ? 4:6;
                for(var k=0;k<lines;k++)
                {
                    var q=t+k*next;V y0=q[0],y1=q[step],y2=q[2*step],y3=q[3*step];
                    var a=Avx.Add(y0,y2);var b=Avx.Add(y1,y3);var d=Fma.MultiplyAdd(four,y2,y0);var e=Fma.MultiplyAdd(eight,y3,Avx.Multiply(two,y1));
                    q[step]=Avx.Add(a,b);q[2*step]=Avx.Subtract(a,b);q[3*step]=Avx.Add(d,e);q[4*step]=Avx.Subtract(d,e);q[5*step]=y3;
                }
            }
            for(var i=0;i<36;i++) Avx.Store(yh+i*stride+c,t[i]);
        }
    }

    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    void TransformInputGradient(float* xh,nint stride,float** x,float** dx)
    {
        var t=stackalloc V[36];var two=Vector256.Create(2f);var four=Vector256.Create(4f);var five=Vector256.Create(5f);
        for(var c=0;c<C;c+=8)
        {
            for(var i=0;i<36;i++) t[i]=Avx.LoadVector256(xh+i*stride+c);
            for(var pass=0;pass<2;pass++)
            {
                int step=pass==0 ? 6:1,next=pass==0 ? 1:6;
                for(var k=0;k<6;k++)
                {
                    var q=t+k*next;V h0=q[0],h5=q[5*step];
                    var s=Avx.Add(q[step],q[2*step]);var d=Avx.Subtract(q[step],q[2*step]);
                    var m=Avx.Add(q[3*step],q[4*step]);var n=Avx.Subtract(q[3*step],q[4*step]);
                    q[0]=Avx.Multiply(four,h0);
                    q[step]=Avx.Subtract(Avx.Multiply(four,Avx.Subtract(h5,d)),Avx.Multiply(two,n));
                    q[2*step]=Avx.Subtract(Avx.Subtract(V.Zero,Fma.MultiplyAdd(five,h0,m)),Avx.Multiply(four,s));
                    q[3*step]=Fma.MultiplyAddNegated(five,h5,Fma.MultiplyAdd(two,n,d));
                    q[4*step]=Avx.Add(h0,Avx.Add(s,m));
                }
            }
            for(var i=0;i<36;i++)
            {
                if(x[i]==null) continue;
                var on=Avx.CompareGreaterThan(Avx.LoadVector256(x[i]+c),V.Zero);
                Avx.Store(dx[i]+c,Avx.Add(Avx.LoadVector256(dx[i]+c),Avx.And(on,t[i])));
            }
        }
    }

    /// <summary>Given the gradient <paramref name="dy"/> of the output, adds the weights' gradient and, to <paramref name="dx"/>, that of x (before its ReLU).</summary>
    public void Backward(Boards boards,float* x,float* dy,float* dx,Buffer work)
    {
        var p=stackalloc float*[36];var q=stackalloc float*[36];var s=stackalloc float*[16];
        nint stride=Chunk*C;var xh=work.Need(72L*stride);var yh=xh+36*stride;
        for(var start=0;start<boards.Cells;start+=Chunk)
        {
            var n=Math.Min(Chunk,boards.Cells-start);var rows=(n+5)/6*6;
            for(var k=0;k<n;k++)
            {
                Window(boards,start+k,x,p,6,1);TransformInput(p,xh+k*C,stride);
                Window(boards,start+k,dy,s,4,0);TransformGradient(s,yh+k*C,stride);
            }
            for(var f=0;f<36;f++)
            {
                Blas.Multiply(C,C,n,xh+f*stride,1,C,yh+f*stride,C,dwh.P+(long)f*C*C,C,true);
                if(rows>n) NativeMemory.Clear(yh+f*stride+n*C,(nuint)((rows-n)*C*4));
                Blas.Multiply(rows,C,C,yh+f*stride,C,1,wht.P+(long)f*C*C,C,xh+f*stride,C,false);
            }
            for(var k=0;k<n;k++)
            {
                Window(boards,start+k,x,p,6,1);Window(boards,start+k,dx,q,6,1);
                TransformInputGradient(xh+k*C,stride,p,q);
            }
        }
    }
    public void Dispose() { wh.Dispose();wht.Dispose();dwh.Dispose();bias.Dispose();dbias.Dispose(); }
}
