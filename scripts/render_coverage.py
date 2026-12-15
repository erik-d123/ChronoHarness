"""Build a self-contained local match viewer from the public coverage diagnostics."""

from __future__ import annotations

import argparse
import gzip
import json
import re
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[1] / "docs" / "coverage_template.html"
MARKER = '<script type="application/json" id="games">[]</script>'


def check_summary(value):
    """Only embed audited identifiers and numeric diagnostics in the offline document."""
    if isinstance(value, dict):
        for key, item in value.items():
            check_summary(key)
            check_summary(item)
    elif isinstance(value, list):
        for item in value:
            check_summary(item)
    elif isinstance(value, str) and not re.fullmatch(r"[A-Za-z0-9_./ -]*", value):
        raise ValueError("Unexpected free text in coverage diagnostics")


def render(source: Path) -> str:
    """Only accept audited summaries, never the private model or server logs."""
    with gzip.open(source, "rt", encoding="utf-8") as stream:
        rows = [json.loads(line) for line in stream if line.strip()]
    seen = set()
    for game in rows:
        if "diagnostics" not in game or {"transcripts", "bot_logs", "lessons"} & game.keys():
            raise ValueError("Expected sanitized coverage.jsonl.gz from scripts.audit_coverage")
        check_summary(game)
        slot = game["task"], game["model"], game["harness"], game["attempt"]
        if slot in seen:
            raise ValueError("Duplicate match in coverage file")
        seen.add(slot)
    data = json.dumps(rows, separators=(",", ":"), allow_nan=False).replace("<", r"\u003c")
    template = TEMPLATE.read_text(encoding="utf-8")
    if template.count(MARKER) != 1:
        raise ValueError("Missing unique data element in viewer template")
    return template.replace(MARKER, MARKER.replace("[]", data))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("results/coverage.jsonl.gz"))
    parser.add_argument("--out", type=Path, default=Path("../ChronoHarness-traces.html"))
    args = parser.parse_args()
    if args.out.suffix.lower() != ".html" or args.out.resolve() == TEMPLATE:
        parser.error("Choose a separate .html output file")
    page = render(args.input)
    args.out.write_text(page, encoding="utf-8")
    print(f"Saved {args.out.resolve()}")


if __name__ == "__main__":
    main()
