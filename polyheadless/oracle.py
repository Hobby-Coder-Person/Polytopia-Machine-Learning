"""
polyheadless.oracle -- action-level ground truth from the live Polytopia engine.

The retail engine expands each Command into a LIFO stack of ActionBase objects.
`ActionManagerUtils.SimulateAction(state)` executes exactly one of them, so we
can drive the authoritative timeline one action at a time and snapshot the world
after each. Verified byte-identical to `ActionManager.ExecuteCommand` once the
CommandStack bookkeeping is replayed (see tools/probes/probe_fixup.py).

Unlike a replay log scraped from a running client, this emits:
  * every intermediate state, not just per-command snapshots
  * the real RNG outcomes (ruins reward, city reward, battle rolls) read off the
    action objects themselves instead of deduced by diffing snapshots
  * unscrubbed unit types / ids / health
  * any game version the engine still supports, not just the installed one
"""
import ctypes as C

from .game import Engine, GL, NATURE_PLAYER_ID, _arr_ptr
from .runtime import (Obj, Class, Il2CppError, i32, u8, u16, u32, enum, out,
                      ret_i32, ret_u8, ret_u16, ret_u32, ret_bool, ret_obj,
                      ARRAY_DATA_OFFSET)

PRIM = {
    "System.Boolean": (C.c_uint8, bool), "System.Byte": (C.c_uint8, int),
    "System.SByte": (C.c_int8, int), "System.Int16": (C.c_int16, int),
    "System.UInt16": (C.c_uint16, int), "System.Int32": (C.c_int32, int),
    "System.UInt32": (C.c_uint32, int), "System.Int64": (C.c_int64, int),
    "System.UInt64": (C.c_uint64, int), "System.Single": (C.c_float, float),
    "System.Double": (C.c_double, float), "System.Char": (C.c_uint16, int),
}
F_STATIC = 0x0010


class Oracle:
    """Wraps an Engine with reflection helpers and action-level stepping."""

    def __init__(self, eng=None):
        self.eng = eng or Engine._inst or Engine()
        rt = self.rt = self.eng.rt
        self.AMU = rt.cls(GL, "", "ActionManagerUtils")
        self.ImprovementState = rt.cls(GL, "", "ImprovementState")
        self.ResourceState = rt.cls(GL, "", "ResourceState")
        self.WorldCoordinates = rt.cls(GL, "", "WorldCoordinates")

        self.IOFF = self._offsets(self.ImprovementState, (
            "type", "owner", "founder", "level", "founded", "xp", "population",
            "production", "baseScore", "borderSize", "upgrade",
            "connectedToCapitalOfPlayer"))
        self.ROFF = self._offsets(self.ResourceState, ("type",))
        self.TOFF = self.eng.TOFF
        self.UOFF = self.eng.UOFF
        self.POFF = self._offsets(self.eng.PlayerState, (
            "<Id>k__BackingField", "currency", "score", "cities", "kills",
            "casualities", "tribe", "resignedTurn", "killedTurn", "color",
            "<AutoPlay>k__BackingField", "startTile", "endScore", "wipeOuts",
            "killerId", "knownPlayers", "builtUniqueImprovements", "relations", "handicap"))
        self.DROFF = self._offsets(rt.cls(GL, "", "DiplomacyRelation"), (
            "State", "LastAttackTurn", "EmbassyLevel", "LastPeaceBrokenTurn",
            "FirstMeet", "EmbassyBuildTurn", "PreviousAttackTurn"))
        self._relation_layout = None
        # schema v2: internal state the rules depend on but v1 did not record
        for n in ("explorers", "effects", "hadRoute"):
            self.TOFF.setdefault(
                n, rt.field_get_offset(self.eng.TileData.field(n)))
        self.UOFF2 = self._offsets(self.eng.UnitState, (
            "home", "passengerUnit", "effects", "previousTurnEndCoordinates",
            "leader", "follower", "isTemporaryExplorerUnit"))
        self.IOFF2 = self._offsets(self.ImprovementState, ("rewards", "effects"))
        self._field_cache = {}
        # explored_by / tile_effects are read straight out of List<T> memory
        # (see _raw_list), so they are cheap enough to record by default.
        self.include_lists = True

    @staticmethod
    def _raw_list(lst_ptr, ctype):
        """List<T> of a blittable T read from memory: _items @0x10, _size @0x18.

        Verified against managed get_Item on every tile (probe_list.py)."""
        if not lst_ptr:
            return []
        size = C.c_int32.from_address(lst_ptr + 0x18).value
        if size <= 0:
            return []
        items = C.c_void_p.from_address(lst_ptr + 0x10).value
        return list((ctype * size).from_address(items + ARRAY_DATA_OFFSET))

    def _offsets(self, cls, names):
        return {n: self.rt.field_get_offset(cls.field(n)) for n in names}

    # ---- generic reflection -------------------------------------------
    @staticmethod
    def clean_name(name):
        """'<PlayerId>k__BackingField' -> 'PlayerId'."""
        if name.startswith("<") and ">k__BackingField" in name:
            return name[1:name.index(">")]
        return name

    def _fields_of(self, cls_ptr):
        """[(name, offset, kind, ctype)] for instance fields, incl. inherited.

        il2cpp_class_get_fields only yields a class's OWN fields, so a
        CaptureCommand would lose CommandBase.PlayerId entirely. Walk parents.
        """
        if cls_ptr in self._field_cache:
            return self._field_cache[cls_ptr]
        rt = self.rt
        res, seen = [], set()
        chain, k = [], cls_ptr
        while k:
            chain.append(k)
            k = rt.class_get_parent(k)
        for kptr in reversed(chain):          # base fields first
            res.extend(self._own_fields(kptr, seen))
        self._field_cache[cls_ptr] = res
        return res

    def _own_fields(self, cls_ptr, seen):
        rt = self.rt
        it, res = C.c_void_p(0), []
        while True:
            f = rt.class_get_fields(cls_ptr, C.byref(it))
            if not f:
                break
            if rt.field_get_flags(f) & F_STATIC:
                continue
            name = self.clean_name(rt.field_get_name(f).decode())
            if name in seen:
                continue
            seen.add(name)
            off = rt.field_get_offset(f)
            ftype = rt.field_get_type(f)
            tname = rt.type_get_name(ftype).decode()
            if tname in PRIM:
                res.append((name, off, "prim", PRIM[tname]))
            elif tname.endswith("WorldCoordinates"):
                res.append((name, off, "coords", None))
            elif tname == "System.String":
                res.append((name, off, "string", None))
            elif tname.startswith("System.Collections.Generic.List<"):
                # MoveAction.Path is List<WorldCoordinates> and carries the
                # actual route; without it a port cannot reproduce the move.
                res.append((name, off, "list", tname))
            else:
                try:
                    k = rt.class_of_type(ftype)
                    if rt.class_is_enum(k.ptr):
                        # emit the symbolic name too: the port's data tables are
                        # keyed by name ('warrior'), not by the numeric value
                        res.append((name, off, "enum", self._enum_names(k)))
                        continue
                except Il2CppError:
                    pass
                res.append((name, off, "ref", tname))
        return res

    def _enum_names(self, cls):
        key = cls.ptr
        cache = getattr(self, "_enum_cache", None)
        if cache is None:
            cache = self._enum_cache = {}
        if key not in cache:
            try:
                cache[key] = {v: n for n, v in self.rt.enum_values(cls).items()}
            except Exception:
                cache[key] = {}
        return cache[key]

    def read_list(self, ptr, limit=512):
        """List<T> -> [int] or [{'x':..,'y':..}], best effort."""
        if not ptr:
            return None
        rt = self.rt
        lst = Obj(rt, ptr)
        try:
            n = min(ret_i32(rt, lst.call("get_Count")), limit)
        except Il2CppError:
            return None
        out_items = []
        for k in range(n):
            box = ret_obj(rt, lst.call("get_Item", i32(k)))
            if box is None:
                out_items.append(None)
                continue
            data = rt.object_unbox(box.ptr)
            cname = box.cls.name
            if cname.endswith("WorldCoordinates"):
                out_items.append({"x": C.c_int32.from_address(data).value,
                                  "y": C.c_int32.from_address(data + 4).value})
            elif rt.class_is_enum(box.cls.ptr) or cname.startswith("System.Int"):
                out_items.append(C.c_int32.from_address(data).value)
            elif cname == "System.Byte":
                out_items.append(C.c_uint8.from_address(data).value)
            else:
                out_items.append({"__type__": cname})
        return out_items

    def reflect(self, obj, include_refs=False):
        """Managed object -> JSON-safe dict of its instance fields."""
        rt = self.rt
        res = {}
        for name, off, kind, extra in self._fields_of(obj.cls.ptr):
            addr = obj.ptr + off
            if kind == "prim":
                ctype, conv = extra
                res[name] = conv(ctype.from_address(addr).value)
            elif kind == "enum":
                v = C.c_int32.from_address(addr).value
                if extra:
                    res[name] = extra.get(v, v)
                    res[name + "_Native"] = v
                else:
                    res[name] = v
            elif kind == "coords":
                res[name] = {"x": C.c_int32.from_address(addr).value,
                             "y": C.c_int32.from_address(addr + 4).value}
            elif kind == "string":
                p = C.c_void_p.from_address(addr).value
                res[name] = rt.to_str(p) if p else None
            elif kind == "list":
                res[name] = self.read_list(C.c_void_p.from_address(addr).value)
            elif include_refs:
                p = C.c_void_p.from_address(addr).value
                res[name] = {"__type__": extra, "__null__": not p}
        return res

    # ---- snapshots -----------------------------------------------------
    def _byte_list(self, lst_ptr):
        if not lst_ptr:
            return []
        lst = Obj(self.rt, lst_ptr)
        n = ret_i32(self.rt, lst.call("get_Count"))
        return [ret_u8(self.rt, lst.call("get_Item", i32(k))) for k in range(n)]

    def _int_list(self, lst_ptr):
        if not lst_ptr:
            return []
        lst = Obj(self.rt, lst_ptr)
        n = ret_i32(self.rt, lst.call("get_Count"))
        return [ret_i32(self.rt, lst.call("get_Item", i32(k))) for k in range(n)]

    def tile_dict(self, t, w):
        """One tile in the replay-log schema (unscrubbed)."""
        T, I, U = self.TOFF, self.IOFF, self.UOFF
        g8 = lambda o: C.c_uint8.from_address(t + o).value
        g32 = lambda o: C.c_int32.from_address(t + o).value
        d = {
            "x": g32(T["coordinates"]), "y": g32(T["coordinates"] + 4),
            "terrain": g32(T["terrain"]), "climate": g32(T["climate"]),
            "altitude": g32(T["altitude"]), "owner": g8(T["owner"]),
            "road": bool(g8(T["hasRoad"])), "water_route": bool(g8(T["hasRoute"])),
        }
        d["had_route"] = bool(g8(T["hadRoute"]))
        if self.include_lists:
            d["explored_by"] = self._raw_list(
                C.c_void_p.from_address(t + T["explorers"]).value, C.c_uint8)
            d["tile_effects"] = self._raw_list(
                C.c_void_p.from_address(t + T["effects"]).value, C.c_int32)
        cap = g8(T["capitalOf"])
        d["capital_of"] = cap if cap else None
        rc = T["rulingCityCoordinates"]
        rx, ry = g32(rc), g32(rc + 4)
        d["ruling_city"] = {"x": rx, "y": ry} if (rx >= 0 and ry >= 0) else None

        res = C.c_void_p.from_address(t + T["resource"]).value
        d["resource"] = (C.c_int32.from_address(res + self.ROFF["type"]).value
                         if res else None)

        imp = C.c_void_p.from_address(t + T["improvement"]).value
        if imp:
            gi32 = lambda o: C.c_int32.from_address(imp + o).value
            gi16 = lambda o: C.c_uint16.from_address(imp + o).value
            gi8 = lambda o: C.c_uint8.from_address(imp + o).value
            d["improvement_details"] = {
                "type": gi32(I["type"]), "level": gi16(I["level"]),
                "growth": C.c_int16.from_address(imp + I["population"]).value,
                "xp": C.c_int16.from_address(imp + I["xp"]).value,
                "production": gi16(I["production"]),
                "base_score": gi16(I["baseScore"]),
                "border_size": gi16(I["borderSize"]),
                "founded_turn": gi16(I["founded"]),
                "founder": gi8(I["founder"]), "owner": gi8(I["owner"]),
                "upgrade": gi16(I["upgrade"]),
                "connected_to_capital_of_player":
                    gi8(I["connectedToCapitalOfPlayer"]),
                "rewards": self._raw_list(C.c_void_p.from_address(
                    imp + self.IOFF2["rewards"]).value, C.c_int32),
                "effects": self._raw_list(C.c_void_p.from_address(
                    imp + self.IOFF2["effects"]).value, C.c_int32),
            }

        u = C.c_void_p.from_address(t + T["<unit>k__BackingField"]).value
        if u:
            d["unit_details"] = self.unit_dict(u)
        return d

    def unit_dict(self, u, depth=0):
        """One UnitState, including the v2 internals (home, passenger, effects).

        A carrier's passengerUnit is a full UnitState living inside the carrier;
        it is recorded recursively so embark/disembark can be replayed exactly."""
        U, U2 = self.UOFF, self.UOFF2
        gu8 = lambda o: C.c_uint8.from_address(u + o).value
        gu16 = lambda o: C.c_uint16.from_address(u + o).value
        gu32 = lambda o: C.c_uint32.from_address(u + o).value
        gxy = lambda o: {"x": C.c_int32.from_address(u + o).value,
                         "y": C.c_int32.from_address(u + o + 4).value}
        d = {
            "unit_id_native": gu32(U["id"]), "owner": gu8(U["owner"]),
            "unit_type": C.c_int32.from_address(u + U["type"]).value,
            "hp": gu16(U["health"]),
            "promotion_level": gu16(U["promotionLevel"]),
            "is_veteran": gu16(U["promotionLevel"]) > 0,
            "xp": gu16(U["xp"]),
            "moved": bool(gu8(U["moved"])),
            "attacked": bool(gu8(U["attacked"])),
            "created_turn": gu16(U["createdTurn"]),
            "x": C.c_int32.from_address(u + U["coordinates"]).value,
            "y": C.c_int32.from_address(u + U["coordinates"] + 4).value,
            "home": gxy(U2["home"]),
            "prev_end": gxy(U2["previousTurnEndCoordinates"]),
            "leader": gu32(U2["leader"]), "follower": gu32(U2["follower"]),
            "temp_explorer": bool(gu8(U2["isTemporaryExplorerUnit"])),
            "effects": self._raw_list(
                C.c_void_p.from_address(u + U2["effects"]).value, C.c_int32),
        }
        pu = C.c_void_p.from_address(u + U2["passengerUnit"]).value
        d["passenger"] = self.unit_dict(pu, depth + 1) if pu and depth < 2 else None
        if getattr(self,"include_scheduler",False) or getattr(self,"include_direction",False):
            d["direction"]=C.c_int32.from_address(u+0x58).value
        return d

    # ---- fast change detection -----------------------------------------
    # Object sizes from the runtime API dump (instance fields start at 0x10).
    _TILE_END, _UNIT_END, _IMP_END = 0x98, 0x78, 0x40

    def _list_raw(self, lst_ptr, elsize):
        """Raw bytes of a List<T>'s live items (size prefix included)."""
        if not lst_ptr:
            return b"-"
        size = C.c_int32.from_address(lst_ptr + 0x18).value
        if size <= 0:
            return b"0"
        items = C.c_void_p.from_address(lst_ptr + 0x10).value
        return C.string_at(items + ARRAY_DATA_OFFSET, size * elsize)

    def _unit_key(self, u, depth=0):
        ub = C.string_at(u + 0x10, self._UNIT_END - 0x10)
        eff = self._list_raw(C.c_void_p.from_address(u + self.UOFF2["effects"]).value, 4)
        pu = C.c_void_p.from_address(u + self.UOFF2["passengerUnit"]).value
        pk = self._unit_key(pu, depth + 1) if pu and depth < 2 else b""
        return ub + eff + pk

    def tile_key(self, t):
        """Bytes that change whenever anything tile_dict reports could change.

        Covers the TileData fields, its unit (with effects and passenger), its
        improvement (with rewards/effects), resource type and the explorer and
        effect lists. Pointer identity is part of the key, so a replaced object
        also counts as a change; the decoded dict is still compared before a
        tile is reported, so benign byte churn produces no delta."""
        T = self.TOFF
        parts = [C.string_at(t + 0x10, self._TILE_END - 0x10)]
        u = C.c_void_p.from_address(t + T["<unit>k__BackingField"]).value
        if u:
            parts.append(self._unit_key(u))
        imp = C.c_void_p.from_address(t + T["improvement"]).value
        if imp:
            parts.append(C.string_at(imp + 0x10, self._IMP_END - 0x10))
            parts.append(self._list_raw(C.c_void_p.from_address(imp + self.IOFF2["rewards"]).value, 4))
            parts.append(self._list_raw(C.c_void_p.from_address(imp + self.IOFF2["effects"]).value, 4))
        res = C.c_void_p.from_address(t + T["resource"]).value
        if res:
            parts.append(C.string_at(res + self.ROFF["type"], 4))
        parts.append(self._list_raw(C.c_void_p.from_address(t + T["explorers"]).value, 1))
        parts.append(self._list_raw(C.c_void_p.from_address(t + T["effects"]).value, 4))
        return b"|".join(parts)

    def _tile_ptrs(self, match):
        rt = self.rt
        mp = ret_obj(rt, match.state.call("get_Map"))
        w = ret_i32(rt, mp.call("get_Width"))
        arr = ret_obj(rt, mp.call("get_Tiles"))
        n = rt.array_length(arr.ptr)
        p = _arr_ptr(rt, arr)
        return [p[k] for k in range(n)], w

    def prime_tiles(self, match, grid):
        """Seed the change-detection cache from a full snapshot's map_grid."""
        ptrs, _ = self._tile_ptrs(match)
        self._tile_cache = [(self.tile_key(ptrs[k]), grid[k]) for k in range(len(ptrs))]

    def changed_tiles(self, match):
        """Tile dicts that differ from the last call (or prime_tiles)."""
        ptrs, w = self._tile_ptrs(match)
        out_ = []
        cache = self._tile_cache
        for k, t in enumerate(ptrs):
            key = self.tile_key(t)
            if key == cache[k][0]:
                continue
            d = self.tile_dict(t, w)
            if d != cache[k][1]:
                out_.append(d)
            cache[k] = (key, d)
        return out_

    def meta(self, match):
        """Turn/active player/phase/CurrentUnitId plus all player records."""
        rt = self.rt
        players = [self.player_dict(pl) for pl in match.players()
                   if match.player_id(pl) != NATURE_PLAYER_ID]
        return {
            "turn": int(match.turn),
            "active_player_id": match.player_id(match.current_player()),
            "phase": match.phase,
            "current_unit_id": ret_u32(rt, match.state.call("get_CurrentUnitId")),
            "players": players,
        }

    def relations_dict(self, player):
        """Dictionary<byte, DiplomacyRelation>, with reflected generic layout.

        Entry offsets include the boxed value header; array elements omit it.
        HashCode < 0 marks deleted entries in this runtime's Dictionary.
        """
        dictionary = player.get_obj("relations")
        if not dictionary:
            return {}
        if self._relation_layout is None:
            cls = dictionary.cls
            entries_field = cls.field("_entries")
            ty = ret_obj(self.rt, self.rt.type_get_object(self.rt.field_get_type(entries_field)))
            entry_ty = ret_obj(self.rt, ty.call("GetElementType"))
            entry_cls = Class(self.rt, self.rt.class_from_system_type(entry_ty.ptr))
            self._relation_layout = (
                self.rt.field_get_offset(entries_field),
                self.rt.field_get_offset(cls.field("_count")),
                self.rt.class_instance_size(entry_cls.ptr) - 16,
                {name: self.rt.field_get_offset(entry_cls.field(name)) - 16
                 for name in ("hashCode", "key", "value")})
        entries_offset, count_offset, stride, offsets = self._relation_layout
        entries = C.c_void_p.from_address(dictionary.ptr + entries_offset).value
        count = C.c_int32.from_address(dictionary.ptr + count_offset).value
        result = {}
        for index in range(count):
            entry = entries + ARRAY_DATA_OFFSET + index * stride
            if C.c_int32.from_address(entry + offsets["hashCode"]).value < 0:
                continue
            relation = C.c_void_p.from_address(entry + offsets["value"]).value
            if relation:
                key = C.c_uint8.from_address(entry + offsets["key"]).value
                result[str(key)] = {name: C.c_int32.from_address(relation + offset).value
                                    for name, offset in self.DROFF.items()}
        return result

    def player_dict(self, p):
        rt, P = self.rt, self.POFF
        pid = C.c_uint8.from_address(p.ptr + P["<Id>k__BackingField"]).value
        st = P["startTile"]
        return {
            "id": pid,
            "relations": self.relations_dict(p),
            "stars": C.c_int32.from_address(p.ptr + P["currency"]).value,
            "score": C.c_uint32.from_address(p.ptr + P["score"]).value,
            "tribe_id": C.c_int32.from_address(p.ptr + P["tribe"]).value,
            "handicap": C.c_int32.from_address(p.ptr + P["handicap"]).value,
            "cities": C.c_int32.from_address(p.ptr + P["cities"]).value,
            "kills": C.c_uint32.from_address(p.ptr + P["kills"]).value,
            "casualties": C.c_uint32.from_address(p.ptr + P["casualities"]).value,
            "resigned_turn": C.c_int32.from_address(p.ptr + P["resignedTurn"]).value,
            "killed_turn": C.c_uint32.from_address(p.ptr + P["killedTurn"]).value,
            "auto_play": bool(C.c_uint8.from_address(
                p.ptr + P["<AutoPlay>k__BackingField"]).value),
            "start_pos": {"x": C.c_int32.from_address(p.ptr + st).value,
                          "y": C.c_int32.from_address(p.ptr + st + 4).value},
            "unlocked_technologies": self._raw_list(
                p.get("availableTech", C.c_void_p), C.c_int32),
            "end_score": C.c_uint32.from_address(p.ptr + P["endScore"]).value,
            "wipe_outs": C.c_uint32.from_address(p.ptr + P["wipeOuts"]).value,
            "killer_id": C.c_uint8.from_address(p.ptr + P["killerId"]).value,
            "known_players": self._raw_list(C.c_void_p.from_address(
                p.ptr + P["knownPlayers"]).value, C.c_uint8),
            "built_unique_improvements": self._raw_list(C.c_void_p.from_address(
                p.ptr + P["builtUniqueImprovements"]).value, C.c_int32),
        }

    def snapshot(self, match, sequence=None, action=None):
        """Full world state in the port's replay-log schema."""
        rt = self.rt
        st = match.state
        mp = ret_obj(rt, st.call("get_Map"))
        w = ret_i32(rt, mp.call("get_Width"))
        h = ret_i32(rt, mp.call("get_Height"))
        arr = ret_obj(rt, mp.call("get_Tiles"))
        n = rt.array_length(arr.ptr)
        p = _arr_ptr(rt, arr)
        players = [self.player_dict(pl) for pl in match.players()
                   if match.player_id(pl) != NATURE_PLAYER_ID]
        snap = {
            "sequence": sequence,
            "world_seed": ret_i32(rt, st.call("get_Seed")),
            "turn": int(match.turn),
            "active_player_id": match.player_id(match.current_player()),
            "current_command_index": ret_i32(rt, st.call("get_CurrentCommand")),
            "current_unit_id": ret_u32(rt, st.call("get_CurrentUnitId")),
            "phase": match.phase,
            "map_width": w, "map_height": h,
            "players": players,
            "map_grid": [self.tile_dict(p[k], w) for k in range(n)],
        }
        if action is not None:
            snap["action_taken"] = action
        if getattr(self, "include_scheduler", False):
            for player, native in zip(players, (pl for pl in match.players() if match.player_id(pl)!=NATURE_PLAYER_ID)):
                for field in ("messages", "tasks"):
                    items=native.get_obj(field)
                    player[field]=[] if not items else [dict(self.reflect(a),native_type=a.cls.name)
                        for k in range(ret_i32(rt,items.call("get_Count")))
                        for a in [ret_obj(rt,items.call("get_Item",i32(k)))]]
            stack = self.action_stack(match)
            snap["pending_actions"] = [self.action_dict(a.cls.name, self.reflect(a))
                for k in range(ret_i32(rt, stack.call("get_Count")))
                for a in [ret_obj(rt, stack.call("get_Item", i32(k)))]]
            triggers = st.get_obj("pendingCommandTriggers")
            snap["pending_triggers"] = [] if not triggers else [self.reflect(
                ret_obj(rt, triggers.call("get_Item", i32(k))))
                for k in range(ret_i32(rt, triggers.call("get_Count")))]
            snap["rules_version"] = ret_i32(rt, st.call("get_Version"))
            snap["settings"] = self.reflect(ret_obj(rt, st.call("get_Settings")))
            snap["game_rules"] = self.reflect(ret_obj(rt,st.call("get_Settings")).get_obj("rules"))
        return snap

    def hidden(self, match):
        """The state a trace's deltas leave out: every player's tasks and diplomacy messages, the action stack
        and pending command triggers, and the command counter. oracle_trace.py --hidden writes it before each command,
        so a replay can hand the forward simulator the engine's exact state."""
        rt = self.rt
        st = match.state
        players = []
        for native in match.players():
            pid = match.player_id(native)
            if pid == NATURE_PLAYER_ID:
                continue
            entry = {"id": int(pid)}
            for field in ("messages", "tasks"):
                items = native.get_obj(field)
                entry[field] = [] if not items else [dict(self.reflect(a), native_type=a.cls.name)
                    for k in range(ret_i32(rt, items.call("get_Count")))
                    for a in [ret_obj(rt, items.call("get_Item", i32(k)))]]
            players.append(entry)
        triggers = st.get_obj("pendingCommandTriggers")
        stack = self.action_stack(match)
        return {
            "players": players,
            # Actions a pending trigger left on the stack: they run after the next command's own.
            "pending_actions": [self.action_dict(a.cls.name, self.reflect(a))
                for k in range(ret_i32(rt, stack.call("get_Count")))
                for a in [ret_obj(rt, stack.call("get_Item", i32(k)))]],
            "pending_triggers": [] if not triggers else [self.reflect(
                ret_obj(rt, triggers.call("get_Item", i32(k))))
                for k in range(ret_i32(rt, triggers.call("get_Count")))],
            "current_command_index": ret_i32(rt, st.call("get_CurrentCommand")),
            # Set by every ExploreAction and cleared only by RunDeferredAction, so it can outlive a command.
            "routes_flagged": ret_bool(rt, st.call("get_HasFlaggedNeedForUpdateRoutes")),
        }

    # ---- action-level stepping -----------------------------------------
    def action_stack(self, match):
        return ret_obj(self.rt, match.state.call("get_ActionStack"))

    def step_command(self, match, cmd, before=None, after=None, after_execute=None,
                     max_actions=4000):
        """Execute one command, one ActionBase at a time.

        `before(index, action_type, fields)` fires with the action's field values
        read *before* it runs (this is where RNG outcomes already live, e.g. the
        chosen CityReward). `after(index, action_type, fields)` fires once the
        action has been applied, which is where the caller should snapshot.

        Byte-identical to ActionManager.ExecuteCommand once the CommandStack
        fixup below runs -- see tools/probes/probe_fixup.py.
        """
        rt = self.rt
        st = match.state
        e = out()
        valid = ret_bool(rt, cmd.call("IsValid", st, e))
        if not valid:
            return False, rt.to_str(e.value), []

        cmd.call("Execute", st)
        # A command may change state itself before pushing its actions (e.g.
        # exhausting the unit). Give the caller a chance to snapshot that, so
        # it is not attributed to the first recorded action.
        if after_execute is not None:
            after_execute()
        stack = self.action_stack(match)
        names, k = [], 0
        while ret_i32(rt, stack.call("get_Count")) > 0 and k < max_actions:
            trigger = C.create_string_buffer(16)
            if ret_bool(rt, st.call("TryGetPendingCommandTrigger",
                    u8(match.player_id(match.current_player())), trigger)):
                break
            cnt = ret_i32(rt, stack.call("get_Count"))
            top = ret_obj(rt, stack.call("get_Item", i32(cnt - 1)))
            aname = top.cls.name
            fields = self.reflect(top)
            if before is not None:
                before(k, aname, fields)
            self.AMU.call("SimulateAction", st)
            if after is not None:
                after(k, aname, fields)
            names.append(aname)
            k += 1

        # replay the bookkeeping ActionManager.ExecuteCommand would have done
        cs = ret_obj(rt, st.call("get_CommandStack"))
        cs.call("Add", cmd)
        st.call("set_CurrentCommand", u16(ret_i32(rt, cs.call("get_Count"))))
        return True, None, names

    def command_dict(self, cmd):
        d = self.reflect(cmd)
        d["action_type"] = cmd.cls.name
        d["player_id_native"] = d.get("PlayerId")
        return d

    def action_dict(self, name, fields):
        d = dict(fields)
        d["action_type"] = name
        d["player_id_native"] = d.get("PlayerId")
        return d
