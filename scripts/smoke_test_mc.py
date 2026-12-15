"""Live smoke test: verify RCON, /tick step, TNT cannon ballistics, redstone timing, and live minecart gate."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # run from a checkout without an install

from chronoharness.harness.causal_debugger import format_causal_trace  # noqa: E402
from chronoharness.harness.llm_client import load_dotenv  # noqa: E402
from chronoharness.mc import ArenaManager, BlockSpec, MinecraftRcon, RconConfig, TickTelemetryRecorder  # noqa: E402
from chronoharness.tasks import get_task_map  # noqa: E402


def build_reference_cannon(num_propellant: int = 3, repeater_delay_total: int = 16) -> list[BlockSpec]:
    """
    Working vanilla 1.21.4 TNT cannon triggered from input terminal (-1, 0, 0):
    - Wire at (0,0,0) splits to z=-1 and z=+1 (separated from water by solid backstop at x=1!)
    - Water source at (2,0,0) flows +X through trough x=2..7, stopped by bottom slab at (8,0,0)
    - Propellant TNT at x=4..6 in flowing water -> all flow to x=7.5 right behind slab!
    - Payload TNT at (8,1,0) on slab, ignited after repeater chain along z=+1.
    """
    blocks: list[BlockSpec] = [
        # Input split at x=0 (dry!)
        BlockSpec(0, 0, 0, "redstone_wire"),
        BlockSpec(0, 0, -1, "redstone_wire"),
        BlockSpec(0, 0, 1, "redstone_wire"),
        # Backstop at x=1 (keeps water from touching x=0 wire!)
        BlockSpec(1, 0, 0, "stone"),
        BlockSpec(1, 1, 0, "stone"),
    ]
    # Trough walls x=1..8 at z=-1 and z=+1
    for x in range(1, 9):
        blocks.append(BlockSpec(x, 0, -1, "stone"))
        blocks.append(BlockSpec(x, 0, 1, "stone"))
    # Water source at (2,0,0) + bottom slab muzzle at (8,0,0)
    blocks.append(BlockSpec(2, 0, 0, "water"))
    blocks.append(BlockSpec(8, 0, 0, "stone_slab[type=bottom]"))

    # Propellant TNT in flowing water (x=6, 5, 4, 3)
    for x in [6, 5, 4, 3][:num_propellant]:
        blocks.append(BlockSpec(x, 0, 0, "tnt"))
    # Payload TNT on muzzle slab
    blocks.append(BlockSpec(8, 1, 0, "tnt"))

    # Left branch (propellant immediate ignition): (1..6, 1, -1)
    for x in range(1, 7):
        blocks.append(BlockSpec(x, 1, -1, "redstone_wire"))

    # Right branch (delayed payload): wire (1,1,1) -> 5 repeaters (2..6,1,1) -> repeater (7,1,1) powering solid stone at (8,1,1) -> ignites payload TNT at (8,1,0)!
    blocks.append(BlockSpec(1, 1, 1, "redstone_wire"))
    rem = repeater_delay_total
    for i, x in enumerate((2, 3, 4, 5, 6, 7)):
        left_slots = 5 - i
        d = max(1, min(4, rem - left_slots))
        rem -= d
        blocks.append(BlockSpec(x, 1, 1, f"repeater[facing=west,delay={d}]"))
    blocks.append(BlockSpec(8, 1, 1, "stone"))  # strongly powered by repeater at (7,1,1) -> ignites adjacent TNT at (8,1,0)!
    return blocks


def build_reference_redstone_delay() -> list[BlockSpec]:
    """Delay signal from (-1,0,0) to lamp at (10,0,0) by 13 redstone ticks (~26 game ticks)."""
    return [
        BlockSpec(0, 0, 0, "redstone_wire"),
        BlockSpec(1, 0, 0, "repeater[facing=west,delay=4]"),  # +8 ticks
        BlockSpec(2, 0, 0, "repeater[facing=west,delay=4]"),  # +8 ticks
        BlockSpec(3, 0, 0, "repeater[facing=west,delay=4]"),  # +8 ticks
        BlockSpec(4, 0, 0, "repeater[facing=west,delay=1]"),  # +2 ticks -> total 26 ticks!
        BlockSpec(5, 0, 0, "redstone_wire"),
        BlockSpec(6, 0, 0, "redstone_wire"),
        BlockSpec(7, 0, 0, "redstone_wire"),
        BlockSpec(8, 0, 0, "redstone_wire"),
        BlockSpec(9, 0, 0, "redstone_wire"),
    ]


def main() -> None:
    load_dotenv()  # MC_RCON_* may live in .env
    tmap = get_task_map()
    with MinecraftRcon(RconConfig()) as rcon:
        rcon.setup_world_rules()
        rcon.set_tick_rate(400)
        arena = ArenaManager(rcon)
        recorder = TickTelemetryRecorder(rcon, arena)

        print("\n=== 1. Family 1: TNT Cannon (cannon_safe_launch) ===")
        res1 = tmap["cannon_safe_launch"].evaluate_build(rcon, arena, recorder, build_reference_cannon(3, 16))
        print(format_causal_trace(res1))

        print("\n=== 2. Family 2: Redstone Timing (redstone_exact_delay) ===")
        res2 = tmap["redstone_exact_delay"].evaluate_build(rcon, arena, recorder, build_reference_redstone_delay())
        print(format_causal_trace(res2))

        print("\n=== 3. Family 3: Live Minecart Gate (live_minecart_gate) ===")
        res3 = tmap["live_minecart_gate"].evaluate_schedule(rcon, arena, recorder, [{"at_tick": 40, "action": "open_gate"}])
        print(format_causal_trace(res3))

        print("\n=== 4. Family 3: Live Manual Cannon (live_manual_cannon_30) ===")
        res4 = tmap["live_manual_cannon_30"].evaluate_schedule(
            rcon,
            arena,
            recorder,
            [
                {"at_tick": 0, "action": "ignite_propellant", "count": 4},
                {"at_tick": 44, "action": "ignite_payload"},
            ],
        )
        print(format_causal_trace(res4))

        print("\n=== 5. Family 3: Live Manual Airburst (live_manual_airburst) ===")
        res5 = tmap["live_manual_airburst"].evaluate_schedule(
            rcon,
            arena,
            recorder,
            [
                {"at_tick": 0, "action": "ignite_propellant", "count": 5},
                {"at_tick": 10, "action": "ignite_payload"},
            ],
        )
        print(format_causal_trace(res5))


if __name__ == "__main__":
    main()
