"""Reconcile the six approved recommendation histories from school storage to the live query service."""
import argparse
import hashlib
import json
from datetime import date, timedelta
from pathlib import Path
from urllib.request import urlopen


APPROVED = {
    "2024-08-31": (3460, 6041),
    "2024-09-02": (3331, 6168),
    "2024-09-03": (3332, 6040),
}


def history_dates(day):
    return [(date.fromisoformat(day) - timedelta(days=n)).isoformat() for n in range(6, -1, -1)]


def export_school(lab):
    root = lab / "outputs/regional-observed-effort-v1"
    index = json.loads((root / "checked.json").read_bytes())
    result = {}
    cache = {}
    for day, cells in APPROVED.items():
        result[day] = {}
        for when in history_dates(day):
            if when not in cache:
                row = index[when]
                blob = (root / row["file"]).read_bytes()
                if hashlib.sha256(blob).hexdigest() != row["sha256"]:
                    raise ValueError("School product digest differs on " + when)
                data = json.loads(blob)
                if (data["date"] != when or data["source_sha256"] != row["source_sha256"]
                        or data["columns"] != ["cell", "vessel_hours", "fishing_hours"]):
                    raise ValueError("School product origin differs on " + when)
                cache[when] = {cell: effort for cell, presence, effort in data["cells"] if presence > 0}
            for cell in cells:
                hours = cache[when].get(cell)
                result[day].setdefault(str(cell), []).append({
                    "date": when, "hours": hours, "status": "missing" if hours is None else "observed",
                })
    return {"schema": "ocean-public-school-history/v1", "days": result}


def compare_service(record, base, release):
    def read(path):
        with urlopen(base.rstrip("/") + path, timeout=20) as stream:
            return json.load(stream)

    if read("/api/release")["release_id"] != release:
        raise ValueError("Unexpected running release")
    if record.get("schema") != "ocean-public-school-history/v1" or set(record["days"]) != set(APPROVED):
        raise ValueError("Unexpected date scope")
    for day, cells in APPROVED.items():
        if set(record["days"][day]) != {str(c) for c in cells}:
            raise ValueError("Unexpected cell scope")
        for cell in cells:
            expected = record["days"][day][str(cell)]
            detail = read(f"/api/classroom/dates/{day}/cells/{cell}")
            if (detail["release_id"] != release or detail["cell"] != cell
                    or [h["date"] for h in expected] != history_dates(day)
                    or detail["history"] != expected or detail["observed_hours"] != expected[-1]["hours"]):
                raise ValueError(f"School and service disagree for {day} cell {cell}")
    return {"release_id": release, "dates": sorted(APPROVED), "cell_queries": 6, "matched_history_rows": 42}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(dest="action", required=True)
    export = modes.add_parser("export")
    export.add_argument("--lab", type=Path, default=Path.home() / "ocean-lab")
    export.add_argument("--output", type=Path, required=True)
    check = modes.add_parser("compare")
    check.add_argument("input", type=Path)
    check.add_argument("base")
    check.add_argument("release")
    args = cli.parse_args()
    if args.action == "export":
        body = (json.dumps(export_school(args.lab), sort_keys=True, indent=2) + "\n").encode()
        with args.output.open("xb") as file:
            file.write(body)
        print(hashlib.sha256(body).hexdigest())
    else:
        print(json.dumps(compare_service(json.loads(args.input.read_bytes()), args.base, args.release)))
