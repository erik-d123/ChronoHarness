"""Set aside PvP attempts with missing referee reads before a like-for-like rerun."""

import argparse
import fcntl
import gzip
import json
import os
from pathlib import Path

from scripts.audit_coverage import audit, require


def archive(raw, apply=False):
    from scripts.coverage import HARNESSES, name, PVP
    from scripts.audit_coverage import HARNESS

    with (raw / "study.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rows, _ = audit(raw, main=True)
        names = {HARNESS[h]: h for h in HARNESSES}
        records = []
        for row in rows:
            if row["task"] not in PVP or not row["channel_errors"]:
                continue
            key = name(row["model"], row["task"], names[row["harness"]], 1)
            source = raw / (key + ".json")
            missed = json.loads(source.read_text())["channel_errors"]
            row["referee_losses"] = missed.get("referee", 0)
            row["freeze_losses"] = missed.get("freeze", 0)
            if not row["referee_losses"]:
                continue
            folder = raw / "excluded"
            target = folder / f"{key}.{row['starts']}.json"
            require(not target.exists(), "archived run already exists")
            print(key, row["starts"], row["referee_losses"])
            if apply:
                folder.mkdir(exist_ok=True, mode=0o700)
                target.with_suffix(".summary").write_text(json.dumps(row) + "\n")
                source.rename(target)
            records.append(row)
        if apply:
            summaries = sorted((raw / "excluded").glob("*.summary"))
            body = "".join(p.read_text() for p in summaries)
            (raw / "coverage_excluded.jsonl.gz").write_bytes(gzip.compress(body.encode(), mtime=0))
        return records


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument(
        "--apply", action="store_true", help="move failed raw files under excluded/ and export sanitized records"
    )
    args = parser.parse_args()
    os.umask(0o077)
    os.environ["CHRONO_SKIP_DOTENV"] = "1"
    archive(args.raw, args.apply)
