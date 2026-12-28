# Polytopia mechanics and Polysharp parity

Research target: installed Steam client **2.17.3.16375**, game rules **123**, data **28**. Updated: **1 October 2026**. These versions matter: the supplied notes combine rules from before and after multiple tribe/naval reworks.

**Polysharp.Native now provides original-engine gameplay through a complete C# ML interface.** It executes the installed original engine and is the faster complete backend in the measured workload. The independent Polysharp.Core achieves 100% recorded action replay parity and remains an incomplete forward simulator. See the [native ML guide](native-api.md) for API, validation and throughput.

## Evidence and coverage

The requested [wiki](https://polytopia.fandom.com/wiki/The_Battle_of_Polytopia_Wiki) could not be exhaustively crawled: direct page/API access returned robots restrictions and HTTP 402/403. Indexed wiki articles were researched instead. They include historical rules and internal contradictions, so they are secondary evidence for this installed version.

The primary evidence is your locally extracted game data (`gamedata/GameLogicData28.json`, extracted from your own install and not in the repository), reflected engine methods, recorded full games, behavioral fixtures and read-only diagnostic native disassembly. Core fixtures reconstruct recorded tile/player state; old traces omit some hidden fields. Native executes the original implementation with its complete internal state, while its differential fixtures compare complete serialized states.

The [complete table inventory](rule-tables.md) covers **59 unit definitions, 49 technologies, 49 improvements/resource actions, 16 playable tribes, 9 terrain definitions, 10 resource definitions and 9 task definitions**, plus all diplomacy and skin data. The JSON catalog that `tools/mechanics_catalog.py` writes retains every extracted field and a SHA-256 source fingerprint. Internal and legacy entries are included and labelled; they are not all legal recruitable units.

This is a complete inventory of the extracted tables. The prose is not an exhaustive specification of every code-defined mechanic. Native provides original victory conditions, tasks, scheduling, map generation, combat side effects and legality by executing the original implementation. Removing that dependency would require extending the independent Core.

## Corrections to the supplied notes

The following current values come from local data or engine probes, except where a wiki source is identified.

| Subject | Installed version 123 |
|---|---|
| Technology price | `4 + tier × number_of_cities`: one-city tiers cost **5, 6, 7**; three-city tiers cost **7, 10, 13**. |
| Literacy | Exact two-thirds of the ordinary price, **rounded up**. A six-star tech costs four. `ceil(price × 0.67)` is wrong at multiples of three. |
| Roads | **3** stars per tile. |
| Port unlock | **Fishing** in local data, not Sailing. Cost remains **7**, population **1**. Wiki building descriptions still name Sailing. |
| Mountain defence | Climbing supplies the bonus; Meditation does not. |
| City defence | Requires the unit's **Fortify** ability. Giants do not receive the city/wall bonus. |
| Knight | **10 HP**, attack 3.5, defence 1, movement 3, range 1, cost 8. |
| Swordsman | Has Dash, but **no Fortify** in this data. |
| Cloak | **5 HP**. Its stored attack value is 2, but Stiff/infiltration rules constrain its combat; it is not an ordinary melee attacker. |
| Poison | Halves the existing defence bonus with integer rounding; it does **not** erase terrain/city-wall bonuses. Also reduces movement and makes recovery cure poison instead of healing. |
| Promotion | Three kills make eligible units promotable. Promotion is a separate choice/action, not an automatic full heal for every unit. |
| Enchant Animal | **3** stars; Polytaur has 15 HP, attack 3, defence 1, Dash/Fortify/Independent/Static. |
| Dragon ranges | Baby Dragon **1**, Fire Dragon **2**. Their growth intervals are three turns each. |
| Cymanti Swarm | Current Swift effect gives movement; the old +0.5-attack Boost rule belongs to an earlier ruleset. |
| Fungi | Cost **5**, immediate **1 population**, then growth rewards; not immediate +3 population. |
| Harvest Spores | Separate **3-star**, +1-population action. |
| Tridention | **10 HP**, attack **2.5**, range 2, **Dash/Persist/Amphibious**, cost 8; no Escape. |
| Crab | **40 HP**, attack **4**, defence 4, movement 2, Escape/Swim/AutoFlood/Amphibious/Static. |
| Ice Bank | Cost 20. Wiki describes two stars per twenty frozen tiles, capped at sixty stars; not a percentage-of-map formula. |
| Metropolis | One level-5-or-higher city, not five level-5 cities. |
| Exploration monument | Current wiki task is finding all lighthouses, rather than revealing every tile. |

The technology and Literacy changes are also described by [Technology](https://polytopia.fandom.com/wiki/Technology) and [Philosophy](https://polytopia.fandom.com/wiki/Philosophy). The road change is described by [Roads](https://polytopia.fandom.com/wiki/Roads_%28Building%29). The Fortify and poison distinctions are described by [Combat](https://polytopia.fandom.com/wiki/Combat). The last two monument corrections are supported by [Buildings](https://polytopia.fandom.com/wiki/Buildings) and [Park of Fortune](https://polytopia.fandom.com/wiki/Park_of_Fortune).

## Economy cities and improvements

Research scales with currently controlled cities, so capturing a city changes subsequent purchase prices. The observed standard price is `4 + tier × cities`; with Literacy, compute `(2 × price + 2) / 3` using integer division. Probes cover all three tiers, one through twenty cities, with and without Literacy. Existing research actions still consume the recorded outcome price; the new price function supports future command generation.

City income combines city level with workshop/park/capital bonuses. Occupation affects income, and capital bonuses depend on match settings and bot handicap. Connection population must be accounted for at both the linked city and capital. Unit capacity is city level plus one; independent units and super-unit spawning need their own rules. These concepts are described by [City](https://polytopia.fandom.com/wiki/City); exact income, siege, capacity and command-validation combinations are not newly certified by the pricing probes.

| Reached city level | New population required | Choice A | Choice B |
|---|---:|---|---|
| 2 | 2 | Workshop: permanent +1 income | Explorer |
| 3 | 3 | City wall for Fortify units | 5 stars |
| 4 | 4 | Border expansion | 3 population |
| 5 and above | Reached level | Tribe super unit | Park: +1 income and 250 score |

| Ordinary action/building | Cost | Population / other immediate effect |
|---|---:|---|
| Fruit / animal / fish harvest | 2 | +1 population |
| Farm / mine | 5 | +2 population |
| Lumber hut | 3 | +1 population |
| Clear forest | 0 | +1 star, removes the old resource |
| Burn forest | 3 | Creates field and crop |
| Grow forest | 5 | Creates forest |
| Road | 3 | Movement/network effect |
| Port | 7 | +1 population; embarkation/network effect |
| Windmill / sawmill / forge | 5 | Population from relevant adjacent improvements |
| Market | 5 | Income based on adjacent production-building levels; max level 8 |
| Monument | 0 | +3 population, 400 score; unique |
| Starfish harvest | 0 | +8 stars; action constraints still apply |
| Temple / mountain / water / ice temple | 20 | Initial population/score, then age-based score growth |
| Forest temple | 15 | Initial population/score, then age-based score growth |

The [Market](https://polytopia.fandom.com/wiki/Market) article describes the current production-building-level rule. Some other wiki pages retain earlier market/customs-house descriptions. Local requirements, adjacency lists, growth rewards, caps and tribe replacements are preserved in the inventory.

Monuments are tied to task classes. Wiki milestones include five peaceful turns, researching the whole tree, connecting five cities, accumulating 100 stars, killing ten units, reaching city level five, and finding all lighthouses. Cymanti has a conversion milestone replacement. These thresholds are secondary-source findings, not a newly verified task engine. [Buildings](https://polytopia.fandom.com/wiki/Buildings)

Population removal changes the city's score contribution, not just a flat five points. Public engine probes establish the city worth as `max(0, 50 + 50 × level + 5 × xp + 100 × min(xp, 0))`. Removing one population charges the difference between old and new worth to the city's owner. This explains losses of 105, 95 and zero as progress drops below a level threshold. Probes cover levels one through six and XP −12 through four.

Embassy prices queried from version 123 are **4 + 2 × current embassy count**; the first costs four and the next six, independent of city count and Literacy. Recorded later purchases establish eight, ten and twelve. The raw data's `embassyCost=5` is insufficient to determine this rule. Older snapshots do not encode existing diplomatic relations, so replay bookkeeping only covers embassies established in the stream; destruction/restoration and snapshots taken mid-game remain a coverage gap.

## Units movement and combat

The unit inventory gives every stored statistic and ability. Movement and attack range use eight-neighbour/chessboard distance. Dash permits attack after moving; Escape restores movement after attack; Persist permits another attack after a qualifying kill. Terrain entry costs, roads, occupation, zone of control, technology permissions and transport determine legal movement; a movement statistic alone does not specify reachable tiles.

Skating Escape uses the **predicted post-combat tile**. Killing a land unit and advancing off ice prevents retreat; killing a ship from ice does not move the land unit onto water. This rule was checked against recorded Battle Sled attacks across all three large games. Persist also needs available enemy targets and diplomatic state; its flags are resolved by the command before the individual attack action executes.

Eligible units may be promoted after three kills, gaining five maximum HP and a full heal. Many Static/independent/naval/super units cannot be promoted. Recovery cures poison without simultaneously restoring HP. Ordinary recovery heals up to four HP in friendly territory and two elsewhere; allied-territory interpretation is one of the unresolved old-trace cases. [Units](https://polytopia.fandom.com/wiki/Units)

For ordinary direct damage, let `A = attack × attackerHP / attackerMaxHP` and `D = defence × defenceBonus × defenderHP / defenderMaxHP`. Damage in displayed HP is `round_half_up(4.5 × attack × A / (A + D))`. Polysharp uses an equivalent integer rational expression to avoid floating-point rounding drift. **2,494 public battle queries** validate the attack result; the regression harness also checks maximum health and defence bonuses. These samples do not certify every unobserved status/ability combination or a complete retaliation/splash command generator.

Defence multipliers are encoded in tenths: ordinary 10, terrain/city 15, wall 40. Poison integer-halves them to 5, 7 and 20. Technology supplies forest, mountain and water bonuses; own-city bonuses require Fortify. Ordinary bonuses are not multiplied together. Retaliation depends on survival, range and abilities/status; it is not simply a second independent attack with the original health values. [Combat](https://polytopia.fandom.com/wiki/Combat)

Standard naval units inherit passenger HP. Raft/transport is the initial carrier; Scout and Rammer upgrades cost five, Bomber fifteen. Scout has Dash, movement three and range two; Rammer has attack/defence three, movement three and melee range; Bomber has attack three, range three and Splash/Stiff. Giants embark as Juggernauts; cloaks have a separate hidden carrier. Embarking, upgrading and growth have observable unit-ID consumption rules that replay must also reproduce. Local tables retain the exact carrier abilities and upgrade links.

Bridge level is orientation: zero for north/south, one for east/west. Opposite land anchors permit a bridge; north/south wins when both orientations are possible. Public probes enumerate all sixteen cardinal-anchor combinations. A controlled pathfinder corridor establishes that a five-movement budget accepts a 5.5-cost path but rejects a 6.0-cost path. A full-network regression on a legal recorded state also exercises this boundary. Bridges participate in route/path logic, whose complete behaviour is still unresolved.

## Special tribes

| Tribe | Current distinguishing rules from local data | Consequence for simulation |
|---|---|---|
| Elyrion | Forest Magic; animals become Polytaurs; sanctuary replaces clear forest; burn forest disabled; rainbow/ruin vision; Dragon Egg replaces Giant | Resource actions, vision, independent-unit capacity, sanctuary growth and dragon aging must be separate rules. |
| Polaris | Frostwork start with Mooni; Ice Archer/Gaami; freezing and climate spread; Ice Bank replaces market; Outposts/skating units replace normal naval progression | Ice is a changing traversable terrain. Freeze, movement, enemy thawing and world-wide bank production must be synchronized. |
| Cymanti | Farming/Shaman start; Fungi/Mycelium/Algae/Clathrus; poison resistance; newer Mantis/Moth/Insect Egg/Larva/Boomchi/Island roster; Swarm/Swift and Parasite | The older nine-bug roster and Boost economy are incomplete for version 123. Segment chains, spore growth, conversion and explosions need explicit state. |
| Aquarion | Aquabase/Mermaid Warrior start; many amphibious mermaid replacements; Spearing/Marine Life/Aquaculture/Aquafishing/Waterways; Atoll/Canal/Fertilize; flooded tiles; Crab | The rewrite must handle the whole current amphibious roster and effective wet terrain, rather than only old Amphibian/Tridention replacements. |

Elyrion dragon growth uses three-turn intervals: Egg 10 HP, Baby 15 HP/attack three/range one, Fire Dragon 20 HP/attack four/range two. Sanctuary has cost five, work one, animal adjacency, growth rate two and maximum level eight in the tables. Neither these fields nor a wiki paragraph alone fully specify spawn/production timing.

Polaris's Mooni has movement two and AutoFreeze in current data. Gaami has 30 HP, attack four and defence three. The [Ice Bank](https://polytopia.fandom.com/wiki/Ice_Bank) article describes its frozen-tile thresholds; the [naval update](https://polytopia.fandom.com/wiki/Path_of_the_Ocean) gives historical context for changed freezing, ships and removed Elyrion Navalons.

Cymanti's Centipede has 20 HP, attack four, defence three and movement two. Eat kills grow linked segments; capture exhausts the linked chain, and the tail's previous position matters when extending it. Mycelium costs five and has range three; Fungi grows population; Clathrus derives income from adjacent Fungi. The current local unit/tech replacements are more reliable than older descriptions on [Cymanti](https://polytopia.fandom.com/wiki/Cymanti).

Aquarion's Tridention now has Persist rather than Escape, and Crab has AutoFlood with attack four. Mermaid, Siren, Aquapult, Shark and Jelly definitions are part of the installed roster. Some indexed [Aquarion](https://polytopia.fandom.com/wiki/Aquarion) text mentions other patch-era units absent from these tables; the installed version is the parity target, not a union of all wiki eras. [Tridention](https://polytopia.fandom.com/wiki/Tridention)

## Implementation and measured parity

Core now includes integer damage calculation, state-derived research and embassy prices, starvation score losses, infiltration damage, Persist/Escape flags, centipede capture/tail handling, resource clearing, bridge orientation, complete recorded route updates, diplomatic relations and deterministic Lost City resource generation. Lost City checks include 336 tribe/seed/terrain fixtures. Replay honours schema-2.2/2.3 command records without repeating an unrecorded mutation. Unknown actions raise errors, exceptions cannot count as parity, turn/player differences are checked, and `--strict` rejects incomplete replay parity.

The independent regression harness passes **211,666 comparisons**. All **106,943 recorded actions across 23 complete games** match in both replay modes, with zero divergences, unchecked-only actions or execution errors. The [acceptance summary](../../reports/parity_summary.json) reports each run. Closed-loop replay receives resolved actions from the trace; it does not establish independent forward command generation.

| Corpus | Actions | Per-action exact | Whole games exact without resync |
|---|---:|---:|---:|
| Continents, 16 tribes | 18,942 | 100% | 1/1 |
| Archipelago, 16 tribes, schema 2.3 | 25,532 | 100% | 1/1 |
| Pangea, 16 tribes, schema 2.3 | 26,194 | 100% | 1/1 |
| Training, 12 games | 19,924 | 100% | 12/12 |
| Holdout, 8 games | 16,351 | 100% | 8/8 |

The larger Archipelago/Pangea games were re-recorded with diplomacy; old schema-2.2 files remain as historical evidence. Absent neutral relation caches are normalized to native defaults, while nondefault relation state and timestamps are checked. Task/scheduler internals, complete RNG and original continent state remain outside the replay certificate.

For throughput, the selected complete backend is **Polysharp.Native**, which calls the installed original engine directly. Its original-engine command consequences, full hidden state and complete tribe behavior do not depend on Core's partial forward implementation. The [native acceptance](../../reports/native_acceptance.json) records:

- **573 exact full serialized state transitions** using separately captured original-engine command fixtures.
- **561 exact legal-action sets**, all 16 tribes and four map presets.
- **51 additional exact state/legal-set fixtures** for roads and bridges on neutral tiles without friendly units.
- **16 ML episodes, 3,849 agent commands**, native/CLR GC, cloning, wire encoding, fog and strict invalid-action checks.
- Python transport, batched environments, Gym-style results and original save/load.

The 20-game [benchmark](../../reports/backend_benchmarks.json) measures **320 C# commands/sec** with legal enumeration and observations versus **98 in Python**, approximately **3.25×**. C# encodes 24 fog-aware planes; Python's legacy encoder has 15 privileged planes. Startup, IPC and model inference are excluded. Native ties/query behavior can affect episode trajectories, so this measures workload throughput rather than guaranteeing identical seeded hashes. Removing the original DLL dependency would still require completing independent command generation, scheduler/tasks, map generation and the ML environment in Core.

## Reproduce the artifacts and checks

Run from the repository root:

```powershell
python tools/mechanics_catalog.py
dotnet restore polysharp/src/Polysharp.Tests/Polysharp.Tests.csproj --configfile polysharp/NuGet.Config
dotnet build polysharp/src/Polysharp.Cli/Polysharp.Cli.csproj --no-restore
dotnet run --project polysharp/src/Polysharp.Tests/Polysharp.Tests.csproj --no-restore
python tools/check_polysharp_parity.py
dotnet build polysharp/src/Polysharp.Cli/Polysharp.Cli.csproj -c Release --no-restore
python tools/check_native_parity.py
```

Both acceptance commands return nonzero on a failed check. Probe artifacts live in `reports/`; `probe_rules.py`, `probe_combat_corpus.py`, `probe_economy.py`, `probe_bridges.py`, `probe_path_budget.py`, `probe_resources.py` and `probe_lost_city.py` reproduce the corresponding engine queries. Native fixture capture and throughput measurement use `tools/capture_native_fixtures.py` and `tools/benchmark_backends.py`. The old combat corpus's two-tile command flags are not proof of Persist target availability; its battle/stat outputs support the independent combat regression tests.
