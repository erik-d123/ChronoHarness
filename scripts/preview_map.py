"""Build one unscored arena for a connected spectator on a disposable local server."""

import argparse
import re

from chronoharness.mc import ArenaManager, MinecraftRcon
from embodied.hard_tasks import get_hard_tasks
from embodied.spectator import place_camera
from scripts.run_memory import TASKS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=TASKS)
    parser.add_argument("--spectator", required=True)
    args = parser.parse_args()
    task = get_hard_tasks()[args.task]
    with MinecraftRcon() as rcon:
        name = args.spectator
        if not re.fullmatch(r"[A-Za-z0-9_]{1,16}", name) or rcon.cmd("list").split(": ")[-1].strip() != name:
            parser.error("Join as the only player on the dedicated server before previewing.")
        rcon.setup_world_rules()
        rcon.cmd("scoreboard objectives setdisplay sidebar")
        place_camera(rcon, name, task.camera_angle)
        task.setup_world(rcon, ArenaManager(rcon))
        place_camera(rcon, name, task.camera_angle)
        print(f"{task.title} preview. No model calls or score.")


if __name__ == "__main__":
    main()
