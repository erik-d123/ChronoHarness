"""Analyze all 64+ Co-op ablation, scaling, and 3v3 PvP showcase arena matches and render plain-English plots."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt


PLAIN_HARNESS = {
    "B0": "Baseline\n(Turn-Based)",
    "H1": "+ Team Board",
    "H2": "+ 10Hz Policy",
    "H3": "Board + 10Hz",
    "HYBRID": "Board + Hybrid",
}

SHORT_HARNESS = {
    "B0": "Baseline",
    "H1": "+Team Board",
    "H2": "+10Hz Policy",
    "H3": "Board+10Hz",
    "HYBRID": "Board+Hybrid",
}


def load_jsonl(paths: list[Path]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for p in paths:
        if not p.is_file():
            raise FileNotFoundError(p)
        for line in p.read_text().splitlines():
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def tally(matches: list[dict[str, Any]]) -> tuple[int, int, int]:
    """Wins of the alternative harness, wins of the B0 baseline, draws."""
    baseline = sum(r.get(f"{r.get('winner')}_harness") == "B0" for r in matches)
    draws = sum(r.get("winner") == "draw" for r in matches)
    return len(matches) - baseline - draws, baseline, draws


def plot_bedwars_2x2(pvp_rows: list[dict[str, Any]], out_path: Path) -> None:
    bw = [r for r in pvp_rows if r["task_id"] == "mini_bedwars"]

    def bucket(r: dict[str, Any]) -> str | None:
        s = {(r["red_model"], r["red_harness"]), (r["blue_model"], r["blue_harness"])}
        if s == {("gpt-6.1-terra", "H1"), ("gpt-6.1-terra", "B0")}:
            return "+ Team Board only\nvs Baseline (Terra)"
        if s == {("gpt-6.1-terra", "H2"), ("gpt-6.1-terra", "B0")}:
            return "+ 10Hz Policy only\nvs Baseline (Terra)"
        if s == {("gpt-6.1-terra", "H3"), ("gpt-6.1-terra", "B0")}:
            return "Board + 10Hz\nvs Baseline (Terra)"
        if s == {("gpt-6.1-terra", "HYBRID"), ("gpt-6.1-terra", "B0")}:
            return "Board + Hybrid\nvs Baseline (Terra)"
        if s == {("gpt-6.2-sol", "H3"), ("gpt-6.2-sol", "B0")}:
            return "Board + 10Hz\nvs Baseline (Sol)"
        if s == {("gpt-6.1-terra", "H3"), ("gpt-6.2-sol", "B0")}:
            return "Terra (Board+10Hz)\nvs Sol Baseline"
        return None

    order = [
        "+ Team Board only\nvs Baseline (Terra)",
        "+ 10Hz Policy only\nvs Baseline (Terra)",
        "Board + 10Hz\nvs Baseline (Terra)",
        "Board + Hybrid\nvs Baseline (Terra)",
        "Board + 10Hz\nvs Baseline (Sol)",
        "Terra (Board+10Hz)\nvs Sol Baseline",
    ]

    fig, ax = plt.subplots(figsize=(10.5, 5.0), dpi=180)
    y = np.arange(len(order))
    test_w, draws, base_w = [], [], []
    annots = []

    for label in order:
        sub = [r for r in bw if bucket(r) == label]
        n = max(1, len(sub))
        wt, wb, d = tally(sub)
        test_w.append(100.0 * wt / n)
        draws.append(100.0 * d / n)
        base_w.append(100.0 * wb / n)
        tag = "Team Board" if "Team Board only" in label else "10Hz Variant"
        annots.append(f"{tag} {wt}–{wb} Baseline" + (f" ({d}D)" if d else ""))

    ax.barh(y, test_w, color="#10b981", edgecolor="#0f172a", linewidth=0.7, label="Intervention Wins")
    ax.barh(y, draws, left=test_w, color="#94a3b8", edgecolor="#0f172a", linewidth=0.7, label="Draw")
    left_b = [a + b for a, b in zip(test_w, draws)]
    ax.barh(y, base_w, left=left_b, color="#ef4444", edgecolor="#0f172a", linewidth=0.7, label="Turn-Based Baseline Wins")

    # Separator line between Team Board only (turn-based) and all 10Hz continuous variants
    ax.axhline(0.5, color="#0f172a", linestyle="--", linewidth=1.3, alpha=0.8)

    for idx, txt in enumerate(annots):
        ax.text(50, idx, txt, ha="center", va="center", fontsize=9.2, fontweight="bold", color="#ffffff",
                bbox=dict(boxstyle="round,pad=0.22", facecolor="#0f172a", alpha=0.80, edgecolor="none"))

    ax.set_xlim(0, 100)
    ax.set_xlabel("Share of Side-Swapped 3v3 Matches (%)")
    ax.set_yticks(y)
    ax.set_yticklabels(order, fontsize=9.2)
    ax.invert_yaxis()
    ax.grid(axis="x", alpha=0.25)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.14), ncol=3, fontsize=8.8, frameon=True)
    fig.suptitle(f"Mini BedWars team outcomes across {len(bw)} recorded matches",
                 fontsize=12.2, fontweight="bold", y=0.97)
    ax.set_title("Each row shows the intervention against a turn-based baseline. Draws are included.",
                 fontsize=9.5, color="#065f46", fontweight="bold", pad=8)
    fig.tight_layout(rect=[0, 0.04, 1, 0.93])
    fig.savefig(out_path)
    plt.close(fig)


def plot_pvp_double_dissociation(pvp_rows: list[dict[str, Any]], out_path: Path) -> None:
    def matchup_key(r: dict[str, Any]) -> str | None:
        s = {(r["red_model"], r["red_harness"]), (r["blue_model"], r["blue_harness"])}
        if s == {("gpt-6.1-terra", "H3"), ("gpt-6.1-terra", "B0")}:
            return "Terra: Board+10Hz\nvs Baseline"
        if s == {("gpt-6.1-terra", "HYBRID"), ("gpt-6.1-terra", "B0")}:
            return "Terra: Board+Hybrid\nvs Baseline"
        if s == {("gpt-6.2-sol", "H3"), ("gpt-6.2-sol", "B0")}:
            return "Sol: Board+10Hz\nvs Baseline"
        if s == {("gpt-6.1-terra", "H3"), ("gpt-6.2-sol", "B0")}:
            return "Terra (Board+10Hz)\nvs Sol Baseline"
        return None

    order = [
        "Terra: Board+10Hz\nvs Baseline",
        "Terra: Board+Hybrid\nvs Baseline",
        "Sol: Board+10Hz\nvs Baseline",
        "Terra (Board+10Hz)\nvs Sol Baseline",
    ]
    tasks = [("mini_bedwars", "Mini BedWars (Reactive PvP)"), ("tnt_cannon_duel", "TNT Cannon Duel (Artillery Construction)")]

    fig, axes = plt.subplots(1, 2, figsize=(12.2, 4.8), dpi=180, sharey=True)
    y = np.arange(len(order))

    for ax, (tid, title) in zip(axes, tasks):
        hw, dr, bw = [], [], []
        counts = []
        for mk in order:
            sub = [r for r in pvp_rows if r["task_id"] == tid and matchup_key(r) == mk]
            n = max(1, len(sub))
            wh, wb, d = tally(sub)
            counts.append((wh, wb, d))
            hw.append(100.0 * wh / n)
            dr.append(100.0 * d / n)
            bw.append(100.0 * wb / n)

        ax.barh(y, hw, color="#10b981", edgecolor="#0f172a", linewidth=0.7, label="10Hz / Hybrid Harness Wins")
        ax.barh(y, dr, left=hw, color="#94a3b8", edgecolor="#0f172a", linewidth=0.7, label="Draw")
        ax.barh(y, bw, left=[a + b for a, b in zip(hw, dr)], color="#ef4444", edgecolor="#0f172a", linewidth=0.7, label="Turn-Based Baseline Wins")

        for idx, (wh, wb, d) in enumerate(counts):
            ax.text(50, idx, f"Harness {wh}–{wb} Base" + (f" ({d}D)" if d else ""),
                    ha="center", va="center", fontsize=8.8, fontweight="bold", color="#ffffff",
                    bbox=dict(boxstyle="round,pad=0.22", facecolor="#0f172a", alpha=0.80, edgecolor="none"))

        ax.set_title(title, fontsize=11, fontweight="bold")
        ax.set_xlim(0, 100)
        ax.set_xlabel("Share of Side-Swapped Matches (%)")
        ax.set_yticks(y)
        ax.set_yticklabels(order, fontsize=9.0)
        ax.invert_yaxis()
        ax.grid(axis="x", alpha=0.25)

    handles, lbls = axes[1].get_legend_handles_labels()
    fig.legend(handles, lbls, loc="lower center", ncol=3, fontsize=8.8, frameon=True, bbox_to_anchor=(0.5, 0.01))
    fig.suptitle("Team outcomes across two Minecraft arenas",
                 fontsize=12.0, fontweight="bold", y=0.97)
    fig.tight_layout(rect=[0, 0.08, 1, 0.93])
    fig.savefig(out_path)
    plt.close(fig)


def plot_prep_ablation(prep_rows: list[dict[str, Any]], out_path: Path) -> None:
    rows_3 = [r for r in prep_rows if int(r.get("bots_per_team", 3)) == 3]
    harnesses = ["B0", "H1", "H2", "H3"]
    models = ["gpt-6.1-terra", "gpt-6.2-sol"]
    labels = {"gpt-6.1-terra": "GPT-6.1 Terra (0.40/1.60 USD/M)", "gpt-6.2-sol": "GPT-6.2 Sol (1.50/6.00 USD/M)"}
    colors = {"gpt-6.1-terra": "#0ea5e9", "gpt-6.2-sol": "#8b5cf6"}

    by_mh: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in rows_3:
        by_mh[(r["red_model"], r["red_harness"])].append(r)

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.8, 4.7), dpi=180)
    x = np.arange(len(harnesses))
    w = 0.36

    for idx, m in enumerate(models):
        offset = (-w / 2) if idx == 0 else (w / 2)
        kills = [float(np.mean([r["metrics"]["kills"] for r in by_mh[(m, h)]])) if by_mh[(m, h)] else 0.0 for h in harnesses]
        durs = [float(np.mean([r["duration_s"] for r in by_mh[(m, h)]])) if by_mh[(m, h)] else 0.0 for h in harnesses]
        ns = [len(by_mh[(m, h)]) for h in harnesses]

        b1 = ax1.bar(x + offset, kills, w, label=labels[m], color=colors[m], edgecolor="#0f172a", linewidth=0.7)
        b2 = ax2.bar(x + offset, durs, w, label=labels[m], color=colors[m], edgecolor="#0f172a", linewidth=0.7)
        for bar, val, n in zip(b1, kills, ns):
            ax1.text(bar.get_x() + bar.get_width() / 2, val + 0.5, f"{val:.1f}\n(n={n})", ha="center", va="bottom", fontsize=8.0, fontweight="bold")
        for bar, val in zip(b2, durs):
            ax2.text(bar.get_x() + bar.get_width() / 2, val + 1.8, f"{val:.0f}s", ha="center", va="bottom", fontsize=8.5, fontweight="bold")

    if by_mh[("gpt-6.2-sol", "B0")]:
        sol_b0_kills = float(np.mean([r["metrics"]["kills"] for r in by_mh[("gpt-6.2-sol", "B0")]]))
        sol_b0_dur = float(np.mean([r["duration_s"] for r in by_mh[("gpt-6.2-sol", "B0")]]))
        ax1.axhline(sol_b0_kills, color="#8b5cf6", linestyle="--", linewidth=1.2, alpha=0.7)
        ax2.axhline(sol_b0_dur, color="#8b5cf6", linestyle="--", linewidth=1.2, alpha=0.7, label="Sol Baseline")

    xtick_lbls = [PLAIN_HARNESS[h] for h in harnesses]
    ax1.set_title("Spawned mobs absent at final poll", fontsize=11, fontweight="bold")
    ax1.set_xticks(x)
    ax1.set_xticklabels(xtick_lbls, fontsize=8.8)
    ax1.set_ylabel("Mobs absent")
    ax1.set_ylim(0, 26)
    ax1.grid(axis="y", alpha=0.25)

    ax2.set_title("Recorded time, including cleanup", fontsize=11, fontweight="bold")
    ax2.set_xticks(x)
    ax2.set_xticklabels(xtick_lbls, fontsize=8.8)
    ax2.set_ylabel("Elapsed seconds")
    ax2.set_ylim(0, 120)
    ax2.grid(axis="y", alpha=0.25)
    ax2.legend(loc="upper left", fontsize=8.2, frameon=True)

    fig.suptitle("Prep & Survive (Hardcore 4-Wave Siege, No Armor): 2×2 Harness Ablation (Pooled)", fontsize=12.0, fontweight="bold", y=0.98)
    fig.tight_layout(rect=[0, 0, 1, 0.94])
    fig.savefig(out_path)
    plt.close(fig)


def plot_cost_pareto(prep_rows: list[dict[str, Any]], pvp_rows: list[dict[str, Any]], out_path: Path) -> None:
    rows_3 = [r for r in prep_rows if int(r.get("bots_per_team", 3)) == 3]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.8, 4.7), dpi=180)

    by_mh: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for r in rows_3:
        by_mh[(r["red_model"], r["red_harness"])].append(r)

    styles = {
        "gpt-6.1-terra": ("#0ea5e9", "o", "GPT-6.1 Terra"),
        "gpt-6.2-sol": ("#8b5cf6", "s", "GPT-6.2 Sol"),
    }
    for m, (col, mk, lbl) in styles.items():
        pts = []
        for h in ["B0", "H1", "H2", "H3"]:
            sub = by_mh[(m, h)]
            if not sub:
                continue
            cost = float(np.mean([r["team_stats"]["team1"]["cost"] for r in sub]))
            kills = float(np.mean([r["metrics"]["kills"] for r in sub]))
            pts.append((cost, kills, SHORT_HARNESS[h]))
        if pts:
            ax1.plot([p[0] for p in pts], [p[1] for p in pts], color=col, linewidth=1.6, alpha=0.65)
            for cost, kills, hlbl in pts:
                ax1.scatter([cost], [kills], color=col, marker=mk, s=75, edgecolor="#0f172a", zorder=5)
                dy = -1.6 if (m == "gpt-6.2-sol" and hlbl == "+10Hz Policy") or (m == "gpt-6.1-terra" and hlbl == "+Team Board") else 0.7
                dx = 0.004 if hlbl != "+10Hz Policy" else -0.015
                ax1.text(cost + dx, kills + dy, hlbl, fontsize=8.0, fontweight="bold", color=col)
        ax1.scatter([], [], color=col, marker=mk, s=70, label=lbl, edgecolor="#0f172a")

    ax1.set_title("Prep & Survive • 3-bot teams", fontsize=11, fontweight="bold")
    ax1.set_xlabel("Mean recorded team cost (USD)")
    ax1.set_ylabel("Mean mobs absent")
    ax1.set_xlim(0, 0.24)
    ax1.set_ylim(0, 24)
    ax1.grid(True, alpha=0.25)
    ax1.legend(loc="lower right", fontsize=8.5, frameon=True)

    bw = [r for r in pvp_rows if r["task_id"] == "mini_bedwars"]
    bw_stats: dict[tuple[str, str], dict[str, Any]] = defaultdict(lambda: {"wins": 0, "losses": 0, "costs": []})
    for r in bw:
        w = r.get("winner")
        for side, mkey, hkey in (("red", "red_model", "red_harness"), ("blue", "blue_model", "blue_harness")):
            h_group = "10Hz Harness" if r[hkey] in ("H2", "H3", "HYBRID") else SHORT_HARNESS[r[hkey]]
            key = (r[mkey], h_group)
            bw_stats[key]["costs"].append(r["team_stats"][side]["cost"])
            if w == side:
                bw_stats[key]["wins"] += 1
            elif w in ("red", "blue"):
                bw_stats[key]["losses"] += 1

    for (m, hg), st in bw_stats.items():
        dec = st["wins"] + st["losses"]
        if dec == 0:
            continue
        wr = 100.0 * st["wins"] / dec
        cost = float(np.mean(st["costs"]))
        col, mk, short = styles[m]
        ax2.scatter([cost], [wr], color=col, marker=mk, s=110, edgecolor="#0f172a", zorder=5)
        y_off = -11 if wr > 80 else (5 if wr < 20 else 6)
        x_off = 0.005 if cost < 0.18 else -0.055
        ax2.text(cost + x_off, wr + y_off, f"{short}\n{hg} ({st['wins']}-{st['losses']})",
                 fontsize=8.2, fontweight="bold", color=col)

    ax2.set_title(f"Mini BedWars • {len(bw)} matches", fontsize=11, fontweight="bold")
    ax2.set_xlabel("Mean recorded team cost (USD)")
    ax2.set_ylabel("Decisive Win Rate (%)")
    ax2.set_xlim(0, 0.27)
    ax2.set_ylim(-10, 114)
    ax2.grid(True, alpha=0.25)

    fig.suptitle("Reported model cost and outcomes", fontsize=12.0, fontweight="bold", y=0.98)
    fig.tight_layout(rect=[0, 0, 1, 0.94])
    fig.savefig(out_path)
    plt.close(fig)


def main() -> None:
    p = argparse.ArgumentParser(description="Analyze showcase arena results and render plain-English plots.")
    p.add_argument("files", nargs="+", type=Path)
    p.add_argument("--plots-dir", type=Path, default=Path("results/plots"))
    args = p.parse_args()

    rows = load_jsonl(args.files)
    if any(r.get("red_harness") not in SHORT_HARNESS or (r.get("is_pvp") and "B0" not in
           (r.get("red_harness"), r.get("blue_harness"))) for r in rows):
        p.error("This analysis expects the legacy baseline sweeps. Use analyze_callbacks.py for the callback study.")
    prep_rows = [r for r in rows if r["task_id"] == "prep_and_survive"]
    pvp_rows = [r for r in rows if r.get("is_pvp")]

    print(f"Loaded {len(rows)} matches ({len(prep_rows)} Co-op Prep & Survive, {len(pvp_rows)} PvP).\n")

    if prep_rows:
        print("=== Prep & Survive (Pooled by Model × Team Size × Harness) ===")
        by_key: dict[tuple[str, int, str], list[dict[str, Any]]] = defaultdict(list)
        for r in prep_rows:
            by_key[(r["red_model"], int(r.get("bots_per_team", 3)), r["red_harness"])].append(r)
        for (m, nb, h), sub in sorted(by_key.items()):
            kills = np.mean([r["metrics"]["kills"] for r in sub])
            dur = np.mean([r["duration_s"] for r in sub])
            cost = np.mean([r["team_stats"]["team1"]["cost"] for r in sub])
            print(f"  {m:14s} {nb}b {SHORT_HARNESS[h]:12s}: n={len(sub)} | missing_mobs={kills:4.1f} | recorded_duration={dur:5.1f}s | cost=${cost:.4f}")

    if pvp_rows:
        print("\n=== 3v3 PvP Head-to-Head (Side-Swapped) ===")
        groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for r in pvp_rows:
            pair = sorted([(r["red_model"], SHORT_HARNESS[r["red_harness"]]), (r["blue_model"], SHORT_HARNESS[r["blue_harness"]])])
            label = f"{pair[0][0]} ({pair[0][1]}) vs {pair[1][0]} ({pair[1][1]})"
            groups[(r["task_id"], label)].append(r)
        bw_10hz_w, bw_10hz_l, bw_10hz_d = 0, 0, 0
        for (tid, label), sub in sorted(groups.items()):
            wt, wb, d = tally(sub)
            if tid == "mini_bedwars" and "+Team Board" not in label:
                bw_10hz_w += wt
                bw_10hz_l += wb
                bw_10hz_d += d
            print(f"  {tid:16s} | {label:58s} | alternative wins={wt}, baseline wins={wb}, draws={d}")
        print(f"\n  >> Combined Continuous-10Hz Variants in Mini BedWars: {bw_10hz_w}-{bw_10hz_l}-{bw_10hz_d} (descriptive, pooled across matchups)")

    args.plots_dir.mkdir(parents=True, exist_ok=True)
    if pvp_rows:
        plot_bedwars_2x2(pvp_rows, args.plots_dir / "bedwars_2x2_and_scaling.png")
        plot_pvp_double_dissociation(pvp_rows, args.plots_dir / "arena_pvp_winrates.png")
    if prep_rows:
        plot_prep_ablation(prep_rows, args.plots_dir / "arena_ablation_prep.png")
    if prep_rows and pvp_rows:
        plot_cost_pareto(prep_rows, pvp_rows, args.plots_dir / "arena_cost_vs_perf.png")
    print(f"\nSaved plots to {args.plots_dir}/")


if __name__ == "__main__":
    main()
