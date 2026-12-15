"""Plot team-level adoption from the two complete open-ended cohorts."""

import argparse
import json
from pathlib import Path
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Patch
from embodied.open_plan_analysis import summarize


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--optional", type=Path, default=Path("results/exp16_open_plan.jsonl"))
    p.add_argument("--onboarding", type=Path, default=Path("results/exp16_onboarding.jsonl"))
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    groups = []
    for path, cohort, tags in [
        (a.optional, "optional", [("plan", "Optional notebook", "Six games against chat only")]),
        (a.onboarding, "onboarding", [("available", "Optional notebook", "Four games against guided"),
                                      ("guided", "Guided notebook", "The same four games")]),
    ]:
        stats = summarize([json.loads(s) for s in path.read_text().splitlines()], cohort)
        for arm, label, detail in tags:
            groups.append((label, detail, [r[arm] for r in stats["per_game"]]))
    colors = {"No writes": "#e7e9e1", "Published only": "#e9ae58", "Teammate read": "#287567"}
    fig = plt.figure(figsize=(9, 3.7), facecolor="#faf9f5")
    ax = fig.add_axes((.02, .19, .96, .58), facecolor="#faf9f5")
    ax.set_xlim(-2.45, 7.7)
    ax.set_ylim(-.55, 2.55)
    ax.axis("off")
    fig.text(.04, .9, "Did a teammate read the team's plan?", fontsize=21, weight="bold", color="#18392e")
    fig.text(.04, .815, "Each tile is one three-bot Terra team in one BedWars match.", fontsize=11, color="#4e635c")
    for i, (label, detail, matches) in enumerate(groups):
        y = 2 - i
        ax.text(-2.24, y+.08, label, va="center", weight="bold", fontsize=11)
        ax.text(-2.24, y-.2, detail, va="center", fontsize=8, color="#53675e")
        for col, row in enumerate(matches):
            state = "Teammate read" if row["peer_reads"] else "Published only" if row["writes"] else "No writes"
            ax.add_patch(FancyBboxPatch((col, y-.28), .82, .56, boxstyle="round,pad=0.02,rounding_size=.1",
                                       linewidth=0, facecolor=colors[state]))
            ax.text(col+.41, y, str(col+1), ha="center", va="center", fontsize=11, weight="bold",
                    color="white" if state=="Teammate read" else "#35463f")
        received = sum(r["peer_reads"] > 0 for r in matches)
        ax.text(6.1, y, f"{received}/{len(matches)} teams", va="center", weight="bold", fontsize=11)
    fig.legend([Patch(facecolor=c) for c in colors.values()], list(colors), loc="lower left",
               bbox_to_anchor=(.03,.015), ncol=3, frameon=False, fontsize=10)
    fig.savefig(a.out, dpi=185, facecolor=fig.get_facecolor())
    plt.close(fig)


if __name__ == "__main__":
    main()
