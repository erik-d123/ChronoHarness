"""Spatial-View ACI: 2D orthographic ASCII slices + domain-general static linter."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from chronoharness.harness.llm_client import env_without_api_keys
from chronoharness.mc import INPUT_TERMINAL, BlockSpec
from chronoharness.tasks.base import BuildBounds


_REPEATER_FACING_RE = re.compile(r"facing=(north|south|east|west)")
_REPEATER_DELAY_RE = re.compile(r"delay=([1-4])")

# Repeater `facing` points toward INPUT; signal exits in the OPPOSITE direction
# facing -> (dx, dz, ASCII glyph) of the output side
_REPEATER_OUT = {
    "west": (1, 0, ">"),    # input west -> signal travels +X (east)
    "east": (-1, 0, "<"),   # input east -> signal travels -X (west)
    "south": (0, -1, "^"),  # input south -> signal travels -Z (north)
    "north": (0, 1, "v"),   # input north -> signal travels +Z (south)
}
TIMEOUT_S = 3.0


def execute_build_code(code: str) -> tuple[list[BlockSpec], str]:
    """
    Programmatic Construction ACI: execute a compact Python builder script exposing
    `place(x, y, z, block)` and `fill(x1, y1, z1, x2, y2, z2, block)` to emit blocks cleanly.
    """
    harness_wrapper = (
        "import json, math\n"
        "_grid = {}\n"
        "def place(x, y, z, block):\n"
        "    _grid[(int(x), int(y), int(z))] = str(block)\n"
        "def clear(x, y, z):\n"
        "    _grid.pop((int(x), int(y), int(z)), None)\n"
        "def fill(x1, y1, z1, x2, y2, z2, block):\n"
        "    for x in range(min(int(x1), int(x2)), max(int(x1), int(x2)) + 1):\n"
        "        for y in range(min(int(y1), int(y2)), max(int(y1), int(y2)) + 1):\n"
        "            for z in range(min(int(z1), int(z2)), max(int(z1), int(z2)) + 1):\n"
        "                _grid[(x, y, z)] = str(block)\n"
        + code
        + "\nprint('__BLOCKS_JSON__:' + json.dumps([{'x': x, 'y': y, 'z': z, 'block': b} for (x, y, z), b in _grid.items()]))\n"
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-c", harness_wrapper],
            capture_output=True,
            text=True,
            timeout=TIMEOUT_S,
            check=False,
            env=env_without_api_keys(),
        )
    except subprocess.TimeoutExpired:
        return [], f"build_code timed out after {TIMEOUT_S}s"
    if proc.returncode != 0:
        return [], f"build_code error: {(proc.stderr or proc.stdout).strip()[:500]}"
    stdout_lines = proc.stdout.splitlines()
    blocks: list[BlockSpec] = []
    user_logs: list[str] = []
    for line in stdout_lines:
        if line.startswith("__BLOCKS_JSON__:"):
            raw = json.loads(line[len("__BLOCKS_JSON__:") :])
            blocks = [BlockSpec.from_dict(b) for b in raw]
        else:
            user_logs.append(line)
    return blocks, "\n".join(user_logs).strip()


def _block_glyph(blk: BlockSpec) -> str:
    base = blk.base_name()
    if base == "tnt":
        return "T"
    if "water" in base:
        return "W"
    if base == "redstone_wire":
        return "r"
    if base == "repeater":
        m = _REPEATER_FACING_RE.search(blk.block)
        return _REPEATER_OUT[m.group(1)][2] if m else "R"
    if "slab" in base:
        return "="
    if "piston" in base:
        return "P"
    if "lamp" in base:
        return "L"
    if "torch" in base:
        return "i"
    if "stone" in base or "cobble" in base or "brick" in base or "iron" in base:
        return "S"
    return "#"


def render_ascii_slices(blocks: list[BlockSpec], bounds: BuildBounds) -> str:
    """Render occupied horizontal Y-layers and the central Z=0 vertical side profile."""
    if not blocks:
        return "(empty build)"
    grid = {(b.x, b.y, b.z): b for b in blocks}
    ys = sorted({b.y for b in blocks})
    xs = range(bounds.x_min, bounds.x_max + 1)
    zs = range(bounds.z_min, bounds.z_max + 1)

    out: list[str] = [
        "Legend: S=solid W=water T=tnt ==slab r=redstone_wire >/<-/^/v=repeater(flow dir) P=piston L=lamp .=air"
    ]
    # Top-down Y slices
    for y in ys:
        out.append(f"--- Horizontal Slice Y={y} (X across {bounds.x_min}..{bounds.x_max}, Z down {bounds.z_min}..{bounds.z_max}) ---")
        hdr = "z\\x " + "".join(f"{x % 10}" for x in xs)
        out.append(hdr)
        for z in zs:
            row = "".join(_block_glyph(grid[(x, y, z)]) if (x, y, z) in grid else "." for x in xs)
            if any(ch != "." for ch in row) or z == 0:
                out.append(f"{z:3d} {row}")

    # Side profile at Z=0
    out.append(f"--- Side Profile Z=0 (X across {bounds.x_min}..{bounds.x_max}, Y up) ---")
    for y in range(max(ys), bounds.y_min - 1, -1):
        row = "".join(_block_glyph(grid[(x, y, 0)]) if (x, y, 0) in grid else "." for x in xs)
        out.append(f"y={y} {row}")
    out.append("    " + "".join(f"{x % 10}" for x in xs))
    return "\n".join(out)


def lint_build(
    blocks: list[BlockSpec],
    bounds: BuildBounds | None,
    forbidden_blocks: set[str],
) -> list[str]:
    """
    Domain-general Minecraft physical & redstone pre-flight linter.
    Checks generic engine physics only (no hardcoded task/cannon templates).
    """
    warnings: list[str] = []
    # Detect duplicate coordinates (silent overwrite!)
    seen_coords: dict[tuple[int, int, int], str] = {}
    for b in blocks:
        key = (b.x, b.y, b.z)
        if key in seen_coords and seen_coords[key] != b.block:
            warnings.append(f"DUPLICATE_COORD: ({b.x},{b.y},{b.z}) placed twice (`{seen_coords[key]}` overwritten by `{b.block}`).")
        seen_coords[key] = b.block

    grid = {(b.x, b.y, b.z): b for b in blocks}

    # Check bounds and forbidden blocks
    if bounds is not None:
        for b in blocks:
            if not bounds.contains(b.x, b.y, b.z):
                warnings.append(f"OUT_OF_BOUNDS: ({b.x},{b.y},{b.z}) {b.block}")
            if b.base_name() in forbidden_blocks:
                warnings.append(f"FORBIDDEN_BLOCK: ({b.x},{b.y},{b.z}) {b.base_name()}")

    # Check input terminal connectivity (is any block adjacent to (-1, 0, 0)?)
    ix, iy, iz = INPUT_TERMINAL
    adj_input = any(
        (ix + dx, iy + dy, iz + dz) in grid
        for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))
    )
    if not adj_input:
        warnings.append(f"DISCONNECTED_INPUT: No block adjacent to input terminal {INPUT_TERMINAL}.")

    # Check redstone support & water hazards
    water_coords = {(b.x, b.y, b.z) for b in blocks if "water" in b.base_name()}
    for b in blocks:
        base = b.base_name()
        if base in ("redstone_wire", "repeater", "comparator"):
            # Must rest on floor (y==0) or a solid block below
            if b.y > 0:
                below = grid.get((b.x, b.y - 1, b.z))
                if below is None or below.base_name() in ("air", "water", "redstone_wire", "repeater", "tnt"):
                    warnings.append(
                        f"UNSUPPORTED_REDSTONE: {base} at ({b.x},{b.y},{b.z}) has no solid support block at y={b.y - 1}."
                    )
            # Adjacent or overhead water washes away redstone
            for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 0, 1), (0, 0, -1), (0, 1, 0)):
                if (b.x + dx, b.y + dy, b.z + dz) in water_coords:
                    warnings.append(
                        f"WATER_HAZARD: Water at ({b.x + dx},{b.y + dy},{b.z + dz}) will wash away {base} at ({b.x},{b.y},{b.z})."
                    )
        if base == "repeater":
            m_face = _REPEATER_FACING_RE.search(b.block)
            if not m_face:
                warnings.append(f"REPEATER_NO_FACING: ({b.x},{b.y},{b.z}) `{b.block}` missing explicit `facing=...`.")
            else:
                dx, dz, _ = _REPEATER_OUT[m_face.group(1)]
                ox, oy, oz = b.x + dx, b.y, b.z + dz
                # Note: output may point into a fixed fixture just outside build bounds (e.g. lamp at x=10)
                if bounds is not None and bounds.contains(ox, oy, oz) and (ox, oy, oz) not in grid:
                    warnings.append(
                        f"REPEATER_INTO_AIR: repeater at ({b.x},{b.y},{b.z}) `{b.block}` outputs toward ({ox},{oy},{oz}) which is empty air!"
                    )
            if "delay=" in b.block and not _REPEATER_DELAY_RE.search(b.block):
                warnings.append(f"REPEATER_BAD_DELAY: ({b.x},{b.y},{b.z}) `{b.block}` delay must be 1..4.")

    return warnings
