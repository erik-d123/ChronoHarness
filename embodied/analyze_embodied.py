"""Summarize and plot Embodied Multi-Agent Minecraft sweep results (Harness x Team Size x Task)."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any


HARNESS_ORDER = ["H0_vanilla_chat", "H1_shared_board", "H2_tick_runtime"]
HARNESS_LABELS = {
    "H0_vanilla_chat": "H0: Vanilla Chat\n(1 action/call)",
    "H1_shared_board": "H1: + Shared Spatial\nBlackboard (DeLM)",
    "H2_tick_runtime": "H2: + Tick-Synced\nSkill Runtime",
}
HARNESS_COLORS = {
    "H0_vanilla_chat": "#9aa0a6",
    "H1_shared_board": "#4285f4",
    "H2_tick_runtime": "#0f9d58",
}


def load_records(paths: list[Path]) -> list[dict[str, Any]]:
    recs = []
    for p in paths:
        if p.exists():
            for line in p.read_text().splitlines():
                if line.strip():
                    recs.append(json.loads(line))
    return recs


def summarize(recs: list[dict[str, Any]]) -> None:
    grp: dict[tuple[str, str, int, str], list[dict[str, Any]]] = defaultdict(list)
    for r in recs:
        grp[(r["model"], r["task_id"], int(r["num_bots"]), r["harness"])].append(r)

    print("| Model | Task | Bots | Harness | N | Pass Rate | Avg Score | Avg Time (s) | Avg Cost ($) |")
    print("|---|---|---:|---|---:|---:|---:|---:|---:|")
    for (m, t, nb, h), items in sorted(grp.items()):
        n = len(items)
        pr = 100.0 * sum(x["passed"] for x in items) / n
        sc = sum(x["score"] for x in items) / n
        dt = sum(x["duration_s"] for x in items) / n
        cc = sum(x["total_cost_usd"] for x in items) / n
        print(f"| {m} | {t} | {nb} | {h} | {n} | {pr:.1f}% | {sc:.2f} | {dt:.1f} | ${cc:.4f} |")

    print("\n### Overall by Team Size × Harness")
    print("| Model | Bots | Harness | N | Pass Rate | Avg Score | Avg Time (s) | Total Cost ($) |")
    print("|---|---:|---|---:|---:|---:|---:|---:|")
    agg: dict[tuple[str, int, str], list[dict[str, Any]]] = defaultdict(list)
    for r in recs:
        agg[(r["model"], int(r["num_bots"]), r["harness"])].append(r)
    for (m, nb, h), items in sorted(agg.items()):
        n = len(items)
        pr = 100.0 * sum(x["passed"] for x in items) / n
        sc = sum(x["score"] for x in items) / n
        dt = sum(x["duration_s"] for x in items) / n
        tc = sum(x["total_cost_usd"] for x in items)
        print(f"| {m} | {nb} | {h} | {n} | {pr:.1f}% | {sc:.2f} | {dt:.1f} | ${tc:.4f} |")


def plot_embodied(recs: list[dict[str, Any]], out_dir: Path) -> None:
    import matplotlib.pyplot as plt
    import numpy as np

    out_dir.mkdir(parents=True, exist_ok=True)
    tasks = [t for t in ("skybase_lava", "bridge_dual_switch", "cannon_siege") if any(r["task_id"] == t for r in recs)]
    harnesses = [h for h in HARNESS_ORDER if any(r["harness"] == h for r in recs)]
    bot_counts = sorted({int(r["num_bots"]) for r in recs})

    # Plot 1: Pass Rate & Progress Score by Task x Harness (for max team size, e.g. 2 bots)
    nb_focus = max(bot_counts)
    sub_multi = [r for r in recs if int(r["num_bots"]) == nb_focus]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11, 4.5))
    x = np.arange(len(tasks))
    w = 0.78 / max(1, len(harnesses))
    for i, h in enumerate(harnesses):
        prs, scs = [], []
        for t in tasks:
            items = [r for r in sub_multi if r["task_id"] == t and r["harness"] == h]
            prs.append(100.0 * sum(r["passed"] for r in items) / len(items) if items else 0.0)
            scs.append(100.0 * sum(r["score"] for r in items) / len(items) if items else 0.0)
        offset = (i - (len(harnesses) - 1) / 2) * w
        b1 = ax1.bar(x + offset, prs, width=w, color=HARNESS_COLORS[h], edgecolor="#222", linewidth=0.6, label=HARNESS_LABELS[h].replace("\n", " "))
        b2 = ax2.bar(x + offset, scs, width=w, color=HARNESS_COLORS[h], edgecolor="#222", linewidth=0.6, label=HARNESS_LABELS[h].replace("\n", " "))
        for b, v in zip(b1, prs):
            ax1.text(b.get_x() + b.get_width() / 2, v + 1.5, f"{v:.0f}%", ha="center", va="bottom", fontsize=8, fontweight="bold")
        for b, v in zip(b2, scs):
            ax2.text(b.get_x() + b.get_width() / 2, v + 1.5, f"{v:.0f}", ha="center", va="bottom", fontsize=8, fontweight="bold")
    for ax, title, yl in ((ax1, f"Pass Rate ({nb_focus} Bots)", "Pass Rate (%)"), (ax2, f"Progress Score ({nb_focus} Bots)", "Mean Score (%)")):
        ax.set_xticks(x)
        ax.set_xticklabels([t.replace("_", "\n").title() for t in tasks], fontsize=9)
        ax.set_ylim(0, 115)
        ax.set_ylabel(yl)
        ax.set_title(title, fontweight="bold")
        ax.grid(axis="y", alpha=0.25)
    ax1.legend(frameon=False, fontsize=8, loc="upper left")
    fig.tight_layout()
    p1 = out_dir / "embodied_by_task.png"
    fig.savefig(p1, dpi=220)
    plt.close(fig)

    # Plot 2: 1-Bot vs 2-Bot Scaling across Harnesses (W11 Single vs Multi-Agent!)
    if len(bot_counts) >= 2:
        fig, ax = plt.subplots(figsize=(7.5, 4.5))
        xb = np.arange(len(bot_counts))
        for i, h in enumerate(harnesses):
            vals = []
            for nb in bot_counts:
                items = [r for r in recs if int(r["num_bots"]) == nb and r["harness"] == h]
                vals.append(100.0 * sum(r["passed"] for r in items) / len(items) if items else 0.0)
            bars = ax.bar(xb + (i - (len(harnesses) - 1) / 2) * w, vals, width=w, color=HARNESS_COLORS[h], edgecolor="#222", linewidth=0.6, label=HARNESS_LABELS[h].replace("\n", " "))
            for b, v in zip(bars, vals):
                ax.text(b.get_x() + b.get_width() / 2, v + 1.5, f"{v:.0f}%", ha="center", va="bottom", fontsize=8.5, fontweight="bold")
        ax.set_xticks(xb)
        ax.set_xticklabels([f"{nb} Bot{'s' if nb > 1 else ''}" for nb in bot_counts], fontsize=10)
        ax.set_ylim(0, 115)
        ax.set_ylabel("Overall Pass Rate (%)")
        ax.set_title("Single-Agent vs. Multi-Agent Scaling Across Harnesses", fontweight="bold")
        ax.legend(frameon=False, fontsize=8.5)
        ax.grid(axis="y", alpha=0.25)
        fig.tight_layout()
        p2 = out_dir / "embodied_1v2_scaling.png"
        fig.savefig(p2, dpi=220)
        plt.close(fig)
        print(f"Wrote plots: {p1}, {p2}")
    else:
        print(f"Wrote plot: {p1}")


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
    plot_embodied(recs, args.plot_dir)


if __name__ == "__main__":
    main()
