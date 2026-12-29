# Setup guide

The studio's **Set up everything** button does all of this. Use this page for a scripted or headless setup, or when something goes wrong.

## Requirements

- Windows x64
- The Battle of Polytopia from Steam. Checked with 2.18.3.16970, 2.18.0.16751 (both game version 124) and 2.17.3.16375 (game version 123)
- 64-bit Python 3.10 or newer (3.12 recommended)
- .NET 9: the SDK to build from source, or only the runtime with a release download

## One command

```powershell
python dashboard/setup_task.py all
```

## Step by step

```powershell
# 1. Python packages
python -m pip install -r requirements.txt

# 2. Extract the rule tables from your own copy of the game (use your game folder)
python tools/unitybundle.py "GAME_FOLDER/Polytopia_Data/data.unity3d" bundle.bin
python tools/extract_gamedata.py bundle.bin gamedata

# 3. Build the engine driver (not needed with a release download)
dotnet build polysharp/src/Polysharp.Cli -c Release

# 4. Run the tests (about a minute)
.\Test-Polytopia.cmd
```

The game folder is taken from the `POLYTOPIA_DIR` environment variable, else from the folder saved on the studio's Start page,
else from your Steam libraries. The launchers look for Python themselves; set `POLY_PYTHON` to choose one.

**Optional game art.** The studio draws a plain map. To use the official art, download the asset pack from Polytopia's
[press kit](https://polytopia.io/press-kit) and run `python tools/import_assets.py "PATH/TO/ASSET/PACK"`.

## Common commands

| Do this | Command |
|---|---|
| Open the studio | `Dashboard-Polytopia.cmd` |
| Is everything ready? | `python -m polylearn doctor` |
| Start a training run | `Perpetual-Polytopia.cmd --preset continue --init models/sharp_48x4.pt --name "My run" --cores 12` |
| Measure a model against the Crazy bot | `python tools/range_eval.py NAME=MODEL.pt --temperature 0 --players 14` |
| Compare two models | `Playtest-Polytopia.cmd compare A.pt B.pt --pairs 100` |
| See how a model plays | `python tools/profile_play.py MODEL.pt --games 48` |
| Imitate the Crazy bot from scratch | `python polylearn/imitate.py --rounds 3 --out models/imitation.pt` |

`--players` and `--cores` are numbers of processes; use about as many as your CPU has cores. `--preset continue` holds the settings that suit
the recommended model, which learned to predict results only; anything you add to the command wins over it. `python -m polylearn` lists every command.

## What is not in the repository

These are made on your PC or come from your copy of the game: `gamedata/`, `dumps/`, `decompiled/` (extracted from the game), `traces/` and
`polysharp/tests/fixtures/` (recorded engine states), `logs/` (training runs) and build output. Checks that need them are skipped or
say what to record first.

## Problems

- **"Validated targets are rules 123/124":** your game is newer than this project knows. See [how the last update was handled](../engine/game-update-2.18.md).
- **The game is not found:** paste its folder (the one with `GameAssembly.dll`) on the studio's Start page.
- **`native-golden`, `native-differential` or `validate_polysharp_transport.py` fail** on game version 124: their recorded reference data is from version 123.
