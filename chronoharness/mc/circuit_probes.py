"""General-purpose physical settle diff & automatic redstone logic-analyzer probes."""

from __future__ import annotations

from chronoharness.mc.arena import INPUT_TERMINAL, WIRE_POWERED, ArenaManager, BlockSpec

# name prefixes of the auto probes, the causal trace reads them back to tell them from fixture probes
REPEATER_PROBE = "rep@"
WIRE_PROBE = "wire@"
MAX_PROBES = 14


def check_settle_diff(arena: ArenaManager, placed_blocks: list[BlockSpec]) -> list[tuple[int, int, int, str]]:
    """
    Compare placed blocks right before t=0 trigger (after water/physics settle).
    Returns coordinates of any non-air/non-water block that already vanished
    (e.g. washed away by water or popped off due to missing support).
    """
    vanished: list[tuple[int, int, int, str]] = []
    # Deduplicate by final placed block at each coordinate
    final_map: dict[tuple[int, int, int], BlockSpec] = {(b.x, b.y, b.z): b for b in placed_blocks}
    for blk in final_map.values():
        base = blk.base_name()
        if base in ("air", "water", "flowing_water"):
            continue
        if arena.is_air(blk.x, blk.y, blk.z) or arena.block_matches(blk.x, blk.y, blk.z, "minecraft:water"):
            vanished.append((blk.x, blk.y, blk.z, base))
    return vanished


def build_auto_circuit_probes(
    placed_blocks: list[BlockSpec],
    terminal_targets: list[tuple[int, int, int]] | None = None,
) -> dict[str, tuple[int, int, int, str]]:
    """
    Automatically instrument the agent's placed repeaters, terminal-adjacent wires,
    and sample wires so the causal trace reports exact signal propagation ticks.
    """
    probes: dict[str, tuple[int, int, int, str]] = {}
    final_map = {(b.x, b.y, b.z): b for b in placed_blocks}
    unique_blocks = list(final_map.values())

    repeaters = [b for b in unique_blocks if b.base_name() == "repeater"]
    wires = [b for b in unique_blocks if b.base_name() == "redstone_wire"]
    tnts = [b for b in unique_blocks if b.base_name() == "tnt"]

    # 1. All repeaters (up to MAX_PROBES - 4)
    for b in sorted(repeaters, key=lambda blk: (blk.x, blk.z, blk.y))[: MAX_PROBES - 4]:
        probes[f"{REPEATER_PROBE}({b.x},{b.y},{b.z})"] = (b.x, b.y, b.z, "minecraft:repeater[powered=true]")

    # 2. Wires directly adjacent to output lamps or TNT or the input terminal
    priority_targets = list(terminal_targets or []) + [(t.x, t.y, t.z) for t in tnts] + [INPUT_TERMINAL]
    priority_wires: list[BlockSpec] = []
    for w in wires:
        if any(abs(w.x - tx) + abs(w.y - ty) + abs(w.z - tz) == 1 for tx, ty, tz in priority_targets):
            priority_wires.append(w)

    for w in priority_wires:
        if len(probes) >= MAX_PROBES:
            break
        probes[f"{WIRE_PROBE}({w.x},{w.y},{w.z})"] = (w.x, w.y, w.z, WIRE_POWERED)

    # 3. Fill remaining slots with evenly spaced wires
    rem = MAX_PROBES - len(probes)
    if rem > 0 and wires:
        wires_sorted = sorted(wires, key=lambda b: (b.x, b.z, b.y))
        step = max(1, len(wires_sorted) // rem)
        for w in wires_sorted[::step]:
            if len(probes) >= MAX_PROBES:
                break
            key = f"{WIRE_PROBE}({w.x},{w.y},{w.z})"
            if key not in probes:
                probes[key] = (w.x, w.y, w.z, WIRE_POWERED)
    return probes
