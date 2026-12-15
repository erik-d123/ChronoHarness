"""Collect first-draw JavaScript team programs for the physical team relay."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from embodied.policy_generator import digest, prompt_digest, request_program
from embodied.team_relay_design import VARIABLE

MODELS = ("gpt-6.1-terra", "gpt-6.2-sol")
SYSTEM = "Write a compact synchronous JavaScript program for a cooperative Minecraft team. Return one code block."
BRIEF = """Implement function step(obs, state) for two scouts and an operator. Copies share source but private state objects.
No libraries, timers or randomness. Goal: pull LEFT if WEST and EAST stations' FINAL observed colors match, RIGHT otherwise.
There are two epochs 0 then 1. Each scout sees its own color once per epoch. At one station the color changes. A message
from epoch 0 might arrive AFTER epoch 1. The operator may be replaced by a fresh copy after all reports, before GO.
When obs.role==='scout', fields are {role,station,position,epoch,color}. station is 'WEST' or 'EAST', position is a
string coordinate ('0,130,2' or '8,130,2'), color 'RED' or 'BLUE'. Return {text:<short string up to 96 UTF-8 bytes>,
value:<plain JSON object up to 96 UTF-8 bytes>}. Define your team's own message and shared-plan encoding.
When obs.role==='operator', fields are {role,phase,channel,message,history,plan,index}. phase is 'REPORT' or 'GO'.
'isolated': no communication. 'live_chat': message is the newest delivered scout text during REPORT or null at GO;
copy can keep private state. 'chat_history': same plus history array of recent text strings, up to four, at GO.
'json_plan': plan is an object with WEST and EAST keys when available, containing last ARRIVING value for each station.
'map_clock': index maps coordinate strings to {station,position,epoch,value}, with latest OBSERVED epoch kept.
Unavailable message is null; unavailable history is []; unavailable plan/index is {}. You may mutate state as desired.
Each operator present during delivery receives four REPORT events and one GO. Its relief instead sees ONLY GO with new state.
Return 'LEFT' or 'RIGHT' at GO and null on REPORT. When evidence is missing you may guess; wrong or absent choices score zero.
Do not assume reports arrive in epoch order. Code only, no invocation."""

VARIABLE_BRIEF = BRIEF.replace(
    "At one station the color changes.",
    "From epoch 0 to epoch 1, each station can independently change color or keep it. There is no guaranteed change."
)

def generate(spec):
    model, rep, variable = spec
    brief = VARIABLE_BRIEF if variable else BRIEF
    code, response = request_program(model, SYSTEM, brief)
    return {"team": f"{model}-{rep}" + (VARIABLE if variable else ""), "brief": "variable" if variable else "one-change", "model": model, "repeat": rep,
            "prompt_sha256": prompt_digest(SYSTEM, brief),
            "code": code, "code_sha256": digest(code), "raw_response": response.text,
            "latency_s": response.latency_s, "input_tokens": response.input_tokens,
            "output_tokens": response.output_tokens, "estimated_usd": response.cost_usd}

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--variable", action="store_true")
    args = p.parse_args()
    out = args.out
    specs = [(m, r, args.variable) for r in range(1, 4) for m in MODELS]
    if out.exists():
        p.error("Output already exists")
    with ThreadPoolExecutor(max_workers=3) as pool, out.open("x") as f:
        for row in pool.map(generate, specs):
            f.write(json.dumps(row) + "\n")
            f.flush()
            print(row["team"], row["input_tokens"], row["output_tokens"], flush=True)

if __name__ == "__main__":
    main()
