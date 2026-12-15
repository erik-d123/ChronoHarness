"""Recompute relay outcomes, inspect delivered observations and bound choices from actual inputs."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path

from embodied.signal_design import lever_side
from embodied.team_relay_design import CHANNELS, ORACLE, SEED, design, transfer_design

ROOT = Path(__file__).resolve().parents[1] / "results"


def load(name):
    return [json.loads(line) for line in (ROOT / name).read_text().splitlines()]


def decoded_operators(scene):
    reports = scene["scout_reports"]
    for channel, operator in zip(scene["channels"], scene["operators"], strict=True):
        plan, index, history, inputs = {}, {}, [], []
        for idx in scene["order"]:
            reading = reports[idx]
            obs = reading["obs"]
            pos = obs["position"]
            msg = reading["text"] if channel in ("live_chat", "chat_history") else None
            if channel == "chat_history" and msg is not None:
                history.append(msg)
            if channel == "json_plan" and reading["value"] is not None:
                plan[obs["station"]] = reading["value"]
            if channel == "map_clock" and reading["value"] is not None and obs["epoch"] >= index.get(pos, {}).get("epoch", -1):
                index[pos] = {"station": obs["station"], "position": pos, "epoch": obs["epoch"], "value": reading["value"]}
            inputs.append({"role": "operator", "phase": "REPORT", "channel": channel, "message": msg,
                           "history": list(history), "plan": dict(plan), "index": dict(index)})
        go = {**inputs[-1], "phase": "GO", "message": None}
        if go != operator["go"] or inputs != operator["report_inputs"]:
            raise ValueError("Saved input differs from reconstructed channel delivery")
        visible = [go] if scene["handoff"] else inputs + [go]
        yield channel, operator, json.dumps(visible, separators=(",", ":"))


def audit(rows, programs, transfer=False):
    planned = list((transfer_design if transfer else design)(SEED))
    expected = {(pid, n) for pid in programs for n in range(len(planned))}
    counts = defaultdict(Counter)
    observable = defaultdict(lambda: defaultdict(Counter))
    errors = Counter()
    run_hashes = set()
    for scene in rows:
        pid, n = scene["team"], scene["scene"]
        if (pid, n) not in expected:
            raise ValueError("Unscheduled or duplicate fixture")
        expected.remove((pid, n))
        if any(scene[k] != v for k, v in planned[n].items()) or scene["source_sha256"] != programs[pid]:
            raise ValueError("Schedule or frozen program mismatch")
        run_hashes.add(tuple(sorted(scene["runtime_sha256"].items())))
        first = scene["initial"]
        if not transfer:
            initial_check = list(scene["final"])
            change = ("WEST", "EAST").index(scene["change"])
            initial_check[change] = "RED" if initial_check[change] == "BLUE" else "BLUE"
            if initial_check != first:
                raise ValueError("Initial state differs from precommitted scene")
        if scene["order"] != ([1, 2, 3, 0] if scene["backfill"] else [0, 1, 2, 3]):
            raise ValueError("Unexpected report delivery")
        target = "LEFT" if scene["final"][0] == scene["final"][1] else "RIGHT"
        if scene["target"] != target:
            raise ValueError("Incorrect target")
        errors["scout_errors"] += len(scene["scout_errors"])
        for j, report in enumerate(scene["scout_reports"]):
            site, epoch = j % 2, j // 2
            role = {"role": "scout", "station": ("WEST", "EAST")[site], "position": ("0,130,2", "8,130,2")[site],
                    "color": (first, scene["final"])[epoch][site], "epoch": epoch}
            if report["obs"] != role:
                raise ValueError("Scout did not receive its assigned local observation")
            errors["invalid_text"] += not report["valid_text"]
            errors["invalid_json"] += not report["valid_json"]
        for i, (channel, operator, visible) in enumerate(decoded_operators(scene)):
            actual = lever_side(operator["physical_code"])
            if (operator["channel"], operator["lane"], operator["actual"], operator["correct"]) != (channel, i, actual, actual == target):
                raise ValueError("Invalid lane, choice or scoreboard classification")
            errors["operator_errors"] += len(operator["errors"])
            errors["dispatch_errors"] += bool(operator["dispatch_error"])
            errors["request_physical_mismatches"] += operator["requested"] != actual
            errors["abstentions"] += operator["requested"] is None
            k = (pid, scene["backfill"], scene["handoff"], channel)
            counts[k]["correct"] += int(actual == target)
            counts[k]["n"] += 1
            observable[k][visible][target] += 1
    if expected or len(run_hashes) != 1:
        raise ValueError("Missing fixtures or mixed runtime")
    cells = []
    for (pid, backfill, handoff, c), t in sorted(counts.items()):
        groups = observable[pid, backfill, handoff, c]
        maximum = sum(max(outcomes.values()) for outcomes in groups.values())
        cells.append({"team": pid, "backfill": backfill, "handoff": handoff, "channel": c, **t,
                      "observable_maximum": maximum, "unique_inputs": len(groups)})
    return {"groups": len(rows), "physical_choices": sum(v["n"] for v in counts.values()), "errors": dict(errors),
            "runtime_hashes": dict(next(iter(run_hashes))), "cells": cells}


def results():
    orig = load("exp14_team_programs.jsonl")
    new = load("exp14_variable_programs.jsonl")
    def hashes(sources):
        records = {p["team"]: sha256(p["code"].encode()).hexdigest() for p in sources}
        if len(records) != len(sources) or any(records[p["team"]] != p["code_sha256"] for p in sources):
            raise ValueError("Nonunique team or corrupt source")
        return records
    first = audit(load("exp14_team_relay.jsonl"), hashes(orig))
    followup = audit(load("exp14_team_transfer.jsonl"), hashes(orig + new), transfer=True)
    oracle = audit(load("exp14_team_oracle.jsonl"), {"mechanics-oracle": sha256(ORACLE.encode()).hexdigest()})
    return {"primary": first, "transfer": followup, "mechanics": oracle, "generation": {
        "calls": len(orig + new), "input_tokens": sum(p["input_tokens"] for p in orig + new),
        "output_tokens": sum(p["output_tokens"] for p in orig + new),
        "estimated_usd": round(sum(p["estimated_usd"] for p in orig + new), 6),
        "source_hashes": hashes(orig + new), "channels": list(CHANNELS)}}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", required=True, type=Path)
    p.parse_args().out.write_text(json.dumps(results(), indent=2) + "\n")

if __name__ == "__main__":
    main()
