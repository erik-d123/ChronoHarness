"""PvP & Co-op Minecraft 1.21.4 showcase arenas: Mini BedWars (3v3), TNT Cannon Duel (3v3), Prep & Survive (Co-op)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from chronoharness.mc import ArenaManager, BlockSpec, MinecraftRcon
from embodied.spectator import Camera


@dataclass
class TeamBotSpec:
    bot_id: str
    team: str  # "red" | "blue" | "team1"
    username: str
    spawn_pos: tuple[float, float, float]
    items: list[tuple[str, int]]
    armor_color: int | None = None  # RGB int for dyed leather chestplate/helmet
    chestplate: str | None = None  # worn instead of the dyed leather chestplate


@dataclass
class ArenaMatchOutcome:
    task_id: str
    is_pvp: bool
    winner: str | None  # "red" | "blue" | "draw" | "pass" | "fail"
    passed: bool  # True for Co-op pass, or True if red won in PvP
    score_red: float
    score_blue: float
    duration_s: float
    summary: str
    metrics: dict[str, Any] = field(default_factory=dict)


class TeamArena(ABC):
    """World, team and gear setup shared by every live team arena."""

    task_id: str
    time_limit_s: float = 120.0
    spectate_until_respawn: bool = False
    symmetric_ties: bool = False  # Preserve historical timing-study rules by default.

    @abstractmethod
    def setup_world(self, rcon: MinecraftRcon, arena: ArenaManager) -> None:
        """Reset the arena and build the task world."""

    @abstractmethod
    def instructions_for(
        self,
        spec: TeamBotSpec,
        teammates: list[str],
        opponents: list[str],
    ) -> str:
        """Task brief, identical across harness levels."""

    def setup_teams_and_gear(self, rcon: MinecraftRcon, roster: list[TeamBotSpec]) -> None:
        """Assign Minecraft scoreboard teams (colored nametags, no friendly fire) and kit bots."""
        rcon.cmd("team remove red")
        rcon.cmd("team remove blue")
        rcon.cmd("team remove team1")
        rcon.cmd("team add red")
        rcon.cmd("team modify red color red")
        rcon.cmd("team modify red friendlyFire false")
        rcon.cmd("team add blue")
        rcon.cmd("team modify blue color blue")
        rcon.cmd("team modify blue friendlyFire false")
        rcon.cmd("team add team1")
        rcon.cmd("team modify team1 color green")
        rcon.cmd("team modify team1 friendlyFire false")
        for spec in roster:
            self.kit_bot(rcon, spec)

    def kit_bot(self, rcon: MinecraftRcon, spec: TeamBotSpec) -> None:
        u = spec.username
        x, y, z = spec.spawn_pos
        rcon.cmd(f"team join {spec.team} {u}")
        rcon.cmd(f"gamemode survival {u}")
        rcon.cmd(f"clear {u}")
        rcon.cmd(f"spawnpoint {u} {int(x)} {int(y)} {int(z)}")
        rcon.cmd(f"tp {u} {x} {y} {z}")
        rcon.cmd(f"effect clear {u}")
        rcon.cmd(f"effect give {u} minecraft:instant_health 1 10 true")
        rcon.cmd(f"effect give {u} minecraft:saturation 1 10 true")
        rcon.cmd(f"effect give {u} minecraft:fire_resistance 2 1 true")
        for item, count in spec.items:
            rcon.cmd(f"give {u} minecraft:{item} {count}")
        if spec.armor_color is not None:
            c = spec.armor_color
            rcon.cmd(f"item replace entity {u} armor.head with minecraft:leather_helmet[minecraft:dyed_color={c}] 1")
            chest = spec.chestplate or f"leather_chestplate[minecraft:dyed_color={c}]"
            rcon.cmd(f"item replace entity {u} armor.chest with minecraft:{chest} 1")

    @abstractmethod
    def on_poll(
        self,
        rcon: MinecraftRcon,
        arena: ArenaManager,
        elapsed_s: float,
        bot_states: dict[str, dict[str, Any]],
        roster: list[TeamBotSpec],
        state: dict[str, Any],
    ) -> dict[str, Any]:
        """Called every ~0.5s: enforce rules/respawns/waves, compute HUD + team objectives + early win."""


class ShowcaseArena(TeamArena):
    is_pvp: bool = True
    camera_angle: Camera

    @abstractmethod
    def build_roster(
        self,
        red_usernames: list[str],
        blue_usernames: list[str] | None = None,
    ) -> list[TeamBotSpec]:
        """Build full bot spawn specs for red (and blue if PvP)."""

    @abstractmethod
    def final_outcome(self, elapsed_s: float, roster: list[TeamBotSpec], state: dict[str, Any]) -> ArenaMatchOutcome:
        """Score the last accepted poll using its saved state only."""


class MiniBedWarsArena(ShowcaseArena):
    """
    3v3 Sky-Island Mini BedWars over a lava void (120s):
    - Red Island (x=0..8, z=-4..4, y=15), Red Bed at (2, 16, 0) & (1, 16, 0)
    - Center Bridge Island (x=15..19, z=-3..3, y=15)
    - Blue Island (x=26..34, z=-4..4, y=15), Blue Bed at (32, 16, 0) & (33, 16, 0)
    Break the enemy bed to disable their respawns, then eliminate all enemy players.
    """

    task_id = "mini_bedwars"
    is_pvp = True
    time_limit_s = 120.0
    camera_angle = (17.0, 29.0, -21.0, 0.0, 38.0)

    RED_BED_POS = (2, 16, 0)
    BLUE_BED_POS = (32, 16, 0)

    def build_roster(
        self,
        red_usernames: list[str],
        blue_usernames: list[str] | None = None,
    ) -> list[TeamBotSpec]:
        blue_usernames = blue_usernames or []
        kit = [
            ("iron_sword", 1),
            ("iron_pickaxe", 1),
            ("bow", 1),
            ("arrow", 24),
            ("cobblestone", 64),
            ("tnt", 4),
            ("flint_and_steel", 1),
            ("cooked_beef", 16),
        ]
        red_spawns = [(4.5, 16.5, -2.0), (4.5, 16.5, 0.5), (4.5, 16.5, 2.5)]
        blue_spawns = [(30.5, 16.5, -2.0), (30.5, 16.5, 0.5), (30.5, 16.5, 2.5)]
        out: list[TeamBotSpec] = []
        for i, u in enumerate(red_usernames):
            out.append(
                TeamBotSpec(
                    bot_id=f"red_{i + 1}",
                    team="red",
                    username=u,
                    spawn_pos=red_spawns[i % len(red_spawns)],
                    items=list(kit),
                    armor_color=14423100,  # crimson red
                )
            )
        for i, u in enumerate(blue_usernames):
            out.append(
                TeamBotSpec(
                    bot_id=f"blue_{i + 1}",
                    team="blue",
                    username=u,
                    spawn_pos=blue_spawns[i % len(blue_spawns)],
                    items=list(kit),
                    armor_color=3042525,  # cobalt blue
                )
            )
        return out

    def setup_world(self, rcon: MinecraftRcon, arena: ArenaManager) -> None:
        arena.clear_for_live_play()
        rcon.cmd("difficulty normal")
        rcon.cmd("time set 6000")
        rcon.cmd("gamerule keepInventory false")
        rcon.cmd("gamerule doImmediateRespawn true")
        # Clear sky volume up to y=35
        for y_min in (0, 18):
            rcon.cmd(f"fill -6 {y_min} -14 40 {y_min + 17} 14 minecraft:air")
        # Lava void floor at y=-1 (falling below y=6 kills immediately)
        rcon.cmd("fill -6 -1 -14 40 -1 14 minecraft:lava")

        # Red Island (x=0..8, z=-4..4, y=15)
        rcon.cmd("fill 0 14 -4 8 15 4 minecraft:stone_bricks")
        rcon.cmd("fill 0 15 -4 8 15 -4 minecraft:red_terracotta")
        rcon.cmd("fill 0 15 4 8 15 4 minecraft:red_terracotta")
        rcon.cmd("fill 0 15 -4 0 15 4 minecraft:red_terracotta")
        # Red Bed at (2,16,0) foot / (1,16,0) head + light starter wool cover
        rcon.cmd("setblock 1 16 0 minecraft:red_bed[facing=west,part=head]")
        rcon.cmd("setblock 2 16 0 minecraft:red_bed[facing=west,part=foot]")
        for bx, by, bz in [(2, 17, 0), (1, 17, 0), (3, 16, 0), (2, 16, -1), (2, 16, 1), (1, 16, -1), (1, 16, 1)]:
            rcon.cmd(f"setblock {bx} {by} {bz} minecraft:red_wool")

        # Center Island (x=15..19, z=-3..3, y=15) with gold block marker & cover pillars
        rcon.cmd("fill 15 14 -3 19 15 3 minecraft:polished_andesite")
        rcon.cmd("setblock 17 15 0 minecraft:gold_block")
        rcon.cmd("fill 17 16 -2 17 17 -2 minecraft:stone_bricks")
        rcon.cmd("fill 17 16 2 17 17 2 minecraft:stone_bricks")

        # Blue Island (x=26..34, z=-4..4, y=15)
        rcon.cmd("fill 26 14 -4 34 15 4 minecraft:stone_bricks")
        rcon.cmd("fill 26 15 -4 34 15 -4 minecraft:blue_terracotta")
        rcon.cmd("fill 26 15 4 34 15 4 minecraft:blue_terracotta")
        rcon.cmd("fill 34 15 -4 34 15 4 minecraft:blue_terracotta")
        # Blue Bed at (32,16,0) foot / (33,16,0) head + matching starter wool cover
        rcon.cmd("setblock 33 16 0 minecraft:blue_bed[facing=east,part=head]")
        rcon.cmd("setblock 32 16 0 minecraft:blue_bed[facing=east,part=foot]")
        for bx, by, bz in [(32, 17, 0), (33, 17, 0), (31, 16, 0), (32, 16, -1), (32, 16, 1), (33, 16, -1), (33, 16, 1)]:
            rcon.cmd(f"setblock {bx} {by} {bz} minecraft:blue_wool")

        # Safe barrier staging deck above center + move worldspawn off lava floor
        rcon.cmd("fill 15 29 -2 19 29 2 minecraft:barrier")
        rcon.cmd("setworldspawn 17 30 0")

    def instructions_for(self, spec: TeamBotSpec, teammates: list[str], opponents: list[str]) -> str:
        is_red = spec.team == "red"
        our_island = "x=0..8, z=-4..4, y=15" if is_red else "x=26..34, z=-4..4, y=15"
        our_bed = "(2, 16, 0)" if is_red else "(32, 16, 0)"
        enemy_island = "x=26..34, z=-4..4, y=15" if is_red else "x=0..8, z=-4..4, y=15"
        enemy_bed = "(32, 16, 0)" if is_red else "(2, 16, 0)"
        bridge_dir = "+X toward x=15..19 then x=26" if is_red else "-X toward x=19..15 then x=8"
        return "\n".join([
            f"ARENA: Mini BedWars 3v3 ({int(self.time_limit_s)}s real-time PvP)",
            f"You are {spec.username} on TEAM {spec.team.upper()}. Teammates: {', '.join(teammates)}. Enemies: {', '.join(opponents)}.",
            "MAP (y=15 sky islands over lava void! Do NOT walk off edges without bridging):",
            f"- YOUR island: {our_island} | YOUR BED: {our_bed} (covered in wool — keep it intact!)",
            "- CENTER island: x=15..19, z=-3..3, y=15 (6-block gap from each island)",
            f"- ENEMY island: {enemy_island} | ENEMY BED: {enemy_bed}",
            "GEAR: iron_sword, iron_pickaxe, bow + 24 arrows, 64 cobblestone, 4 TNT + flint_and_steel, 16 cooked_beef.",
            "RULES: While your bed is intact, deaths respawn on your island after 4s. Once a bed is destroyed (digging or TNT), any further death on that team is a FINAL KILL!",
            f"WIN CONDITION: Bridge {bridge_dir}, break the enemy bed at {enemy_bed}, and eliminate all enemy players (or hold your bed intact + break theirs by t={int(self.time_limit_s)}s).",
        ])

    def bed_intact(self, arena: ArenaManager, pos: tuple[int, int, int], expected: str) -> bool:
        return arena.block_matches(pos[0], pos[1], pos[2], f"minecraft:{expected}")

    def on_poll(
        self,
        rcon: MinecraftRcon,
        arena: ArenaManager,
        elapsed_s: float,
        bot_states: dict[str, dict[str, Any]],
        roster: list[TeamBotSpec],
        state: dict[str, Any],
    ) -> dict[str, Any]:
        events: list[str] = []
        eliminated: set[str] = state.setdefault("eliminated", set())
        if "prev_deaths" not in state:
            state["prev_deaths"] = {s.bot_id: int((bot_states.get(s.bot_id) or {}).get("deaths", 0)) for s in roster}
        prev_deaths: dict[str, int] = state["prev_deaths"]
        pending_respawn: dict[str, float] = state.setdefault("pending_respawn", {})

        red_bed = self.bed_intact(arena, self.RED_BED_POS, "red_bed")
        blue_bed = self.bed_intact(arena, self.BLUE_BED_POS, "blue_bed")
        if state.get("red_bed_prev", True) and not red_bed:
            events.append("RED BED DESTROYED!")
            rcon.cmd('tellraw @a {"text":"[BedWars] RED BED DESTROYED!","color":"red","bold":true}')
        if state.get("blue_bed_prev", True) and not blue_bed:
            events.append("BLUE BED DESTROYED!")
            rcon.cmd('tellraw @a {"text":"[BedWars] BLUE BED DESTROYED!","color":"aqua","bold":true}')
        state["red_bed_prev"] = red_bed
        state["blue_bed_prev"] = blue_bed

        spec_by_id = {s.bot_id: s for s in roster}
        for bid, spec in spec_by_id.items():
            if bid in eliminated:
                continue
            st = bot_states.get(bid) or {}
            pos = st.get("pos") or {}
            # Instant void kill if fallen below y=6
            if pos and pos.get("y", 16) < 6.0 and st.get("alive", True):
                rcon.cmd(f"kill {spec.username}")
            cur_deaths = int(st.get("deaths", 0))
            if cur_deaths > prev_deaths.get(bid, 0):
                prev_deaths[bid] = cur_deaths
                team_bed = red_bed if spec.team == "red" else blue_bed
                if not team_bed:
                    eliminated.add(bid)
                    rcon.cmd(f"gamemode spectator {spec.username}")
                    rcon.cmd(f"tp {spec.username} 17 30 0")
                    events.append(f"FINAL KILL: {spec.username} eliminated!")
                else:
                    # Schedule fast island respawn with fresh kit
                    if self.spectate_until_respawn:
                        rcon.cmd(f'gamemode spectator {spec.username}')
                    pending_respawn[bid] = elapsed_s + 3.5
                    rcon.cmd(f"tp {spec.username} 17 30 0")
            if bid in pending_respawn and elapsed_s >= pending_respawn[bid]:
                del pending_respawn[bid]
                team_bed = red_bed if spec.team == "red" else blue_bed
                if team_bed and bid not in eliminated:
                    self.kit_bot(rcon, spec)
                else:
                    eliminated.add(bid)
                    rcon.cmd(f"gamemode spectator {spec.username}")

        red_alive = sum(1 for s in roster if s.team == "red" and s.bot_id not in eliminated)
        blue_alive = sum(1 for s in roster if s.team == "blue" and s.bot_id not in eliminated)
        red_deaths = sum(prev_deaths.get(s.bot_id, 0) for s in roster if s.team == "red")
        blue_deaths = sum(prev_deaths.get(s.bot_id, 0) for s in roster if s.team == "blue")

        done = False
        winner = None
        if self.symmetric_ties and not red_bed and not blue_bed and red_alive == blue_alive == 0:
            done, winner = True, "draw"
            events.append("Both teams eliminated on the same poll")
        elif not blue_bed and blue_alive == 0:
            done, winner = True, "red"
            events.append("RED TEAM WINS BEDWARS!")
        elif not red_bed and red_alive == 0:
            done, winner = True, "blue"
            events.append("BLUE TEAM WINS BEDWARS!")

        time_left = max(0, int(round(self.time_limit_s - elapsed_s)))
        state["red_bed"] = red_bed
        state["blue_bed"] = blue_bed
        state["red_alive"] = red_alive
        state["blue_alive"] = blue_alive
        state["red_deaths"] = red_deaths
        state["blue_deaths"] = blue_deaths
        state["winner"] = winner

        return {
            "done": done,
            "events": events,
            "hud": {
                "RedBed": 1 if red_bed else 0,
                "BlueBed": 1 if blue_bed else 0,
                "RedAlive": red_alive,
                "BlueAlive": blue_alive,
            },
            "team_objectives": {
                "red": {
                    "our_bed_intact": red_bed,
                    "enemy_bed_intact": blue_bed,
                    "our_alive": red_alive,
                    "enemy_alive": blue_alive,
                    "time_left_s": time_left,
                },
                "blue": {
                    "our_bed_intact": blue_bed,
                    "enemy_bed_intact": red_bed,
                    "our_alive": blue_alive,
                    "enemy_alive": red_alive,
                    "time_left_s": time_left,
                },
            },
        }

    def final_outcome(self, elapsed_s, roster, state) -> ArenaMatchOutcome:
        red_bed = bool(state.get("red_bed", True))
        blue_bed = bool(state.get("blue_bed", True))
        red_alive = int(state.get("red_alive", 0))
        blue_alive = int(state.get("blue_alive", 0))
        red_deaths = int(state.get("red_deaths", 0))
        blue_deaths = int(state.get("blue_deaths", 0))

        winner = state["winner"]
        if winner is None:
            # Tiebreaker: bed intact > remaining players > kills (enemy deaths)
            r_key = (1 if red_bed else 0, red_alive, blue_deaths)
            b_key = (1 if blue_bed else 0, blue_alive, red_deaths)
            if r_key > b_key:
                winner = "red"
            elif b_key > r_key:
                winner = "blue"
            else:
                winner = "draw"

        # Continuous score [0..1]: 0.5 for breaking enemy bed + 0.5 for eliminations/win
        n_blue = max(1, sum(1 for s in roster if s.team == "blue"))
        n_red = max(1, sum(1 for s in roster if s.team == "red"))
        score_red = round((0.5 if not blue_bed else 0.0) + 0.5 * ((n_blue - blue_alive) / n_blue), 3)
        score_blue = round((0.5 if not red_bed else 0.0) + 0.5 * ((n_red - red_alive) / n_red), 3)
        if winner == "red":
            score_red = max(score_red, 0.75)
        elif winner == "blue":
            score_blue = max(score_blue, 0.75)

        summary = (
            f"WINNER={winner.upper()} in {elapsed_s:.1f}s | "
            f"Red(bed={int(red_bed)}, alive={red_alive}, deaths={red_deaths}) vs "
            f"Blue(bed={int(blue_bed)}, alive={blue_alive}, deaths={blue_deaths})"
        )
        return ArenaMatchOutcome(
            task_id=self.task_id,
            is_pvp=True,
            winner=winner,
            passed=(winner == "red"),
            score_red=score_red,
            score_blue=score_blue,
            duration_s=round(elapsed_s, 1),
            summary=summary,
            metrics={
                "red_bed_intact": red_bed,
                "blue_bed_intact": blue_bed,
                "red_alive": red_alive,
                "blue_alive": blue_alive,
                "red_deaths": red_deaths,
                "blue_deaths": blue_deaths,
            },
        )


class TntCannonDuelArena(ShowcaseArena):
    """
    3v3 Symmetric TNT Cannon Duel across an unbridgeable lava chasm (130s):
    - Red Deck: x=0..10, z=-6..6 | Red Wool Core: x=0..1, y=0..3, z=-3..2 (48 blocks)
    - Lava Chasm: x=11..25, z=-10..10 (bridging blocks cleared every poll tick)
    - Blue Deck: x=26..36, z=-6..6 | Blue Wool Core: x=35..36, y=0..3, z=-3..2 (48 blocks)
    First team to destroy >= 12 enemy wool core blocks wins immediately.
    """

    task_id = "tnt_cannon_duel"
    is_pvp = True
    time_limit_s = 130.0
    camera_angle = (18.0, 17.0, -23.0, 0.0, 32.0)

    WIN_HITS = 12

    def __init__(self) -> None:
        self._red_core = [
            BlockSpec(x, y, z, "red_wool")
            for x in range(0, 2)
            for y in range(0, 4)
            for z in range(-3, 3)
        ]
        self._blue_core = [
            BlockSpec(x, y, z, "blue_wool")
            for x in range(35, 37)
            for y in range(0, 4)
            for z in range(-3, 3)
        ]

    def build_roster(
        self,
        red_usernames: list[str],
        blue_usernames: list[str] | None = None,
    ) -> list[TeamBotSpec]:
        blue_usernames = blue_usernames or []
        kit = [
            ("stone", 64),
            ("stone_slab", 16),
            ("water_bucket", 2),
            ("tnt", 48),
            ("flint_and_steel", 1),
            ("redstone", 32),
            ("repeater", 8),
            ("stone_button", 4),
            ("iron_pickaxe", 1),
            ("cooked_beef", 16),
        ]
        red_spawns = [(4.5, 0.5, -2.5), (5.5, 0.5, 0.5), (4.5, 0.5, 3.5)]
        blue_spawns = [(32.5, 0.5, -2.5), (31.5, 0.5, 0.5), (32.5, 0.5, 3.5)]
        out: list[TeamBotSpec] = []
        for i, u in enumerate(red_usernames):
            out.append(
                TeamBotSpec(
                    bot_id=f"red_{i + 1}",
                    team="red",
                    username=u,
                    spawn_pos=red_spawns[i % len(red_spawns)],
                    items=list(kit),
                    armor_color=14423100,
                )
            )
        for i, u in enumerate(blue_usernames):
            out.append(
                TeamBotSpec(
                    bot_id=f"blue_{i + 1}",
                    team="blue",
                    username=u,
                    spawn_pos=blue_spawns[i % len(blue_spawns)],
                    items=list(kit),
                    armor_color=3042525,
                )
            )
        return out

    def setup_world(self, rcon: MinecraftRcon, arena: ArenaManager) -> None:
        arena.clear_for_live_play()
        rcon.cmd("difficulty normal")
        rcon.cmd("time set 6000")
        rcon.cmd("gamerule keepInventory false")
        rcon.cmd("gamerule doImmediateRespawn true")
        # Clear wide arena & lay smooth stone floor
        rcon.cmd("fill -4 -2 -12 40 20 12 minecraft:air")
        rcon.cmd("fill -4 -2 -12 40 -1 12 minecraft:smooth_stone")
        # Unbridgeable lava chasm between x=11..25
        rcon.cmd("fill 11 -1 -10 25 -1 10 minecraft:lava")
        # Outer containment border
        rcon.cmd("fill -3 0 -10 39 2 -10 minecraft:stone_bricks")
        rcon.cmd("fill -3 0 10 39 2 10 minecraft:stone_bricks")
        rcon.cmd("fill -3 0 -10 -3 2 10 minecraft:stone_bricks")
        rcon.cmd("fill 39 0 -10 39 2 10 minecraft:stone_bricks")
        # Red Core Wall (48 red_wool) and Blue Core Wall (48 blue_wool)
        arena.place_blocks(self._red_core)
        arena.place_blocks(self._blue_core)
        rcon.cmd("setworldspawn 5 1 0")

    def instructions_for(self, spec: TeamBotSpec, teammates: list[str], opponents: list[str]) -> str:
        is_red = spec.team == "red"
        deck = "x=2..10, z=-6..6, y=0" if is_red else "x=26..34, z=-6..6, y=0"
        fire_dir = "EAST (+X)" if is_red else "WEST (-X)"
        our_core = "x=0..1, y=0..3, z=-3..2 (red_wool)" if is_red else "x=35..36, y=0..3, z=-3..2 (blue_wool)"
        enemy_core = "x=35..36, y=0..3, z=-3..2 (blue_wool)" if is_red else "x=0..1, y=0..3, z=-3..2 (red_wool)"
        return "\n".join([
            f"ARENA: TNT Cannon Duel 3v3 ({int(self.time_limit_s)}s Artillery Race)",
            f"You are {spec.username} on TEAM {spec.team.upper()}. Teammates: {', '.join(teammates)}. Enemies: {', '.join(opponents)}.",
            "MAP:",
            f"- YOUR build deck: {deck} | YOUR core wall: {our_core}",
            "- UNBRIDGEABLE LAVA CHASM: x=11..25 (any bridge blocks placed over the chasm vanish automatically!)",
            f"- ENEMY core wall (25 blocks away, direction {fire_dir}): {enemy_core}",
            "GEAR: 64 stone, 16 stone_slab, 2 water_bucket, 48 TNT, flint_and_steel, 32 redstone, 8 repeater, 4 stone_button, iron_pickaxe, 16 cooked_beef.",
            f"PHYSICS HINT: A classic water-buffered cannon is a 1-wide stone trough pointing {fire_dir} with water at the back, a stone_slab muzzle at the front, 4-5 propellant TNT in the water, and 1 payload TNT above the slab lit ~2.0-2.8s AFTER the propellants.",
            f"WIN CONDITION: First team to destroy >= {self.WIN_HITS}/48 blocks of the enemy wool core wins! (Deaths respawn on your deck after 3.5s.)",
        ])

    def on_poll(self, rcon, arena, elapsed_s, bot_states, roster, state) -> dict[str, Any]:
        events: list[str] = []
        # Block any bridge attempts across the lava chasm
        for mat in ("cobblestone", "stone", "stone_slab", "oak_planks", "red_wool", "blue_wool"):
            rcon.cmd(f"fill 11 0 -10 25 5 10 minecraft:air replace minecraft:{mat}")

        if "prev_deaths" not in state:
            state["prev_deaths"] = {s.bot_id: int((bot_states.get(s.bot_id) or {}).get("deaths", 0)) for s in roster}
        prev_deaths: dict[str, int] = state["prev_deaths"]
        pending_respawn: dict[str, float] = state.setdefault("pending_respawn", {})
        for spec in roster:
            st = bot_states.get(spec.bot_id) or {}
            cur_d = int(st.get("deaths", 0))
            if cur_d > prev_deaths.get(spec.bot_id, 0):
                prev_deaths[spec.bot_id] = cur_d
                if self.spectate_until_respawn:
                    rcon.cmd(f'gamemode spectator {spec.username}')
                pending_respawn[spec.bot_id] = elapsed_s + 3.5
            if spec.bot_id in pending_respawn and elapsed_s >= pending_respawn[spec.bot_id]:
                del pending_respawn[spec.bot_id]
                self.kit_bot(rcon, spec)

        _, red_tot, red_lost = arena.count_intact(self._red_core)
        _, blue_tot, blue_lost = arena.count_intact(self._blue_core)
        red_hits = len(blue_lost)   # Missing enemy-core cells determine credited damage.
        blue_hits = len(red_lost)   # enemy blocks destroyed by Blue

        done = False
        winner = None
        if self.symmetric_ties and red_hits == blue_hits and red_hits >= self.WIN_HITS:
            done, winner = True, "draw"
            events.append("Both cores reached the same threshold score on one poll")
        elif red_hits >= self.WIN_HITS and red_hits >= blue_hits:
            done, winner = True, "red"
            events.append(f"RED CANNON BREACHED BLUE CORE ({red_hits}/{blue_tot})!")
        elif blue_hits >= self.WIN_HITS and blue_hits > red_hits:
            done, winner = True, "blue"
            events.append(f"BLUE CANNON BREACHED RED CORE ({blue_hits}/{red_tot})!")

        time_left = max(0, int(round(self.time_limit_s - elapsed_s)))
        state["red_hits"] = red_hits
        state["blue_hits"] = blue_hits
        state["winner"] = winner
        return {
            "done": done,
            "events": events,
            "hud": {
                "RedHits": red_hits,
                "BlueHits": blue_hits,
                "WinAt": self.WIN_HITS,
            },
            "team_objectives": {
                "red": {
                    "enemy_core_destroyed": red_hits,
                    "our_core_destroyed": blue_hits,
                    "hits_needed": self.WIN_HITS,
                    "time_left_s": time_left,
                },
                "blue": {
                    "enemy_core_destroyed": blue_hits,
                    "our_core_destroyed": red_hits,
                    "hits_needed": self.WIN_HITS,
                    "time_left_s": time_left,
                },
            },
        }

    def final_outcome(self, elapsed_s, roster, state) -> ArenaMatchOutcome:
        red_hits = int(state.get("red_hits", 0))
        blue_hits = int(state.get("blue_hits", 0))
        winner = state["winner"]
        if winner is None:
            if red_hits > blue_hits:
                winner = "red"
            elif blue_hits > red_hits:
                winner = "blue"
            else:
                winner = "draw"
        score_red = round(min(1.0, red_hits / float(self.WIN_HITS)), 3)
        score_blue = round(min(1.0, blue_hits / float(self.WIN_HITS)), 3)
        summary = (f"WINNER={winner.upper()} in {elapsed_s:.1f}s | Missing core cells: "
                   f"Blue {red_hits}/48, Red {blue_hits}/48")
        return ArenaMatchOutcome(
            task_id=self.task_id,
            is_pvp=True,
            winner=winner,
            passed=(winner == "red"),
            score_red=score_red,
            score_blue=score_blue,
            duration_s=round(elapsed_s, 1),
            summary=summary,
            metrics={"red_hits": red_hits, "blue_hits": blue_hits, "win_threshold": self.WIN_HITS},
        )


class PrepAndSurviveArena(ShowcaseArena):
    """
    Co-op Hardcore Base Defense (120s, NO ARMOR):
    - Phase 1 (0..25s, Daytime): Prep courtyard fortifications, trenches, or traps around (6,0,0).
    - Phase 2 (25..120s, Midnight): 4 escalating waves of zombies, skeletons, creepers, witches, and pillagers.
    Win: >= 1 bot survives to t=120s AND >= 12 hostile mobs killed.
    """

    task_id = "prep_and_survive"
    is_pvp = False
    time_limit_s = 120.0
    camera_angle = (6.5, 18.0, -15.0, 0.0, 44.0)

    def build_roster(
        self,
        red_usernames: list[str],
        blue_usernames: list[str] | None = None,
    ) -> list[TeamBotSpec]:
        coords = [(4.5, 0.5, 0.5), (6.5, 0.5, -1.5), (8.5, 0.5, 1.5), (6.5, 0.5, 2.5)]
        kit = [
            ("iron_sword", 1),
            ("bow", 1),
            ("arrow", 40),
            ("cobblestone", 64),
            ("tnt", 8),
            ("flint_and_steel", 1),
            ("water_bucket", 1),
            ("cooked_beef", 16),
        ]
        return [
            TeamBotSpec(
                bot_id=f"bot{i + 1}",
                team="team1",
                username=u,
                spawn_pos=coords[i % len(coords)],
                items=list(kit),
                armor_color=None,  # No armor -> high lethality, reflexes matter!
            )
            for i, u in enumerate(red_usernames)
        ]

    def setup_world(self, rcon: MinecraftRcon, arena: ArenaManager) -> None:
        arena.clear_for_live_play()
        rcon.cmd("difficulty hard")
        rcon.cmd("time set 6000")  # Daytime prep phase!
        rcon.cmd("gamerule keepInventory false")
        # Perimeter wall (x=-8..20, z=-14..14)
        rcon.cmd("fill -8 0 -14 20 4 -14 minecraft:stone_bricks")
        rcon.cmd("fill -8 0 14 20 4 14 minecraft:stone_bricks")
        rcon.cmd("fill -8 0 -14 -8 4 14 minecraft:stone_bricks")
        rcon.cmd("fill 20 0 -14 20 4 14 minecraft:stone_bricks")
        # Central emerald core monument at (6,0,0)
        rcon.cmd("setblock 6 0 0 minecraft:emerald_block")
        rcon.cmd("setblock 6 1 0 minecraft:torch")
        rcon.cmd("setworldspawn 5 1 0")

    def instructions_for(self, spec: TeamBotSpec, teammates: list[str], opponents: list[str]) -> str:
        return "\n".join([
            f"ARENA: Prep & Survive ({int(self.time_limit_s)}s Hardcore Base Defense — NO ARMOR!)",
            f"You are {spec.username}. Teammates: {', '.join(teammates)}.",
            "PHASE 1 — PREP (0..25s, daytime): You spawn near the emerald monument (6,0,0) inside a walled arena (x=-8..20, z=-14..14). Use the 25s prep window to build defensive walls, chokepoints, towers, or traps!",
            "PHASE 2 — SIEGE (25..120s, midnight HARD difficulty): 4 escalating waves of zombies, skeletons, creepers, witches, and pillagers spawn at t=25s, 50s, 75s, and 95s.",
            "GEAR: iron_sword, bow + 40 arrows, 64 cobblestone, 8 TNT + flint_and_steel, water_bucket, 16 cooked_beef (eat when HP < 14!).",
            "WIN CONDITION: Keep teammates ALIVE until t=120s AND kill >= 12 hostile mobs! (Death is permanent — no respawns.)",
        ])

    MOBS = ("zombie", "skeleton", "creeper", "witch", "pillager")

    def on_poll(self, rcon, arena, elapsed_s, bot_states, roster, state) -> dict[str, Any]:
        events: list[str] = []
        waves: set[int] = state.setdefault("waves", set())
        total_spawned = int(state.get("spawned", 0))
        dead_bots: set[str] = state.setdefault("dead_bots", set())

        if elapsed_s >= 25.0 and 1 not in waves:
            waves.add(1)
            rcon.cmd("time set 18000")
            for x, z in [(-4, -9), (16, -9), (-4, 9), (16, 9)]:
                rcon.cmd(f"summon minecraft:zombie {x} 1 {z}")
            for x, z in [(6, -11), (6, 11)]:
                rcon.cmd(f"summon minecraft:skeleton {x} 1 {z}")
            total_spawned += 6
            events.append("NIGHTFALL! WAVE 1 SPAWNED (4 zombies, 2 skeletons)!")

        if elapsed_s >= 50.0 and 2 not in waves:
            waves.add(2)
            for x, z in [(-5, 0), (17, 0), (0, -10), (12, 10)]:
                rcon.cmd(f"summon minecraft:zombie {x} 1 {z}")
            for x, z in [(17, -8), (-5, 8)]:
                rcon.cmd(f"summon minecraft:skeleton {x} 1 {z}")
            for x, z in [(15, 7), (-3, -7)]:
                rcon.cmd(f"summon minecraft:creeper {x} 1 {z}")
            total_spawned += 8
            events.append("WAVE 2 SPAWNED (4 zombies, 2 skeletons, 2 creepers)!")

        if elapsed_s >= 75.0 and 3 not in waves:
            waves.add(3)
            for x, z in [(-5, -6), (-5, 6), (17, -6), (17, 6), (6, -11)]:
                rcon.cmd(f"summon minecraft:zombie {x} 1 {z}")
            for x, z in [(0, 11), (12, -11), (17, 0)]:
                rcon.cmd(f"summon minecraft:skeleton {x} 1 {z}")
            for x, z in [(-4, 0), (6, 11)]:
                rcon.cmd(f"summon minecraft:creeper {x} 1 {z}")
            rcon.cmd("summon minecraft:witch 16 1 0")
            total_spawned += 11
            events.append("WAVE 3 SPAWNED (5 zombies, 3 skeletons, 2 creepers, 1 witch)!")

        if elapsed_s >= 95.0 and 4 not in waves:
            waves.add(4)
            for x, z in [(-5, -8), (17, 8), (-5, 8), (17, -8)]:
                rcon.cmd(f"summon minecraft:zombie {x} 1 {z}")
            for x, z in [(6, -11), (6, 11), (-5, 0)]:
                rcon.cmd(f"summon minecraft:skeleton {x} 1 {z}")
            for x, z in [(16, -4), (16, 4), (-4, 0)]:
                rcon.cmd(f"summon minecraft:creeper {x} 1 {z}")
            rcon.cmd("summon minecraft:pillager 17 1 0")
            total_spawned += 11
            events.append("WAVE 4 SPAWNED (4 zombies, 3 skeletons, 3 creepers, 1 pillager)!")

        for spec in roster:
            st = bot_states.get(spec.bot_id) or {}
            if int(st.get("deaths", 0)) > 0 or not st.get("alive", True):
                if spec.bot_id not in dead_bots:
                    dead_bots.add(spec.bot_id)
                    rcon.cmd(f"gamemode spectator {spec.username}")
                    events.append(f"{spec.username} DIED!")

        alive_bots = len(roster) - len(dead_bots)
        mobs_alive = sum(arena.count_entities(f"@e[type=minecraft:{mob}]") for mob in self.MOBS)
        kills = max(0, total_spawned - mobs_alive)
        state["spawned"] = total_spawned
        state["kills"] = kills
        state["alive_bots"] = alive_bots

        phase = "prep" if elapsed_s < 25.0 else f"wave_{len(waves)}"
        done = alive_bots == 0
        if done:
            events.append("SQUAD WIPED OUT!")

        return {
            "done": done,
            "events": events,
            "hud": {
                "Wave": len(waves),
                "BotsAlive": alive_bots,
                "Kills": kills,
                "MobsLeft": mobs_alive,
            },
            "team_objectives": {
                "team1": {
                    "phase": phase,
                    "wave": len(waves),
                    "bots_alive": alive_bots,
                    "kills": kills,
                    "kills_needed": 12,
                    "mobs_remaining": mobs_alive,
                    "time_left_s": max(0, int(round(self.time_limit_s - elapsed_s))),
                }
            },
        }

    def final_outcome(self, elapsed_s, roster, state) -> ArenaMatchOutcome:
        alive = int(state.get("alive_bots", 0))
        kills = int(state.get("kills", 0))
        spawned = int(state.get("spawned", 0))
        survived_full = alive > 0 and elapsed_s >= (self.time_limit_s - 2.0)
        passed = survived_full and kills >= 12
        time_frac = min(1.0, elapsed_s / self.time_limit_s)
        score = round(0.45 * time_frac + 0.25 * (alive / max(1, len(roster))) + 0.30 * min(1.0, kills / 12.0), 3)
        summary = (
            f"{'PASS' if passed else 'FAIL'}: {alive}/{len(roster)} alive at {elapsed_s:.1f}s, {kills}/{spawned} mobs killed."
        )
        return ArenaMatchOutcome(
            task_id=self.task_id,
            is_pvp=False,
            winner="pass" if passed else "fail",
            passed=passed,
            score_red=score,
            score_blue=0.0,
            duration_s=round(elapsed_s, 1),
            summary=summary,
            metrics={"bots_alive": alive, "total_bots": len(roster), "kills": kills, "spawned": spawned},
        )


def get_showcase_arenas() -> dict[str, ShowcaseArena]:
    arenas: list[ShowcaseArena] = [
        MiniBedWarsArena(),
        TntCannonDuelArena(),
        PrepAndSurviveArena(),
    ]
    return {a.task_id: a for a in arenas}
