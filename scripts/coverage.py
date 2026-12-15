"""One run per model and condition, with each console lesson tied to its own fresh attempt."""

from __future__ import annotations
import argparse
import fcntl
import hashlib
import json
import os
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx2
from chronoharness.harness.llm_client import UnifiedLLMClient
from chronoharness.mc import ArenaManager
from embodied.bridge import BotServerClient
from embodied.console_tasks import SignalSprint, CipherLock
from embodied.hard_tasks import get_hard_tasks
from embodied.matrix_runner import run_matrix_match
from embodied.signal_relay import minecraft
from scripts.run_memory import HARNESSES, recollect
from scripts.audit_pilots import extract

MODELS = {
    "Opus": "anthropic/claude-opus-5.5",
    "Sonnet": "anthropic/claude-sonnet-5.5",
    "Sol": "openai/gpt-6.1-sol",
    "Terra": "openai/gpt-5.6-terra",
    "Neon": "google/gemini-4-neon",
    "DeepSeek": "deepseek/deepseek-v4.1-flash-1017",
}
CONSOLES = {"signal_sprint": SignalSprint, "cipher_lock": CipherLock}
TEAM = ("redstone_vault", "demolition_order", "harvest_market")


def blocks():
    # Rotate which harness is tried first. Each pair stays on one server.
    models = list(MODELS)
    for offset in range(6):
        for j in range(len(models)):
            m = models[j]
            yield m, tuple(CONSOLES)[(offset + j) % 2], HARNESSES[(j + offset) % 3]
    for offset in range(9):
        for j, m in enumerate(models[:-1]):
            yield m, TEAM[(offset + j) % 3], HARNESSES[(offset // 3 + j) % 3]


def challenge_blocks():
    for offset in range(6):
        for j, model in enumerate(MODELS):
            yield model, ("prism_relay", "freight_switch")[(offset + j) % 2], HARNESSES[(offset + j) % 3]


COOP = ("harvest_market", "prism_relay")
PVP = ("mini_bedwars", "tnt_cannon_duel")


def opponent(m, t, h):
    if t not in PVP:
        return None
    step = 1 if (list(MODELS).index(m) + PVP.index(t)) % 2 == 0 else -1
    return HARNESSES[(HARNESSES.index(h) + step) % 3]


def main_blocks():
    for tasks in (COOP, PVP):
        for offset in range(6):
            for j, m in enumerate(MODELS):
                t = tasks[(offset + j) % 2]
                if m == "DeepSeek" and t == "harvest_market":
                    continue
                yield m, t, HARNESSES[(offset + j) % 3]


def task_for(t):
    if t in PVP:
        from embodied.pvp_arenas import get_showcase_arenas

        return get_showcase_arenas()[t]
    if t == "prism_relay":
        from embodied.prism_relay import PrismRelay

        return PrismRelay()
    if t == "freight_switch":
        from embodied.freight_switch import FreightSwitch

        return FreightSwitch()
    return CONSOLES[t]() if t in CONSOLES else get_hard_tasks()[t]


def name(m, t, h, a):
    return f"{m}-{t}-{h}-{a}"


def write(p, r):
    temp = p.with_suffix(".part")
    temp.write_text(json.dumps(r, ensure_ascii=False) + "\n")
    temp.replace(p)


def audit(r, prev):
    d = extract(r, prev)
    flags = []
    if (
        r["worker_errors"]
        or r["unfinished_workers"]
        or r["channel_errors"]
        or r["observation_errors"]
        or r["bridge_errors"]
    ):
        flags.append("bridge")
    if d["length_errors"]:
        flags.append("length")
    if d["llm_errors"] > d["deadline_errors"]:
        flags.append("api")
    if None in d["first_script_s"]:
        flags.append("missing")
    if r["task_id"] == "harvest_market" and r["metrics"]["coins"]["blue"] != 144:
        flags.append("opponent")
    if r["task_id"] in CONSOLES and len(r["metrics"]["checks"]) != 10:
        flags.append("checks")
    if r["attempt"] == 2 and len(r["prior_hash"]) != len(r["bot_logs"]):
        raise RuntimeError("missing note")
    if r["tps"] < 18:
        flags.append("lag")
    if d["reported_background_errors"]:
        flags.append("background")
    if d["script_timeouts"]:
        flags.append("script")
    return flags


def run(args):
    path = args.out
    path.mkdir(parents=True, exist_ok=True)
    guard = (path / "study.lock").open("a")
    fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
    lock = threading.RLock()
    jobs = queue.Queue()
    blocked = set()
    stop = threading.Event()
    usage = path / "usage.tsv"
    http = path / "http.tsv"
    spent = sum(float(line.split("\t")[-1]) for line in usage.read_text().splitlines()) if usage.exists() else 0
    if args.phase:
        plan = (b for b in main_blocks() if args.phase == "all" or b[1] in (PVP if args.phase == "pvp" else COOP))
    else:
        plan = challenge_blocks() if args.challenges else blocks()
    pairs = COOP if args.phase else CONSOLES
    for block in plan:
        m, t, h = block
        if not (path / (name(m, t, h, 2 if t in pairs else 1) + ".json")).exists():
            jobs.put(block)

    class Context(threading.local):
        label = "startup"

    ctx = Context()
    start = threading.Thread.start

    def tag(self, *a, **kw):
        self.study_label = getattr(threading.current_thread(), "study_label", ctx.label)
        return start(self, *a, **kw)

    threading.Thread.start = tag

    def label():
        return getattr(threading.current_thread(), "study_label", ctx.label)

    def log(file, *items):
        with lock, file.open("a") as f:
            print(time.time(), label(), *items, sep="\t", file=f)

    original = httpx2.Client.send

    def send(self, *a, **kw):
        status = "unknown"
        try:
            response = original(self, *a, **kw)
            status = response.status_code
            if status in (401, 402, 403, 404):
                with lock:
                    blocked.add(label().split("-")[0])
            if status == 429:
                stop.set()
            return response
        except Exception as exc:
            status = type(exc).__name__
            raise
        finally:
            log(http, status)

    httpx2.Client.send = send
    chat = UnifiedLLMClient.chat

    def meter(self, *a, **kw):
        nonlocal spent
        with lock:
            if spent >= args.budget * 0.93:
                stop.set()
                raise RuntimeError("Budget")
        result = chat(self, *a, **kw)
        with lock:
            spent += result.cost_usd
            log(usage, result.input_tokens, result.output_tokens, result.cost_usd)
        return result

    UnifiedLLMClient.chat = meter

    def worker(lane):
        port = 25800 + lane
        with minecraft(port, port + 30, args.jar, args.java, grass_world=True) as rcon:
            while not stop.is_set() and not (path / "pause").exists():
                try:
                    m, t, h = jobs.get_nowait()
                except queue.Empty:
                    return
                if m in blocked:
                    continue
                model = MODELS[m]
                paired = t in pairs
                solo = t in CONSOLES or t == "freight_switch"
                prev = None

                def client():
                    return UnifiedLLMClient(model, temperature=0.2, max_tokens=None, effort="low")

                for a in [1, 2] if paired else [1]:
                    key = name(m, t, h, a)
                    threading.current_thread().study_label = key
                    file = path / (key + ".json")
                    if file.exists():
                        prev = json.loads(file.read_text())
                        continue
                    if m in blocked:
                        break
                    if (path / "pause").exists() or stop.is_set() or spent >= args.budget * 0.90:
                        return
                    log(path / f"lane{lane}.tsv", "start", round(spent, 3))
                    try:
                        note_file = path / (key + ".note")
                        if a == 2 and note_file.exists():
                            prior, cost = json.loads(note_file.read_text())
                        elif a == 2:
                            prior, cost = recollect(prev, "lessons", client)
                            write(note_file, [prior, cost])
                        else:
                            prior, cost = {}, []
                        task = task_for(t)
                        bridge = BotServerClient(port=3400 + lane)
                        rcon.setup_world_rules()
                        try:
                            bridge.start()
                            begin = time.monotonic()
                            tick = rcon.gametime()
                            r = run_matrix_match(
                                task,
                                model,
                                h,
                                rcon,
                                ArenaManager(rcon),
                                bridge,
                                bots_per_team=1 if solo else 3,
                                game_port=port,
                                repeat_idx=a - 1,
                                prior=prior,
                                record_transcript=True,
                                max_requests=5 if args.phase else (6 if paired else None),
                                **({"blue_harness": opponent(m, t, h)} if t in PVP else {}),
                            )
                            tps = (rcon.gametime() - tick) / (time.monotonic() - begin)
                        finally:
                            bridge.stop()
                        r.update(
                            cell=[t, h, "lessons" if paired else "none", a],
                            study=dict(
                                pilot=False,
                                isolated=True,
                                version=5 if args.phase else 4,
                                max_requests=5 if args.phase else (6 if paired else None),
                            ),
                            fair_calls=os.environ.get("CHRONO_FAIR_CALLS") == "1",
                            attempt=a,
                            model_label=m,
                            lane=lane,
                            tps=round(tps, 2),
                            memory_arm="lessons" if paired else "none",
                            lessons=prior,
                            lesson_usage=cost,
                            prior_hash={k: hashlib.sha256(v.encode()).hexdigest() for k, v in prior.items()},
                            total_cost_usd=round(r["cost_usd"] + sum(x["cost_usd"] for x in cost), 6),
                        )
                        pending = file.with_suffix(".pending")
                        write(pending, r)
                        r["flags"] = audit(r, prev)
                        write(pending, r)
                        pending.replace(file)
                        log(
                            path / f"lane{lane}.tsv",
                            "end",
                            r["score"],
                            r["llm_calls"],
                            r["llm_errors"],
                            r["flags"],
                            r["tps"],
                            round(spent, 4),
                        )
                        print(lane, key, r["score"], r["flags"], round(spent, 3), flush=True)
                        if set(r["flags"]) & {"bridge", "checks", "opponent", "length"} or not r["llm_calls"]:
                            break
                        prev = r
                    except Exception as e:
                        log(path / f"lane{lane}.tsv", "failed", type(e).__name__)
                        print(key, "failed", type(e).__name__, flush=True)
                        break

    with ThreadPoolExecutor(max_workers=args.lanes) as pool:
        futures = [pool.submit(worker, i) for i in range(args.lanes)]
        for f in futures:
            f.result()
    print("Usage estimate", spent, "blocked", sorted(blocked), "paused", stop.is_set())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jar", type=Path, default=Path("mc_data/minecraft_server.1.21.4.jar"))
    parser.add_argument("--java", default="java")
    parser.add_argument("--lanes", type=int, choices=range(1, 9), default=6)
    parser.add_argument("--out", type=Path, required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--phase", choices=("coop", "pvp", "all"))
    group.add_argument("--pilot-grid", action="store_true", help="Earlier console and team pilot grid only")
    group.add_argument("--challenges", action="store_true", help="Fresh Prism Relay and Freight Switch games only")
    parser.add_argument("--budget", type=float, required=True)
    args = parser.parse_args()
    if not 0 < args.budget < float("inf"):
        parser.error("a positive finite budget is required")
    if os.environ.get("CHRONO_SKIP_DOTENV") != "1" or not os.environ.get("PRIME_FRIEND_API_KEY"):
        parser.error("inject a dedicated Prime key with dotenv disabled")
    os.environ.pop("PRIME_API_KEY", None)
    os.umask(0o077)
    run(args)
