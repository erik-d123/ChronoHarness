"""Embed all fast-flash observations in the offline showcase replay."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # run from a checkout without an install

from embodied.html_template import embed, script_json  # noqa: E402


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", type=Path, default=Path("results/exp12_signal_sampling.jsonl"))
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    rows = [json.loads(line) for line in args.input.read_text().splitlines()]
    if len(rows) != 1152 or len({(r["trial_id"], r["lane"]) for r in rows}) != len(rows):
        raise ValueError("Expected 1,152 unique physical lever decisions")
    def rounded(trace):
        return [[round(t, 2), v] for t, v in trace]

    data = [
        {"group": r["trial_id"], "program": r["policy_id"], "width": r["target_width_ms"],
         "offset": r["onset_offset_ms"], "color": r["cues"][0], "arm": r["condition"],
         "events": rounded(r["client_transitions_ms"]), "reads": rounded(r["client_samples_ms"]),
         "action": r["action"], "correct": r["correct"], "inputs": [o["signal"] for o in r["policy_inputs"]]}
        for r in rows
    ]
    template = (Path(__file__).resolve().parents[1] / "docs/flash-replay.html").read_text()
    args.out.write_text(embed(template, 'id="embedded">[]</script>', f'id="embedded">{script_json(data)}</script>'))


if __name__ == "__main__":
    main()
