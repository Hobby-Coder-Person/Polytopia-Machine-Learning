"""Hydrate recorded states for black-box queries to the locally installed engine.

This uses reflected fields and public methods only; no engine code is read.
Keep all created managed objects rooted for the lifetime of the fixture.
"""
import ctypes as C
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from polyheadless.game import Engine, GL, coords, _arr_ptr
from polyheadless.runtime import Obj, i32, u8, u16, u32, enum, boolean, ret_obj, ret_i32  # noqa: F401 - the probes import these from here


def set_coord(obj, name, value):
    if value is None:
        value = {"x": -1, "y": -1}
    c = coords(value["x"], value["y"])
    C.memmove(obj._faddr(name), C.byref(c), 8)


class Fixture:
    def __init__(self, snapshot, settings=None):
        self.eng = Engine()
        self.rt = self.eng.rt
        players = sorted((p for p in snapshot["players"] if p["id"] != 255), key=lambda p: p["id"])
        self.match = self.eng.new_match(opponents=len(players)-1,
                                       map_size=snapshot["map_width"], seed=snapshot.get("world_seed",1),
                                       map_preset=(settings or {}).get("map_preset",3),
                                       game_mode=1, tribes=[p["tribe_id"] for p in players])
        self.match.start()
        self.state = self.match.state
        self.map = ret_obj(self.rt, self.state.call("get_Map"))
        arr = ret_obj(self.rt, self.map.call("get_Tiles"))
        ptrs = _arr_ptr(self.rt, arr)
        self.tiles = [Obj(self.rt, ptrs[k], self.eng.TileData) for k in range(self.rt.array_length(arr.ptr))]
        self.width = snapshot["map_width"]
        self.roots = []
        self.improvement_cls = self.rt.cls(GL, "", "ImprovementState")
        self.resource_cls = self.rt.cls(GL, "", "ResourceState")

    def unit(self, data):
        ud = ret_obj(self.rt, self.eng.gld.call("GetUnitData", enum(data["unit_type"])))
        u = ret_obj(self.rt, self.eng.UnitState.call("Create", self.state, u8(data["owner"]),
                    u32(data.get("created_turn", 0)), ud, coords(data["x"], data["y"]), coords(-1, -1), argc=6))
        self.roots.append(u)
        for name, key, ctype in [("id", "unit_id_native", u32), ("health", "hp", u16),
                                  ("promotionLevel", "promotion_level", u16), ("xp", "xp", u16),
                                  ("moved", "moved", boolean), ("attacked", "attacked", boolean),
                                  ("leader", "leader", u32), ("follower", "follower", u32)]:
            u.set(name, ctype(data.get(key, 0)))
        set_coord(u, "home", data.get("home"))
        set_coord(u, "previousTurnEndCoordinates", data.get("prev_end", {"x": 0, "y": 0}))
        effects = u.get_obj("effects")
        effects.call("Clear")
        for effect in data.get("effects", []):
            effects.call("Add", enum(effect))
        if data.get("passenger"):
            u.set("passengerUnit", self.unit(data["passenger"]))
        return u

    def player(self, data):
        p = self.match.player(data["id"])
        for name, key, ctype in [("cities", "cities", i32), ("currency", "stars", i32),
                                  ("score", "score", u32), ("tribe", "tribe_id", enum)]:
            p.set(name, ctype(data[key]))
        techs = p.get_obj("availableTech")
        techs.call("Clear")
        for t in data["unlocked_technologies"]:
            techs.call("Add", enum(t))
        cache = p.get_obj("unlockedTechCache")
        cache.call("Clear")
        for t in data["unlocked_technologies"]:
            cache.call("Add", ret_obj(self.rt, self.eng.gld.call("GetTechData", enum(t))))
        known = p.get_obj("knownPlayers")
        known.call("Clear")
        for pid in data.get("known_players", []):
            known.call("Add", u8(pid))
        if "relations" in data:
            relations = p.get_obj("relations")
            relations.call("Clear")
            for opponent, values in data["relations"].items():
                relation = self.rt.cls(GL,"","DiplomacyRelation").new()
                self.roots.append(relation)
                for name, value in values.items():
                    relation.set(name, i32(value))
                relations.call("Add", u8(int(opponent)), relation)
        return p

    def tile(self, data):
        tile = self.tiles[data["y"] * self.width + data["x"]]
        for name, key, ctype in [("terrain", "terrain", enum), ("owner", "owner", u8),
                                  ("climate", "climate", enum), ("altitude", "altitude", i32),
                                  ("hasRoute", "water_route", boolean), ("hadRoute", "had_route", boolean)]:
            tile.set(name, ctype(data.get(key, 0)))
        tile.call("set_HasRoad", boolean(data.get("road", False)))
        set_coord(tile, "rulingCityCoordinates", data.get("ruling_city"))
        tile.set("capitalOf", u8(data.get("capital_of") or 0))
        for field, key, ctype in [("explorers", "explored_by", u8), ("effects", "tile_effects", enum)]:
            lst = tile.get_obj(field)
            lst.call("Clear")
            for x in data.get(key, []):
                lst.call("Add", ctype(x))
        resource = None
        if data.get("resource") is not None:
            resource = self.resource_cls.new()
            resource.set("type", enum(data["resource"]))
            self.roots.append(resource)
        tile.call("SetResource", resource)
        imp = None
        if data.get("improvement_details"):
            d = data["improvement_details"]
            imp = self.improvement_cls.new()
            self.roots.append(imp)
            for field, key, ctype in [("type", "type", enum), ("level", "level", u16),
                 ("population", "growth", C.c_int16), ("xp", "xp", C.c_int16),
                 ("production", "production", u16), ("baseScore", "base_score", u16),
                 ("borderSize", "border_size", u16), ("upgrade", "upgrade", u16),
                 ("founder", "founder", u8), ("owner", "owner", u8),
                 ("founded", "founded_turn", u16), ("connectedToCapitalOfPlayer", "connected_to_capital_of_player", u8)]:
                imp.set(field, ctype(d.get(key, 0)))
            for field in ("rewards", "effects"):
                lst = imp.get_obj(field)
                for x in d.get(field, []):
                    lst.call("Add", enum(x))
        tile.call("SetImprovement", imp)
        tile.call("SetUnit", self.unit(data["unit_details"]) if data.get("unit_details") else None)
        return tile

    def hydrate(self, tiles, players):
        for p in players.values():
            if p["id"] != 255:
                self.player(p)
        for t in tiles.values():
            self.tile(t)
