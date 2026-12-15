"""Small, deterministic backdrops inside the shared reset footprint."""

import math


def pine(rcon, x, y, z, height):
    rcon.cmd(f"fill {x} {y} {z} {x} {y + height - 1} {z} minecraft:spruce_log")
    for level, radius in enumerate((0, 1, 1, 2, 1, 2, 2, 1, 3)[:height]):
        h = y + height - level
        leaves = "minecraft:spruce_leaves[persistent=true] keep"
        inner = max(0, radius - 1)
        rcon.cmd(f"fill {x - radius} {h} {z - inner} {x + radius} {h} {z + inner} {leaves}")
        if radius:
            rcon.cmd(f"fill {x - inner} {h} {z - radius} {x + inner} {h} {z + radius} {leaves}")


def ridge(rcon, start, end, depth, *, axis="x", side=1, volcanic=False, clearance=0):
    """Step a wooded or volcanic bank away from the field, leaving the play surface flat."""
    for i in range(start, end + 1, 2):
        j = min(i + 1, end)
        wave = math.sin(i * 0.33 + side) + 0.65 * math.cos(i * 0.71)
        height = round(5 + 2 * wave) + (3 if volcanic else 0)
        near = depth + round(wave)
        for offset, top in ((0, 1), (2, height // 2), (4, height)):
            a, b = side * max(clearance, near + offset), side * (depth + 6)
            x, z, u, v = (i, a, j, b) if axis == "x" else (a, i, b, j)
            rock = "blackstone" if offset == 0 else "basalt"
            material = rock if volcanic else "grass_block"
            rcon.cmd(f"fill {x} 0 {z} {u} {top} {v} minecraft:{material}")
        if not volcanic and (i - start) % 6 == 0 and start + 2 <= i <= end - 2:
            x, z = (i, side * (depth + 4)) if axis == "x" else (side * (depth + 4), i)
            pine(rcon, x, 1, z, height + 8 + (i * side) % 5)
