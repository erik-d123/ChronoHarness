"""Generate and archive independently authored cart controllers before running the study."""

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from embodied.policy_generator import digest, prompt_digest, request_program
from embodied.reservation_analysis import MODELS, SEATS


SYSTEM = "Write a short deterministic JavaScript cart-dispatch controller. Return one JavaScript code block."
BRIEF = """Write a single synchronous function decide(obs, state) for one cart in a two-cart cooperative rail system.
Another programmer independently writes the teammate. You receive only your own route as an array of five [x,z] cells; if you depart at t your cart occupies route[i] on tick t+i. Both carts disappear after their last cell. If both occupy any identical cell on the same tick they crash. Starts and goals are private sidings. Your integer departure must be between earliest and latest inclusive. Holding or an invalid departure misses delivery. Maximize the number of deliveries, then minimize delay. Roles A and B are labels, not movement priority. Some routes cross and others are disjoint. Your teammate's window and route are private unless communicated.
obs={id, peer, mode, phase, round, route, earliest, latest, chat, plans, claims, receipt}. id and peer are 'A'/'B'. Only two planning callbacks (round 0 and 1), then one 'drive' callback (round 2). Everyone reads final team state before independently deciding to drive. Your function can mutate persistent state. Each fixture starts with state={}. Do not use random, external libraries or timestamps. Some rounds deliver earlier peers' writes immediately; other rounds give both agents the same old team snapshot. You do not know which schedule applies.
During phase 'plan' return an object with any supported fields. In mode 'solo' no communication exists. In 'chat', publish text using {message:string}; obs.chat contains {from,text} in order. In 'json' and 'reserve', publish a JSON value using {plan:value}; obs.plans is an object keyed by A/B containing each latest value. No given plan format is enforced. For interoperability, a suggested publication is {depart: integer,route: [[x,z],...],earliest:integer,latest:integer} or its JSON string in chat. A rejected claim does not retract an ordinary plan publication.
Only in 'reserve', optionally atomically request your own space-time cells with {claim:[{x,z,t},...]}; at most 8 distinct integer triples are allowed. Conflicting claims are rejected without changing the previous accepted claim; resubmitting replaces your own claim on success. obs.claims is keyed by cart ID, each value its currently accepted array of triples. obs.receipt is null initially, otherwise your previous claim result {ok:boolean,reason:string}. A reservation does not change your actual departure or automatically stop either cart from colliding. During 'drive' return {depart:integer} or {depart:null}. The final dispatch is simultaneous in all modes, with no more messages or claim writes. You may use builtin Math, JSON, and arrays. Supply only the function, with no demonstration call."""


def generate(model, roster, seat):
    requested = {"model": model, "roster": roster, "seat": seat, "prompt_sha256": prompt_digest(SYSTEM, BRIEF)}
    try:
        code, reply = request_program(model, SYSTEM, BRIEF)
    # any failure of the paid request is archived as an error row, so the other eleven responses are kept
    except Exception as exc:
        return {**requested, "error": type(exc).__name__, "code": "", "code_sha256": digest("")}
    return {**requested, "code": code, "code_sha256": digest(code), "raw_response": reply.text,
            "input_tokens": reply.input_tokens, "output_tokens": reply.output_tokens,
            "estimated_usd": reply.cost_usd, "latency_s": round(reply.latency_s, 3)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    with args.out.open("x") as output, ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(generate, model, roster, seat) for roster in range(1, 4)
                for model in MODELS for seat in SEATS]
        for job in as_completed(jobs):
            row = job.result()
            output.write(json.dumps(row, separators=(",", ":")) + "\n")
            output.flush()
            print(row["model"], row["roster"], row["seat"], len(row["code"]), row.get("error", "returned"), flush=True)


if __name__ == "__main__":
    main()
