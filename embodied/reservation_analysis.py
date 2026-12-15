"""Verify every scheduled cart episode, score its actual dispatch and aggregate paired outcomes."""

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
import gzip
import hashlib
import itertools
import json
from pathlib import Path


MODES = ("solo", "chat", "json", "reserve")
SEATS = ("A", "B")
MODELS = ("gpt-6.1-terra", "gpt-6.2-sol")
DIMS = ("model", "roster", "geometry", "alignment", "horizontal", "first", "schedule", "mode")
PRIMARY = ("crossing", "tied", "simultaneous")  # geometry, alignment, schedule of the primary contrast


def fixture_keys():
    return set(itertools.product(MODELS, range(1, 4), ("crossing", "disjoint"),
                                 ("tied", "A_earlier", "B_earlier"), SEATS, SEATS,
                                 ("simultaneous", "ordered"), MODES))


def independent_outcome(agents, departures):
    paths = {}
    trips = {}
    for seat, a in agents.items():
        d = departures[seat]
        if type(d) is not int or not a["earliest"] <= d <= a["latest"]:
            trips[seat] = {"depart": None, "status": "held", "occupied": []}
            paths[seat] = []
        else:
            paths[seat] = [(d+i, x, z) for i, (x, z) in enumerate(a["route"])]
            trips[seat] = {"depart": d, "status": "delivered", "occupied": list(map(list, paths[seat]))}
    collisions = sorted(set(paths["A"]) & set(paths["B"]))
    if collisions:
        for seat in SEATS:
            trips[seat].update(status="crashed", occupied=[list(q) for q in paths[seat] if q[0] <= collisions[0][0]])
    return trips, list(collisions[0]) if collisions else None


def score(agents, trips):
    delivered = [k for k, q in trips.items() if q["status"] == "delivered"]
    delay = sum(trips[k]["depart"] - agents[k]["earliest"] for k in delivered)
    # Arrival cost is travel duration plus delay, measured relative to private release.
    cost = sum(len(agents[k]["route"])-1 for k in delivered) + delay + 10*(2-len(delivered))
    return len(delivered), delay, cost


def verify_public_reads(row):
    board = {"chat": [], "plans": {}, "claims": {}, "receipts": {seat: None for seat in SEATS}}
    before = None
    mode = row["mode"]
    for i, callback in enumerate(row["trace"]):
        seat = callback["id"]
        peer = "A" if seat == "B" else "B"
        if i in (0, 2):
            before = deepcopy(board)
        visible = before if i < 4 and row["schedule"] == "simultaneous" else board
        obs = callback["obs"]
        if (any(obs[k] != visible[k] for k in ("chat", "plans", "claims"))
                or obs["receipt"] != visible["receipts"][seat]):
            raise ValueError("Controller observation disagrees with the delivery schedule")
        if i >= 4:
            continue
        action = callback["intent"] or {}
        writes = {}
        if mode == "chat" and isinstance(action.get("message"), str):
            msg = action["message"].encode("utf-16-le")[:1024].decode("utf-16-le", errors="surrogatepass")
            board["chat"].append({"from": seat, "text": msg})
            writes["message"] = True
        if mode in ("json", "reserve") and "plan" in action:
            size = len(json.dumps(action["plan"], ensure_ascii=False, separators=(",", ":")).encode("utf-16-le"))//2
            writes["plan"] = size <= 512
            if writes["plan"]:
                board["plans"][seat] = action["plan"]
        if mode == "reserve" and "claim" in action:
            cells = action["claim"]
            valid = (isinstance(cells, list) and len(cells) <= 8
                     and all(isinstance(c, dict) and all(type(c.get(k)) is int for k in ("x", "z", "t")) for c in cells))
            triples = [(c["x"], c["z"], c["t"]) for c in cells] if valid else []
            occupied = {(c["x"], c["z"], c["t"]) for c in board["claims"].get(peer, [])}
            if not valid or len(triples) != len(set(triples)):
                reason = "invalid"
            elif occupied.intersection(triples):
                reason = "occupied"
            else:
                reason = "accepted"
                board["claims"][seat] = [dict(zip(("x","z","t"), t)) for t in triples]
            writes["receipt"] = {"ok": reason == "accepted", "reason": reason}
            board["receipts"][seat] = writes["receipt"]
        if writes != callback["writes"]:
            raise ValueError("Stored tool receipt disagrees with independent arbitration")


def summarize(rows, policies):
    expected = fixture_keys()
    source = {(r["model"], r["roster"], r["seat"]): r for r in policies}
    if len(source) != len(policies) or len(source) != 12 or len({p["prompt_sha256"] for p in policies}) != 1:
        raise ValueError("Expected twelve independently requested policies under one prompt")
    for p in policies:
        if hashlib.sha256(p["code"].encode()).hexdigest() != p["code_sha256"]:
            raise ValueError("Source hash mismatch")
    groups = defaultdict(Counter)
    paired = defaultdict(dict)
    depart_pairs = defaultdict(dict)
    claim_outcomes = Counter()
    observed = set()
    samples = []
    for r in rows:
        key = tuple(r[k] for k in DIMS)
        if key in observed or key not in expected:
            raise ValueError("Unscheduled or duplicate episode")
        observed.add(key)
        if any(r["sources"][seat] != source[r["model"], r["roster"], seat]["code_sha256"] for seat in SEATS):
            raise ValueError("Roster source mismatch")
        verify_public_reads(r)
        agents, trace = r["agents"], r["trace"]
        order = [r["first"], "B" if r["first"] == "A" else "A"]
        if [q["id"] for q in trace] != order*2 + list(SEATS):
            raise ValueError("Controller callback order mismatch")
        for seat in SEATS:
            a = agents[seat]
            earliest = int(r["alignment"] == a["peer"] + "_earlier")
            cross_x = 0 if r["geometry"] == "crossing" else 4
            route = [[i, 0] if seat == r["horizontal"] else [cross_x, i] for i in range(-2, 3)]
            if (a["id"], a["peer"], a["route"], a["earliest"], a["latest"]) != (
                seat, "A" if seat == "B" else "B", route, earliest, earliest+2
            ):
                raise ValueError("Unexpected route or release window")
        totals = Counter(episodes=1, scheduled_carts=2)
        for i, q in enumerate(trace):
            obs = q["obs"]
            if (obs["phase"], obs["round"], obs["mode"]) != ("drive" if i >= 4 else "plan", i//2, r["mode"]):
                raise ValueError("Unscheduled phase")
            if any(obs[k] != v for k, v in agents[q["id"]].items()):
                raise ValueError("Private observation mismatch")
            if ((r["mode"] != "chat" and obs["chat"]) or (r["mode"] not in ("json", "reserve") and obs["plans"])
                or (r["mode"] != "reserve" and (obs["claims"] or obs["receipt"] is not None))):
                raise ValueError("Interface leakage")
            totals["callback_errors"] += int(q["error"] is not None)
            writes = q.get("writes", {})
            totals["messages"] += int(writes.get("message") is True)
            totals["plan_writes"] += int(writes.get("plan") is True)
            totals["oversize_plans"] += int(writes.get("plan") is False)
            if writes.get("message"):
                totals["truncated_messages"] += len(q["intent"]["message"].encode("utf-16-le"))//2 > 512
            if "receipt" in writes:
                totals["claim_requests"] += 1
                totals["claim_"+writes["receipt"]["reason"]] += 1
            if i in (1, 3) and r["schedule"] == "simultaneous":
                if any(obs[k] != trace[i-1]["obs"][k] for k in ("plans", "claims", "chat")):
                    raise ValueError("Simultaneous reads diverged")
        drive = {q["id"]: (q["intent"] or {}).get("depart") for q in trace[-2:]}
        trips, crash = independent_outcome(agents, drive)
        if (trips, crash) != (r["trips"], r["crash"]):
            raise ValueError("Recorded movement disagrees with private route and chosen departure")
        n, delay, cost = score(agents, trips)
        totals.update(delivered=n, dispatched=sum(t["depart"] is not None for t in trips.values()),
                      full_delivery=int(n == 2), collision=int(crash is not None), held=sum(t["status"] == "held" for t in trips.values()),
                      delivered_delay=delay, arrival_cost=cost)
        lowest = min(score(agents, independent_outcome(agents, dict(zip(SEATS, ds)))[0])[2]
                     for ds in itertools.product(*(range(agents[id]["earliest"], agents[id]["latest"]+1) for id in SEATS)))
        totals["optimal_cost"] = lowest
        totals["optimal_episodes"] = int(cost == lowest)
        for q in trace[-2:]:
            id = q["id"]
            claim = q["obs"]["claims"].get(id)
            if claim:
                totals["dispatches_with_claim"] += 1
                proposed = drive[id]
                path = set()
                if type(proposed) is int and agents[id]["earliest"] <= proposed <= agents[id]["latest"]:
                    path = {(x, z, proposed+i) for i, (x, z) in enumerate(agents[id]["route"])}
                totals["claims_off_chosen_path"] += any((p["x"], p["z"], p["t"]) not in path for p in claim)
        primary = (r["geometry"], r["alignment"], r["schedule"]) == PRIMARY
        keys = ["all/"+r["mode"], "schedule/"+r["schedule"]+"/"+r["mode"],
                "geometry/"+r["geometry"]+"/"+r["mode"], "roster/"+str((r["model"], r["roster"]))+"/"+r["mode"]]
        if r["geometry"] == "crossing" and r["alignment"] == "tied":
            keys += ["tied_crossing/"+r["schedule"]+"/"+r["mode"]]
        if primary:
            keys += ["primary/"+r["mode"], "primary_roster/"+str((r["model"], r["roster"]))+"/"+r["mode"]]
        for group in keys:
            groups[group].update(totals)
        paired[key[:-1]][r["mode"]] = n
        depart_pairs[key[:-1]][r["mode"]] = tuple(trips[id]["depart"] for id in SEATS)
        if r["mode"] == "reserve" and totals["claim_occupied"]:
            claim_outcomes["episodes_with_rejection"] += 1
            claim_outcomes["rejection_and_crash"] += int(crash is not None)
            claim_outcomes["rejection_and_both_delivered"] += int(n == 2)
        if primary and r["mode"] == "reserve" and totals["claim_occupied"] and len(samples) < 6:
            samples.append({"model":r["model"],"roster":r["roster"],"first":r["first"],"horizontal":r["horizontal"],
                            "occupied_rejections":totals["claim_occupied"],"actual_departures":drive,"delivered":n})
    if observed != expected:
        raise ValueError(f"Missing {len(expected-observed)} assigned episodes")
    comparisons = defaultdict(Counter)
    for key, counts in paired.items():
        model, roster, geometry, alignment, horizontal, first, schedule = key
        diff = counts["reserve"]-counts["json"]
        for group in ["all"] + (["primary"] if (geometry, alignment, schedule) == PRIMARY else []):
            comparisons[group][("improved" if diff>0 else "worsened" if diff<0 else "tied")] += 1
            comparisons[group]["cart_difference"] += diff
    policy_cost = {m:sum(p.get("estimated_usd", 0) for p in policies if p["model"] == m) for m in MODELS}
    return {"episodes":len(observed),"scheduled_carts":2*len(observed),"rosters":6,
            "response_errors":sum("error" in p for p in policies),"generation_cost_usd":policy_cost,
            "groups":dict(sorted(groups.items())),"reserve_vs_json":dict(comparisons),
            "episodes_with_identical_departures":{
                f"{a}_vs_{b}": sum(pair[a] == pair[b] for pair in depart_pairs.values())
                for a, b in [("chat", "json"), ("json", "reserve")]},
            "claim_outcomes":dict(claim_outcomes),
            "examples_with_rejection":samples}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--episodes", type=Path, default=Path("results/exp15_reservation_episodes.jsonl.gz"))
    p.add_argument("--policies", type=Path, default=Path("results/exp15_reservation_policies.jsonl"))
    p.add_argument("--summary", type=Path, required=True)
    args = p.parse_args()
    sources = [json.loads(s) for s in args.policies.read_text().splitlines()]
    with gzip.open(args.episodes, "rt") as f:
        result = summarize((json.loads(s) for s in f), sources)
    args.summary.write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")
    print(result["episodes"], "episodes verified.", dict(result["reserve_vs_json"]["primary"]))


if __name__ == "__main__":
    main()
