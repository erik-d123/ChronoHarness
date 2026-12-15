"""Aggregate ChronoHarness JSONL logs into markdown tables and publication-ready matplotlib plots."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any


HARNESS_ORDER = ["H0_baseline", "H3_tick_only", "H1_causal_trace", "H2_predict_reconcile"]
HARNESS_LABELS = {
    "H0_baseline": "H0: Baseline\n(Outcome / Live-Sync)",
    "H3_tick_only": "H3: Tick-Schedule\n(Outcome Only)",
    "H1_causal_trace": "H1: + Spatial ACI &\nCausal Tick-Diff",
    "H2_predict_reconcile": "H2: + Predict-Reconcile\n& Python REPL",
}
HARNESS_COLORS = {
    "H0_baseline": "#9aa0a6",
    "H3_tick_only": "#fbbc04",
    "H1_causal_trace": "#4285f4",
    "H2_predict_reconcile": "#0f9d58",
}


def load_records(paths: list[Path]) -> list[dict[str, Any]]:
    recs: list[dict[str, Any]] = []
    for p in paths:
        if not p.exists():
            continue
        with p.open() as f:
            for line in f:
                line = line.strip()
                if line:
                    recs.append(json.loads(line))
    return recs


def _self_destructed(rec: dict[str, Any]) -> bool:
    """True when any attempt of the episode blew up part of its own cannon."""
    return any(a.get("metrics", {}).get("cannon_blocks_destroyed", 0) > 0 for a in rec.get("attempts", []))


def summarize(recs: list[dict[str, Any]]) -> None:
    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in recs:
        grouped[(r["model"], r["family"], r["harness"])].append(r)

    print("| Model | Family | Harness | N | Pass Rate | Avg Attempts (Passed) | Self-Destruct Rate | Avg Cost ($) |")
    print("|---|---|---|---:|---:|---:|---:|---:|")
    for (model, family, harness), items in sorted(grouped.items()):
        n = len(items)
        passed = [x for x in items if x["passed"]]
        pass_rate = 100.0 * len(passed) / n
        avg_att = sum(x["attempts_used"] for x in passed) / len(passed) if passed else float("nan")
        sd = sum(_self_destructed(x) for x in items)
        sd_rate = 100.0 * sd / n
        avg_cost = sum(x["total_cost_usd"] for x in items) / n
        att_s = f"{avg_att:.2f}" if passed else "—"
        print(f"| {model} | {family} | {harness} | {n} | {pass_rate:.1f}% | {att_s} | {sd_rate:.1f}% | ${avg_cost:.4f} |")

    # Also print overall by (model, harness)
    print("\n### Overall by Model × Harness")
    print("| Model | Harness | N | Pass Rate | Avg Attempts (All) | Total Cost ($) |")
    print("|---|---|---:|---:|---:|---:|")
    mh: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in recs:
        mh[(r["model"], r["harness"])].append(r)
    for (model, harness), items in sorted(mh.items()):
        n = len(items)
        pr = 100.0 * sum(x["passed"] for x in items) / n
        aa = sum(x["attempts_used"] for x in items) / n
        tc = sum(x["total_cost_usd"] for x in items)
        print(f"| {model} | {harness} | {n} | {pr:.1f}% | {aa:.2f} | ${tc:.4f} |")


def plot_results(recs: list[dict[str, Any]], out_dir: Path) -> None:
    import matplotlib.pyplot as plt
    import numpy as np

    out_dir.mkdir(parents=True, exist_ok=True)
    families = [f for f in ("cannons", "redstone_timing", "live_timing") if any(r["family"] == f for r in recs)]
    harnesses = [h for h in HARNESS_ORDER if any(r["harness"] == h for r in recs)]

    # 1. Pass rate by task family and harness
    fig, ax = plt.subplots(figsize=(9.5, 4.8))
    x = np.arange(len(families))
    w = 0.78 / max(1, len(harnesses))
    for i, h in enumerate(harnesses):
        rates = []
        for fam in families:
            sub = [r for r in recs if r["family"] == fam and r["harness"] == h]
            rates.append(100.0 * sum(r["passed"] for r in sub) / len(sub) if sub else 0.0)
        bars = ax.bar(
            x + (i - (len(harnesses) - 1) / 2) * w,
            rates,
            width=w,
            label=HARNESS_LABELS.get(h, h).replace("\n", " "),
            color=HARNESS_COLORS.get(h, None),
            edgecolor="#222",
            linewidth=0.6,
        )
        for b, val in zip(bars, rates):
            ax.text(b.get_x() + b.get_width() / 2, val + 1.8, f"{val:.0f}%", ha="center", va="bottom", fontsize=8.5, fontweight="bold")

    ax.set_xticks(x)
    ax.set_xticklabels([f.replace("_", " ").title() for f in families], fontsize=10)
    ax.set_ylim(0, 115)
    ax.set_ylabel("Pass Rate (%)", fontsize=10)
    ax.set_title("ChronoHarness: Pass Rate by Task Family and Harness Intervention", fontsize=12, fontweight="bold")
    ax.legend(frameon=False, loc="upper left", fontsize=8.5)
    ax.grid(axis="y", alpha=0.25)
    fig.tight_layout()
    p1 = out_dir / "pass_rate_by_family.png"
    fig.savefig(p1, dpi=220)
    plt.close(fig)

    # 2. Sample efficiency (Avg Attempts) + Cannon Self-Destruct Rate
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.5, 4.3))
    avg_atts = []
    sd_rates = []
    for h in harnesses:
        sub = [r for r in recs if r["harness"] == h]
        avg_atts.append(sum(r["attempts_used"] for r in sub) / len(sub) if sub else 0.0)
        can = [r for r in sub if r["family"] == "cannons"]
        sd = sum(_self_destructed(r) for r in can)
        sd_rates.append(100.0 * sd / len(can) if can else 0.0)

    labels = [HARNESS_LABELS.get(h, h) for h in harnesses]
    colors = [HARNESS_COLORS.get(h, "#666") for h in harnesses]
    ax1.bar(range(len(harnesses)), avg_atts, color=colors, edgecolor="#222", linewidth=0.6)
    ax1.set_xticks(range(len(harnesses)))
    ax1.set_xticklabels(labels, fontsize=8)
    ax1.set_ylabel("Avg Attempts Used (Lower = Better)")
    ax1.set_title("Sample Efficiency Across Harnesses", fontweight="bold")
    ax1.grid(axis="y", alpha=0.25)

    ax2.bar(range(len(harnesses)), sd_rates, color=colors, edgecolor="#222", linewidth=0.6)
    ax2.set_xticks(range(len(harnesses)))
    ax2.set_xticklabels(labels, fontsize=8)
    ax2.set_ylim(0, 110)
    ax2.set_ylabel("Episodes with Cannon Damage (%)")
    ax2.set_title("Cannon Self-Destruct Rate", fontweight="bold")
    ax2.grid(axis="y", alpha=0.25)
    fig.tight_layout()
    p2 = out_dir / "efficiency_and_safety.png"
    fig.savefig(p2, dpi=220)
    plt.close(fig)

    # 3. Cost vs. Pass Rate Pareto scatter (by Model x Harness)
    fig, ax = plt.subplots(figsize=(7.5, 4.8))
    mh: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in recs:
        mh[(r["model"], r["harness"])].append(r)
    markers = ["o", "s", "^", "D", "P", "X"]
    models = sorted({r["model"] for r in recs})
    model_marker = {m: markers[i % len(markers)] for i, m in enumerate(models)}
    for (model, harness), items in sorted(mh.items()):
        pr = 100.0 * sum(x["passed"] for x in items) / len(items)
        avg_c = sum(x["total_cost_usd"] for x in items) / len(items)
        ax.scatter(
            avg_c,
            pr,
            s=110,
            color=HARNESS_COLORS.get(harness, "#333"),
            marker=model_marker[model],
            edgecolors="#111",
            linewidths=0.8,
            zorder=3,
        )
        ax.annotate(f"{model}\n({harness.split('_')[0]})", (avg_c, pr), textcoords="offset points", xytext=(7, 4), fontsize=8)
    ax.set_xlabel("Avg Cost per Episode (USD)")
    ax.set_ylabel("Overall Pass Rate (%)")
    ax.set_ylim(-5, 110)
    ax.set_title("Cost vs. Accuracy Frontier (Model × Harness)", fontweight="bold")
    ax.grid(alpha=0.25)
    fig.tight_layout()
    p3 = out_dir / "cost_vs_accuracy.png"
    fig.savefig(p3, dpi=220)
    plt.close(fig)

    print(f"Wrote plots: {p1}, {p2}, {p3}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("logs", nargs="+", type=Path)
    p.add_argument("--plot-dir", type=Path, default=Path("results/plots"))
    args = p.parse_args()
    recs = load_records(args.logs)
    if not recs:
        print("No records found.")
        return
    summarize(recs)
    plot_results(recs, args.plot_dir)


if __name__ == "__main__":
    main()
