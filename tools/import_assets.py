"""Copy the official Polytopia art the Watch view needs into dashboard/web/assets/.

The source is the asset pack published on Polytopia's website (Terrain/, Units/,
Buildings/, Fruits/, Animals/, Misc/). Sprites are resized and saved as WebP
under short names, and manifest.json lists what exists so the renderer can
fall back to vector drawing for anything missing. The output is not committed
(see .gitignore). Run it once per machine:

  python tools/import_assets.py "PATH/TO/drive-download-..."

Numbering: the pack numbers tribes 1-16 in the game's own order (Xin-xi 1 ...
Ai-Mo 10, Aquarion 11, Quetzali 12, Elyrion 13, Yadakk 14, Polaris 15, Cymanti 16),
as its file names show (House_<n>_<level>.png). The Watch renderer maps the
engine's TribeType ids onto these numbers.
"""
import argparse
import json
from pathlib import Path
import sys

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'dashboard/web/assets'
# Pack folder name (Units/, Buildings/) -> pack tribe number.
FOLDERS = {'Xin-xi': 1, 'Xin-Xi': 1, 'Imperius': 2, 'Bardur': 3, 'Oumaji': 4, 'Kickoo': 5, 'Hoodrick': 6, 'Luxidoor': 7,
           'Vengir': 8, 'Zebasi': 9, 'Ai-Mo': 10, 'Aquarion': 11, 'Quetzali': 12, '∑∫ỹriȱŋ': 13, 'Yadakk': 14, 'Yădakk': 14,
           'Polaris': 15, 'Cymanti': 16}
TILE, SPRITE = 256, 300      # output widths: terrain tiles, units and buildings


JOBS = []


def save(src, name, width, written):
    """Queue one sprite; ``convert`` writes them all in parallel."""
    if src.is_file():
        JOBS.append((str(src), name, width))


def convert_one(job):
    src, name, width = job
    target = OUT / f'{name}.webp'
    im = Image.open(src).convert('RGBA')
    if im.width > width:
        im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        im.save(target, 'WEBP', quality=88, method=3)
    return name, [im.width, im.height]


def convert(written):
    from concurrent.futures import ProcessPoolExecutor
    with ProcessPoolExecutor(6) as pool:
        for name, size in pool.map(convert_one, JOBS, chunksize=8):
            written[name] = size


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('pack', help='folder of the official asset pack')
    a = ap.parse_args()
    pack = Path(a.pack)
    if not (pack / 'Terrain').is_dir():
        sys.exit(f'{pack} does not look like the Polytopia asset pack (no Terrain/ folder)')
    written = {}
    t = pack / 'Terrain'
    for n in range(1, 17):
        save(t / f'Tiles/ground_{n}.png', f'terrain/ground_{n}', TILE, written)
        save(t / f'Forests/Forest_{n}.png', f'terrain/forest_{n}', TILE, written)
        save(t / f'Mountains/mountain_{n}.png', f'terrain/mountain_{n}', TILE, written)
        save(pack / f'Fruits/ResourceGFX_fruit_{n}.png', f'resource/fruit_{n}', TILE, written)
        animal = pack / f'Animals/horse{n:04d}.png'
        save(animal if animal.is_file() else pack / f'Animals/animal_{n}.png', f'resource/animal_{n}', TILE, written)
    for name in ('water', 'ocean', 'water_wall_left', 'water_wall_right', 'water_wall_left_wall_right',
                 'ocean_wall_left', 'ocean_wall_right', 'ocean_wall_left_wall_right'):
        save(t / f'Water/{name}.png', f'terrain/{name}', TILE, written)
    save(t / 'Tiles/ice.png', 'terrain/ice', TILE, written)
    for name in ('crop', 'metal', 'ruin', 'starfish', 'aquacrop'):
        save(t / f'Misc/ResourceGFX_{name}.png', f'resource/{name}', TILE, written)
    save(t / 'Misc/fungi_1.png', 'resource/spores', TILE, written)
    common = pack / 'Buildings/common'
    for name, src in dict(farm='Farm', windmill='Windmill_3', port='Port', mine='Mine', forge='Forge_3', sawmill='Sawmill_3',
                          lumber_hut='Lumber Hut', temple='Temple_1', forest_temple='Forest Temple_1', water_temple='Water Temple_1',
                          mountain_temple='Mountain Temple_1', market='Market01', bridge='bridge', city_wall='CityWallGFX').items():
        save(common / f'{src}.png', f'building/{name}', SPRITE, written)
    save(pack / 'Misc/Road.png', 'building/road', TILE, written)
    for folder in sorted((pack / 'Buildings').iterdir()):
        n = FOLDERS.get(folder.name)
        if not n:
            continue
        houses = next((p for p in folder.glob('*/Houses') if p.parent.name.lower() == 'default'), None)
        if houses:
            for level in range(1, 8):
                save(houses / f'House_{n}_{level}.png', f'building/house_{n}_{level}', SPRITE, written)
        monuments = next((p for p in folder.glob('*/Monuments') if p.parent.name.lower() == 'default'), None)
        if monuments:
            for k in range(1, 8):
                save(monuments / f'Monument{k}_{n}.png', f'building/monument{k}_{n}', SPRITE, written)
    for folder in sorted((pack / 'Units').iterdir()):
        n = FOLDERS.get(folder.name)
        default = next((p for p in folder.iterdir() if p.is_dir() and p.name.lower() == 'default'), None) if n else None
        if not default:
            continue
        for src in default.glob('*.png'):
            unit = src.stem.rsplit('_', 1)[-1] if '_default_' not in src.stem else src.stem.split('_default_', 1)[1]
            save(src, f'unit/{n}_{unit.lower()}', SPRITE, written)
    for name in ('capital', 'star', 'population'):
        save(pack / f'Misc/{name}.png', f'misc/{name}', 96, written)
    convert(written)
    (OUT / 'manifest.json').write_text(json.dumps(dict(sizes=written), indent=0))
    total = sum(p.stat().st_size for p in OUT.rglob('*.webp'))
    print(f'{len(written)} sprites, {total / 1e6:.1f} MB, in {OUT.relative_to(ROOT)}')


if __name__ == '__main__':
    main()
