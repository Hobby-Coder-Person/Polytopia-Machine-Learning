# Decompiled game logic

Polysharp.Core's parity work used to read the engine one method at a time:
capstone disassembly (`tools/probes/decode_method.py`) and behavioural probes.
`tools/decompile/` now decompiles the whole game-logic assembly into readable C,
one file per class, with the game's own names, field layouts, enum values and
signatures, and maps each Core function to the engine methods it ports.

```bash
python tools/decompile/run.py --ghidra <ghidra install dir>
python tools/decompile/lookup.py --core Combat.DefenceBonus
```

The output goes to `decompiled/`. It is derived from the game binary, so like
`gamedata/` and `dumps/` it is never committed. Rebuild it after a game update.

## Requirements

All local; the scripts download nothing.

- **Cpp2IL 2022.1** (pre-release 21 or later; earlier builds don't read
  metadata v39). MelonLoader ships one in the game folder
  (`MelonLoader/Dependencies/Il2CppAssemblyGenerator/Cpp2IL/Cpp2IL.exe`),
  and `run.py` uses it if present. Otherwise pass `--cpp2il` or set `CPP2IL`.
  Il2CppDumper does not work: this Unity 6.3 build uses IL2CPP metadata
  version 39.
- **Ghidra** 11.3 or later (tested with 12.1.4) on JDK 21: `--ghidra` or
  `GHIDRA_INSTALL_DIR`.
- The .NET 9 SDK and Python, as for the rest of the project. Step 3 boots the
  engine headless through `polyheadless`.

A full run of GameLogicAssembly from scratch takes under a minute and a half
(Cpp2IL about 20 s, Ghidra about a minute); adding PolytopiaBackendBase makes it
about two and a half. Each step is cached against the game
binary; `--force` redoes them all. `--assemblies GameLogicAssembly,PolytopiaBackendBase`
adds assemblies. `--only BattleHelpers__,UnitDataExtensions__` decompiles just those
methods (labels are `Class__Method`) for a quick test.

## Output

| Path | Contents |
|---|---|
| `decompiled/GameLogicAssembly/<Namespace>/<Class>.c` | The class layout as a comment (fields with offsets, vtable slots, static fields), then every method: C# signature, RVA, size and decompiled body. Nested and compiler-generated types (`<>c`, `DisplayClass`, iterators) follow their outer class. Types without a namespace are in `_global/`. |
| `decompiled/GameLogicAssembly/enums.cs` | Every enum with its values, in decimal and hex |
| `decompiled/methods.tsv` | RVA, class, method, file and line of every body |
| `decompiled/_work/` | Intermediate files: Cpp2IL stubs, `index.json`, `metadata.json`, the Ghidra project and logs |

For build 2.17.3.16375 (game version 123), GameLogicAssembly gives 302 class
files and 2,374 distinct method bodies (3,000 methods, some sharing machine
code), with no decompiler failures.

## How it works

1. **Cpp2IL** (`--use-processor attributeinjector --output-as dll_empty`)
   writes stub assemblies whose methods carry `[Address(RVA, Length)]` and
   whose fields carry `[FieldOffset]`. Cpp2IL's IL recovery produces only
   `throw null` bodies for this build, so the bodies come from Ghidra.
2. **`Il2CppIndex`** (C#, System.Reflection.Metadata) turns those stubs into
   `index.json`: every type's layout including inherited fields, enum values,
   and every method's RVA, length, C label and typed parameters. Generic
   instances such as `List<TileData>` get their own layouts, laid out as IL2CPP
   does.
3. **`resolve_metadata.py`** boots the installed runtime and works out what
   the code's global slots refer to. Each method starts with
   `lea rcx,[slot]; call il2cpp_codegen_initialize_runtime_metadata` for the
   types, methods and strings it uses. The script makes the same calls, then
   reads what each slot points at: 457 types, 909 methods, 711 string
   literals. It also:
   - instantiates each class once to read its vtable (IL2CPP builds vtables on
     first use);
   - reads static field offsets and the `Il2CppClass` offsets (`vtable` at
     0x138, `static_fields` at 0xB8);
   - names inlined generic copies from the `MethodInfo` their call sites pass;
   - keeps a table of eleven IL2CPP codegen helpers in this build (object
     and array allocation, null and bounds throws, class init, interface
     dispatch), besides the metadata initialiser it finds itself. Each helper is kept only if the code still calls it often
     enough, so a game update cannot silently mislabel them.
4. **`ghidra/PolyDecompile.java`** runs headless without auto-analysis. It:
   - creates the data types: object structs, value types, enums, `T[]` arrays,
     and per-class `_c` structs with named vtable slots;
   - labels all 86,191 methods of every assembly, the slots and the helpers;
   - creates the target functions with their exact Cpp2IL lengths and applies
     the IL2CPP signatures (`this`, the parameters, then
     `const MethodInfo* method`) to them and to their direct callees;
   - marks tail jumps as calls;
   - decompiles everything in parallel.
5. **`organize.py`** lays the result out per class.

## Reading the output

```c
int UnitDataExtensions__GetDefenceBonus(UnitState *unit,GameState *gameState,MethodInfo *method)
  ...
  if (gameState->Version < 0x73) {                 // 115
      bVar2 = UnitState__HasEffect(unit,Poisoned,(MethodInfo *)0x0);
  ...
            bVar2 = TileData__HasImprovement(__this,City,(MethodInfo *)0x0);
  ...
                  bVar2 = ImprovementDataExtensions__HasReward(__this->improvement,CityWall,(MethodInfo *)0x0);
                  uVar5 = 0xf;
                  if (bVar2) uVar5 = 0x28;
```

| You see | It means |
|---|---|
| `Class__Method`, `Class__Method_3` | A method; the suffix is the parameter count when overloads share a name (a further `_2` separates same-count overloads) |
| `__this`, `MethodInfo *method` | The receiver, and IL2CPP's hidden last argument. Callers pass `0` for ordinary calls; generic shared code receives the real `MethodInfo`. |
| `Version < 0x73` | Constants are hex: `0x73` is 115 |
| `Execute` → `ExecuteDefault` / `ExecuteV120` / … | **Version dispatch.** `ExecuteVnnn` is the behaviour for games of version *nnn* and below, and `ExecuteDefault` is the current one. `AttackCommand.Execute` sends `< 60` to V59, `< 80` to V79, `80` to V80, `< 105` to V104, `< 121` to V120, and newer games to `Default`. Version 123 games run `Default` unless a method's own thresholds say otherwise, so read the dispatcher first. |
| `X_TypeInfo` | Class `X` (allocation, casts, statics: `X_TypeInfo->static_fields->field`) |
| `Method_List_TileData__GetEnumerator` | The `MethodInfo` passed to a generic method |
| `StringLiteral_Invalid_attack_target` | A string constant, its name cut at 48 characters (full text in `_work/metadata.json`) |
| `if (s_Il2CppMethodInitialized_… == false) { il2cpp_codegen_initialize_runtime_metadata(…); … }` | IL2CPP's lazy metadata setup. Skip it. |
| `ThrowNullReferenceException()`, `ThrowIndexOutOfRangeException()` | The null and bounds checks C# inserts implicitly. Not game rules. |
| `(*obj->klass->vtable.Execute.methodPtr)(obj, …)` | A virtual call: `obj.Execute(…)` |
| `il2cpp_codegen_object_new(X_TypeInfo)` then `X___ctor_n(…)` | `new X(…)` |
| `__return_storage_ptr__` | Struct return (for example `BattleResults`) through a caller buffer |
| `object`, `System_Collections_Generic_List_Add_inline` | Shared generic code: one body serves every reference-type instantiation, so the element type is unknown. The `Method_…` argument names the real instantiation. |
| `Tentacles`, `Splash`, `City` | Enum members, where the parameter or field has an enum type (values in `enums.cs`) |

Inside shared generic code, element accesses show as offsets on an `object`.
`foreach (var tile in tiles)` over a `List<TileData>` reads `current + 0x60`,
which is `TileData.unit` according to the layout header of `TileData.c`. Keep
the layout header of the relevant class open next to such loops.

## Parity workflow

1. A divergence names a mechanic: an action type in `fuzz_regress.py`'s
   output, or a Core function in a stack trace. For a forward divergence,
   `python tools/forward_cases.py RUN COMMAND --fields` lists the actions Core
   generated next to the ones the engine ran; the first difference usually
   names the engine method to read.
2. `python tools/decompile/lookup.py --core <Core function>` prints the engine
   methods it ports, with their bodies. `lookup.py <Class.Method>` or
   `lookup.py "MoveAction.Execute*"` goes the other way; each body is followed
   by the Core functions that port it.
3. Read the dispatcher, then the branch that version 123 runs, then the
   callees. `decompiled/methods.tsv` gives file and line for any method.
4. Port, then run `python tools/core_regression.py` as usual.
5. When a Core function starts porting a new engine method, add it to
   `tools/decompile/core_map.json`. `lookup.py --check` reports entries whose
   Core function or engine method no longer exists. Run it after a game update
   or a Core refactor.

`lookup.py --list [area]` prints the map: about 130 entries covering combat,
movement and pathfinding, bridges, routes, economy, diplomacy, resources,
randomness, every action and command Core executes, and the forward simulator.

## Limits

- Inlining: the compiler inlined many small methods into their callers, so a
  rule can appear in several bodies. `methods.tsv` lists only methods with
  their own code.
- Generic shared code loses element types (see above). Generic method
  arguments are not shown.
- About 600 call sites (73 targets) remain anonymous: shared generic code
  reached without a `MethodInfo` argument, such as `List.AddWithResize`.
- 82 data references remain unnamed, mostly runtime-owned globals.
- The helper table in `resolve_metadata.py` is specific to this build.
  After an update, the script warns about helpers it no longer finds; find
  their new addresses from their call sites (see the table's comment).
- Ghidra types local variables from data flow. Where IL2CPP reuses a register,
  a local can show a misleading type (for example a damage value typed
  `UnitData *`). The arithmetic is still right.
