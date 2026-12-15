"""Regenerate the showcase figures, numbers and offline demos from the committed game logs."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True, help="Directory for regenerated files")
    args = p.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if out == ROOT / "results":
        p.error("Use a separate directory to compare regenerated numbers with the published evidence")
    env = {**os.environ, "MPLBACKEND": "Agg"}
    steps = [
        ("embodied.analyze_callbacks", "--periodic", "results/exp9_periodic_replay.jsonl",
         "--replication", "results/exp10_sol_callbacks.jsonl", "--summary", out / "callback_summary.json",
         "--figure", out / "controller_timing.png", "--matchup-figure", out / "fixed_program_matchups.png"),
        ("embodied.analyze_crossover", "--summary", out / "crossover_summary.json"),
        ("embodied.analyze_signal", "--summary", out / "signal_summary.json", "--figure", out / "signal_relay.png"),
        ("embodied.analyze_sampling", "--summary", out / "sampling_summary.json", "--figure", out / "fast_flash.png"),
        ("scripts.analyze_server_clock", "--out", out / "local_clock_summary.json"),
        ("scripts.build_replay_view", "--out", out / "BedWars replay.html"),
        ("scripts.build_flash_view", "--out", out / "Flash replay.html"),
    ]
    for module, *options in steps:
        subprocess.run([sys.executable, "-m", module, *options], cwd=ROOT, env=env, check=True)
    for name in ("callback", "crossover", "signal", "sampling", "local_clock"):
        filename = f"{name}_summary.json"
        expected = json.loads((ROOT / "results" / filename).read_text())
        if expected != json.loads((out / filename).read_text()):
            raise ValueError(f"Regenerated metrics differ from {filename}")
    print(f"Five published summaries match the raw records. Four figures and two offline demos are in {out}.")


if __name__ == "__main__":
    main()
