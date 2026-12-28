using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Runtime.Intrinsics;
using System.Runtime.Intrinsics.X86;
namespace Polysharp.Kernels;

/// <summary>
/// polylearn's PolyNet (model.py), forward and backward, on one thread. Boards of a batch keep their own size, legal
/// actions are a flat list, and what the network computes from a small vocabulary (embeddings, action kinds) is looked
/// up. Weights and gradients cross as one flat array in the order of the model's parameters; the offsets come with the
/// configuration (kernel.py writes it, the constructor reads it in the same order).
/// </summary>
public sealed unsafe class Net : IDisposable
{
    readonly record struct Category(int Channel,int Vocabulary,int Size,int At);
    const int ThreatPlanes=8,MaxReach=5,Distances=17,Units=64,Scalar=32;

    readonly int C,H,total,scalars,empireInputs,kinds,parameters,opponents,dense;
    readonly int unitType,unitHealth,unitSelf,unitEnemy,terrain;
    readonly Category[] categories;
    readonly int[] bits,numbers;
    readonly float[] divisors,threatScale,units;
    readonly Dense stem,scalarIn,trunk1,trunk2,value1,value2,action,context,score1,score2;
    readonly Dense? threat,empire1,empire2,auxTiles,auxScalar;
    readonly Table[] stemTables;
    readonly Table kindTable,parameterTable,opponentTable;
    readonly Conv[] a,b;
    readonly Dense?[] pooling;
    readonly int noTile,distance,tileColumn;
    readonly List<Dense> layers=[];
    readonly Dictionary<string,Buffer> buffers=[];
    readonly Buffer weights=new(),work=new();
    readonly Boards boards=new();
    readonly float[] threats=new float[ThreatPlanes];

    // The last batch.
    int B,N,T;
    int[] codes=[],rowBoard=[],rowKind=[],rowParameter=[],rowOpponent=[],rowDistance=[];
    float[] delta=[];
    readonly int[][] map=[[],[]],source=[[],[]],rowTile=[[],[]];
    readonly int[] unique=new int[2];
    bool kept,withAux;

    public Net(int* c,float* f)
    {
        int Next() => *c++;
        Dense Layer(int inputs,int outputs) { var layer=new Dense(inputs,outputs,Next(),Next());layers.Add(layer);return layer; }
        Dense? Optional(int inputs,int outputs)
        {
            int w=Next(),bias=Next();if(w<0) return null;
            var layer=new Dense(inputs,outputs,w,bias);layers.Add(layer);return layer;
        }
        C=Next();var blocks=Next();H=Next();total=Next();scalars=Next();empireInputs=Next();kinds=Next();parameters=Next();opponents=Next();
        if(C%Blas.Lanes!=0 || H%Blas.Lanes!=0) throw new ArgumentException("Width and hidden size must be multiples of 16");
        categories=new Category[Next()];for(var i=0;i<categories.Length;i++) categories[i]=new(Next(),Next(),Next(),Next());
        bits=new int[Next()];for(var i=0;i<bits.Length;i++) bits[i]=Next();
        numbers=new int[Next()];for(var i=0;i<numbers.Length;i++) numbers[i]=Next();
        unitType=Next();unitHealth=Next();unitSelf=Next();unitEnemy=Next();terrain=Next();
        divisors=new Span<float>(f,numbers.Length).ToArray();f+=numbers.Length;
        threatScale=new Span<float>(f,ThreatPlanes).ToArray();f+=ThreatPlanes;
        units=new Span<float>(f,5*Units).ToArray();
        dense=8*bits.Length+numbers.Length;
        var columns=categories.Sum(v=>v.Size);
        stem=Layer(columns+dense,C);threat=Optional(ThreatPlanes,C);
        stemTables=new Table[categories.Length];var at=0;
        for(var i=0;i<categories.Length;i++) { stemTables[i]=new(stem,at,categories[i].Vocabulary,categories[i].Size,categories[i].At);at+=categories[i].Size; }
        a=new Conv[blocks];b=new Conv[blocks];pooling=new Dense?[blocks];
        for(var i=0;i<blocks;i++) { a[i]=new(C,Next(),Next());b[i]=new(C,Next(),Next());pooling[i]=Optional(2*C,C); }
        scalarIn=Layer(scalars,Scalar);trunk1=Layer(2*C+Scalar,H);trunk2=Layer(H,H);value1=Layer(H,H);value2=Layer(H,1);
        int kind=Next(),parameter=Next(),opponent=Next();noTile=Next();
        const int kindSize=32,parameterSize=32,opponentSize=8;tileColumn=kindSize+parameterSize+opponentSize;
        action=Layer(tileColumn+2*C+2,H);
        kindTable=new(action,0,kinds,kindSize,kind);parameterTable=new(action,kindSize,parameters,parameterSize,parameter);
        opponentTable=new(action,kindSize+parameterSize,opponents,opponentSize,opponent);
        context=Layer(H,H);score1=Layer(H,H);score2=Layer(H,1);distance=Next();
        empire1=Optional(empireInputs,64);empire2=Optional(64,H);auxTiles=Optional(C,6);auxScalar=Optional(H,2);
    }

    float* Get(string name,long count,bool clear=false)
    {
        if(!buffers.TryGetValue(name,out var buffer)) buffers[name]=buffer=new();
        return buffer.Need(count,clear);
    }
    static void Grow(ref int[] array,int count) { if(array.Length<count) array=new int[count+count/4]; }

    public void Load(float* flat,bool train)
    {
        System.Buffer.MemoryCopy(flat,weights.Need(total),total*4L,total*4L);
        foreach(var layer in layers) layer.Load(flat,train);
        foreach(var table in stemTables) table.Load(flat);
        kindTable.Load(flat);parameterTable.Load(flat);opponentTable.Load(flat);
        for(var i=0;i<a.Length;i++) { a[i].Load(flat,train);b[i].Load(flat,train); }
        kept=false;
    }

    // ---------------------------------------------------------------- board input
    /// <summary>The eight tactical planes of a board (model.py <c>threats</c>): every unit adds its weight to the square it can reach.</summary>
    void Threats(float* planes,int h,int w,int rows,int plane,float* into)
    {
        void Ball(int channel,int y,int x,int radius,float weight)
        {
            radius=Math.Clamp(radius,0,MaxReach);
            if(radius==0 || weight==0) return;
            for(var v=Math.Max(0,y-radius);v<=Math.Min(h-1,y+radius);v++)
                for(var u=Math.Max(0,x-radius);u<=Math.Min(w-1,x+radius);u++) into[(v*w+u)*ThreatPlanes+channel]+=weight;
        }
        for(var y=0;y<h;y++) for(var x=0;x<w;x++)
        {
            var at=y*rows+x;bool own=planes[(long)unitSelf*plane+at]>0,enemy=planes[(long)unitEnemy*plane+at]>0;
            if(!own && !enemy) continue;
            var type=Math.Clamp((int)planes[(long)unitType*plane+at],0,Units-1);
            float health=units[type],attack=units[Units+type],move=units[2*Units+type],range=units[3*Units+type],dash=units[4*Units+type];
            var armed=attack>0 ? 1f:0f;
            var force=attack/10*Math.Clamp(planes[(long)unitHealth*plane+at]*100/Math.Max(health,1),0,1.5f);
            for(var side=0;side<2;side++)
            {
                if(!(side==0 ? own:enemy)) continue;
                var reach=(int)(armed*(range+dash*move));
                Ball(4*side,y,x,reach,1);Ball(4*side+1,y,x,reach,force);Ball(4*side+2,y,x,(int)(armed*range),1);Ball(4*side+3,y,x,(int)move,1);
            }
        }
    }

    void Encode(float** planes,int* rows,int* plane,float* x)
    {
        int k=categories.Length,first=stem.In-dense;Grow(ref codes,T*k);
        var values=Get("values",(long)T*dense,true);
        var danger=threat is null ? null:Get("threats",(long)T*ThreatPlanes,true);
        for(var i=0;i<B;i++)
        {
            int h=boards.H[i],w=boards.W[i],start=boards.Start[i];var p=planes[i];
            if(danger!=null) Threats(p,h,w,rows[i],plane[i],danger+(long)start*ThreatPlanes);
            for(var y=0;y<h;y++) for(var u=0;u<w;u++)
            {
                int t=start+y*w+u,at=y*rows[i]+u;
                var row=x+(long)t*C;var v=values+(long)t*dense;
                System.Buffer.MemoryCopy(stem.B,row,C*4,C*4);
                for(var j=0;j<k;j++)
                {
                    var code=Math.Clamp((int)p[(long)categories[j].Channel*plane[i]+at],0,categories[j].Vocabulary-1);
                    codes[t*k+j]=code;Blas.Add(row,stemTables[j].Row(code),C);
                }
                var column=0;
                foreach(var channel in bits)
                {
                    var set=Math.Clamp((int)p[(long)channel*plane[i]+at],0,255);
                    for(var bit=0;bit<8;bit++,column++) if((set>>bit&1)!=0) v[column]=1;
                }
                for(var j=0;j<numbers.Length;j++) v[column++]=p[(long)numbers[j]*plane[i]+at]/divisors[j];
                for(var j=0;j<dense;j++) if(v[j]!=0) Blas.AddScaled(row,v[j],stem.Wt+(long)(first+j)*C,C);
                if(danger!=null)
                {
                    var d=danger+(long)t*ThreatPlanes;
                    for(var j=0;j<ThreatPlanes;j++) if(d[j]!=0) { d[j]/=threatScale[j];Blas.AddScaled(row,d[j],threat!.Wt+(long)j*C,C); }
                }
            }
        }
        Blas.Relu(x,(long)T*C);
    }

    // ---------------------------------------------------------------- pooling over a board
    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    static void Pool(float* x,int tiles,int c,float* mean,float* max)
    {
        var scale=Vector256.Create(1f/tiles);
        for(var j=0;j<c;j+=8)
        {
            var sum=Vector256<float>.Zero;var top=Avx.LoadVector256(x+j);
            for(var t=0;t<tiles;t++) { var v=Avx.LoadVector256(x+(long)t*c+j);sum=Avx.Add(sum,v);top=Avx.Max(top,v); }
            Avx.Store(mean+j,Avx.Multiply(sum,scale));Avx.Store(max+j,top);
        }
    }
    /// <summary>Tiles that share a maximum share its gradient, as in torch's amax.</summary>
    [MethodImpl(MethodImplOptions.AggressiveOptimization)]
    static void PoolGradient(float* x,int tiles,int c,float* dmean,float* dmax,float* dx)
    {
        var scale=Vector256.Create(1f/tiles);var one=Vector256.Create(1f);
        for(var j=0;j<c;j+=8)
        {
            var top=Avx.LoadVector256(x+j);var count=Vector256<float>.Zero;
            for(var t=1;t<tiles;t++) top=Avx.Max(top,Avx.LoadVector256(x+(long)t*c+j));
            for(var t=0;t<tiles;t++) count=Avx.Add(count,Avx.And(one,Avx.CompareEqual(top,Avx.LoadVector256(x+(long)t*c+j))));
            var mean=Avx.Multiply(Avx.LoadVector256(dmean+j),scale);
            var share=Avx.Divide(Avx.LoadVector256(dmax+j),Avx.Max(count,one));
            for(var t=0;t<tiles;t++)
            {
                var at=(long)t*c+j;var on=Avx.And(share,Avx.CompareEqual(top,Avx.LoadVector256(x+at)));
                Avx.Store(dx+at,Avx.Add(Avx.LoadVector256(dx+at),Avx.Add(mean,on)));
            }
        }
    }
    int Size(int board) => boards.H[board]*boards.W[board];

    // ---------------------------------------------------------------- forward
    /// <summary>
    /// Board i's channel c, row y, column x is at planes[i][c*plane[i]+y*rows[i]+x]; tiles of negative terrain are padding
    /// below and to the right. Returns 1, having computed nothing, for a padding of another shape.
    /// </summary>
    public int Forward(int count,float** planes,int* h,int* w,int* rows,int* plane,float* inputs,int* counts,int* features,
        float* logits,float* value,float* tileLogits,int auxH,int auxW,float* finals,bool keep)
    {
        kept=false;
        int* hs=stackalloc int[count],ws=stackalloc int[count];
        for(var i=0;i<count;i++)
        {
            var p=planes[i]+(long)terrain*plane[i];int height=0,width=0,on=0;
            while(height<h[i] && p[(long)height*rows[i]]>=0) height++;
            while(width<w[i] && p[width]>=0) width++;
            for(var y=0;y<h[i];y++) for(var x=0;x<w[i];x++) if(p[(long)y*rows[i]+x]>=0) { on++;if(y>=height || x>=width) return 1; }
            if(on==0 || on!=height*width) return 1;
            hs[i]=height;ws[i]=width;
        }
        boards.Set(count,hs,ws);B=count;T=boards.Tiles;
        var layer=(long)T*C;var blocks=a.Length;
        float* X(int i) => Get(keep ? "x"+i:"x",layer);
        float* Y(int i) => Get(keep ? "y"+i:"y",layer);

        var x0=X(0);Encode(planes,rows,plane,x0);
        var pools=Get("pools",(long)B*2*C);var push=Get("push",(long)B*C);
        for(var i=0;i<blocks;i++)
        {
            var y=Y(i);a[i].Forward(boards,x0,null,y,work);
            if(pooling[i] is { } g)
            {
                for(var k=0;k<B;k++) Pool(y+(long)boards.Start[k]*C,Size(k),C,pools+(long)k*2*C,pools+(long)k*2*C+C);
                if(keep) System.Buffer.MemoryCopy(pools,Get("pools"+i,(long)B*2*C),B*8L*C,B*8L*C);
                g.Forward(B,pools,2*C,push);
                for(var k=0;k<B;k++) for(var t=0;t<Size(k);t++) Blas.Add(y+(long)(boards.Start[k]+t)*C,push+(long)k*C,C);
            }
            var next=X(i+1);b[i].Forward(boards,y,x0,next,work);x0=next;
        }

        // The global vector.
        int inputWidth=scalars+empireInputs,trunkWidth=2*C+Scalar;
        var s1=Get("s1",(long)B*Scalar);scalarIn.Forward(B,inputs,inputWidth,s1);Blas.Relu(s1,(long)B*Scalar);
        var pooled=Get("pooled",(long)B*trunkWidth);
        for(var k=0;k<B;k++)
        {
            var to=pooled+(long)k*trunkWidth;Pool(x0+(long)boards.Start[k]*C,Size(k),C,to,to+C);
            System.Buffer.MemoryCopy(s1+(long)k*Scalar,to+2*C,Scalar*4,Scalar*4);
        }
        var t1=Get("t1",(long)B*H);trunk1.Forward(B,pooled,trunkWidth,t1);Blas.Relu(t1,(long)B*H);
        var t2=Get("t2",(long)B*H);trunk2.Forward(B,t1,H,t2);Blas.Relu(t2,(long)B*H);
        var gv=Get("g",(long)B*H);System.Buffer.MemoryCopy(t2,gv,B*4L*H,B*4L*H);
        if(empire1 is not null)
        {
            var e1=Get("e1",(long)B*64);empire1.Forward(B,inputs+scalars,inputWidth,e1);Blas.Relu(e1,(long)B*64);
            var e2=Get("e2",(long)B*H);empire2!.Forward(B,e1,64,e2);Blas.Add(gv,e2,B*H);
            if(keep) System.Buffer.MemoryCopy(inputs,Get("inputs",(long)B*inputWidth),B*4L*inputWidth,B*4L*inputWidth);
        }
        else if(keep) System.Buffer.MemoryCopy(inputs,Get("inputs",(long)B*inputWidth),B*4L*inputWidth,B*4L*inputWidth);
        var v1=Get("v1",(long)B*H);value1.Forward(B,gv,H,v1);Blas.Relu(v1,(long)B*H);
        var v2=Get("v2",(long)B*Blas.Lanes);value2.Forward(B,v1,H,v2);
        for(var k=0;k<B;k++) value[k]=v2[k*Blas.Lanes];

        Actions(x0,gv,counts,features,logits);
        withAux=tileLogits!=null;
        if(withAux)
        {
            var width=auxTiles!.OutP;var at=Get("at",(long)T*width);auxTiles.Forward(T,x0,C,at);
            NativeMemory.Clear(tileLogits,(nuint)(B*6L*auxH*auxW*4));
            for(var k=0;k<B;k++) for(var y=0;y<boards.H[k];y++) for(var x=0;x<boards.W[k];x++) for(var c=0;c<6;c++)
                tileLogits[((k*6L+c)*auxH+y)*auxW+x]=at[(long)(boards.Start[k]+y*boards.W[k]+x)*width+c];
            var sc=Get("as",(long)B*Blas.Lanes);auxScalar!.Forward(B,gv,H,sc);
            for(var k=0;k<B;k++) { finals[2*k]=sc[k*Blas.Lanes];finals[2*k+1]=sc[k*Blas.Lanes+1]; }
        }
        kept=keep;
        return 0;
    }

    /// <summary>Scores every legal action. Tiles are projected once however many actions use them.</summary>
    void Actions(float* tiles,float* g,int* counts,int* features,float* logits)
    {
        N=0;for(var k=0;k<B;k++) N+=counts[k];
        Grow(ref rowBoard,N);Grow(ref rowKind,N);Grow(ref rowParameter,N);Grow(ref rowOpponent,N);Grow(ref rowDistance,N);
        if(delta.Length<2*N) delta=new float[2*N+N/2];
        for(var slot=0;slot<2;slot++)
        {
            Grow(ref map[slot],T+1);Array.Fill(map[slot],-1,0,T+1);Grow(ref source[slot],Math.Min(N,T+1));Grow(ref rowTile[slot],N);unique[slot]=0;
        }
        var n=0;
        for(var k=0;k<B;k++)
        {
            int h=boards.H[k],w=boards.W[k];float extent=Math.Max(h,w);
            for(var j=0;j<counts[k];j++,n++)
            {
                var f=features+(long)n*7;int ox=f[1],oy=f[2],tx=f[3],ty=f[4];
                rowBoard[n]=k;rowKind[n]=Math.Clamp(f[0],0,kinds-1);
                rowParameter[n]=Math.Clamp(f[5]+1,0,parameters-1);rowOpponent[n]=Math.Clamp(f[6]+1,0,opponents-1);
                var both=ox>=0 && tx>=0;
                delta[2*n]=both ? (tx-ox)/extent:0;delta[2*n+1]=both ? (ty-oy)/extent:0;
                rowDistance[n]=both ? Math.Min(Math.Max(Math.Abs(tx-ox),Math.Abs(ty-oy)),Distances-2):Distances-1;
                for(var slot=0;slot<2;slot++)
                {
                    int x=slot==0 ? ox:tx,y=slot==0 ? oy:ty;
                    var tile=(uint)x<(uint)w && (uint)y<(uint)h ? boards.Start[k]+y*w+x:T;
                    ref var at=ref map[slot][tile];
                    if(at<0) { at=unique[slot]++;source[slot][at]=tile; }
                    rowTile[slot][n]=at;
                }
            }
        }
        var projected=stackalloc float*[2];
        for(var slot=0;slot<2;slot++)
        {
            var count=unique[slot];var gathered=Get("gather"+slot,(long)count*C+1);
            for(var i=0;i<count;i++)
                System.Buffer.MemoryCopy(source[slot][i]==T ? weights.P+noTile+slot*C:tiles+(long)source[slot][i]*C,gathered+(long)i*C,C*4,C*4);
            projected[slot]=Get("projected"+slot,(long)count*H+1);
            Blas.Multiply(count,H,C,gathered,C,1,action.Wt+(long)(tileColumn+slot*C)*H,H,projected[slot],H,false);
        }
        var c=Get("context",(long)B*H);context.Forward(B,g,H,c);
        for(var k=0;k<B;k++) Blas.Add(c+(long)k*H,action.B,H);
        var h1=Get("h1",(long)N*H+1);
        for(n=0;n<N;n++)
        {
            var row=h1+(long)n*H;System.Buffer.MemoryCopy(c+(long)rowBoard[n]*H,row,H*4,H*4);
            Blas.Add(row,kindTable.Row(rowKind[n]),H);Blas.Add(row,parameterTable.Row(rowParameter[n]),H);Blas.Add(row,opponentTable.Row(rowOpponent[n]),H);
            for(var slot=0;slot<2;slot++) Blas.Add(row,projected[slot]+(long)rowTile[slot][n]*H,H);
            for(var i=0;i<2;i++) if(delta[2*n+i]!=0) Blas.AddScaled(row,delta[2*n+i],action.Wt+(long)(tileColumn+2*C+i)*H,H);
            if(distance>=0) Blas.Add(row,weights.P+distance+(long)rowDistance[n]*H,H);
        }
        Blas.Relu(h1,(long)N*H);
        var h2=Get("h2",(long)N*H+1);score1.Forward(N,h1,H,h2);Blas.Relu(h2,(long)N*H);
        var s=Get("scores",(long)N*Blas.Lanes+1);score2.Forward(N,h2,H,s);
        for(n=0;n<N;n++) logits[n]=s[(long)n*Blas.Lanes];
    }

    // ---------------------------------------------------------------- backward
    /// <summary>The gradient of the last <c>Forward(keep: true)</c>'s weights. Returns 1 when there is none.</summary>
    public int Backward(float* dlogits,float* dvalue,float* dtileLogits,int auxH,int auxW,float* dfinals,float* gradient)
    {
        if(!kept) return 1;
        NativeMemory.Clear(gradient,(nuint)total*4);
        foreach(var l in layers) l.Zero();
        foreach(var t in stemTables) t.Zero();
        kindTable.Zero();parameterTable.Zero();opponentTable.Zero();
        foreach(var v in a) v.Zero();
        foreach(var v in b) v.Zero();
        var layer=(long)T*C;var blocks=a.Length;var tiles=Get("x"+blocks,layer);var g=Get("g",(long)B*H);
        var dx=Get("dx",layer,true);var dg=Get("dg",(long)B*H,true);

        // Policy head.
        var ds=Get("ds",(long)N*Blas.Lanes+1,true);for(var n=0;n<N;n++) ds[(long)n*Blas.Lanes]=dlogits[n];
        var h2=Get("h2",(long)N*H+1);var dh2=Get("dh2",(long)N*H+1);score2.Backward(N,h2,H,ds,dh2);Blas.Gate(dh2,h2,(long)N*H);
        var h1=Get("h1",(long)N*H+1);var dh1=Get("dh1",(long)N*H+1);score1.Backward(N,h1,H,dh2,dh1);Blas.Gate(dh1,h1,(long)N*H);
        var dc=Get("dc",(long)B*H,true);var dp=stackalloc float*[2];
        for(var slot=0;slot<2;slot++) dp[slot]=Get("dprojected"+slot,(long)unique[slot]*H+1,true);
        for(var n=0;n<N;n++)
        {
            var row=dh1+(long)n*H;Blas.Add(dc+(long)rowBoard[n]*H,row,H);
            Blas.Add(kindTable.Touch(rowKind[n]),row,H);Blas.Add(parameterTable.Touch(rowParameter[n]),row,H);Blas.Add(opponentTable.Touch(rowOpponent[n]),row,H);
            for(var slot=0;slot<2;slot++) Blas.Add(dp[slot]+(long)rowTile[slot][n]*H,row,H);
            for(var i=0;i<2;i++) if(delta[2*n+i]!=0) Blas.AddScaled(action.DWt+(long)(tileColumn+2*C+i)*H,delta[2*n+i],row,H);
            if(distance>=0) Blas.Add(gradient+distance+(long)rowDistance[n]*H,row,H);
        }
        for(var k=0;k<B;k++) Blas.Add(action.DB,dc+(long)k*H,H);
        for(var slot=0;slot<2;slot++)
        {
            var count=unique[slot];var column=tileColumn+slot*C;var gathered=Get("gather"+slot,(long)count*C+1);
            Blas.Multiply(C,H,count,gathered,1,C,dp[slot],H,action.DWt+(long)column*H,H,true);
            // The input side needs the weights by output: columns of W, which is [H, InP].
            var dt=Get("dgather",(long)count*C+1);Blas.Multiply(count,C,H,dp[slot],H,1,action.W+column,action.InP,dt,C,false);
            for(var i=0;i<count;i++) Blas.Add(source[slot][i]==T ? gradient+noTile+slot*C:dx+(long)source[slot][i]*C,dt+(long)i*C,C);
        }
        context.Backward(B,g,H,dc,dg,true);

        // Value and auxiliary heads.
        var dv=Get("dv",(long)B*Blas.Lanes,true);for(var k=0;k<B;k++) dv[k*Blas.Lanes]=dvalue[k];
        var v1=Get("v1",(long)B*H);var dv1=Get("dv1",(long)B*H);value2.Backward(B,v1,H,dv,dv1);Blas.Gate(dv1,v1,(long)B*H);
        value1.Backward(B,g,H,dv1,dg,true);
        if(withAux && dtileLogits!=null)
        {
            var width=auxTiles!.OutP;var da=Get("da",(long)T*width,true);
            for(var k=0;k<B;k++) for(var y=0;y<boards.H[k];y++) for(var x=0;x<boards.W[k];x++) for(var c=0;c<6;c++)
                da[(long)(boards.Start[k]+y*boards.W[k]+x)*width+c]=dtileLogits[((k*6L+c)*auxH+y)*auxW+x];
            auxTiles.Backward(T,tiles,C,da,dx,true);
            Get("dv",(long)B*Blas.Lanes,true);for(var k=0;k<B;k++) { dv[k*Blas.Lanes]=dfinals[2*k];dv[k*Blas.Lanes+1]=dfinals[2*k+1]; }
            auxScalar!.Backward(B,g,H,dv,dg,true);
        }

        // The global vector.
        int inputWidth=scalars+empireInputs,trunkWidth=2*C+Scalar;var inputs=Get("inputs",(long)B*inputWidth);
        if(empire1 is not null)
        {
            var e1=Get("e1",(long)B*64);var de=Get("de",(long)B*64);empire2!.Backward(B,e1,64,dg,de);Blas.Gate(de,e1,(long)B*64);
            empire1.Backward(B,inputs+scalars,inputWidth,de,null);
        }
        var t1=Get("t1",(long)B*H);var t2=Get("t2",(long)B*H);Blas.Gate(dg,t2,(long)B*H);
        var dt1=Get("dt1",(long)B*H);trunk2.Backward(B,t1,H,dg,dt1);Blas.Gate(dt1,t1,(long)B*H);
        var dpool=Get("dpooled",(long)B*trunkWidth);trunk1.Backward(B,Get("pooled",(long)B*trunkWidth),trunkWidth,dt1,dpool);
        var dscalar=Get("dscalar",(long)B*Scalar);
        for(var k=0;k<B;k++)
        {
            var from=dpool+(long)k*trunkWidth;var at=(long)boards.Start[k]*C;
            PoolGradient(tiles+at,Size(k),C,from,from+C,dx+at);System.Buffer.MemoryCopy(from+2*C,dscalar+(long)k*Scalar,Scalar*4,Scalar*4);
        }
        Blas.Gate(dscalar,Get("s1",(long)B*Scalar),(long)B*Scalar);scalarIn.Backward(B,inputs,inputWidth,dscalar,null);

        // The tower. dx is the gradient of a block's output and, with what its convolutions add, of its input.
        for(var i=blocks-1;i>=0;i--)
        {
            var y=Get("y"+i,layer);var dy=Get("dy",layer,true);b[i].Backward(boards,y,dx,dy,work);
            if(pooling[i] is { } g2)
            {
                var push=Get("push",(long)B*C,true);var dq=Get("dpools",(long)B*2*C);
                for(var k=0;k<B;k++) for(var t=0;t<Size(k);t++) Blas.Add(push+(long)k*C,dy+(long)(boards.Start[k]+t)*C,C);
                g2.Backward(B,Get("pools"+i,(long)B*2*C),2*C,push,dq);
                for(var k=0;k<B;k++) { var at=(long)boards.Start[k]*C;PoolGradient(y+at,Size(k),C,dq+(long)k*2*C,dq+(long)k*2*C+C,dy+at); }
            }
            a[i].Backward(boards,Get("x"+i,layer),dy,dx,work);
        }

        // The board input.
        Blas.Gate(dx,Get("x0",layer),layer);
        int kc=categories.Length,first=stem.In-dense;var values=Get("values",(long)T*dense);
        var danger=threat is null ? null:Get("threats",(long)T*ThreatPlanes);
        for(var t=0;t<T;t++)
        {
            var row=dx+(long)t*C;var v=values+(long)t*dense;Blas.Add(stem.DB,row,C);
            for(var j=0;j<kc;j++) Blas.Add(stemTables[j].Touch(codes[t*kc+j]),row,C);
            for(var j=0;j<dense;j++) if(v[j]!=0) Blas.AddScaled(stem.DWt+(long)(first+j)*C,v[j],row,C);
            if(danger==null) continue;
            var d=danger+(long)t*ThreatPlanes;
            for(var j=0;j<ThreatPlanes;j++) if(d[j]!=0) Blas.AddScaled(threat!.DWt+(long)j*C,d[j],row,C);
        }

        foreach(var t in stemTables) t.Export(gradient,weights.P);            // tables first: they add to their layer's gradient
        kindTable.Export(gradient,weights.P);parameterTable.Export(gradient,weights.P);opponentTable.Export(gradient,weights.P);
        foreach(var l in layers) l.Export(gradient);
        foreach(var v in a) v.Export(gradient);
        foreach(var v in b) v.Export(gradient);
        return 0;
    }

    public void Dispose()
    {
        foreach(var v in buffers.Values) v.Dispose();
        foreach(var v in layers) v.Dispose();
        foreach(var v in stemTables) v.Dispose();
        foreach(var v in a) v.Dispose();
        foreach(var v in b) v.Dispose();
        kindTable.Dispose();parameterTable.Dispose();opponentTable.Dispose();weights.Dispose();work.Dispose();
    }
}
