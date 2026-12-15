"""Replay coordination policies and regenerate the follow-up studies offline."""

import argparse
import gzip
import json
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"


def run(*args):
    subprocess.run(list(map(str, args)), cwd=ROOT, check=True)


def module(name, *args):
    run(sys.executable, "-m", name, *args)


def verify_summary(actual, published):
    if json.loads(actual.read_text()) != json.loads(published.read_text()):
        raise ValueError(f"Regenerated metrics differ from {published.name}")


def verify_episodes(actual, published):
    with gzip.open(actual, "rt") as a, gzip.open(published, "rt") as b:
        if a.read() != b.read():
            raise ValueError(f"Regenerated trajectories differ from {published.name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    out = parser.parse_args().out.resolve()
    if out.is_relative_to(ROOT / "results") or out.is_relative_to(ROOT / "docs"):
        parser.error("Choose a separate output directory")
    out.mkdir(parents=True, exist_ok=True)

    relay = out / "scout-handoff.json"
    module("embodied.team_relay_audit", "--out", relay)
    run("node", "embodied/team_relay_verify.mjs")
    verify_summary(relay, RESULTS / "exp14_team_summary.json")
    guard = out / "scout-write-order.json"
    run("node", "embodied/team_relay_write_order.mjs", guard)
    verify_summary(guard, RESULTS / "exp14_write_order_replay.json")
    module("scripts.build_handoff_demo", "--out", out / "scout-handoff.html")

    junction = out / "junction.jsonl.gz"
    with tempfile.TemporaryDirectory(dir=out) as temporary:
        staged = Path(temporary) / junction.name
        run("node", "embodied/reservation_study.mjs", RESULTS / "exp15_reservation_policies.jsonl", staged)
        verify_episodes(staged, RESULTS / "exp15_reservation_episodes.jsonl.gz")
        staged.replace(junction)
    module("embodied.reservation_analysis", "--episodes", junction, "--summary", out / "junction.json")
    verify_summary(out / "junction.json", RESULTS / "exp15_reservation_summary.json")
    interlock = out / "dispatch-check.jsonl.gz"
    module("embodied.reservation_interlock", "--source", junction, "--out", interlock,
           "--summary", out / "dispatch-check.json")
    verify_episodes(interlock, RESULTS / "exp15_reservation_interlock.jsonl.gz")
    verify_summary(out / "dispatch-check.json", RESULTS / "exp15_reservation_interlock_summary.json")

    for mode, file, args in (("optional", "exp16_open_plan", []), ("guided", "exp16_onboarding", ["--cohort", "onboarding"])):
        dst = out / f"bedwars-{mode}.json"
        module("embodied.open_plan_analysis", "--source", RESULTS / f"{file}.jsonl", "--out", dst, *args)
        verify_summary(dst, RESULTS / f"{file}_summary.json")
    module("embodied.open_plan_replay", "--add-onboarding", RESULTS / "exp16_onboarding.jsonl",
           "--out", out / "open-bedwars.html")
    print(f"All five coordination summaries and all 192 guarded-write counterfactuals match. Replayed junction and dispatch-check trajectories match. Demos: {out}")


if __name__ == "__main__":
    main()
