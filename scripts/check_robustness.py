"""Reproduce attrition, gaps, and the competitive records from the shareable archive."""

from __future__ import annotations

import argparse
import gzip
import json
from collections import Counter
from pathlib import Path
from statistics import mean

from scripts.audit_coverage import PVP, pvp_totals, read, require


def pairing(row):
    return row["task"], row["model"], row["harness"], row["blue_harness"]


def summarize(directory):
    rows, meta = read(directory)
    with gzip.open(directory / "coverage_excluded.jsonl.gz", "rt") as f:
        excluded = [json.loads(line) for line in f]
    require(meta["study"] == "main", "wrong study")
    attempts = Counter(pairing(r) for r in excluded)
    for r in excluded:
        require(r["task"] in PVP and r["channel_errors"] and r["referee_losses"], "bad exclusion")
    if not meta["missing"]:
        require({pairing(r): r["starts"] - 1 for r in rows if r["starts"] > 1} == attempts, "retry mismatch")
        require(abs(sum(r["usd"] for r in excluded) - meta["unassigned_usd_plan"]) < 1e-5, "billing mismatch")
    print(f"{len(rows)} retained, {len(excluded)} excluded attempts in {len(attempts)} pairings")
    for task in PVP:
        group = [r for r in rows if r["task"] == task]
        for label, sample in (
            ("retained", group),
            ("without scheduling fix", [r for r in group if not r["fair_calls"]]),
            ("no replays", [r for r in group if pairing(r) not in attempts]),
            ("gaps <=3.5s", [r for r in group if r["poll_gap"] <= 3.5]),
            ("both", [r for r in group if pairing(r) not in attempts and r["poll_gap"] <= 3.5]),
        ):
            records = pvp_totals(sample)
            print(
                task,
                label,
                len(sample),
                "games",
                *(
                    h + " " + " / ".join(str(records[task, h][x]) for x in ("win", "draw", "loss"))
                    for h in ("Bare", "Skills", "Continuous")
                ),
            )
    for task in ("prism_relay", "harvest_market"):
        for h in ("Bare", "Skills", "Continuous"):
            group = [r for r in rows if r["task"] == task and r["harness"] == h]
            print(
                task, h, *(round(mean(v), 2) for i in (1, 2) if (v := [r["value"] for r in group if r["attempt"] == i]))
            )
    for r in rows:
        if r["task"] == "harvest_market":
            sales = r["diagnostics"]["sales"]
            require(r["diagnostics"]["sales_complete"], "partial sales ledger")
            for team, coins in (("red", r["value"]), ("blue", r["blue"])):
                require(sum(s["coins"] for s in sales if s["team"] == team) == coins, "sale mismatch")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=Path("results"))
    summarize(parser.parse_args().directory)
