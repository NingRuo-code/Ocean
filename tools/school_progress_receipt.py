"""Collect a portable read-only checkpoint from the two private school intake queues."""
import argparse
import getpass
import hashlib
import json
import subprocess
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


def load(path):
    return json.loads(path.read_bytes()) if path.exists() else {}


def collect(lab):
    annual, training = {}, {}
    for path in sorted((lab / "outputs/classroom-20261202/annual-raw-v1").glob("2024-??/checkpoint.json")):
        annual[path.parent.name] = sum(row["status"] == "verified" for row in load(path)["jobs"].values())
    for path in sorted((lab / "outputs/training-intake-2023").glob("2023-??/checkpoint.json")):
        training[path.parent.name] = sum(map(len, load(path).values()))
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
            "checked_products": verification, "jobs": [line for line in queue.splitlines() if "|Ocean-" in line]}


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
