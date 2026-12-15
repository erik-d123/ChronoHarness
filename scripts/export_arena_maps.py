"""Export playable vanilla Java 1.21.4 world saves from the benchmark's arena builders."""

import argparse
from pathlib import Path
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

from chronoharness.mc import ArenaManager
from embodied import signal_relay, team_relay
from embodied.combat_tasks import get_combat_tasks
from embodied.tasks import get_embodied_tasks
from embodied.pvp_arenas import get_showcase_arenas


LABELS = {
    "mini_bedwars": "Mini BedWars",
    "tnt_cannon_duel": "Cannon Duel",
    "prep_and_survive": "Prep and Survive",
    "signal_relay": "Signal Relay",
    "team_relay": "Scout Handoff",
}
COOPERATIVE = {
    "scratch_cannon_siege": "Cooperative Cannon",
    "fortress_tnt_raid": "Fortress Raid",
    "nightfall_siege": "Nightfall Siege",
    "skybase_lava": "Skybase Lava",
    "bridge_dual_switch": "Dual Switch Bridge",
    "cannon_siege": "Cannon Siege",
}
# Positions are landmarks in each arena's own coordinate frame.
LANDMARKS = {
    "scratch_cannon_siege": [(30, 0, 0, "red_wool"), (30, 7, 4, "red_wool"), (18, -1, 0, "lava")],
    "fortress_tnt_raid": [(31, 4, 0, "red_wool"), (31, 5, -5, "stone_bricks"), (18, -1, 0, "lava")],
    "nightfall_siege": [(-8, 4, -14, "stone_bricks"), (3, 1, -3, "cobblestone"), (9, 2, 3, "torch")],
    "skybase_lava": [(3, -1, -3, "gold_block"), (6, -1, 0, "gold_block"), (9, -1, 3, "gold_block")],
    "bridge_dual_switch": [(8, 0, 0, "lava"), (16, 5, -4, "lever"), (16, 5, 4, "lever")],
    "cannon_siege": [(32, 7, 4, "red_wool"), (8, 0, 0, "stone_slab"), (1, 0, 0, "water")],
    "mini_bedwars": [(1, 16, 0, "red_bed"), (33, 16, 0, "blue_bed"), (17, 15, 0, "gold_block")],
    "tnt_cannon_duel": [(0, 3, 0, "red_wool"), (35, 3, 0, "blue_wool"), (18, -1, 0, "lava")],
    "prep_and_survive": [(6, 0, 0, "emerald_block"), (-8, 4, 0, "stone_bricks"), (20, 4, 0, "stone_bricks")],
    "signal_relay": [(0, 130, 2, "gray_concrete"), (1, 129, 1, "lever"), (25, 129, 1, "lever")],
    "team_relay": [(0, 130, 2, "gray_concrete"), (8, 130, 2, "gray_concrete"), (57, 129, 1, "lever")],
}
GUIDE = """ChronoHarness Minecraft Java 1.21.4 arena saves

Extract this ZIP. Copy the folders starting with ChronoHarness into your Minecraft
Java saves directory. On macOS, it is ~/Library/Application Support/minecraft/saves.
In Minecraft Java 1.21.4 choose Singleplayer and open a map. The small glass balcony
sets the viewing position outside the play area. Look down toward the arena and press
F1 (or Fn+F1 on some Macs) to hide the HUD for a screenshot.

These are starting geometries, exported from the same builders as the studies. The
harness runs the agents, wave schedules, respawns, scoring and color changes during a
trial. A standalone save is for exploring or filming the layout. The rail junction is
a separate discrete simulation. It has no Minecraft world save.

"""


def export(args):
    arenas = get_showcase_arenas()
    cooperative = {**get_combat_tasks(), **get_embodied_tasks()}
    selected = COOPERATIVE if args.collection == "cooperative" else LABELS
    if args.out.exists():
        raise FileExistsError(f"Choose a new output path: {args.out}")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.out.parent) as temporary:
        stage = Path(temporary)
        index = []
        for key, label in selected.items():
            name = f"ChronoHarness - {label}"
            with signal_relay.minecraft(args.mc_port, args.rcon_port, args.server_jar, args.java, save_world_to=stage / name) as rcon:
                rcon.setup_world_rules()
                arena = ArenaManager(rcon)
                if key in arenas:
                    game = arenas[key]
                    game.setup_world(rcon, arena)
                    cx, cy, cz, yaw, pitch = game.camera_angle
                elif key in cooperative:
                    cooperative[key].setup_world(rcon, arena)
                    cx, cy, cz, yaw, pitch = cooperative[key].camera_angle
                else:
                    module = signal_relay if key == "signal_relay" else team_relay
                    module.build_world(rcon)
                    cx, cy, cz, yaw, pitch = (12 if key == "signal_relay" else 24), 138, -18, 0, 30
                x, y, z = round(cx), round(cy), round(cz)
                rcon.batch(["tick unfreeze", "time set midnight" if key == "nightfall_siege" else "time set noon", "defaultgamemode creative", "gamerule spawnRadius 0",
                            f"fill {x-1} {y-1} {z-1} {x+1} {y-1} {z+1} glass", f"setworldspawn {x} {y} {z} {yaw}"])
                for bx, by, bz, block in LANDMARKS[key]:
                    if not arena.block_matches(bx, by, bz, "minecraft:" + block):
                        raise ValueError(f"{label}: missing {block} at {(bx, by, bz)}")
                if not arena.block_matches(x, y-1, z, "minecraft:glass"):
                    raise ValueError(f"{label}: camera balcony is missing")
                index.append(f"{label} camera: /tp @s {cx} {cy} {cz} {yaw} {pitch}")
            if not (stage / name / "level.dat").is_file() or not list((stage / name / "region").glob("*.mca")):
                raise ValueError(f"{label}: world metadata or terrain file missing")
            print(f"Verified {label}", flush=True)
        output = stage / "maps.zip"
        with ZipFile(output, "w", ZIP_DEFLATED) as archive:
            archive.writestr("Start here.txt", GUIDE + "\n".join(index) + "\n")
            for name in selected.values():
                for file in sorted((stage / f"ChronoHarness - {name}").rglob("*")):
                    if file.is_file():
                        archive.write(file, file.relative_to(stage))
        with ZipFile(output) as archive:
            if archive.testzip() is not None:
                raise ValueError("Map ZIP integrity check failed")
        # Exclusive creation avoids overwriting a parallel export.
        args.out.hardlink_to(output)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--server-jar", type=Path, required=True)
    p.add_argument("--java", default="java")
    p.add_argument("--mc-port", type=int, default=26565)
    p.add_argument("--rcon-port", type=int, default=26575)
    p.add_argument("--collection", choices=("showcase", "cooperative"), default="showcase")
    p.add_argument("--out", type=Path, required=True)
    export(p.parse_args())


if __name__ == "__main__":
    main()
