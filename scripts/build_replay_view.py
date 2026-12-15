"""Embed all archived opening replay positions in a portable offline viewer."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # run from a checkout without an install

from embodied.html_template import embed, script_json  # noqa: E402


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input", type=Path, default=Path("results/exp8_opening_replay.jsonl"))
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    records = [json.loads(s) for s in args.input.read_text().splitlines()]
    if len(records) != 24 or {r["replay_index"] for r in records} != set(range(24)):
        raise ValueError("Expected all 24 archived opening replays")
    compact = []
    for r in records:
        lead = r["replay_assignment"][-1]
        late = "blue" if lead == "red" else "red"
        release = min(v["requested_s"] for k, v in r["installs"].items() if k.startswith(late))
        compact.append(
            {**{k: r[k] for k in ("replay_assignment", "duration_s", "winner", "positions")}, "release_s": release}
        )
    template = (Path(__file__).resolve().parents[1] / "docs/replay.html").read_text()
    args.out.write_text(embed(template, 'id="embedded">[]</script>', f'id="embedded">{script_json(compact)}</script>'))


if __name__ == "__main__":
    main()
