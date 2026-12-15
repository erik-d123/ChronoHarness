"""Draw team delivery outcomes and the prespecified simulated junction trace."""

import argparse
import gzip
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

from embodied.reservation_analysis import MODES


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--summary", type=Path, default=Path("results/exp15_reservation_summary.json"))
    p.add_argument("--episodes", type=Path, default=Path("results/exp15_reservation_episodes.jsonl.gz"))
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    data = json.loads(args.summary.read_text())
    sample = {}
    with gzip.open(args.episodes, "rt") as f:
        for line in f:
            row = json.loads(line)
            if (row["model"],row["roster"],row["geometry"],row["alignment"],row["horizontal"],row["first"],row["schedule"]) == (
                "gpt-6.1-terra",1,"crossing","tied","A","A","simultaneous"
            ):
                sample[row["mode"]] = row
    fig, (delivery, path) = plt.subplots(1,2, figsize=(11,4.6), gridspec_kw={"width_ratios":[1.1,1]})
    ink, teal, clay = "#183c35", "#117b6b", "#c45b36"
    names = ["JS only","Text chat","Shared JSON","JSON + claims"]
    for yi, mode in enumerate(MODES):
        for schedule,offset,color in [("simultaneous",-.16,teal),("ordered",.16,"#8db9af")]:
            s = data["groups"][f"tied_crossing/{schedule}/{mode}"]
            delivery.barh(yi+offset,s["full_delivery"],height=.29,color=color,
                          label=schedule.capitalize()+" reads" if yi==0 else None)
            delivery.text(s["full_delivery"]+.35,yi+offset,str(s["full_delivery"]),va="center",fontsize=9,color=ink)
        row = sample[mode]
        for who,offset,color,marker in [("A",-.13,teal,"o"),("B",.13,clay,"s")]:
            trace = row["trips"][who]
            ticks = [t for t,x,z in trace["occupied"] if x==z==0]
            if ticks:
                path.scatter(ticks[0],yi+offset,c=color,s=43,marker=marker)
            else:
                path.text(5.15,yi+offset,who+" held",ha="left",va="center",color=color,fontsize=8)
        if row["crash"]:
            path.plot([row["crash"][0],row["crash"][0]],[yi-.12,yi+.12],color=clay,linewidth=2,zorder=0)
            path.text(row["crash"][0]+.17,yi,"crash",fontsize=8,color=clay,va="center")
    for ax in (delivery,path):
        ax.set_yticks(range(4),names)
        ax.set_ylim(3.6,-.65)
        ax.spines[["top","right","left"]].set_visible(False)
        ax.tick_params(axis="both",length=0,colors=ink)
        ax.grid(axis="x",alpha=.15)
        ax.set_axisbelow(True)
    handles = [Line2D([], [], marker=marker, color=color, linestyle="none", markersize=7, label=label)
               for marker, color, label in [("o", teal, "Cart A"), ("s", clay, "Cart B")]]
    legend = dict(loc="upper left", bbox_to_anchor=(0, -.25), frameon=False, ncol=2, fontsize=9)
    delivery.legend(**legend)
    path.legend(handles=handles, **legend)
    delivery.set_title("Both carts delivered",loc="left",fontweight="bold",color=ink)
    delivery.set_xlabel("Completed episodes out of 24",color=ink)
    delivery.set(xlim=(0,26),xticks=[0,6,12,18,24])
    path.set_title("One recorded simultaneous-read fixture",loc="left",fontweight="bold",color=ink)
    path.set_xlabel("Tick recorded at the junction cell (0, 0)",color=ink)
    path.set(xlim=(1.5,6.0),xticks=[2,3,4,5])
    fig.text(.075,.95,"When two carts want the same junction tick",fontsize=17,weight="bold",color=ink)
    fig.text(.075,.885,"Exact grid simulation. The trace replays the first Terra roster with A on the horizontal route.",fontsize=10,color="#48645d")
    fig.subplots_adjust(top=.77,bottom=.26,left=.11,right=.96,wspace=.46)
    fig.savefig(args.out,dpi=170,bbox_inches="tight")
    plt.close(fig)


if __name__ == "__main__":
    main()
