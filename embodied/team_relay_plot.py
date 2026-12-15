"""Draw the matched physical handoff results from the published relay audit."""
import argparse
from collections import Counter
import json
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap

from embodied.team_relay_design import CHANNELS, VARIABLE


def plot(summary, out):
    columns = [
        ("primary", "Incumbent", "One change", lambda c: c["backfill"] and not c["handoff"]),
        ("primary", "Relief", "One change", lambda c: c["backfill"] and c["handoff"]),
        ("transfer", "Original code", "Independent colors", lambda c: not c["team"].endswith(VARIABLE)),
        ("transfer", "New brief", "Independent colors", lambda c: c["team"].endswith(VARIABLE)),
    ]
    cmap = LinearSegmentedColormap.from_list("teal", ["#f3f5ed", "#b5d9cc", "#176659"])
    fig, ax = plt.subplots(figsize=(9.3, 4.3))
    fig.patch.set_facecolor("#fafaf6")
    ax.set_facecolor("#fafaf6")
    labels = ["Isolated JS", "Live text", "Text history", "Shared JSON", "Map + epoch"]
    for x, (key, name, setting, select) in enumerate(columns):
        chosen = [c for c in summary[key]["cells"] if select(c)]
        counts = {ch: Counter() for ch in CHANNELS}
        for c in chosen:
            counts[c["channel"]].update({"correct": c["correct"], "n": c["n"]})
        for y, ch in enumerate(CHANNELS):
            a, n = counts[ch]["correct"], counts[ch]["n"]
            color = cmap((a/n-.5)*2)
            ax.add_patch(plt.Rectangle((x-.48,y-.45), .96, .9, facecolor=color, linewidth=0))
            ax.text(x, y, f"{a}/{n}", ha="center", va="center", color="white" if a/n > .87 else "#173b33",
                    fontsize=13, fontweight="bold")
    ax.set(xlim=(-.5,3.5), ylim=(4.5,-.5), yticks=range(5), yticklabels=labels, xticks=range(4),
           xticklabels=[f"{name}\n{setting}" for _, name, setting, _ in columns])
    ax.xaxis.tick_top()
    ax.tick_params(length=0, pad=7, colors="#18352f", labelsize=11)
    for spine in ax.spines.values():
        spine.set_visible(False)
    fig.text(.23,.065,"Correct physical lever choices. In all four columns the old WEST report arrives last.",color="#405750",size=10)
    fig.subplots_adjust(top=.79, bottom=.16, left=.23, right=.98)
    fig.savefig(out,dpi=175,facecolor=fig.get_facecolor())
    plt.close(fig)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--summary", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    plot(json.loads(args.summary.read_text()), args.out)
