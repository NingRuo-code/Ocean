"""Resume private local staging of a date range. No scoring, product promotion or publishing."""

import argparse
import json
import os
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
from pathlib import Path
from tempfile import NamedTemporaryFile

from classroom_source_inventory import (
    META,
    ROOT,
    fetch,
    locations,
    member_lock,
    sha_file,
)


def save(path, state):
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as out:
        tmp = Path(out.name)
        try:
            json.dump(state, out, separators=(",", ":"), sort_keys=True)
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            out.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def process(args):
    raw = args.raw_root.resolve(strict=True)
    args.state.mkdir(parents=True, exist_ok=True)
    checkpoint = args.state / "checkpoint.json"
    scope = {
        "first": str(args.first),
        "last": str(args.last),
        "raw_root": str(raw),
        "sources": sorted(args.sources),
    }
    state = (
        json.loads(checkpoint.read_bytes())
        if checkpoint.is_file()
        else {"scope": scope, "jobs": {}}
    )
    if state["scope"] != scope:
        raise ValueError(
            "Checkpoint scope differs from requested dates, root or sources"
        )
    days = [
        args.first + timedelta(days=i) for i in range((args.last - args.first).days + 1)
    ]
    pilot = date(2024, 9, 2)
    if pilot in days:
        days.remove(pilot)
        days.insert(0, pilot)
    state["pid"] = os.getpid()
    state["started_utc"] = datetime.now(timezone.utc).isoformat()
    save(checkpoint, state)
    n_downloads = 0
    for day in days:
        for source in args.sources:
            now = datetime.now(timezone.utc)
            key = f"{day}:{source}"
            previous = state["jobs"].get(key, {})
            if previous.get("status") == "verified":
                # Check the digest again across restarts, including replacements of the same length.
                path = raw / locations(day.isoformat())[source]
                if path.is_file() and sha_file(path) == previous["sha256"]:
                    continue
            retry_at = previous.get("retry_after")
            if retry_at and datetime.fromisoformat(retry_at) > now:
                continue
            attempt = previous.get("attempt", 0) + 1
            job = {"attempt": attempt, "started": now.isoformat(), "status": "running"}
            state["jobs"][key] = job
            save(checkpoint, state)
            try:
                result = fetch(raw, source, day)
            except (ValueError, OSError, RuntimeError, HTTPException) as error:
                when = datetime.now(timezone.utc)
                job.update(
                    status="failed",
                    error=f"{type(error).__name__}: {error}",
                    retry_after=(
                        when
                        + timedelta(
                            minutes=min(24 * 60, 15 * (2 ** min(attempt - 1, 7)))
                        )
                    ).isoformat(),
                )
            else:
                job.update(status="verified", **result)
                n_downloads += result["action"] == "downloaded"
            job["ended"] = datetime.now(timezone.utc).isoformat()
            save(checkpoint, state)
            with (args.state / "events.jsonl").open("a", encoding="utf-8") as out:
                out.write(json.dumps({"key": key, **job}) + "\n")
            if n_downloads >= args.max_downloads:
                return


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--first", type=date.fromisoformat, required=True)
    p.add_argument("--last", type=date.fromisoformat, required=True)
    p.add_argument("--state", required=True, type=Path)
    p.add_argument("--raw-root", default=ROOT / "data/raw", type=Path)
    p.add_argument("--sources", choices=tuple(META), nargs="+", default=list(META))
    p.add_argument("--max-downloads", type=int, default=12)
    args = p.parse_args()
    if (
        args.first.year != args.last.year
        or not (args.first.year == 2024 or (args.first.year == 2023 and "gfw" not in args.sources))
        or args.first > args.last
        or args.max_downloads < 1
        or len(args.sources) != len(set(args.sources))
    ):
        p.error(
            "choose a 2024 interval or 2023 front/SST interval, distinct sources and a positive download count"
        )
    with member_lock(args.state / "producer.lock"):
        process(args)


if __name__ == "__main__":
    main()
