// Decompile the game-logic methods of GameAssembly.dll with names, types and signatures.
//
// Inputs (made by tools/decompile/run.py):
//   index.json     Il2CppIndex output: every method's RVA and signature, every type's layout
//   metadata.json  resolve_metadata.py output: metadata slots, generic-instance code,
//                  vtables, static fields and the Il2CppClass offsets
//
// What it does, without Ghidra's auto-analysis (a few minutes instead of hours):
//   1. builds data types: one struct per object type (klass, monitor, fields), value type
//      and enum; T[] arrays; per-class "_c" class structs whose vtable members are named
//      after the methods in each slot and whose static_fields point at a typed struct
//   2. labels every method of every assembly and every metadata slot
//   3. creates functions for the target assemblies' methods and their direct callees and
//      applies the IL2CPP calling convention: [this,] params..., const MethodInfo* method
//   4. decompiles the targets in parallel and writes one JSON line per method
//
// Script arguments: index.json metadata.json out.jsonl assemblies(A+B) [label prefixes, P+Q]
//@category Polytopia

import com.google.gson.*;
import ghidra.app.cmd.function.CreateFunctionCmd;
import ghidra.app.decompiler.*;
import ghidra.app.decompiler.parallel.*;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.*;
import ghidra.program.model.data.*;
import ghidra.program.model.listing.*;
import ghidra.program.model.listing.Function.FunctionUpdateType;
import ghidra.program.model.symbol.*;
import ghidra.util.task.TaskMonitor;

import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.regex.*;

public class PolyDecompile extends GhidraScript {

    static final CategoryPath CAT = new CategoryPath("/il2cpp");
    DataTypeManager dtm;
    long imageBase;
    Map<String, JsonObject> types = new HashMap<>();
    Map<String, String> typeByFullName = new HashMap<>();
    Map<String, DataType> cache = new HashMap<>();
    JsonObject layout;
    Map<String, JsonArray> vtables = new HashMap<>();
    Map<String, JsonArray> statics = new HashMap<>();
    Structure objectStruct, classStruct, methodInfo, invokeData;

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        JsonObject index = JsonParser.parseReader(reader(args[0])).getAsJsonObject();
        JsonObject meta = JsonParser.parseReader(reader(args[1])).getAsJsonObject();
        String outPath = args[2];
        // lists are joined with '+': cmd.exe, which runs analyzeHeadless.bat, splits arguments at commas
        Set<String> assemblies = new HashSet<>(Arrays.asList(args[3].split("[+,]")));
        // optional label prefixes for test runs (no regex: cmd.exe eats '|')
        List<String> only = args.length > 4 ? Arrays.asList(args[4].split("[+,]")) : null;

        dtm = currentProgram.getDataTypeManager();
        imageBase = currentProgram.getImageBase().getOffset();
        for (JsonElement e : index.getAsJsonArray("types")) {
            JsonObject t = e.getAsJsonObject();
            types.put(t.get("c").getAsString(), t);
            typeByFullName.putIfAbsent(t.get("name").getAsString(), t.get("c").getAsString());
        }
        layout = meta.getAsJsonObject("layout");
        for (Map.Entry<String, JsonElement> e : meta.getAsJsonObject("vtables").entrySet()) vtables.put(e.getKey(), e.getValue().getAsJsonArray());
        for (Map.Entry<String, JsonElement> e : meta.getAsJsonObject("statics").entrySet()) statics.put(e.getKey(), e.getValue().getAsJsonArray());
        baseTypes();

        // ---- 2. labels -----------------------------------------------------------------
        SymbolTable st = currentProgram.getSymbolTable();
        Map<Long, JsonObject> byAddr = new HashMap<>();
        Map<Long, List<String>> aliases = new HashMap<>();
        List<JsonObject> targets = new ArrayList<>();
        int labelled = 0;
        for (JsonElement e : index.getAsJsonArray("methods")) {
            JsonObject m = e.getAsJsonObject();
            long rva = m.get("rva").getAsLong();
            if (rva == 0) continue;
            long va = imageBase + rva;
            Address a = toAddr(va);
            if (!currentProgram.getMemory().contains(a)) continue;
            String label = m.get("label").getAsString();
            if (!byAddr.containsKey(va)) {
                byAddr.put(va, m);
                try { st.createLabel(a, label, SourceType.IMPORTED); labelled++; } catch (Exception ex) { }
                if (assemblies.contains(m.get("asm").getAsString()) && (only == null || only.stream().anyMatch(label::startsWith))) targets.add(m);
            } else {
                aliases.computeIfAbsent(va, k -> new ArrayList<>()).add(m.get("type").getAsString() + "." + m.get("name").getAsString());
            }
        }
        for (JsonElement e : meta.getAsJsonArray("code_labels")) {
            JsonObject c = e.getAsJsonObject();
            Address a = toAddr(imageBase + c.get("rva").getAsLong());
            try { st.createLabel(a, sanitize(c.get("name").getAsString()), SourceType.IMPORTED); } catch (Exception ex) { }
        }
        int helpers = 0;
        if (meta.has("helpers")) for (JsonElement e : meta.getAsJsonArray("helpers")) {
            JsonObject h = e.getAsJsonObject();
            Address a = toAddr(imageBase + h.get("rva").getAsLong());
            try {
                if (getInstructionAt(a) == null) disassemble(a);
                Function f = getFunctionAt(a);
                if (f == null) f = createFunction(a, h.get("name").getAsString());
                if (f.getBody().getNumAddresses() <= 1) f.setBody(CreateFunctionCmd.getFunctionBody(currentProgram, a));
                f.setName(h.get("name").getAsString(), SourceType.IMPORTED);
                f.setNoReturn(h.get("noreturn").getAsBoolean());
                List<Variable> ps = new ArrayList<>();
                int i = 0;
                for (JsonElement pe : h.getAsJsonArray("params")) ps.add(new ParameterImpl("p" + i++, dt(pe.getAsString()), currentProgram));
                f.updateFunction("__fastcall", new ReturnParameterImpl(dt(h.get("ret").getAsString()), currentProgram), ps,
                        FunctionUpdateType.DYNAMIC_STORAGE_ALL_PARAMS, true, SourceType.IMPORTED);
                typed.add(a.getOffset());
                helpers++;
            } catch (Exception ex) { println("helper failed " + h + ": " + ex); }
        }
        int slots = labelSlots(meta.getAsJsonArray("slots"), st);
        if (meta.has("init_flags")) for (JsonElement e : meta.getAsJsonArray("init_flags")) {
            JsonObject fl = e.getAsJsonObject();
            Address a = toAddr(imageBase + fl.get("va").getAsLong());
            try {
                clearListing(a);
                createData(a, BooleanDataType.dataType);
                st.createLabel(a, fl.get("label").getAsString(), SourceType.IMPORTED).setPrimary();
            } catch (Exception ex) { }
        }
        println("labelled " + labelled + " methods, " + helpers + " runtime helpers, " + slots + " metadata slots; " + targets.size() + " target bodies");

        // ---- 3. functions + signatures -----------------------------------------------------
        List<Function> funcs = new ArrayList<>();
        Map<Function, JsonObject> fmeta = new HashMap<>();
        for (JsonObject m : targets) {
            Function f = makeFunction(m);
            if (f != null) { funcs.add(f); fmeta.put(f, m); }
        }
        int callees = 0, calls = 0;
        Set<Long> seen = new HashSet<>();
        for (Function f : funcs) {
            for (Instruction ins : currentProgram.getListing().getInstructions(f.getBody(), true)) {
                if (!ins.getFlowType().isCall()) continue;
                calls++;
                for (Address to : ins.getFlows()) {
                    long va = to.getOffset();
                    if (!seen.add(va) || typed.contains(va)) continue;
                    JsonObject cm = byAddr.get(va);
                    try {
                        if (cm != null) { if (makeFunction(cm) != null) callees++; }
                        else if (st.getPrimarySymbol(to) != null && st.getPrimarySymbol(to).getSource() == SourceType.IMPORTED) {
                            if (getInstructionAt(to) == null) disassemble(to);
                            Function g = getFunctionAt(to);
                            if (g == null) createFunction(to, st.getPrimarySymbol(to).getName());
                            else if (g.getBody().getNumAddresses() <= 1) g.setBody(CreateFunctionCmd.getFunctionBody(currentProgram, to));
                        }
                    } catch (Exception ex) { }
                }
            }
        }
        println("created " + funcs.size() + " target functions; " + calls + " call sites, " + callees + " typed callees");

        // Tail calls: a jmp to another function's entry is a call followed by return. Ghidra's
        // "shared return calls" analyzer would mark these; without it every version branch of a
        // dispatcher (Execute -> ExecuteDefault / ExecuteV120 / ...) gets inlined.
        int tails = 0;
        for (Function f : funcs) {
            for (Instruction ins : currentProgram.getListing().getInstructions(f.getBody(), true)) {
                if (!ins.getFlowType().isJump() || ins.getFlowType().isConditional()) continue;
                for (Address to : ins.getFlows()) {
                    Function g = getFunctionAt(to);
                    if (g != null && g != f) { ins.setFlowOverride(FlowOverride.CALL_RETURN); tails++; }
                }
            }
        }
        println("marked " + tails + " tail calls");

        // ---- 4. decompile ----------------------------------------------------------------
        DecompileConfigurer conf = di -> {
            DecompileOptions o = new DecompileOptions();
            o.grabFromProgram(currentProgram);
            di.setOptions(o);
            di.toggleCCode(true);
            di.toggleSyntaxTree(false);
            di.setSimplificationStyle("decompile");
        };
        ConcurrentLinkedQueue<String> lines = new ConcurrentLinkedQueue<>();
        DecompilerCallback<Void> dcb = new DecompilerCallback<Void>(currentProgram, conf) {
            @Override
            public Void process(DecompileResults res, TaskMonitor mon) {
                Function f = res.getFunction();
                JsonObject m = fmeta.get(f);
                JsonObject o = new JsonObject();
                o.addProperty("label", m.get("label").getAsString());
                o.addProperty("type", m.get("type").getAsString());
                o.addProperty("name", m.get("name").getAsString());
                o.addProperty("asm", m.get("asm").getAsString());
                o.addProperty("rva", m.get("rva").getAsLong());
                o.addProperty("len", m.get("len").getAsLong());
                o.addProperty("cs", m.get("cs").getAsString());
                List<String> al = aliases.get(f.getEntryPoint().getOffset());
                if (al != null) { JsonArray arr = new JsonArray(); al.forEach(arr::add); o.add("aliases", arr); }
                if (res.decompileCompleted() && res.getDecompiledFunction() != null) o.addProperty("c", res.getDecompiledFunction().getC());
                else o.addProperty("error", String.valueOf(res.getErrorMessage()));
                lines.add(o.toString());
                return null;
            }
        };
        dcb.setTimeout(180);
        ParallelDecompiler.decompileFunctions(dcb, funcs, monitor);
        dcb.dispose();
        try (Writer w = new OutputStreamWriter(new FileOutputStream(outPath), StandardCharsets.UTF_8)) {
            for (String l : lines) { w.write(l); w.write('\n'); }
        }
        println("DONE decompiled " + lines.size() + " functions -> " + outPath);
    }

    // Pointers must carry the program's size; a bare PointerDataType defaults to 4 bytes.
    DataType ptr(DataType d) { return new PointerDataType(d, 8, dtm); }

    Reader reader(String p) throws IOException {
        return new BufferedReader(new InputStreamReader(new FileInputStream(p), StandardCharsets.UTF_8), 1 << 20);
    }

    // ---------------------------------------------------------------------------------------
    // data types

    void baseTypes() {
        int vt = layout.get("vtable").getAsInt();
        int sf = layout.has("static_fields") ? layout.get("static_fields").getAsInt() : -1;
        methodInfo = new StructureDataType(CAT, "MethodInfo", 8);
        methodInfo.replaceAtOffset(0, ptr(null), 8, "methodPointer", null);
        methodInfo = (Structure) dtm.resolve(methodInfo, DataTypeConflictHandler.REPLACE_HANDLER);
        invokeData = new StructureDataType(CAT, "VirtualInvokeData", 16);
        invokeData.replaceAtOffset(0, ptr(null), 8, "methodPtr", null);
        invokeData.replaceAtOffset(8, ptr(methodInfo), 8, "method", null);
        invokeData = (Structure) dtm.resolve(invokeData, DataTypeConflictHandler.REPLACE_HANDLER);
        classStruct = classHeader("Il2CppClass", null, null, 64);
        objectStruct = new StructureDataType(CAT, "Il2CppObject", 16);
        objectStruct.replaceAtOffset(0, ptr(classStruct), 8, "klass", null);
        objectStruct.replaceAtOffset(8, ptr(null), 8, "monitor", null);
        objectStruct = (Structure) dtm.resolve(objectStruct, DataTypeConflictHandler.REPLACE_HANDLER);
    }

    Structure classHeader(String name, DataType staticsType, Structure vtable, int genericSlots) {
        int vt = layout.get("vtable").getAsInt();
        int sf = layout.has("static_fields") ? layout.get("static_fields").getAsInt() : -1;
        Structure s = new StructureDataType(CAT, name, vt);
        s.replaceAtOffset(0, ptr(null), 8, "image", null);
        s.replaceAtOffset(8, ptr(null), 8, "gc_desc", null);
        s.replaceAtOffset(0x10, ptr(CharDataType.dataType), 8, "name", null);
        s.replaceAtOffset(0x18, ptr(CharDataType.dataType), 8, "namespaze", null);
        // checked at runtime by resolve_metadata.py's probes: array class -> element class at 0x40,
        // and 0xE4 turns 1 once the static constructor has run
        s.replaceAtOffset(0x40, ptr(null), 8, "element_class", null);
        s.replaceAtOffset(0x48, ptr(null), 8, "castClass", null);
        s.replaceAtOffset(0xE4, IntegerDataType.dataType, 4, "cctor_finished_or_no_cctor", null);
        if (sf >= 0) s.replaceAtOffset(sf, staticsType != null ? ptr(staticsType) : ptr(null), 8, "static_fields", null);
        if (vtable != null) s.add(vtable, "vtable", null);
        else s.add(new ArrayDataType(invokeData, genericSlots, 16), "vtable", null);
        return (Structure) dtm.resolve(s, DataTypeConflictHandler.REPLACE_HANDLER);
    }

    int sizeOf(String key) {
        if (key.startsWith("p:")) {
            switch (key.substring(2)) {
                case "bool": case "i8": case "u8": return 1;
                case "i16": case "u16": case "char": return 2;
                case "i32": case "u32": case "f32": return 4;
                case "void": return 0;
                default: return 8;
            }
        }
        if (key.startsWith("e:") || key.startsWith("v:")) return dt(key).getLength();
        return 8;
    }

    DataType prim(String p) {
        switch (p) {
            case "bool": return BooleanDataType.dataType;
            case "i8": return SignedByteDataType.dataType;
            case "u8": return ByteDataType.dataType;
            case "i16": return ShortDataType.dataType;
            case "u16": return UnsignedShortDataType.dataType;
            case "i32": return IntegerDataType.dataType;
            case "u32": return UnsignedIntegerDataType.dataType;
            case "i64": return LongLongDataType.dataType;
            case "u64": return UnsignedLongLongDataType.dataType;
            case "f32": return FloatDataType.dataType;
            case "f64": return DoubleDataType.dataType;
            case "char": return WideChar16DataType.dataType;
            case "void": return VoidDataType.dataType;
            default: return ptr(null);
        }
    }

    DataType dt(String key) {
        DataType c = cache.get(key);
        if (c != null) return c;
        DataType r;
        if (key.startsWith("p:")) r = prim(key.substring(2));
        // Shared generic code and interfaces see an object of unknown class. An opaque typedef
        // keeps the decompiler from reading offsets into it as Il2CppObject fields.
        else if (key.equals("obj")) r = dtm.resolve(new TypedefDataType(CAT, "object", ptr(null)), DataTypeConflictHandler.REPLACE_HANDLER);
        else if (key.startsWith("*:")) r = ptr(dt(key.substring(2)));
        else if (key.startsWith("a:")) r = ptr(arrayStruct(key.substring(2)));
        else if (key.startsWith("e:")) r = enumType(key.substring(2));
        else if (key.startsWith("v:")) r = struct(key.substring(2), false);
        else if (key.startsWith("r:")) { DataType s = struct(key.substring(2), true); r = s == null ? dt("obj") : ptr(s); }
        else r = dt("obj");
        if (r == null) r = key.startsWith("v:") ? Undefined8DataType.dataType : dt("obj");
        cache.put(key, r);
        return r;
    }

    DataType enumType(String cname) {
        JsonObject t = types.get(cname);
        if (t == null) return IntegerDataType.dataType;
        int size = sizeOf(t.has("underlying") ? t.get("underlying").getAsString() : "p:i32");
        EnumDataType e = new EnumDataType(CAT, cname, Math.max(1, size));
        Set<String> names = new HashSet<>();
        for (JsonElement v : t.getAsJsonArray("values")) {
            JsonArray a = v.getAsJsonArray();
            String n = sanitize(a.get(0).getAsString());
            if (!names.add(n)) continue;
            long val = a.get(1).getAsLong();
            if (size < 8) val &= (1L << (8 * size)) - 1;
            try { e.add(n, val); } catch (Exception ex) { }
        }
        return dtm.resolve(e, DataTypeConflictHandler.REPLACE_HANDLER);
    }

    Map<String, Structure> structs = new HashMap<>();

    DataType struct(String cname, boolean reference) {
        Structure have = structs.get(cname);
        if (have != null) return have;
        JsonObject t = types.get(cname);
        if (t == null) return null;
        boolean isClass = reference || t.get("kind").getAsString().equals("class");
        JsonArray fields = t.has("fields") ? t.getAsJsonArray("fields") : new JsonArray();
        int size = isClass ? 0x10 : 1;
        if (!isClass && t.has("size") && t.get("size").getAsInt() > 0) size = t.get("size").getAsInt();
        // placeholder first: object types may point at themselves
        Structure s = new StructureDataType(CAT, cname, isClass ? 0x10 : size);
        s = (Structure) dtm.resolve(s, DataTypeConflictHandler.REPLACE_HANDLER);
        structs.put(cname, s);
        if (isClass) {
            String full = t.get("name").getAsString();
            DataType klass = classStruct;
            if (vtables.containsKey(full) || statics.containsKey(full)) klass = classOf(cname, full);
            s.replaceAtOffset(0, ptr(klass), 8, "klass", null);
            s.replaceAtOffset(8, ptr(null), 8, "monitor", null);
        }
        int end = s.getLength();
        List<Object[]> todo = new ArrayList<>();
        for (JsonElement fe : fields) {
            JsonArray f = fe.getAsJsonArray();
            int off = f.get(1).getAsInt();
            String key = f.get(2).getAsString();
            DataType fdt = dt(key);
            int len = Math.max(1, fdt.getLength());
            end = Math.max(end, off + len);
            todo.add(new Object[] { off, fdt, len, fieldName(f.get(0).getAsString()) });
        }
        if (end > s.getLength()) s.growStructure(end - s.getLength());
        Set<String> names = new HashSet<>();
        for (Object[] f : todo) {
            String n = (String) f[3];
            while (!names.add(n)) n = n + "_";
            try { s.replaceAtOffset((Integer) f[0], (DataType) f[1], (Integer) f[2], n, null); } catch (Exception ex) { }
        }
        if (!isClass && t.has("size") && s.getLength() < t.get("size").getAsInt()) s.growStructure(t.get("size").getAsInt() - s.getLength());
        return s;
    }

    Map<String, Structure> classStructs = new HashMap<>();

    DataType classOf(String cname, String full) {
        Structure have = classStructs.get(cname);
        if (have != null) return have;
        Structure placeholder = (Structure) dtm.resolve(new StructureDataType(CAT, cname + "_c", 8), DataTypeConflictHandler.REPLACE_HANDLER);
        classStructs.put(cname, placeholder);
        DataType staticsType = null;
        JsonArray sf = statics.get(full);
        if (sf != null) {
            Structure ss = new StructureDataType(CAT, cname + "_StaticFields", 0);
            ss = (Structure) dtm.resolve(ss, DataTypeConflictHandler.REPLACE_HANDLER);
            List<Object[]> todo = new ArrayList<>();
            int end = 0;
            for (JsonElement fe : sf) {
                JsonArray f = fe.getAsJsonArray();
                int off = f.get(1).getAsInt();
                DataType fdt = dt(keyFromTypeName(f.get(2).getAsString()));
                int len = Math.max(1, fdt.getLength());
                end = Math.max(end, off + len);
                todo.add(new Object[] { off, fdt, len, fieldName(f.get(0).getAsString()) });
            }
            if (end > 0) ss.growStructure(end);
            for (Object[] f : todo) {
                try { ss.replaceAtOffset((Integer) f[0], (DataType) f[1], (Integer) f[2], (String) f[3], null); } catch (Exception ex) { }
            }
            staticsType = ss;
        }
        Structure vt = null;
        JsonArray slots = vtables.get(full);
        if (slots != null) {
            vt = new StructureDataType(CAT, cname + "_VTable", 0);
            Set<String> names = new HashSet<>();
            for (JsonElement se : slots) {
                String n = se.getAsString();
                n = sanitize(n.substring(n.lastIndexOf('.') + 1));
                String base = n; int k = 2;
                while (!names.add(n)) n = base + "_" + k++;
                vt.add(invokeData, n, se.getAsString());
            }
            vt = (Structure) dtm.resolve(vt, DataTypeConflictHandler.REPLACE_HANDLER);
        }
        Structure c = classHeader(cname + "_c", staticsType, vt, 64);
        classStructs.put(cname, c);
        return c;
    }

    Map<String, Structure> arrays = new HashMap<>();

    DataType arrayStruct(String elemKey) {
        String name = shortKey(elemKey) + "_array";
        Structure have = arrays.get(name);
        if (have != null) return have;
        Structure s = new StructureDataType(CAT, name, 0x20);
        s.replaceAtOffset(0, ptr(classStruct), 8, "klass", null);
        s.replaceAtOffset(8, ptr(null), 8, "monitor", null);
        s.replaceAtOffset(0x10, ptr(null), 8, "bounds", null);
        s.replaceAtOffset(0x18, UnsignedLongLongDataType.dataType, 8, "max_length", null);
        s = (Structure) dtm.resolve(s, DataTypeConflictHandler.REPLACE_HANDLER);
        arrays.put(name, s);
        DataType e = dt(elemKey);
        int len = Math.max(1, e.getLength());
        try { s.add(new ArrayDataType(e, 0, len), "m_Items", null); }
        catch (Exception ex) { s.add(new ArrayDataType(e, 1, len), "m_Items", null); }
        return s;
    }

    static String shortKey(String k) {
        return sanitize(k.replace("r:", "").replace("v:", "").replace("e:", "").replace("p:", "").replace("a:", "arr_").replace("*:", "ptr_"));
    }

    static final Map<String, String> SYS = Map.ofEntries(
        Map.entry("System.Boolean", "p:bool"), Map.entry("System.SByte", "p:i8"), Map.entry("System.Byte", "p:u8"),
        Map.entry("System.Int16", "p:i16"), Map.entry("System.UInt16", "p:u16"), Map.entry("System.Int32", "p:i32"),
        Map.entry("System.UInt32", "p:u32"), Map.entry("System.Int64", "p:i64"), Map.entry("System.UInt64", "p:u64"),
        Map.entry("System.Single", "p:f32"), Map.entry("System.Double", "p:f64"), Map.entry("System.Char", "p:char"),
        Map.entry("System.IntPtr", "p:ptr"), Map.entry("System.String", "r:String"), Map.entry("System.Object", "obj"));

    String keyFromTypeName(String n) {
        if (SYS.containsKey(n)) return SYS.get(n);
        if (n.endsWith("[]")) return "a:" + keyFromTypeName(n.substring(0, n.length() - 2));
        String c = typeByFullName.get(n);
        if (c == null) return "obj";
        String kind = types.get(c).get("kind").getAsString();
        return switch (kind) { case "enum" -> "e:" + c; case "struct" -> "v:" + c; case "interface" -> "obj"; default -> "r:" + c; };
    }

    static String fieldName(String n) {
        Matcher m = Pattern.compile("^<(.+)>k__BackingField$").matcher(n);
        if (m.matches()) return sanitize(m.group(1));
        return sanitize(n);
    }

    static String sanitize(String s) {
        StringBuilder b = new StringBuilder();
        for (char ch : s.toCharArray()) b.append(Character.isLetterOrDigit(ch) && ch < 128 || ch == '_' ? ch : '_');
        String o = b.toString().replaceAll("_{3,}", "__").replaceAll("^_+|_+$", "");
        if (o.isEmpty()) o = "_";
        if (Character.isDigit(o.charAt(0))) o = "_" + o;
        return o;
    }

    // ---------------------------------------------------------------------------------------
    // metadata slots

    int labelSlots(JsonArray slots, SymbolTable st) {
        int n = 0;
        for (JsonElement e : slots) {
            JsonObject s = e.getAsJsonObject();
            if (!s.has("name")) continue;
            String kind = s.get("kind").getAsString();
            String name = s.get("name").getAsString();
            Address a = toAddr(imageBase + s.get("va").getAsLong());
            String label;
            DataType type;
            switch (kind) {
                case "TypeInfo": {
                    String c = typeByFullName.get(name);
                    label = sanitize(shortType(name)) + "_TypeInfo";
                    DataType k = classStruct;
                    if (c != null && (vtables.containsKey(name) || statics.containsKey(name))) k = classOf(c, name);
                    type = ptr(k);
                    break;
                }
                case "MethodDef": case "MethodRef":
                    label = "Method_" + sanitize(shortType(name));
                    type = ptr(methodInfo);
                    break;
                case "StringLiteral":
                    label = "StringLiteral_" + sanitize(name.length() > 48 ? name.substring(0, 48) : name);
                    type = dt("r:String");
                    break;
                case "FieldInfo":
                    label = "Field_" + sanitize(shortType(name));
                    type = ptr(null);
                    break;
                default:
                    label = sanitize(kind + "_" + shortType(name));
                    type = ptr(null);
            }
            if (label.length() > 160) label = label.substring(0, 160);
            try {
                clearListing(a, a.add(7));
                createData(a, type);
                st.createLabel(a, label, SourceType.IMPORTED).setPrimary();
                if (kind.equals("StringLiteral")) setEOLComment(a, "\"" + name + "\"");
                n++;
            } catch (Exception ex) { }
        }
        return n;
    }

    // "System.Collections.Generic.List<Polytopia.Data.TileData>.get_Item" -> "List<TileData>.get_Item"
    Set<String> namespaces = null;

    String shortType(String n) {
        if (namespaces == null) {
            namespaces = new HashSet<>();
            for (String full : typeByFullName.keySet()) {
                if (full.contains("<") || full.contains("`")) continue;
                String[] parts = full.split("\\.");
                StringBuilder pre = new StringBuilder();
                for (int i = 0; i < parts.length - 1; i++) {
                    if (pre.length() > 0) pre.append('.');
                    pre.append(parts[i]);
                    if (typeByFullName.containsKey(pre.toString())) break;
                    namespaces.add(pre.toString());
                }
            }
        }
        Matcher m = Pattern.compile("[A-Za-z_][A-Za-z0-9_`]*(?:\\.[A-Za-z_<][A-Za-z0-9_`>|]*)*").matcher(n);
        StringBuilder out = new StringBuilder();
        int last = 0;
        while (m.find()) {
            String tok = m.group();
            String best = "";
            for (int i = tok.indexOf('.'); i > 0; i = tok.indexOf('.', i + 1))
                if (namespaces.contains(tok.substring(0, i))) best = tok.substring(0, i + 1);
            out.append(n, last, m.start()).append(tok.substring(best.length()));
            last = m.end();
        }
        return out.append(n.substring(last)).toString();
    }

    // ---------------------------------------------------------------------------------------
    // functions

    Set<Long> typed = new HashSet<>();

    Function makeFunction(JsonObject m) {
        Address a = toAddr(imageBase + m.get("rva").getAsLong());
        typed.add(a.getOffset());
        String label = m.get("label").getAsString();
        Function f = getFunctionAt(a);
        try {
            // The PE loader leaves one-byte function stubs at .pdata entries without decoding
            // them, so always disassemble and recompute the body.
            // Cpp2IL knows each method's exact length; following control flow instead would pull
            // tail-called methods into the body.
            if (getInstructionAt(a) == null) disassemble(a);
            long len = m.get("len").getAsLong();
            if (len > 0) {
                AddressSet body = new AddressSet(a, a.add(len - 1));
                Listing listing = currentProgram.getListing();
                for (Function g : listing.getFunctions(body, true))
                    if (!g.getEntryPoint().equals(a)) listing.removeFunction(g.getEntryPoint());
                if (f == null) f = listing.createFunction(label, a, body, SourceType.IMPORTED);
                else f.setBody(body);
            } else {
                if (f == null) f = createFunction(a, label);
                if (f != null && f.getBody().getNumAddresses() <= 1) f.setBody(CreateFunctionCmd.getFunctionBody(currentProgram, a));
            }
            if (f == null) return null;
            if (f.getName().startsWith("FUN_")) f.setName(label, SourceType.IMPORTED);
            List<Variable> params = new ArrayList<>();
            Set<String> used = new HashSet<>();
            if (!m.get("this").isJsonNull()) { params.add(new ParameterImpl("__this", paramType(m.get("this").getAsString()), currentProgram)); used.add("__this"); }
            for (JsonElement pe : m.getAsJsonArray("params")) {
                JsonArray p = pe.getAsJsonArray();
                String n = sanitize(p.get(0).getAsString());
                while (!used.add(n)) n = n + "_";
                params.add(new ParameterImpl(n, paramType(p.get(1).getAsString()), currentProgram));
            }
            String mn = "method";
            while (!used.add(mn)) mn = "_" + mn;
            params.add(new ParameterImpl(mn, ptr(methodInfo), currentProgram));
            ReturnParameterImpl ret = new ReturnParameterImpl(dt(m.get("ret").getAsString()), currentProgram);
            f.updateFunction("__fastcall", ret, params, FunctionUpdateType.DYNAMIC_STORAGE_ALL_PARAMS, true, SourceType.IMPORTED);
            setPlateComment(a, m.get("type").getAsString() + ": " + m.get("cs").getAsString());
        } catch (Exception ex) {
            println("signature failed " + label + ": " + ex);
        }
        return f;
    }

    DataType paramType(String key) {
        DataType d = dt(key);
        if (key.startsWith("v:")) {
            int n = d.getLength();
            if (n != 1 && n != 2 && n != 4 && n != 8) return ptr(d);   // MSVC x64 passes these by reference
        }
        return d;
    }
}
