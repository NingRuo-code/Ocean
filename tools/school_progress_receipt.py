"""Collect a portable read-only checkpoint from the two private school intake queues."""
import argparse
import getpass
import hashlib
import json
import subprocess
from collections import Counter
from datetime import date, datetime, timedelta, timezone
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


def checked_fields(root, calendar, first, last, weights):
    rows = load(root / "checked.json")
    signature = hashlib.sha256()
    for day, row in sorted(rows.items()):
        d = date.fromisoformat(day)
        if not first <= day <= last:
            raise ValueError("Forecast outside its registered period: " + day)
        lags = [(d - timedelta(days=n)).isoformat() for n in (5, 6, 7)]
        if (row["sources"] != {lag: calendar[lag]["gfw"] for lag in lags} or
                row["weights"] != weights or
                row["nominal_cutoff"] != (d - timedelta(days=1)).isoformat() + "T12:00:00+00:00"):
            raise ValueError("Source, weight, or cutoff mismatch on " + day)
        if hashlib.sha256((root / row["file"]).read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError("Private forecast digest differs on " + day)
        signature.update((day + ":" + row["sha256"] + "\n").encode())
    return {"private_days": len(rows), "first": min(rows, default=None), "last": max(rows, default=None),
            "min_eligible_cells": min((r["eligible_cells"] for r in rows.values()), default=None),
            "max_eligible_cells": max((r["eligible_cells"] for r in rows.values()), default=None),
            "index_sha256": signature.hexdigest()}


def first_half_fields(lab, calendar):
    root = lab / "outputs/regional-first-half-r7-v1"
    seal = load(root / "training/seal.json")
    if not seal:
        if load(root / "checked.json"):
            raise ValueError("First-half products missing their training seal")
        return {"private_days": 0}
    protocol_sha = "3745e47d8fdf7b55d3fc384387023d9586094266dfd95339f44f6abd67d60566"
    sources = seal["sources"]
    if (seal["protocol"] != protocol_sha or
            hashlib.sha256((lab / "annual-historical-forecast-protocol.md").read_text(encoding="utf8").encode()).hexdigest() != protocol_sha or
            seal["first_cutoff"] != "2023-12-31T12:00:00+00:00" or seal["shift_days"] != -213 or
            seal["target_period_labels_used"] != 0 or not sources or
            min(sources) != "2023-11-15" or max(sources) != "2023-12-27" or
            any(calendar[day]["gfw"] != digest for day, digest in sources.items())):
        raise ValueError("Unverified first-half training protocol or inputs")
    weights = hashlib.sha256((root / "training/model.joblib").read_bytes()).hexdigest()
    if weights != seal["weight_sha256"]:
        raise ValueError("First-half weights differ")
    result = checked_fields(root, calendar, "2024-01-01", "2024-06-30", weights)
    return dict(result, weight_sha256=weights, protocol_sha256=protocol_sha,
                registered_input_days=len(sources), target_period_labels_used=0)


def annual_files(lab, calendar, effort):
    raw = lab / "data/raw"
    where = lab / "outputs"
    environment = load(where / "regional-environment-history-v1/checked.json")
    autumn = load(where / "regional-autumn-frozen-r7-v1/checked.json")
    spring = load(where / "regional-first-half-r7-v1/checked.json")
    dates, sizes, checked_samples = {}, Counter(), {}
    for i in range(366):
        day = (date(2024, 1, 1) + timedelta(days=i)).isoformat()
        compact = day.replace("-", "")
        files = {
            "front": raw / f"front/2024/front_location{compact}.nc",
            "gfw": raw / f"fishing-source/v3-zenodo-14982712/fleet-daily-csvs-100-v3-{day}.csv",
            "sst": raw / "sst/noaa-ospo-night-originals/2024" /
                   (compact + "000000-OSPO-L4_GHRSST-SSTfnd-Geo_Polar_Blended_Night-GLOB-v02.0-fv01.0.nc"),
        }
        sources = calendar.get(day, {})
        for source, digest in sources.items():
            size = files[source].stat().st_size
            if size <= 0:
                raise ValueError("Empty school source " + str(files[source]))
            sizes[source] += size
            if day in ("2024-01-01", "2024-09-02", "2024-12-31"):
                with files[source].open("rb") as handle:
                    if hashlib.file_digest(handle, "sha256").hexdigest() != digest:
                        raise ValueError("School sample differs: " + str(files[source]))
                checked_samples.setdefault(day, {})[source] = digest
        observed = effort.get(day, {})
        if observed:
            file = where / "regional-observed-effort-v1" / observed["file"]
            if observed["source_sha256"] != sources["gfw"] or hashlib.sha256(file.read_bytes()).hexdigest() != observed["sha256"]:
                raise ValueError("School effort aggregate differs: " + day)
        dates[day] = {"raw": sources, "school_effort": observed.get("sha256"),
                      "school_environment": environment.get(day, {}).get("sha256"),
                      "school_forecast": (autumn.get(day) or spring.get(day, {})).get("sha256")}
    return {"dates": dates, "raw_bytes": dict(sizes), "reread_raw_sha256": checked_samples}


def collect(lab, detailed=False):
    annual = {}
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
        for day, fields in rows.items():
            if day[:7] != path.parent.name:
                raise ValueError("Date outside the training checkpoint month")
            calendars["2023"][day] = {source: row["sha256"] for source, row in fields.items()}
    for folder in ("training-intake-2023", "prejanuary-training-2023"):
        for path in sorted((lab / "outputs" / folder / "verified").glob("*.json")):
            row = load(path)
            day = row["day"]
            if path.stem != day or not day.startswith("2023-"):
                raise ValueError("Unexpected deposited training input")
            if folder.startswith("prejanuary") and not "2023-11-15" <= day <= "2023-12-31":
                raise ValueError("Input outside the January training interval")
            file = lab / "data/raw/fishing-source/v3-zenodo-14982712" / f"fleet-daily-csvs-100-v3-{day}.csv"
            if file.stat().st_size != row["bytes"]:
                raise ValueError("Deposited GFW member size differs on " + day)
            existing = calendars["2023"].setdefault(day, {}).setdefault("gfw", row["sha256"])
            if row["sha256"] != existing:
                raise ValueError("Conflicting GFW digests on " + day)
    training_month_counts = Counter()
    for day, row in calendars["2023"].items():
        training_month_counts[day[:7]] += len(row)
    training = dict(sorted(training_month_counts.items()))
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
    result = {"campus_utc": datetime.now(timezone.utc).isoformat(), "annual_2024": annual,
            "total_2024": sum(annual.values()), "training_2023": training, "total_2023": sum(training.values()),
            "derived_days": dict(sorted(Counter(day[:4] for day in derived).items())),
            "checked_products": verification, "environment": environment_receipt(lab),
            "private_autumn_forecasts": checked_fields(lab / "outputs/regional-autumn-frozen-r7-v1",
                calendars["2024"], "2024-10-01", "2024-12-31",
                "802ed324ed8458c87f9230fb03b50bf6723f6c50c7e4bce53b2b097e8c6c1d49"),
            "private_first_half_forecasts": first_half_fields(lab, {**calendars["2023"], **calendars["2024"]}),
            "raw_calendars": {year: raw_calendar(rows) for year, rows in calendars.items()},
            "jobs": [line for line in queue.splitlines() if "|Ocean-" in line]}
    if detailed:
        result["calendar_2024"] = annual_files(lab, calendars["2024"], derived)
        days = result["calendar_2024"]["dates"]
        for prefix, start, end in (("private_first_half_forecasts", "2024-01-01", "2024-06-30"),
                                   ("private_autumn_forecasts", "2024-10-01", "2024-12-31")):
            fields = [(day, row["school_forecast"]) for day, row in sorted(days.items())
                      if start <= day <= end and row["school_forecast"]]
            summary = result[prefix]
            index = hashlib.sha256("".join(day + ":" + sha + "\n" for day, sha in fields).encode()).hexdigest()
            if len(fields) != summary["private_days"] or (fields and summary["index_sha256"] != index):
                raise ValueError("Private forecasts changed during the annual inventory; collect again")
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--lab", type=Path, default=Path.home() / "ocean-lab")
    p.add_argument("--output", type=Path, required=True, help="A new JSON receipt filename")
    p.add_argument("--annual-calendar", action="store_true", help="Check 2024 original files, products and daily provenance")
    args = p.parse_args()
    result = collect(args.lab, args.annual_calendar)
    blob = (json.dumps(result, sort_keys=True, indent=2) + "\n").encode()
    with args.output.open("xb") as stream:
        stream.write(blob)
    print(args.output, hashlib.sha256(blob).hexdigest())
    print(result["total_2024"], result["total_2023"], result["derived_days"], result["jobs"])
