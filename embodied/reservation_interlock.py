"""Replay frozen dispatch intents with a teammate-claim check at the actuator."""

import argparse
from collections import Counter
import gzip
import json
from pathlib import Path

from embodied.reservation_analysis import DIMS, PRIMARY, SEATS, independent_outcome, score


def replay(row):
    requested = {}
    blocked = {}
    for callback in row["trace"][-2:]:
        seat, obs = callback["id"], callback["obs"]
        peer_claim = obs["claims"].get(obs["peer"], [])
        proposed = (callback["intent"] or {}).get("depart")
        requested[seat] = proposed
        feasible = type(proposed) is int and obs["earliest"] <= proposed <= obs["latest"]
        actual_path = {(x, z, proposed+i) for i, (x, z) in enumerate(obs["route"])} if feasible else set()
        blocked[seat] = [c for c in peer_claim if (c["x"], c["z"], c["t"]) in actual_path]
    executed = {seat: None if blocked[seat] else requested[seat] for seat in SEATS}
    checked, after_crash = independent_outcome(row["agents"], executed)
    base, before_crash = independent_outcome(row["agents"], requested)
    if base != row["trips"] or before_crash != row["crash"]:
        raise ValueError("Advisory replay did not match original episode")
    before, _, _ = score(row["agents"], base)
    after, _, _ = score(row["agents"], checked)
    return {**{k: row[k] for k in DIMS}, "requested": requested, "blocked_by": blocked, "executed": executed,
            "trips": checked, "crash": after_crash, "baseline_crash": before_crash,
            "baseline_deliveries": before, "checked_deliveries": after}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, default=Path("results/exp15_reservation_episodes.jsonl.gz"))
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--summary", type=Path, required=True)
    args = p.parse_args()
    with gzip.open(args.source, "rt") as f:
        records = [replay(row) for line in f if (row := json.loads(line))["mode"] == "reserve"]
    if len(records) != 288 or len({tuple(r[k] for k in DIMS) for r in records}) != 288:
        raise ValueError("Expected each of 288 advisory fixtures once")
    counts = {"all": Counter(), "primary": Counter()}
    transitions = Counter()
    for r in records:
        b, a = r["baseline_deliveries"], r["checked_deliveries"]
        transitions[f"{b}_to_{a}"] += 1
        metric = dict(episodes=1, baseline_deliveries=b, checked_deliveries=a,
                      baseline_completed=int(b == 2), checked_completed=int(a == 2),
                      baseline_crashes=int(r["baseline_crash"] is not None), checked_crashes=int(r["crash"] is not None),
                      blocked_carts=sum(bool(cells) for cells in r["blocked_by"].values()),
                      rescued_deliveries=max(0, a-b), lost_deliveries=max(0, b-a))
        counts["all"].update(metric)
        if (r["geometry"], r["alignment"], r["schedule"]) == PRIMARY:
            counts["primary"].update(metric)
    payload = "".join(json.dumps(r, separators=(",", ":"))+"\n" for r in records)
    args.out.write_bytes(gzip.compress(payload.encode(), mtime=0))
    args.summary.write_text(json.dumps({"groups":counts,"transitions":transitions}, indent=2, sort_keys=True)+"\n")
    print(json.dumps(counts, sort_keys=True))


if __name__ == "__main__":
    main()
