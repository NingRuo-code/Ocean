"""Collect a portable read-only checkpoint from the two private school intake queues."""
import argparse
import getpass
import hashlib
import json
import subprocess
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path


def load(path):
    return json.loads(path.read_bytes()) if path.exists() else {}


def environment_receipt(lab):
    root = lab / "outputs/regional-environment-history-v1"
    rows = load(root / "checked.json")
    dates = sorted(rows)
    digest = hashlib.sha256()
    for day in dates:
        date.fromisoformat(day)
        if "2024-07-01" <= day <= "2024-09-30":
            raise ValueError("An already-audited quarter was added to the extra environment batch")
        row = rows[day]
        if hashlib.sha256((root / row["file"]).read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError("Environment product changed on " + day)
        digest.update((day + ":" + row["sha256"] + "\n").encode())
    return {"version": root.name, "verified_daily_products": len(dates),
            "by_month": dict(sorted(Counter(d[:7] for d in dates).items())),
            "first": dates[0] if dates else None, "last": dates[-1] if dates else None,
            "ordered_product_sha256": digest.hexdigest()}


def raw_calendar(dates):
    sources = {"gfw", "front", "sst"}
    counts = Counter()
    complete = []
    for day, fields in sorted(dates.items()):
        date.fromisoformat(day)
        if fields.keys() - sources or any(len(bytes.fromhex(sha)) != 32 for sha in fields.values()):
            raise ValueError("Unexpected raw checkpoint on " + day)
        counts.update(fields.keys())
        if fields.keys() == sources:
            complete.append(day)
    canonical = json.dumps(dates, sort_keys=True, separators=(",", ":")).encode()
    return {"verified_by_source": dict(sorted(counts.items())), "complete_dates": len(complete),
            "first_complete": next(iter(complete), None), "last_complete": complete[-1] if complete else None,
            "source_index_sha256": hashlib.sha256(canonical).hexdigest()}


def collect(lab):
    annual, training = {}, {}
    calendars = {"2024": {}, "2023": {}}
    for path in sorted((lab / "outputs/classroom-20261202/annual-raw-v1").glob("2024-??/checkpoint.json")):
        rows = load(path)["jobs"]
        annual[path.parent.name] = sum(row["status"] == "verified" for row in rows.values())
        for key, row in rows.items():
            day, source = key.split(":")
            if day[:7] != path.parent.name:
                raise ValueError("Date outside the source checkpoint month")
            if row["status"] == "verified":
                calendars["2024"].setdefault(day, {})[source] = row["sha256"]
    for path in sorted((lab / "outputs/training-intake-2023").glob("2023-??/checkpoint.json")):
        rows = load(path)
        training[path.parent.name] = sum(map(len, rows.values()))
        for day, fields in rows.items():
            if day[:7] != path.parent.name:
                raise ValueError("Date outside the training checkpoint month")
            calendars["2023"][day] = {source: row["sha256"] for source, row in fields.items()}
    derived = load(lab / "outputs/regional-observed-effort-v1/checked.json")
    verification = {}
    for day in ("2023-01-01", "2024-09-02"):
        if day in derived:
            row = derived[day]
            file = lab / "outputs/regional-observed-effort-v1" / row["file"]
            if hashlib.sha256(file.read_bytes()).hexdigest() != row["sha256"]:
                raise ValueError("Checkpoint differs from the actual daily aggregate " + day)
            verification[day] = {k: v for k, v in row.items() if k != "file"}
    queue = subprocess.check_output(["squeue", "-h", "-u", getpass.getuser(), "-o", "%i|%j|%T"], text=True)
    return {"campus_utc": datetime.now(timezone.utc).isoformat(), "annual_2024": annual,
            "total_2024": sum(annual.values()), "training_2023": training, "total_2023": sum(training.values()),
            "derived_days": dict(sorted(Counter(day[:4] for day in derived).items())),
            "checked_products": verification, "environment": environment_receipt(lab),
            "raw_calendars": {year: raw_calendar(rows) for year, rows in calendars.items()},
            "jobs": [line for line in queue.splitlines() if "|Ocean-" in line]}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--lab", type=Path, default=Path.home() / "ocean-lab")
    p.add_argument("--output", type=Path, required=True, help="A new JSON receipt filename")
    args = p.parse_args()
    result = collect(args.lab)
    blob = (json.dumps(result, sort_keys=True, indent=2) + "\n").encode()
    with args.output.open("xb") as stream:
        stream.write(blob)
    print(args.output, hashlib.sha256(blob).hexdigest())
    print(result["total_2024"], result["total_2023"], result["derived_days"], result["jobs"])
