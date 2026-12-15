"""Generate the six fixed signal-relay controllers and save every first model response."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from embodied.policy_generator import digest, prompt_digest, request_program
from embodied.signal_design import MODELS


SYSTEM = "You write short JavaScript programs for a time-sensitive Minecraft arena. Return one JavaScript code block."
BRIEF = """Write a single synchronous function step(obs,state) that maximizes correct physical lever choices.
The one function must handle every task below. No libraries, timers, random numbers or other globals are needed.
A new trial begins with state = {}. You may mutate it. Your return value must be 'LEFT', 'RIGHT', or null.
obs has exactly {rule, phase, signal, history}.
- signal is the CURRENT color at one world block: 'RED', 'BLUE', or 'GRAY'.
- During phase 'WAIT' you may receive repeated callbacks, or none. Action is disabled then.
- At phase 'GO' you get one callback in every case. Choose one lever. Wrong choices and abstentions score zero.
- history is an array of the most recent changes at the same signal block; each entry is its NEW color string.
  Entries are in chronological order. The array can be empty, or contain up to two or four changes.
  That block begins GRAY. A flash is COLOR then GRAY. Repeated callbacks can observe the same physical pulse.
Rules:
1. 'sticky': one color appears and stays visible until GO. Choose LEFT for RED, RIGHT for BLUE.
2. 'flash': one color appears briefly and turns GRAY before GO. Use the same mapping.
3. 'pair': two flashes appear, each separated by GRAY, and both end before GO.
   Choose LEFT if the two colors matched, RIGHT if they differed.
Use only the observations and state. Supply just the function, with no demonstration call or explanation."""


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    prompt = prompt_digest(SYSTEM, BRIEF)
    existing = {}
    if args.out.exists():
        for line in args.out.read_text().splitlines():
            row = json.loads(line)
            if row["policy_id"] in existing or row["prompt_sha256"] != prompt:
                raise ValueError("Conflicting or duplicate policy records")
            existing[row["policy_id"]] = row
    for repeat in range(1, 4):
        for model in MODELS:
            policy_id = f"{model}-{repeat}"
            if policy_id in existing:
                continue
            code, response = request_program(model, SYSTEM, BRIEF)
            result = {
                "policy_id": policy_id,
                "model": model,
                "repeat": repeat,
                "code": code,
                "code_sha256": digest(code),
                "prompt_sha256": prompt,
                "raw_response": response.text,
                "latency_s": round(response.latency_s, 3),
                "input_tokens": response.input_tokens,
                "output_tokens": response.output_tokens,
                "estimated_usd": response.cost_usd,
            }
            with args.out.open("a") as f:
                f.write(json.dumps(result, separators=(",", ":")) + "\n")
            print(policy_id, len(code), "characters", round(response.latency_s, 2), "s", flush=True)


if __name__ == "__main__":
    main()
