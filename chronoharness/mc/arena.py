"""Arena management, deterministic resets, and block placement."""

from __future__ import annotations

from dataclasses import dataclass
import re

from .rcon_client import MinecraftRcon, RconError


# build tasks fire when the harness pulses a redstone_block here
INPUT_TERMINAL = (-1, 0, 0)
INPUT_ON = "setblock {} {} {} minecraft:redstone_block".format(*INPUT_TERMINAL)
INPUT_OFF = "setblock {} {} {} minecraft:air".format(*INPUT_TERMINAL)
INPUT_PAD = "setblock {} {} {} minecraft:gold_block".format(INPUT_TERMINAL[0], INPUT_TERMINAL[1] - 1, INPUT_TERMINAL[2])

# wire has power=0..15 and no powered state, block_matches expands this into a real test
WIRE_POWERED = "minecraft:redstone_wire[powered=true]"


@dataclass(frozen=True)
class BlockSpec:
    x: int
    y: int
    z: int
    block: str  # e.g. "stone", "repeater[facing=east,delay=4]", "water"

    @classmethod
    def from_dict(cls, d: dict) -> BlockSpec:
        return cls(int(d["x"]), int(d["y"]), int(d["z"]), str(d["block"]))

    def normalized_block(self) -> str:
        b = self.block.strip()
        if "[" in b:
            name, rest = b.split("[", 1)
            if not name.startswith("minecraft:"):
                name = f"minecraft:{name}"
            return f"{name}[{rest}"
        return b if b.startswith("minecraft:") else f"minecraft:{b}"

    def base_name(self) -> str:
        b = self.normalized_block()
        return b.split("[", 1)[0].replace("minecraft:", "")


@dataclass
class ArenaBox:
    """Coordinate bounds of an isolated test arena (ground sits at y = floor_y)."""

    x_min: int = -4
    x_max: int = 96
    y_min: int = 0
    y_max: int = 28
    z_min: int = -12
    z_max: int = 12
    floor_y: int = -1  # Solid smooth_stone floor immediately beneath y=0
    floor_block: str = "minecraft:smooth_stone"


# Placement priority: solid blocks first, then fluids/containers, then attached redstone/TNT
_PASS_2_SUBSTRINGS = ("water", "lava", "slab", "stairs", "trapdoor", "fence", "glass", "piston")
_PASS_3_SUBSTRINGS = (
    "redstone", "repeater", "comparator", "lever", "button", "torch",
    "pressure_plate", "observer", "rail", "tnt", "sand", "gravel", "tripwire",
)


def _placement_pass(block_name: str) -> int:
    base = block_name.split("[", 1)[0].replace("minecraft:", "")
    if any(k in base for k in _PASS_3_SUBSTRINGS):
        return 3
    if any(k in base for k in _PASS_2_SUBSTRINGS):
        return 2
    return 1


class ArenaManager:
    """Deterministic arena reset, block placement, and block-state inspection."""

    def __init__(self, rcon: MinecraftRcon, box: ArenaBox | None = None) -> None:
        self.rcon = rcon
        self.box = box or ArenaBox()

    def clear_arena(self) -> None:
        """Reset arena air volume, rebuild floor, and purge non-player entities."""
        b = self.box
        self.rcon.tick_freeze()
        self.rcon.cmd("kill @e[type=!player]")
        # Minecraft /fill limit is 32,768 blocks per command; slice along X
        step_x = 24
        for x0 in range(b.x_min, b.x_max + 1, step_x):
            x1 = min(x0 + step_x - 1, b.x_max)
            self.rcon.cmd(f"fill {x0} {b.y_min} {b.z_min} {x1} {b.y_max} {b.z_max} minecraft:air")
            self.rcon.cmd(f"fill {x0} {b.floor_y} {b.z_min} {x1} {b.floor_y} {b.z_max} {b.floor_block}")
        self.rcon.cmd("kill @e[type=!player]")

    def clear_for_live_play(self) -> None:
        """Reset the arena, then resume ticking at 20 TPS (`clear_arena` leaves ticks frozen)."""
        self.clear_arena()
        self.rcon.cmd("tick unfreeze")
        self.rcon.cmd("tick rate 20")

    def place_blocks(self, blocks: list[BlockSpec]) -> list[str]:
        """Place blocks in dependency-safe order (solids -> water/slabs -> redstone/TNT)."""
        ordered = sorted(blocks, key=lambda blk: (_placement_pass(blk.block), blk.y, blk.x, blk.z))
        errors: list[str] = []
        for blk in ordered:
            resp = self.rcon.cmd(f"setblock {blk.x} {blk.y} {blk.z} {blk.normalized_block()} replace")
            low = resp.lower()
            if "unknown" in low or "invalid" in low or "expected" in low or "incorrect" in low:
                errors.append(f"({blk.x},{blk.y},{blk.z}) {blk.block}: {resp}")
        return errors

    def block_matches(self, x: int, y: int, z: int, block_pred: str) -> bool:
        """Return True iff the block at (x,y,z) matches `block_pred` (e.g. 'minecraft:redstone_lamp[lit=true]')."""
        command = f"execute if block {x} {y} {z} {block_pred}"
        if block_pred == WIRE_POWERED:
            command = (f"execute if block {x} {y} {z} minecraft:redstone_wire "
                       f"unless block {x} {y} {z} minecraft:redstone_wire[power=0]")
        for _ in range(2):
            response = self.rcon.cmd(command).strip()
            result = re.fullmatch(r"test (passed|failed)(?:, count: \d+)?", response, re.IGNORECASE)
            if result:
                return result[1].lower() == "passed"
        raise RconError(f"Unrecognized block-test response at ({x}, {y}, {z}): {response!r}")

    def count_entities(self, selector: str) -> int:
        """Number of entities matching `selector` (0 when none match)."""
        response = self.rcon.cmd(f"execute if entity {selector}")
        if "test passed" not in response.lower():
            return 0
        count = re.search(r"count:\s*(\d+)", response, re.IGNORECASE)
        return int(count[1]) if count else 1

    def is_air(self, x: int, y: int, z: int) -> bool:
        return self.block_matches(x, y, z, "minecraft:air")

    def count_intact(self, blocks: list[BlockSpec], ignore_names: set[str] | None = None) -> tuple[int, int, list[BlockSpec]]:
        """Check how many originally placed blocks still exist (not air / destroyed)."""
        ignore = ignore_names or set()
        total = 0
        intact = 0
        destroyed: list[BlockSpec] = []
        for blk in blocks:
            if blk.base_name() in ignore:
                continue
            total += 1
            if self.is_air(blk.x, blk.y, blk.z):
                destroyed.append(blk)
            else:
                intact += 1
        return intact, total, destroyed
