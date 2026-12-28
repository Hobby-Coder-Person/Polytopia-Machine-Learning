using Polysharp.Core.Model;

namespace Polysharp.Core.Actions;

/// <summary>
/// Executes actions against a GameState. Semantics were calibrated against
/// action-level oracle traces of the shipped engine (see tools/calibrate_csharp.py
/// and docs/engine/differential-fuzzing.md); each executor states its observed contract.
/// </summary>
public static class ActionExecutor
{
    public static void Simulate(GameState s, GameAction action)
    {
        // The engine's ActionUtils.UpdateTentacles recomputes every Jelly zone after
        // actions that move, create, remove or freeze a Jelly, and at end of turn.
        var tentacles = action switch
        {
            MoveAction move => s.AllUnits().Any(u => u.Id == move.UnitId && IsJelly(s, u)),
            KillUnitAction kill => IsJelly(s, s.UnitAt(kill.Coordinates)),
            FreezeUnitAction freeze => IsJelly(s, s.UnitAt(freeze.Target)),
            // A disbanded or exploded Jelly takes its tentacle zone with it (74 of 74 random-play cases).
            CoordinatesAction { TypeName: "DisbandUnitAction" or "ExplodeUnitAction", Coordinates: { } gone } => IsJelly(s, s.UnitAt(gone)),
            EndTurnAction => true,
            _ => false
        };
        SimulateAction(s, action);
        if (action is TrainAction trained && s.UnitAt(trained.Coordinates) is { Passenger: not null } ruinCarrier) s.RuinCarriers.Add(ruinCarrier.Id);
        if (action is TrainAction train && IsJelly(s, s.UnitAt(train.Coordinates)))
        {
            // A new Jelly strikes the units around it at once, like one that moves in; the attacks show on the
            // TrainAction itself (3 random-play trains, fuzz_pilot g000006 seq 5139).
            tentacles = true;
            RecordAreaDamage(s, s.UnitAt(train.Coordinates)!, train.Coordinates);
        }
        if (tentacles) UpdateTentacles(s);
    }

    static bool IsJelly(GameState s, UnitState? u) => u is not null && s.Data!.UnitHasAbility(u.Type, "tentacles");

    /// <summary>Tile effect 3 on the eight neighbours of every unfrozen Jelly, and nowhere else.</summary>
    public static void UpdateTentacles(GameState s)
    {
        foreach (var t in s.Grid) t.Effects.RemoveAll(e => e == TileEffectTentacle);
        foreach (var jelly in s.AllUnits().Where(u => IsJelly(s, u) && !u.HasEffect(0)))
            foreach (var t in Neighbours(s, new WorldCoordinates(jelly.X, jelly.Y)))
                if (!t.Effects.Contains(TileEffectTentacle)) t.Effects.Add(TileEffectTentacle);
    }

    static IEnumerable<TileData> Neighbours(GameState s, WorldCoordinates c)
    {
        for (var dy = -1; dy <= 1; dy++)
        for (var dx = -1; dx <= 1; dx++)
            if ((dx != 0 || dy != 0) && s.InBounds(new WorldCoordinates(c.X + dx, c.Y + dy)))
                yield return s.Tile(new WorldCoordinates(c.X + dx, c.Y + dy));
    }

    private static void SimulateAction(GameState s, GameAction action)
    {
        switch (action)
        {
            case IncreaseScoreAction a: Player(s, a.PlayerId).Score += a.Amount; break;
            case DecreaseScoreAction a: Player(s, a.PlayerId).Score -= a.Amount; break;
            case IncreaseCurrencyAction a: Player(s, a.PlayerId).Stars += a.Amount; break;

            case MoveAction a: ExecuteMove(s, a); break;
            case AttackAction a: ExecuteAttack(s, a); break;
            case EndTurnAction a: ExecuteEndTurn(s, a); break;

            case TrainAction a:
                if (a.Aborted) break;
                Player(s, a.PlayerId).Stars -= a.Cost;
                CreateUnit(s, a.PlayerId, a.Coordinates, a.Type);
                if(a.LookCoordinates!=new WorldCoordinates(-1,-1) && s.UnitAt(a.Coordinates) is {} trained)
                    trained.Direction=DirectionTo(a.Coordinates,a.LookCoordinates);
                break;

            case BuildAction a: ExecuteBuild(s, a); break;

            case ResearchAction a:
                var rp = Player(s, a.PlayerId);
                rp.Stars -= a.Cost;
                if (!rp.UnlockedTechnologies.Contains(a.Type)) rp.UnlockedTechnologies.Add(a.Type);
                break;

            case IncreasePopulationAction a:
                // Target names the city that grows; Source is only the tile the
                // growth is attributed to.
                AdjustCityForPopulation(s, a.Source, a.Target, city => { city.Growth += 1; city.Xp += 1; });
                break;

            case DecreasePopulationAction a:
            {
                var worthLoss = 0;
                var cityOwner = a.PlayerId;
                AdjustRuledCity(s, a.Target, (city, cityTile) =>
                {
                    var oldWorth = CityWorth(city);
                    city.Growth -= 1;
                    city.Xp -= 1;
                    worthLoss = oldWorth - CityWorth(city);
                    cityOwner = cityTile.Owner;
                });
                // Score belongs to the city's owner. Starvation penalties are
                // recomputed from the city's clamped worth, not a flat loss.
                if (s.GetPlayer(cityOwner) is { } owner)
                    owner.Score -= worthLoss;
                break;
            }

            case KillUnitAction a:
                // A killed centipede head hands its turn state to its first segment: the segment takes the
                // head's moved and attacked flags (142 of 142 random-play head deaths; fuzz_r4 g000283 seq 31956,
                // 46120; an unspent head removed by its city's super unit refreshes the segment, g000398 seq 4162).
                if (s.UnitAt(a.Coordinates) is { Follower: not 0 } head && FindUnit(s, head.Follower) is { } next)
                {
                    next.Moved = head.Moved;
                    next.Attacked = head.Attacked;
                }
                RemoveUnit(s, a.Coordinates);
                break;

            case DestroyResourceAction a: s.Tile(a.Coordinates).Resource = null; break;

            case EmbarkAction a:
            {
                // The embarking unit is stored whole inside a new carrier unit.
                // Ledger (132/132 live, v2 traces): the carrier takes the next id
                // and the engine consumes one more — embark always spends two.
                var passenger = RequireUnit(s, a.Coordinates);
                var carrier = new UnitState
                {
                    Id = s.NewUnitId(),
                    Owner = passenger.Owner,
                    Type = CarrierFor(passenger.Type),
                    // The carrier shares the passenger's health both ways.
                    Hp = passenger.Hp,
                    Moved = true,
                    Attacked = true,
                    CreatedTurn = s.Turn,
                    X = passenger.X,
                    Y = passenger.Y,
                    Direction = passenger.Direction,
                    Home = passenger.Home,
                    Passenger = passenger,
                };
                // The boat carries the unit's effects (poison, invisibility...). A cloak's
                // boat is hidden only if the cloak was (a cloak created on water is not).
                carrier.Effects.AddRange(passenger.Effects);
                s.NewUnitId();
                s.Tile(a.Coordinates).Unit = carrier;
                // EmbarkAction: a stomping carrier hits its neighbours (ActionUtils.AreaDamage: no peace partner, no
                // zero-damage hit, no unit hidden from it; fwd_r3 g000051 seq 8953).
                if (s.Data?.UnitHasAbility(carrier.Type,"stomp") == true) RecordAreaDamage(s, carrier, a.Coordinates);
                break;
            }

            case DisembarkAction a:
            {
                var carrier = RequireUnit(s, a.Coordinates);
                var u = carrier.Passenger ?? carrier;
                u.Hp = carrier.Hp;
                u.X = a.Coordinates.X;
                u.Y = a.Coordinates.Y;
                u.Direction=carrier.Direction;
                u.Moved = true;
                u.Attacked = true;
                s.Tile(a.Coordinates).Unit = u;
                break;
            }

            case CityLevelUpAction a:
                AdjustCity(s, a.Coordinates, city =>
                {
                    // Population beyond the level's need (level + 1) carries over: 6 at level 3 leaves 2
                    // (fuzz_r3 g000212 seq 10222).
                    city.Xp = Math.Max(0, city.Xp - (city.Level + 1));
                    city.Level += 1;
                    city.Upgrade = (city.Upgrade - 1) & 0xFFFF;
                });
                break;

            case CaptureCityAction a: ExecuteCapture(s, a); break;

            case ExpandCityAction a:
                var border = RequireCity(s, a.Coordinates).BorderSize;
                ClaimRing(s, a.PlayerId, a.Coordinates, border);
                break;

            case HealAction a:
            {
                var u = RequireUnit(s, a.Coordinates);
                // A poisoned unit is cured instead of healed.
                if (u.HasEffect(EffectPoisoned))
                {
                    u.RemoveEffect(EffectPoisoned);
                    u.Passenger?.RemoveEffect(EffectPoisoned);
                    break;
                }
                // Veterans heal up to their raised maximum (+50); a carrier heals
                // up to its passenger's maximum.
                var maxHp = s.Data?.UnitMaxHp(u.Type) ?? 100;
                var veteran = u.PromotionLevel > 0;
                if (u.Passenger is { } carried)
                {
                    maxHp = s.Data?.UnitMaxHp(carried.Type) ?? 100;      // a pirate (150) carrying a dagger heals to 100
                    veteran |= carried.PromotionLevel > 0;
                }
                if (veteran) maxHp += 50;
                var missing = Math.Max(0, maxHp - u.Hp);
                var tile = s.Tile(a.Coordinates);
                // Calibrated: 40 HP per heal inside the unit's own territory,
                // 20 HP outside, clamped to full health.
                var heal = a.FixedHealAmount != 0 ? a.FixedHealAmount
                    : a.HealAmount != 0 ? a.HealAmount
                    : s.AreAllies(u.Owner, tile.Owner) ? 40 : 20;
                u.Hp += Math.Min(missing, heal);
                break;
            }

            case RecoverAction a:
            {
                var u = RequireUnit(s, a.Coordinates);
                u.Moved = true;
                u.Attacked = true;
                break;
            }

            case ImprovementLevelUpAction a:
                AdjustCityOrImprovement(s, a.Coordinates, imp => imp.Level += 1);
                break;

            case UpgradeAction a:
                var up = Player(s, a.PlayerId);
                up.Stars -= a.Cost;
                var target = RequireUnit(s, a.Coordinates);
                var oldType = target.Type;
                target.Type = a.Type;
                // The upgraded unit is a fresh UnitState that keeps id, owner and
                // passenger: born this turn, no turn-end position. Creating it takes
                // an id (restored afterwards) plus one for a carrier's passenger
                // slot (boats: +2, 99/99 live; dragon growth: +1).
                target.CreatedTurn = s.Turn;
                target.PrevEnd = default;
                target.Leader = 0;
                s.NewUnitId();
                if (s.Data?.UnitCanCarry(a.Type) == true)
                    s.NewUnitId();
                else if (s.Data is { } growData)
                    // A grown unit keeps its damage: health rises by the difference of the
                    // two types' maxima (egg 90/100 -> baby dragon 140/150; bug egg -> larva unchanged).
                    target.Hp += growData.UnitMaxHp(a.Type) - growData.UnitMaxHp(oldType);
                break;

            case ExamineRuinsAction a:
            {
                // The explorer reward spawns a temporary explorer unit, which
                // takes an id even though it never persists on the board.
                if (a.Reward == RuinsRewardExplorer) s.NewUnitId();
                var tile = s.Tile(a.Coordinates);
                tile.Improvement = null;
                if (a.Reward == 9) Rules.Resources.LostCity(s,a.Coordinates,a.PlayerId);
                if (tile.Unit is { } examinee)
                {
                    examinee.RemoveEffect(7);
                    examinee.Moved = true;
                    examinee.Attacked = true;
                }
                break;
            }

            case CityRewardAction a:
                RequireCity(s, a.Coordinates).Rewards.Add(a.Reward);
                // Only reward 5 (border growth) appears in the current traces:
                // border_size +1, with the ring claimed by a following ExpandCityAction.
                if (a.Reward == 5)
                    AdjustCity(s, a.Coordinates, city => city.BorderSize += 1);
                // Explorer rewards consume an id for the spawned explorer
                // (live-capture ledger: 9/9 next_unit_id jumps of exactly one).
                else if (a.Reward == 4)
                    s.NewUnitId();
                break;

            case UpdateRoutesAction:
                // The engine recomputes every player's route network; the action's
                // own tile list is null in traces. See Rules/Routes.cs.
                Rules.Routes.Update(s);
                break;

            case ModifyProductionAction a:
                AdjustCity(s, a.Source, city => city.Production += a.Amount);
                break;

            case ConnectCityAction a:
                AdjustCity(s, a.Coordinates, city => city.ConnectedToCapitalOfPlayer = a.PlayerId);
                break;

            case DisconnectCityAction a:
                AdjustCity(s, a.Coordinates, city => city.ConnectedToCapitalOfPlayer = 0);
                break;

            case PromoteAction a:
            {
                var u = RequireUnit(s, a.Coordinates);
                if (u.Passenger is { } promotedPassenger)
                {
                    // A carrier is promoted through its passenger; the carrier takes
                    // the passenger's full veteran health (transport + swordsman: 200).
                    promotedPassenger.PromotionLevel += 1;
                    promotedPassenger.IsVeteran = true;
                    u.Hp = (s.Data?.UnitMaxHp(promotedPassenger.Type) ?? 100) + 50;
                    break;
                }
                u.PromotionLevel += 1;
                u.IsVeteran = true;
                // Calibrated: promotion sets health to full plus 50 — the sum
                // may exceed the base maximum and is not capped by it.
                u.Hp = (s.Data?.UnitMaxHp(u.Type) ?? 100) + 50;
                break;
            }

            case WipePlayerAction a:
                // The wiped player is recorded as killed on the current turn,
                // which also removes them from the EndTurn rotation.
                if (s.GetPlayer(a.TargetPlayerId) is { } wiped)
                {
                    wiped.KilledTurn = s.Turn;
                    wiped.KillerId = a.PlayerId;
                }
                if (s.GetPlayer(a.PlayerId) is { } wiper)
                    wiper.WipeOuts += 1;
                break;

            case ExploreAction a:
            {
                // Reveals exactly one tile (v2 traces: 677/677); the move that
                // explores a neighbourhood pushes one ExploreAction per tile.
                var explored = s.Tile(a.Coordinates).ExploredBy;
                if (!explored.Contains(a.PlayerId)) explored.Add(a.PlayerId);
                break;
            }

            case MeetAction a:
            {
                // Only the acting player learns of the other; the reverse meeting
                // is a separate MeetAction.
                var known = Player(s, a.PlayerId).KnownPlayers;
                if (!known.Contains(a.OtherPlayerId)) known.Add(a.OtherPlayerId);
                Player(s, a.PlayerId).Relations[a.OtherPlayerId] = s.Relation(a.PlayerId, a.OtherPlayerId) with { FirstMeet = s.Turn };
                break;
            }

            case ImprovementLevelDownAction a:
                AdjustCityOrImprovement(s, a.Coordinates, imp => imp.Level -= a.Amount);
                break;

            case CreateResourceAction a:
                // e.g. a sanctuary attracting wild game (Reason = Attract).
                s.Tile(a.Coordinates).Resource = a.Type;
                break;

            case ChangeCityConnectionAction a:
                // A captured city's capital connection passes to the captor.
                AdjustCity(s, a.Coordinates, city => city.ConnectedToCapitalOfPlayer = a.PlayerId);
                break;

            case FreezeTileAction a:
            {
                // Polaris freezing: the tile takes the Polaris climate, and
                // water/ocean turn to ice. Altitude is kept (-1 water, -2 ocean),
                // which is how thawing knows what to restore.
                var tile = s.Tile(a.Coordinates);
                // The climate is the freezer's own tribe: a non-Polaris player with captured
                // mooni freezes tiles to its tribe's climate (fuzz_r2 g000029 seq 3696).
                tile.Climate = s.Players.TryGetValue(a.PlayerId, out var freezer) ? freezer.TribeId : TribePolaris;
                if (tile.Terrain == TerrainWater || tile.Terrain == TerrainOcean)
                {
                    tile.Terrain = TerrainIce;
                }
                break;
            }

            case ClimateChangeAction a:
                s.Tile(a.Coordinates).Climate = a.Climate;
                break;

            case FreezeUnitAction a:
                // A carrier's passenger is frozen with it.
                if (s.UnitAt(a.Target) is { } frozen)
                {
                    if(s.InBounds(a.Origin) && a.Origin!=new WorldCoordinates(-1,-1))
                    {
                        if(s.UnitAt(a.Origin) is {} iceArcher) iceArcher.Direction=DirectionTo(a.Origin,a.Target);
                        frozen.Direction=DirectionTo(a.Target,a.Origin);
                    }
                    Rules.Diplomacy.RecordAttack(s, a.PlayerId, frozen.Owner);
                    var wasAlive=frozen.Hp>0;
                    frozen.Hp = Math.Max(0,frozen.Hp-a.Damage);
                    // A damaging freeze is a hit: it ends a boost like an attack does; a freeze of 0 keeps it
                    // (fuzz_r2 g000080 seq 11148).
                    if (a.Damage > 0) frozen.RemoveEffect(EffectBoost);
                    if(wasAlive && frozen.Hp==0)
                    {
                        Player(s,frozen.Owner).Casualties++;Player(s,a.PlayerId).Kills++;
                        if(s.InBounds(a.Origin) && s.UnitAt(a.Origin) is {} killer && s.Data?.UnitHasAbility(killer.Type,"static")!=true) killer.Xp++;
                    }
                    AddEffect(frozen, EffectFrozen);
                    // A boat that came out of a ruin with its passenger aboard is frozen alone (GameState.RuinCarriers).
                    if (frozen.Passenger is { } fp && !s.RuinCarriers.Contains(frozen.Id)) AddEffect(fp, EffectFrozen);
                    frozen.Moved = true;
                    frozen.Attacked = true;
                }
                break;

            case BreakIceAction a:
            {
                // BreakIceAction.ExecuteDefault: the ice becomes ocean, or shallow water when one of its four
                // orthogonal neighbours (MapDataExtensions.GetArea(c, 1, false, false)) is land that is not
                // ice: field, forest or mountain (TileData.IsLand). Altitude plays no part (6,016 of 6,016
                // random-play breaks; the altitude guess missed fuzz_r4 g000424 seq 3421).
                var tile = s.Tile(a.Coordinates);
                if (tile.Terrain == TerrainIce)
                {
                    var shore = new[] { (1, 0), (-1, 0), (0, 1), (0, -1) }.Any(d =>
                        s.InBounds(new WorldCoordinates(tile.X + d.Item1, tile.Y + d.Item2))
                        && s.Tile(new WorldCoordinates(tile.X + d.Item1, tile.Y + d.Item2)).Terrain is 3 or 4 or 5);
                    tile.Terrain = shore ? TerrainWater : TerrainOcean;
                }
                break;
            }

            case BreakIceAreaAction a:
                // The breaking unit spends its turn; the tiles thaw via the
                // BreakIceActions this pushes.
                if (s.UnitAt(a.Coordinates) is { } breaker)
                {
                    breaker.Moved = true;
                    breaker.Attacked = true;
                }
                break;

            case PoisonUnitAction a:
                if (s.UnitAt(a.Target) is { } poisoned)
                {
                    AddEffect(poisoned, EffectPoisoned);
                    if (poisoned.Passenger is { } pp) AddEffect(pp, EffectPoisoned);
                }
                break;

            case CoordinatesAction { TypeName: "FloodTileAction", Coordinates: { } flood }:
                if (!s.Tile(flood).Effects.Contains(TileEffectFlooded)) s.Tile(flood).Effects.Add(TileEffectFlooded);
                break;

            case OpponentAction { TypeName: "BreakPeaceAction" } a:
                Rules.Diplomacy.SetPeace(s, a.PlayerId, a.OpponentId, false);
                // Breaking a peace treaty spends the breaker's units for the turn (moved and
                // attacked), except those standing inside the former partner's borders, which
                // are left as they were (26,000 unit observations, random-play fuzzing).
                foreach (var t in s.Grid)
                    if (t.Unit is { } u && u.Owner == action.PlayerId && t.Owner != a.OpponentId)
                    {
                        u.Moved = true;
                        u.Attacked = true;
                    }
                break;

            case CoordinatesAction { TypeName: "BuildRoadAction", Coordinates: { } road }:
                s.Tile(road).Road = true;
                break;

            case CoordinatesAction { TypeName: "HideAction", Coordinates: { } hideAt }:
                if (s.UnitAt(hideAt) is { } hider)
                {
                    AddEffect(hider, EffectInvisible);
                    if (hider.Passenger is { } hidden) AddEffect(hidden, EffectInvisible);
                    hider.Moved = true;
                    hider.Attacked = true;
                }
                break;

            case CoordinatesAction { TypeName: "ExplodeUnitAction", Coordinates: { } explosion }:
                if (s.UnitAt(explosion) is { } exploding) RecordAreaAttack(s, exploding.Owner, explosion);
                RemoveUnit(s, explosion);
                break;

            case CoordinatesAction { TypeName: "DisbandUnitAction", Coordinates: { } gone }:
                RemoveUnit(s, gone);
                break;

            case CoordinatesAction { TypeName: "BoostAction", Coordinates: { } boostAt }:
                // A shaman's swarm boosts its neighbours (UnitEffect 6, 2/2 samples).
                // A boat's passenger is boosted with it (fuzz_r3 g000633 seq 4472).
                if (s.UnitAt(boostAt) is { } boosted) { AddEffect(boosted, EffectBoost); if (boosted.Passenger is { } bp) AddEffect(bp, EffectBoost); }
                break;

            case EatAction a:
                ExecuteEat(s, a);
                break;

            case CoordinatesAction { TypeName: "DestroyImprovementAction", Coordinates: { } destroyed }:
            {
                // The improvement goes; a route opener (port, outpost, mycelium, bridge, atoll) takes
                // the road flag its BuildRoadAction set with it. Population effects arrive as
                // DecreasePopulationActions of their own.
                // An improvement built on a resource leaves that resource behind, whatever covers the tile now
                // (a mine with spores exploded onto it gives back its metal: fuzz_pilot g000009 seq 2631).
                var tile = s.Tile(destroyed);
                if (tile.Improvement is { } gone)
                {
                    if (s.Data!.RouteOpeners.ContainsKey(gone.Type)) tile.Road = false;
                    if (s.Data.ImprovementRequiresResource.TryGetValue(gone.Type, out var resource)) tile.Resource = resource;
                }
                tile.Improvement = null;
                break;
            }

            case CoordinatesAction { TypeName: "DecomposeAction", Coordinates: { } decomposing }:
                // Cymanti decompose: the improvement is marked (effect 0) and destroyed at the
                // owner's next end of turn by a DestroyImprovementAction.
                if (s.Tile(decomposing).Improvement is { } marked && !marked.Effects.Contains(ImprovementEffectDecomposing))
                    marked.Effects.Add(ImprovementEffectDecomposing);
                break;

            case ModifyScoreAction a:
                if (s.Tile(a.Target).Improvement is { } scored) scored.BaseScore += a.Amount;
                break;

            case ClearTileEffectAction a:
            {
                s.Tile(a.Target).Effects.Remove(a.Effect);
                // The clearing unit spends its turn, a second action (DoubleReady) included, like an
                // explorer at ruins.
                if (a.TriggeredByUnit && s.UnitAt(a.Target) is { } clearer)
                {
                    clearer.RemoveEffect(7);
                    clearer.Moved = true;
                    clearer.Attacked = true;
                }
                break;
            }

            case CoordinatesAction:
                // BoostOthersAction / HealOthersAction /
                // DestroyEmbassyAction: effects handled by the actions they push
                // or by their command; calibrated below as traces show more.
                break;

            case ConvertAction a:
                // The target defects to the converter's player and joins the
                // converting unit's city.
                if (s.UnitAt(a.Target) is { } convert)
                {
                    convert.Owner = a.PlayerId;
                    convert.Moved = true;
                    convert.Attacked = true;
                    // The convert joins the converting player's capital, with any
                    // passenger it carries. Without its capital (captured, though still flagged as the
                    // player's) the player's first city in tile order (row by row) takes it
                    // (fuzz_r3 g000155 seq 1366, g000136 seq 7483).
                    var capital = CapitalOf(s, a.PlayerId) is { } c && s.Tile(c).Owner == a.PlayerId ? c : (WorldCoordinates?)null;
                    var firstCity = s.Grid.Where(t => t.Owner == a.PlayerId && t.Improvement?.Type == ImprovementState.TypeCity)
                        .OrderBy(t => t.Y).ThenBy(t => t.X).Select(t => (WorldCoordinates?)new WorldCoordinates(t.X, t.Y)).FirstOrDefault();
                    convert.Home = s.Data?.UnitHasAbility(convert.Type,"independent")==true?new(-1,-1):capital ?? firstCity ?? convert.Home;
                    if (convert.Passenger is { } convertedPassenger)
                    {
                        convertedPassenger.Owner = a.PlayerId;
                        convertedPassenger.Home = convert.Home;
                    }
                }
                break;

            case BubbleAction a:
                if (FindUnit(s, a.UnitId) is { } bubbled)
                {
                    if (a.AddBubble) AddEffect(bubbled, EffectBubble);
                    else bubbled.RemoveEffect(EffectBubble);
                }
                break;

            case InfiltrateAction a:
                // The infiltrator is spent entering the city (the garrison turns only when the reward hits it).
                s.Tile(a.Origin).Unit = null;
                break;

            case InfiltrationRewardAction a:
                // Infiltration hits with a full-health virtual dagger. Terrain,
                // fortification and defender health affect damage normally.
                if (s.Tile(a.Coordinates).Improvement is { } robbed && !robbed.Effects.Contains(ImprovementEffectRobbed))
                    robbed.Effects.Add(ImprovementEffectRobbed);
                if (s.UnitAt(a.Coordinates) is { } garrison)
                {
                    garrison.Direction=DirectionTo(a.Coordinates,new(-1,-1));
                    // InfiltrationRewardAction.ExecuteDefault fights with a fresh unit of the infiltrator's type (a Moth's
                    // Poison, a Cloak's Rebellion).
                    var striker = a.UnitType != 0 ? a.UnitType : UnitDagger;
                    var dagger = new UnitState { Type = striker, Owner = a.PlayerId,
                        Hp = s.Data?.UnitMaxHp(striker) ?? 100, X = a.Coordinates.X, Y = a.Coordinates.Y };
                    var damage = Rules.Combat.AttackDamage(s, dagger, garrison);
                    var alive = garrison.Hp > 0;
                    garrison.Hp = Math.Max(0, garrison.Hp - damage);
                    // ActionUtils.PerformAttack: being hit ends a boost (fwd_r3 g000025 seq 14785).
                    garrison.RemoveEffect(EffectBoost);
                    garrison.Passenger?.RemoveEffect(EffectBoost);
                    if (alive && garrison.Hp == 0)
                    {
                        Player(s, garrison.Owner).Casualties++;
                        Player(s, a.PlayerId).Kills++;
                    }
                }
                break;

            case OpponentAction { TypeName: "PeaceTreatyAction" } a:
                Rules.Diplomacy.SetPeace(s, a.PlayerId, a.OpponentId, true);
                break;

            case PeaceResponseAction a:
                if (a.Accepted) Rules.Diplomacy.SetPeace(s, a.PlayerId, a.SenderId, true);
                break;

            case OpponentAction { TypeName: "DestroyEmbassyAction" } a:
                Player(s, a.OpponentId).Relations[a.PlayerId] = s.Relation(a.OpponentId,a.PlayerId) with { EmbassyLevel = 0 };
                if (s.Embassies.TryGetValue(a.PlayerId,out var existing)) existing.Remove(a.OpponentId);
                break;

            case EstablishEmbassyAction a:
                if (!s.Embassies.TryGetValue(a.PlayerId, out var embassies))
                    s.Embassies[a.PlayerId] = embassies = new HashSet<int>();
                var embassyCount = Player(s,a.PlayerId).RelationsKnown
                    ? s.Players.Values.Count(p => s.Relation(p.Id,a.PlayerId).EmbassyLevel > 0) : embassies.Count;
                Player(s, a.PlayerId).Stars -= Rules.Economy.EmbassyCost(embassyCount);
                embassies.Add(a.OpponentId);
                Player(s, a.OpponentId).Relations[a.PlayerId] = s.Relation(a.OpponentId,a.PlayerId) with { EmbassyLevel = 1, EmbassyBuildTurn = s.Turn };
                break;

            case UnmodelledAction:
                throw new NotSupportedException($"unmodelled action {action.TypeName}");

            case HoudiniAction:                 // HoudiniAction.Execute is empty
            case RunDeferredAction:
            case UpdateCityConnectionsAction:
            case Forward.TaskAction:
            case ReselectAction:
                // Carries no fields of its own. Every observed instance closes a
                // StayCommand, whose exhausting of the unit is the command's own
                // work (Commands/CommandExecutor.cs); schema 2.2 shows the
                // deferred action itself changes nothing observable.
                break;

            case RevealAction a:
                var revealed = RequireUnit(s,a.Coordinates);
                revealed.RemoveEffect(3);
                revealed.Passenger?.RemoveEffect(3);
                // Commands without a revealing unit (BreakIce, for one) report Origin (-1,-1).
                if(s.InBounds(a.Origin) && s.UnitAt(a.Origin) is {} revealer) revealer.Direction=DirectionTo(a.Origin,a.Coordinates);
                break;

            default:
                throw new ArgumentException($"unhandled action {action.TypeName}");
        }

        s.Sequence++;
    }

    private static PlayerState Player(GameState s, int id) =>
        s.GetPlayer(id) ?? throw new InvalidOperationException($"player {id} not in state");

    private static UnitState RequireUnit(GameState s, WorldCoordinates c) =>
        s.UnitAt(c) ?? throw new InvalidOperationException($"no unit at {c.X},{c.Y}");

    private static ImprovementState RequireCity(GameState s, WorldCoordinates c) =>
        s.Tile(c).Improvement ?? throw new InvalidOperationException($"no city at {c.X},{c.Y}");

    private static void AdjustCity(GameState s, WorldCoordinates c, Action<ImprovementState> f)
    {
        var city = RequireCity(s, c);
        f(city);
    }

    /// <summary>
    /// Population actions address a city directly via Target when present;
    /// otherwise the city is the Source tile's ruling city (or the tile's own
    /// improvement for a capital).
    /// </summary>
    private static void AdjustCityForPopulation(GameState s, WorldCoordinates source, WorldCoordinates? target, Action<ImprovementState> f)
    {
        if (target is { } t)
        {
            AdjustCity(s, t, f);
            return;
        }
        AdjustRuledCity(s, source, f);
    }

    /// <summary>
    /// Population actions address a city through any tile it rules: the city
    /// is the tile's ruling city, or the tile's own improvement for the
    /// capital itself.
    /// </summary>
    private static void AdjustRuledCity(GameState s, WorldCoordinates c, Action<ImprovementState> f) =>
        AdjustRuledCity(s, c, (city, _) => f(city));

    private static void AdjustRuledCity(GameState s, WorldCoordinates c, Action<ImprovementState, TileData> f)
    {
        var tile = s.Tile(c);
        var cityTile = tile.RulingCity is { } rc && s.Tile(rc).Improvement != null ? s.Tile(rc) : tile;
        var city = cityTile.Improvement ?? throw new InvalidOperationException($"no city ruling {c.X},{c.Y}");
        f(city, cityTile);
    }


    /// <summary>
    /// What a city contributes to its owner's score, as paid to a captor:
    /// 50 + 50 per level + 5 per point of level progress, less 100 for each
    /// missing population below the level threshold, clamped at zero.
    /// </summary>
    private static int CityWorth(ImprovementState? city)
    {
        var level = Math.Max(1, city?.Level ?? 1);
        var xp = city?.Xp ?? 0;
        // The city's own base score (park rewards) counts before the clamp at zero
        // (7,267 of 7,267 random-play population losses).
        return Math.Max(0, 50 + 50 * level + 5 * xp + Math.Min(0, xp) * 100 + (city?.BaseScore ?? 0));
    }

    private static void AdjustCityOrImprovement(GameState s, WorldCoordinates c, Action<ImprovementState> f)
    {
        var imp = RequireCity(s, c);
        f(imp);
    }

    private const int MoveReasonCommand = 0;
    private const int MoveReasonAttack = 1;
    private const int MoveReasonPush = 2;
    private const int EffectBoost = 6;
    private const int UnitSegment = 34;

    /// <summary>Removes a unit, unlinking it from its centipede leader.</summary>
    private static void RemoveUnit(GameState s, WorldCoordinates at)
    {
        if (s.UnitAt(at) is not { } gone) return;
        if (gone.Leader != 0 && FindUnit(s, gone.Leader) is { } leader && leader.Follower == gone.Id)
            leader.Follower = 0;
        s.Tile(at).Unit = null;
    }

    /// <summary>
    /// A centipede eats (EatAction.ExecuteDefault, read off the native code): the Eater
    /// is the chain's tail. Starting behind it (the opposite of its facing) and fanning
    /// out 0, -1, +1, -2, +2, -3, +3, -4 directions, the first empty neighbour a segment
    /// could step onto from the tail (PathFinder.IsTileAccessible) gets a new segment
    /// (next unit id), linked in behind the tail.
    /// </summary>
    private static void ExecuteEat(GameState s, EatAction a)
    {
        if (FindUnit(s, a.Eater) is not { } eater) return;
        var directions=new WorldCoordinates[]{new(-1,-1),new(-1,0),new(-1,1),new(0,1),new(1,1),new(1,0),new(1,-1),new(0,-1)};
        var facing = eater.Direction;
        if (!eater.DirectionKnown)
        {
            // Facing is not in every trace: a tail that just moved faces away from where it came
            // from; otherwise assume it faces away from the commanded head's origin.
            if (s.LastMoveUnit == eater.Id && s.LastMoveCommand == s.CurrentCommandIndex && s.InBounds(s.LastMoveFrom))
                facing = Rules.Movement.DirectionOf(s.LastMoveFrom, new(eater.X, eater.Y));
            else if (a.CommandOrigin is { } origin && origin != new WorldCoordinates(eater.X, eater.Y))
                facing = Rules.Movement.DirectionOf(origin, new(eater.X, eater.Y));
        }
        var opposite = facing >= 8 ? facing : (facing + 4) % 8;
        var eaterTile = s.Tile(new(eater.X, eater.Y));
        var probe = new UnitState { Owner = a.PlayerId, Type = UnitSegment, Leader = eater.Id };
        var settings = Rules.Movement.CreateForUnit(s, probe);
        WorldCoordinates? spawn = null;
        for (var i = 0; i < 8 && spawn == null; i++)
        {
            var offset = (i % 2 == 0 ? 1 : -1) * ((i + 1) / 2);
            var direction = directions[((8 + offset + opposite) % 8 + 8) % 8];
            var candidate = new WorldCoordinates(eater.X + direction.X, eater.Y + direction.Y);
            if (!s.InBounds(candidate) || s.UnitAt(candidate) != null) continue;
            if (Rules.Movement.IsTileAccessible(s, s.Tile(candidate), eaterTile, settings)) spawn = candidate;
        }
        if(spawn is not {} at) return;
        var segment = new UnitState
        {
            Id = s.NewUnitId(), Owner = eater.Owner, Type = UnitSegment,
            Hp = s.Data?.UnitMaxHp(UnitSegment) ?? 100, Moved = true, Attacked = true,
            CreatedTurn = s.Turn, X = at.X, Y = at.Y, Home = new WorldCoordinates(-1, -1),
            Direction=InitialDirection(s,at),
            DirectionKnown=true,
            Leader = eater.Id,
        };
        eater.Follower = segment.Id;
        s.Tile(at).Unit = segment;
    }
    private const int TribePolaris = 16;
    private const int TerrainWater = 1;
    private const int TerrainOcean = 2;
    private const int TerrainIce = 6;
    private const int EffectFrozen = 0;
    private const int EffectPoisoned = 1;
    private const int EffectInvisible = 3;
    private const int EffectBubble = 4;
    private const int TileEffectFlooded = 1;
    private const int TileEffectTentacle = 3;
    private const int ImprovementEffectDecomposing = 0;
    private const int ImprovementRoad = 3;
    private const int ImprovementEffectRobbed = 1;
    private const int UnitCloak = 38;
    private const int UnitCloakBoat = 39;
    private const int UnitDagger = 37;
    private const int UnitMermaidDagger = 51;
    private const int UnitPirate = 40;
    private const int UnitWarrior = 2;

    private static WorldCoordinates? CapitalOf(GameState s, int playerId)
    {
        foreach (var t in s.Grid)
            if (t.CapitalOf == playerId) return new WorldCoordinates(t.X, t.Y);
        return null;
    }

    private static void AddEffect(UnitState u, int effect)
    {
        if (!u.HasEffect(effect)) u.Effects.Add(effect);
    }
    private const int UnitGiant = 12;
    private const int UnitTransportship = 43;
    private const int UnitJuggernaut = 45;
    private const int RuinsRewardExplorer = 3;

    /// <summary>The carrier a unit embarks into: giants board a juggernaut, everything else a transport ship.</summary>
    private static int CarrierFor(int passengerType) => passengerType switch
    {
        UnitGiant => UnitJuggernaut,
        UnitCloak => UnitCloakBoat,
        UnitDagger => UnitPirate,
        _ => UnitTransportship,
    };

    private static void CreateUnit(GameState s, int owner, WorldCoordinates at, int type)
    {
        var tile = s.Tile(at);
        tile.Unit = new UnitState
        {
            Id = s.NewUnitId(),
            Owner = owner,
            Type = type,
            Hp = s.Data?.UnitMaxHp(type) ?? 100,
            PromotionLevel = 0,
            IsVeteran = false,
            Xp = 0,
            Moved = true,
            Attacked = true,
            CreatedTurn = s.Turn,
            X = at.X,
            Y = at.Y,
            Direction=InitialDirection(s,at),
            DirectionKnown=true,
            // Units created on a city tile belong to it (a Cymanti egg hatched in an enemy
            // city too); units spawned anywhere else (ruins, build-spawned animals) and the
            // daggers of an infiltrated enemy city have no home: (-1,-1).
            Home = tile.Improvement?.Type == ImprovementState.TypeCity && !(tile.Owner != owner && type is UnitDagger or UnitMermaidDagger)
                ? at : new WorldCoordinates(-1, -1),
        };
        // A 'carry' unit is created carrying a fresh warrior, which takes the
        // next id (live ledger: ruins rammership 106 -> 108).
        if (s.Data?.UnitCanCarry(type) == true)
        {
            var carrier = tile.Unit;
            carrier.Passenger = new UnitState
            {
                Id = s.NewUnitId(), Owner = owner, Type = UnitWarrior,
                Hp = s.Data.UnitMaxHp(UnitWarrior), Moved = true, Attacked = true,
                CreatedTurn = s.Turn, X = at.X, Y = at.Y, Home = carrier.Home,
                Direction=InitialDirection(s,at),DirectionKnown=true,
            };
        }
    }

    private static void ExecuteMove(GameState s, MoveAction a)
    {
        // The trace's Path runs destination-first (verified on multi-step moves).
        var destination = a.Path[0];
        var unit = FindUnit(s, a.UnitId);
        if (unit == null) throw new InvalidOperationException($"unit {a.UnitId} not found for move");

        var origin = new WorldCoordinates(unit.X, unit.Y);
        s.LastMoveUnit = unit.Id; s.LastMoveFrom = origin; s.LastMoveSequence = s.Sequence; s.LastMoveCommand = s.CurrentCommandIndex;
        if (s.Tile(destination).Improvement?.Type == ImprovementState.TypeCity)
            Rules.Diplomacy.RecordAttack(s, unit.Owner, s.Tile(destination).Owner);
        s.Tile(origin).Unit = null;
        unit.X = destination.X;
        unit.Y = destination.Y;
        if (a.Path.Count > 1)
        {
            var previous = a.Path[1];
            var dx = Math.Sign(destination.X - previous.X);var dy = Math.Sign(destination.Y - previous.Y);
            unit.Direction = (dx,dy) switch {(-1,-1)=>0,(-1,0)=>1,(-1,1)=>2,(0,1)=>3,(1,1)=>4,(1,0)=>5,(1,-1)=>6,(0,-1)=>7,_=>unit.Direction};
            unit.DirectionKnown=true;
        }
        // MoveAction.ExecuteDefault: any move but a push exhausts movement, except an
        // escaping unit's advance after an attack. 'Skate' units (mooni, battle sled,
        // ice fortress) that end a move off the ice lose the rest of their turn.
        var escapeAdvance = a.Reason == MoveReasonAttack && s.Data?.UnitHasAbility(unit.Type, "escape") == true;
        if (!unit.Moved) unit.Moved = a.Reason != MoveReasonPush && !escapeAdvance;
        if (s.Data?.UnitHasAbility(unit.Type, "skate") == true && s.Tile(destination).Terrain != TerrainIce && a.Reason != MoveReasonPush)
        {
            unit.Moved = true;
            unit.Attacked = true;
        }
        s.Tile(destination).Unit = unit;
        // Stomping and tentacled units hit their new neighbours (ActionUtils.AreaDamage); the
        // attacks register in diplomacy now, the strikes follow as actions.
        if (a.Reason != MoveReasonPush && (s.Data?.UnitHasAbility(unit.Type, "stomp") == true || IsJelly(s, unit)))
            RecordAreaDamage(s, unit, destination);
    }

    /// <summary>ActionUtils.AreaDamageDefault's diplomacy: every neighbour without an active peace treaty
    /// that the striker would damage and can see (not cloaked) counts as attacked.</summary>
    private static void RecordAreaDamage(GameState s, UnitState striker, WorldCoordinates center)
    {
        foreach (var t in Neighbours(s, center))
            if (t.Unit is { } victim && !Rules.Movement.HasActivePeaceTreaty(s, victim, striker.Owner)
                && Rules.Combat.AttackDamage(s, striker, victim) > 0 && !victim.HasEffect(EffectInvisible))
                Rules.Diplomacy.RecordAttack(s, striker.Owner, victim.Owner);
    }

    private static int InitialDirection(GameState s,WorldCoordinates at)
    {
        var dx=s.Width/2-at.X;var dy=s.Height/2-at.Y;
        var directions=new (int X,int Y)[]{(-1,-1),(-1,0),(-1,1),(0,1),(1,1),(1,0),(1,-1),(0,-1)};
        var best=0;var score=0;
        for(var i=0;i<8;i++)
        {
            var d=directions[i];var candidate=(d.X*dx+d.Y*dy)*(d.X*d.X+d.Y*d.Y==1?1393:985);
            if(candidate>score) {score=candidate;best=i;}
        }
        return best;
    }

    private static void RecordAreaAttack(GameState s, int player, WorldCoordinates position)
    {
        foreach (var tile in s.Grid)
            if (tile.Unit is { Hp: > 0 } victim && !s.AreAllies(player,victim.Owner) && s.Relation(player,victim.Owner).State!=3
                && tile.DistanceChebyshev(position) <= 1)
                Rules.Diplomacy.RecordAttack(s,player,victim.Owner);
    }

    private static UnitState? FindUnit(GameState s, int unitId)
    {
        foreach (var t in s.Grid)
            if (t.Unit?.Id == unitId)
                return t.Unit;
        return null;
    }

    private static int DirectionTo(WorldCoordinates from,WorldCoordinates to)
    {
        if(from==to)return 8;
        var dx=to.X-from.X;var dy=to.Y-from.Y;
        var directions=new (int X,int Y)[]{(-1,-1),(-1,0),(-1,1),(0,1),(1,1),(1,0),(1,-1),(0,-1)};
        var best=0;var score=0;
        for(var i=0;i<8;i++) {var d=directions[i];var value=(d.X*dx+d.Y*dy)*(d.X*d.X+d.Y*d.Y==1?1393:985);if(value>score){score=value;best=i;}}
        return best;
    }

    private static void ExecuteAttack(GameState s, AttackAction a)
    {
        var defender = s.UnitAt(a.Target);
        {
            if(s.UnitAt(a.Origin) is {} facing) facing.Direction=DirectionTo(a.Origin,a.Target);
            if(defender!=null) defender.Direction=DirectionTo(a.Target,a.Origin);
        }
        if (defender != null)
        {
            defender.Hp = Math.Max(0, defender.Hp - a.Damage);
            // A boosted unit loses the boost when it is hit (1 sample: a
            // boosted attacker hit by retaliation).
            defender.RemoveEffect(EffectBoost);
            defender.Passenger?.RemoveEffect(EffectBoost);   // and its passenger's (fuzz_r3 g000633 seq 5539)
            if (defender.Hp == 0)
            {
                if (s.GetPlayer(defender.Owner) is { } victim) victim.Casualties += 1;
                // Kill credit follows the striking unit's owner — a retaliation
                // carries the issuing command's PlayerId, not the retaliator's.
                // A splash kill is credited to the acting player.
                var creditId = a.Animation == AttackAction.AnimationSplash ? a.PlayerId
                    : s.UnitAt(a.Origin)?.Owner ?? -1;
                if (s.GetPlayer(creditId) is { } strikerPlayer)
                    strikerPlayer.Kills += 1;
            }
        }

        if (s.UnitAt(a.Origin) is not { } attacker) return;

        // Splash hits (a juggernaut's stomp while moving, splash damage) are
        // side effects of another action: the unit on the Origin tile keeps its
        // flags, but still gains the kill's XP (3/3).
        if (a.Animation == AttackAction.AnimationSplash)
        {
            if (defender is { Hp: 0 } && s.Data?.UnitHasAbility(attacker.Type, "static") != true)
                attacker.Xp += 1;
            return;
        }

        // AttackCommand predicts remaining attacks and sets the flags before
        // its actions run. Retaliation preserves the defending unit's flags.

        // Killing a unit grants XP except to 'static' units (giants, boats,
        // monsters); promotionLimit is not the criterion (sharks gain XP).
        if (defender is { Hp: 0 } && s.Data?.UnitHasAbility(attacker.Type, "static") != true)
            attacker.Xp += 1;
    }

    private static void ExecuteEndTurn(GameState s, EndTurnAction a)
    {
        if (s.GetPlayer(a.PlayerId) is { } endingPlayer)
            foreach (var pair in endingPlayer.Relations.ToArray())
                if (pair.Value.State == 3) endingPlayer.Relations[pair.Key] = pair.Value with { State = 0 };
        // Readying the ending player's units is EndTurnCommand's own work
        // (Commands/CommandExecutor.cs). Frozen lasts until its owner's turn ends.
        // Readying and thawing the ending player's units is EndTurnCommand's
        // own work (Commands/CommandExecutor.cs).
        // A robbed city recovers when its owner's turn ends.
        foreach (var t in s.Grid)
            if (t.Owner == a.PlayerId && t.Improvement?.Type == ImprovementState.TypeCity)
                t.Improvement.Effects.RemoveAll(e => e == ImprovementEffectRobbed);

        // Turn order: players 1..N then nature (255), wrapping back to the
        // first living player; the turn counter increments on the wrap.
        // Dead (wiped/resigned) players are skipped.
        var order = new List<int>();
        for (var id = 1; id <= HighestRealPlayerId(s); id++) order.Add(id);
        order.Add(PlayerState.NaturePlayerId);

        var from = order.IndexOf(a.PlayerId);
        var idx = from;
        do
        {
            idx = (idx + 1) % order.Count;
            if (idx == 0) s.Turn += 1;
        } while (idx != from && IsDead(s, order[idx]));

        s.ActivePlayerId = order[idx];
    }

    private static int HighestRealPlayerId(GameState s)
    {
        var max = 0;
        foreach (var id in s.Players.Keys)
            if (id != PlayerState.NaturePlayerId && id > max)
                max = id;
        return max;
    }

    private static bool IsDead(GameState s, int playerId) =>
        s.Players.TryGetValue(playerId, out var p) &&
        (p.ResignedTurn >= 0 || p.KilledTurn != 0);

    private static void ExecuteBuild(GameState s, BuildAction a)
    {
        // Only a 'manual' improvement (star fishing, canal: built by the unit standing there)
        // spends the unit: moved always goes true, attacked only when it had not moved yet.
        // Every other build leaves units alone (about 3,000 random-play builds with a unit on the tile).
        if (s.Data?.ImprovementHasAbility(a.Type, "manual") == true && s.Tile(a.Coordinates).Unit is { } builder && builder.Owner == a.PlayerId)
        {
            var hadMoved = builder.Moved;
            builder.Moved = true;
            if (!hadMoved) builder.Attacked = true;
        }

        if (a.DeductCost) Player(s, a.PlayerId).Stars -= s.Data?.ImprovementCost(a.Type) ?? 0;

        // 'unique' improvements (monuments, ice bank) are recorded per player.
        if (s.Data?.ImprovementIsUnique(a.Type) == true)
        {
            var built = Player(s, a.PlayerId).BuiltUniqueImprovements;
            if (!built.Contains(a.Type)) built.Add(a.Type);
        }

        // "Consumed" improvements (hunting, enchant animal, harvest fruit,
        // star fishing…) are one-shot actions: stars are spent, but no tile
        // state is ever created — the resource is cleared by a following
        // DestroyResourceAction.
        var tile = s.Tile(a.Coordinates);
        // gamedata "creates": tile effects (algae) and terrain changes (clear,
        // burn, grow forest).
        foreach (var eff in s.Data?.ImprovementCreatesEffects.GetValueOrDefault(a.Type) ?? new List<int>())
            if (!tile.Effects.Contains(eff)) tile.Effects.Add(eff);
        // (A created resource, e.g. burn forest's crop, arrives separately.)
        if (s.Data?.ImprovementCreatesTerrain.TryGetValue(a.Type, out var newTerrain) == true)
        {
            tile.Terrain = newTerrain;
            // Terrain conversion removes the old resource; a following
            // CreateResourceAction places the new one (burn forest -> crop).
            tile.Resource = null;
        }

        if (s.Data?.ImprovementIsConsumed(a.Type) == true) return;
        // Roads are a tile flag (BuildRoadAction); 'discrete' builds (algae)
        // leave no improvement object either.
        if (a.Type == ImprovementRoad || s.Data?.ImprovementHasAbility(a.Type, "discrete") == true) return;

        tile.Improvement = new ImprovementState
        {
            Type = a.Type,
            Level = a.Type == 48 ? Rules.BuildGeometry.BridgeLevel(s, a.Coordinates) : 0,
            Growth = 0,
            Xp = 0,
            Production = 1,
            BaseScore = s.Data?.ImprovementBaseScore(a.Type) ?? 0,
            BorderSize = 0,
            FoundedTurn = s.Turn,
            Founder = a.PlayerId,
            Owner = 0,
            Upgrade = 0,
            ConnectedToCapitalOfPlayer = 0,
        };
    }

    private static void ExecuteCapture(GameState s, CaptureCityAction a)
    {
        Rules.Diplomacy.RecordAttack(s, a.PlayerId, a.OldOwnerId);
        // A city with existing territory flips its ruled tiles to the captor;
        // a nature village (no ruled tiles yet) claims its border ring — the
        // 3×3 for a border_size-1 village. The capturing unit hops onto the
        // city tile and is marked as having acted.
        var city = s.Tile(a.Coordinates).Improvement;
        var ring = Math.Max(1, city?.BorderSize ?? 1);
        var hasTerritory = s.Grid.Any(t => t.RulingCity?.Equals(a.Coordinates) == true);

        foreach (var tile in s.Grid)
        {
            if (hasTerritory)
            {
                if (tile.RulingCity?.Equals(a.Coordinates) != true) continue;
            }
            else
            {
                if (tile.DistanceChebyshev(a.Coordinates) > ring) continue;
                if (tile.Owner != PlayerState.NoPlayerId) continue;
            }
            tile.Owner = a.PlayerId;
            tile.RulingCity = a.Coordinates;
        }

        if (s.GetPlayer(a.OldOwnerId) is { } old && a.OldOwnerId != PlayerState.NoPlayerId)
            old.Cities -= 1;
        if (s.GetPlayer(a.PlayerId) is { } captor)
        {
            captor.Cities += 1;
            // Calibrated (125/125, full_v2 + holdout_v21): the captor gains the
            // city's worth, independent of the action's Score field (0 in
            // traces). The old owner's loss is recorded by separate actions.
            captor.Score += CityWorth(city);
        }

        // Cities of a 'flooded' tribe (Aquarion) stand in flooded tiles; any
        // other captor drains the city tile.
        var cityTile = s.Tile(a.Coordinates);
        var captorTribe = s.GetPlayer(a.PlayerId)?.TribeId ?? 0;
        if (s.Data?.TribeHasAbility(captorTribe, "flooded") == true)
        {
            if (!cityTile.Effects.Contains(TileEffectFlooded)) cityTile.Effects.Add(TileEffectFlooded);
        }
        else
        {
            // ...and tile effect 4 with it (fuzz_r3 g000463 seq 13324; an Aquarion captor keeps it, seq 12733).
            cityTile.Effects.RemoveAll(e => e == TileEffectFlooded || e == 4);
        }

        // The previous owner's units supported by this city lose their home.
        // (Passengers inside carriers keep theirs.)
        foreach (var u in s.AllUnits())
            if (u.Home == a.Coordinates && u.Owner != a.PlayerId)
                u.Home = new WorldCoordinates(-1, -1);

        // The capturing unit now belongs to the city it took — unless it is
        // 'independent' (polytaurs), which never take a home.
        if (s.UnitAt(a.Coordinates) is { } onCity)
        {
            onCity.RemoveEffect(3);
            onCity.Moved = true;
            onCity.Attacked = true;
            if (s.Data?.UnitHasAbility(onCity.Type, "independent") != true) onCity.Home = a.Coordinates;
            if (onCity.Passenger is { } capPassenger && s.Data?.UnitHasAbility(capPassenger.Type, "independent") != true)
                capPassenger.Home = a.Coordinates;
        }
        else
        {
            // The capturing unit hops onto the city tile as part of the capture.
            var mover = FindAdjacentPlayerUnit(s, a.Coordinates, a.PlayerId);
            if (mover is { } m)
            {
                var origin = new WorldCoordinates(m.X, m.Y);
                s.Tile(origin).Unit = null;
                m.X = a.Coordinates.X;
                m.Y = a.Coordinates.Y;
                m.Moved = true;
                m.Attacked = true;
                if (s.Data?.UnitHasAbility(m.Type, "independent") != true) m.Home = a.Coordinates;
                s.Tile(a.Coordinates).Unit = m;
            }
        }
    }

    private static IEnumerable<UnitState> AllUnitsWithPassengers(GameState s)
    {
        foreach (var u in s.AllUnits())
        {
            yield return u;
            if (u.Passenger != null) yield return u.Passenger;
        }
    }

    private static UnitState? FindAdjacentPlayerUnit(GameState s, WorldCoordinates c, int owner)
    {
        for (var dy = -1; dy <= 1; dy++)
        for (var dx = -1; dx <= 1; dx++)
        {
            var n = new WorldCoordinates(c.X + dx, c.Y + dy);
            if (!s.InBounds(n)) continue;
            var u = s.UnitAt(n);
            if (u != null && u.Owner == owner && !(dx == 0 && dy == 0)) return u;
        }
        return null;
    }

    private static void ClaimRing(GameState s, int playerId, WorldCoordinates city, int ring)
    {
        foreach (var tile in s.Grid)
        {
            if (tile.DistanceChebyshev(city) != ring) continue;
            if (tile.Owner != PlayerState.NoPlayerId) continue;
            tile.Owner = playerId;
            tile.RulingCity = city;
        }
    }
}
