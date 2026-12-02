"""Derive private, versioned research inputs from original files on school storage."""
import argparse
import hashlib
import json
import os
import sys
import tempfile
import time
import zipapp
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from shutil import copyfile

from audit_desktop_demo_effort import totals

VERSION = "regional-observed-effort-v1"


def pins(lab):
    found = {}
    for checkpoint in sorted((lab / "outputs/classroom-20261202/annual-raw-v1").glob("2024-??/checkpoint.json")):
        jobs = json.loads(checkpoint.read_bytes())["jobs"]
        for key, row in jobs.items():
            if key.endswith(":gfw") and row["status"] == "verified":
                found[key.split(":")[0]] = row["sha256"]
    for checkpoint in sorted((lab / "outputs/training-intake-2023").glob("2023-??/checkpoint.json")):
        for day, row in json.loads(checkpoint.read_bytes()).items():
            if "gfw" in row:
                found[day] = row["gfw"]["sha256"]
    for path in sorted((lab / "outputs/prejanuary-training-2023/verified").glob("*.json")):
        row = json.loads(path.read_bytes())
        day = row["day"]
        if (path.stem != day or not "2023-11-15" <= day <= "2023-12-31" or
                found.setdefault(day, row["sha256"]) != row["sha256"]):
            raise ValueError("Conflicting training input " + str(path))
    return found


def encode(data):
    return (json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def publish(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def produce(raw, output, day, source_sha, previous):
    date.fromisoformat(day)
    path = output / day[:4] / (day + "-" + source_sha + ".json")
    if previous and previous["source_sha256"] == source_sha and path.is_file():
        if hashlib.sha256(path.read_bytes()).hexdigest() == previous["sha256"]:
            return previous, "reused"
        raise ValueError("Derived research product differs from its checkpoint: " + day)
    source = raw / f"fleet-daily-csvs-100-v3-{day}.csv"
    rows = totals(source, day, range(108 * 128), source_sha)
    if any(hours <= 0 or effort < 0 or effort > hours + 0.001 for hours, effort in rows.values()):
        raise ValueError("Invalid presence or fishing hours on " + day)
    data = encode({"version": VERSION, "date": day, "source_sha256": source_sha,
                   "columns": ["cell", "vessel_hours", "fishing_hours"],
                   "cells": [[cell, *obs] for cell, obs in sorted(rows.items())]})
    if path.exists() and path.read_bytes() != data:
        raise ValueError("Conflicting derived product on " + day)
    if not path.exists():
        publish(path, data)
    return {"file": path.relative_to(output).as_posix(), "sha256": hashlib.sha256(data).hexdigest(),
            "source_sha256": source_sha, "observed_cells": len(rows),
            "observed_zero": sum(v[1] == 0 for v in rows.values())}, "verified"


@contextmanager
def producer(directory):
    import fcntl
    with (directory / "producer.lock").open("a+") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def run(lab, limit, minutes):
    output = lab / "outputs" / VERSION
    output.mkdir(parents=True, exist_ok=True)
    with producer(output):
        checkpoint = output / "checked.json"
        records = json.loads(checkpoint.read_bytes()) if checkpoint.exists() else {}
        raw = lab / "data/raw/fishing-source/v3-zenodo-14982712"
        sources = pins(lab)
        # Prioritize historical context and the already released dates.
        order = sorted(sources, key=lambda d: (d != "2024-09-02", d != "2023-01-01", d))
        start = time.monotonic()
        added = 0
        for day in order:
            row, action = produce(raw, output, day, sources[day], records.get(day))
            if action == "verified":
                records[day] = row
                publish(checkpoint, encode(records))
                added += 1
                print(day, row["observed_cells"], row["sha256"], flush=True)
            if added >= limit or time.monotonic() - start >= 60 * minutes:
                break
        print(json.dumps({"job": os.getenv("SLURM_JOB_ID"), "verified_days": len(records),
                          "new_days": added, "ready_sources": len(sources)}), flush=True)


def bundle(output):
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for name in ("school_effort_history", "audit_desktop_demo_effort", "check_september_raw_cells"):
            source = Path(__file__).with_name(name + ".py")
            copyfile(source, folder / source.name)
        zipapp.create_archive(folder, output, main="school_effort_history:main", compressed=True)
    print(hashlib.sha256(output.read_bytes()).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--lab", type=Path, default=Path.home() / "ocean-lab")
    parser.add_argument("--limit", type=int, default=731)
    parser.add_argument("--minutes", type=int, default=48)
    args = parser.parse_args()
    if args.bundle:
        return bundle(args.bundle)
    if args.limit < 1 or args.minutes < 1:
        parser.error("Positive time and day limits required")
    os.umask(0o077)
    run(args.lab, args.limit, args.minutes)


if __name__ == "__main__":
    main()
