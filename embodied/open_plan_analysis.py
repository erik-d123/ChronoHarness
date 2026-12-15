"""Validate notebook operations, reconstruct who received which publication, and score each archived game."""

import argparse
from collections import Counter
import json
from statistics import median
from pathlib import Path

from embodied.analyze_callbacks import STUDY_PRICES, verify_endpoint
from embodied.open_plan_design import CALLS_PER_BOT, COHORTS, MODEL


def trace_metrics(events, side, start_ms, end_ms, enabled):
    state = {}
    writes = {}
    recipients = {}
    writers, readers, edges = set(), set(), set()
    chat_senders = set()
    reads = peer_reads = chat = commands = 0
    for idx, event in enumerate(events, 1):
        if event["id"] != idx or event["actor"] not in {f"{side}_{i}" for i in (1, 2, 3)}:
            raise ValueError("Actor or operation sequence inconsistent with its team")
        if not start_ms <= event["ms"] <= end_ms:
            continue
        actor = event["actor"]
        if event["kind"] == "chat":
            if event["text"].startswith("/"):
                commands += 1
            else:
                chat += 1
                chat_senders.add(actor)
        elif not enabled:
            raise ValueError("Unexpected structured operation in the chat condition")
        elif event["kind"] == "write":
            state[event["key"]] = idx
            writes[idx] = event
            recipients[idx] = set()
            writers.add(actor)
        elif event["kind"] == "read":
            if event["versions"] != list(state.values()):
                raise ValueError("Returned notebook is inconsistent with latest write per key")
            reads += 1
            peers = [v for v in event["versions"] if writes[v]["actor"] != actor]
            if peers:
                peer_reads += 1
                readers.add(actor)
            for v in peers:
                recipients[v].add(actor)
                edges.add((writes[v]["actor"], actor))
        else:
            raise ValueError("Unknown team operation")
    return {
        "writes": len(writes), "write_slots": len(writers), "distinct_keys": len(state),
        "reads": reads, "peer_reads": peer_reads, "peer_reader_slots": len(readers),
        "writer_reader_pairs": len(edges), "writes_seen_by_peer": sum(bool(v) for v in recipients.values()),
        "writes_seen_by_both_peers": sum(len(v) == 2 for v in recipients.values()),
        "chat": chat, "chat_sender_slots": len(chat_senders), "commands": commands,
    }


def summarize(rows, cohort="optional"):
    sides = COHORTS[cohort]["sides"]
    (primary, primary_mode), (other, other_mode) = COHORTS[cohort]["arms"].items()
    side_key = primary + "_side"
    if [r["study_index"] for r in rows] != list(range(len(sides))):
        raise ValueError("Expected complete cohort in schedule order")
    if len({r["source_commit"] for r in rows}) != 1 or len({r["world_seed"] for r in rows}) != 1:
        raise ValueError("Source revision or world seed differs across games")
    records = []
    totals = {s: Counter() for s in (primary, other)}
    first_installs = {s: [] for s in totals}
    prompt_hashes = {s: set() for s in totals}
    counts = Counter()
    calls = Counter()
    arm_usage = {s: Counter() for s in totals}
    for i, row in enumerate(rows):
        side = row[side_key]
        if side != sides[i] or set(row["plan_traces"]) != {"red", "blue"} or row["telemetry_errors"]:
            raise ValueError("Mismatched arms or missing telemetry")
        if row["bots_per_team"] != 3 or row["max_calls_per_bot"] != CALLS_PER_BOT or row["task_id"] != "mini_bedwars":
            raise ValueError("Unexpected match configuration")
        verify_endpoint(row)
        result = "win" if row["winner"] == side else "draw" if row["winner"] == "draw" else "loss"
        counts[result] += 1
        item = {"game": i + 1, side_key: side, "outcome_for_" + primary: result,
                "ending": row["endpoint"]["reason"], "duration_s": row["duration_s"]}
        for team in ("red", "blue"):
            arm = primary if team == side else other
            expected = primary_mode if team == side else other_mode
            if row[f"{team}_harness"] != expected or row[f"{team}_model"] != MODEL:
                raise ValueError("Unexpected harness or model")
            prompt_hashes[arm].add(row["prompt_sha256"][team])
            u = row["usage"][team]
            if u["issued"] != u["returned"] + u["errors"] + u["unresolved"] or u["issued"] > 3 * CALLS_PER_BOT:
                raise ValueError("Unreconciled usage ledger")
            input_price, output_price = STUDY_PRICES[MODEL]
            if abs(u["estimated_usd"] - (input_price*u["input_tokens"] + output_price*u["output_tokens"])/1e6) > 5.1e-7:
                raise ValueError("Inconsistent cost")
            calls.update(u)
            arm_usage[arm].update(u)
            measure = trace_metrics(row["plan_traces"][team], team, row["clock_origin_ms"], row["endpoint_ms"], arm != "chat")
            for n in (1, 2, 3):
                acks = [log["elapsed_s"] for log in row["bot_logs"][f"{team}_{n}"]
                        if log["ok"] and log["elapsed_s"] <= row["duration_s"]]
                if acks:
                    first_installs[arm].append(min(acks))
            totals[arm].update(measure)
            item[arm] = measure
        records.append(item)
    if any(len(hashes) != 1 for hashes in prompt_hashes.values()):
        raise ValueError("Prompt digest changed within a condition")
    for ledger in (calls, *arm_usage.values()):
        ledger["estimated_usd"] = round(ledger["estimated_usd"], 6)
    return {
        "cohort": cohort,
        "source_commit": rows[0]["source_commit"], "world_seed": rows[0]["world_seed"],
        "prompt_sha256_by_arm": {arm: next(iter(values)) for arm, values in prompt_hashes.items()},
        "matches": len(rows),
        "teams_with_peer_reads": {s: sum(r[s]["peer_reads"] > 0 for r in records) for s in totals},
        "teams_with_writes": {s: sum(r[s]["writes"] > 0 for r in records) for s in totals},
        "outcomes_for_" + primary: dict(counts),
        "arm_totals": {k: dict(v) for k, v in totals.items()},
        "seats_with_successful_install_before_endpoint": {k: len(v) for k, v in first_installs.items()},
        "first_install_ack_median_s": {k: median(v) if v else None for k, v in first_installs.items()},
        "usage": dict(calls), "usage_by_arm": {k: dict(v) for k, v in arm_usage.items()}, "per_game": records,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("results/exp16_open_plan.jsonl"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cohort", choices=COHORTS, default="optional")
    args = parser.parse_args()
    rows = [json.loads(s) for s in args.source.read_text().splitlines()]
    args.out.write_text(json.dumps(summarize(rows, args.cohort), indent=2) + "\n")


if __name__ == "__main__":
    main()
