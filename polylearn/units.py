"""Unit statistics the network's tactical planes are computed from (game version 123, data 28).

Generated from ``gamedata/GameLogicData28.json`` (``unitData``); ``test_units`` checks the
table against the installed game data when it is present. Values are the JSON's own:
health and attack in tenths (a warrior is 100 HP-tenths, attack 20), movement and range
in tiles, and whether the unit may attack after moving (``dash``).
"""
import numpy as np

# idx: (health, attack, movement, range, dash)
UNITS = {
     0: (  0,  0, 0, 0, 0),   # none
     1: (  1,  0, 1, 1, 1),   # scout
     2: (100, 20, 1, 1, 1),   # warrior
     3: (100, 20, 2, 1, 1),   # rider
     4: (100, 35, 3, 1, 1),   # knight
     5: (150, 10, 1, 1, 0),   # defender
     8: (100, 40, 1, 3, 0),   # catapult
     9: (100, 20, 1, 2, 1),   # archer
    10: (100,  0, 1, 1, 0),   # mindbender
    11: (150, 30, 1, 1, 1),   # swordsman
    12: (400, 50, 1, 1, 0),   # giant
    13: (200, 50, 1, 1, 0),   # bunny
    15: (150, 30, 1, 1, 1),   # polytaur
    17: (100,  0, 1, 1, 0),   # dragonegg
    18: (150, 30, 2, 1, 1),   # babydragon
    19: (200, 40, 3, 2, 1),   # firedragon
    20: (100, 20, 2, 1, 1),   # amphibian
    21: (100, 25, 2, 2, 1),   # tridention
    22: (100,  0, 2, 1, 0),   # mooni
    23: (150, 30, 3, 1, 1),   # battlesled
    24: (200, 40, 2, 2, 0),   # icefortress
    25: (100, 10, 1, 2, 1),   # icearcher
    26: (400, 40, 2, 1, 0),   # crab
    27: (300, 40, 1, 1, 0),   # gaami
    28: ( 50, 30, 2, 1, 1),   # hexapod
    29: (200, 35, 3, 1, 1),   # doomux
    30: ( 50,  7, 2, 2, 1),   # phychi
    31: (150, 10, 1, 1, 0),   # kiton
    32: (100, 30, 2, 3, 0),   # exida
    33: (200, 40, 2, 1, 1),   # centipede
    34: (100, 20, 1, 1, 1),   # segment
    35: (100, 30, 3, 1, 1),   # raychi
    36: (100, 10, 1, 1, 0),   # shaman
    37: (100, 20, 1, 1, 1),   # dagger
    38: ( 50, 20, 2, 1, 1),   # cloak
    39: (100, 20, 2, 1, 1),   # cloak_boat
    40: (150, 20, 2, 1, 1),   # pirate
    41: (100, 30, 2, 3, 0),   # bombership
    42: (100, 20, 3, 2, 1),   # scoutship
    43: (100,  0, 2, 2, 0),   # transportship
    44: (100, 30, 3, 1, 1),   # rammership
    45: (100, 40, 2, 1, 0),   # juggernaut
    46: (100, 20, 1, 1, 1),   # mermaidwarrior
    47: (100, 20, 1, 2, 1),   # mermaidarcher
    48: (150, 30, 1, 1, 1),   # mermaidswordsman
    49: (150, 10, 1, 1, 0),   # mermaiddefender
    50: ( 50, 20, 2, 1, 1),   # mermaidcloak
    51: (100, 20, 1, 1, 1),   # mermaiddagger
    52: (200, 20, 2, 1, 0),   # jelly
    53: (100, 35, 3, 1, 1),   # shark
    54: (100,  0, 1, 1, 0),   # siren
    55: (100, 40, 2, 3, 0),   # aquapult
    56: (100, 30, 2, 0, 1),   # boomchi
    57: (200, 40, 2, 1, 0),   # island
    58: ( 50, 10, 1, 1, 1),   # ciru
    59: (150, 30, 1, 1, 1),   # mantis
    60: (100, 20, 0, 0, 0),   # bugegg
    61: (100, 20, 2, 1, 1),   # moth
    62: (100, 20, 1, 1, 1),   # larva
}
SIZE = 64          # the network's unit-type vocabulary (encoding.CATEGORICAL['unit_type'])


def table():
    """Arrays indexed by unit type id: max health, attack, movement, range, dash (0/1)."""
    out = np.zeros((5, SIZE), dtype=np.float32)
    for idx, values in UNITS.items():
        out[:, idx] = values
    return out


def from_gamedata(path):
    """The same table read from a GameLogicData JSON (for checking ``UNITS``)."""
    import json
    from pathlib import Path
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    return {v['idx']: (v.get('health', 0), v.get('attack', 0), v.get('movement', 0), v.get('range', 0),
                       int('dash' in (v.get('unitAbilities') or ()))) for v in data['unitData'].values()}
