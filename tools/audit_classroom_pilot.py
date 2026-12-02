"""Measure the frozen September pilot against the three original products and the static R7 sea mask."""

import argparse
import base64
import csv
import hashlib
import io
import json
import math
import time
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import xarray as xr
from audit_desktop_demo_effort import totals
from classroom_source_inventory import sha_file
from fetch_august_archive_members import publish
from prepare_desktop_demo_layers import circle_cells, exporter

ROOT = Path(__file__).resolve().parents[1]
DAY = date(2024, 9, 2)
BOUNDS = (118, 18, 150, 45)
AREAS = {
    "comparison": (119.125, 24.875),
    "main": (124.0, 30.0),
    "free": (119.375, 24.875),
}
EXPECTED = {
    "comparison": (3331, 1032.0238, 10),
    "main": (6168, 305.5314, 4),
    "free": (3462, 357.1, None),
}


def serialize(data):
    return (
        json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode()


def publish_once(path, data):
    if path.exists():
        if path.read_bytes() != data:
            raise ValueError(
                f"Immutable report already exists with different contents: {path}"
            )
    else:
        publish(path, data)


def bin_pixels(mask, lat, lon):
    """Count contributing native pixel centres in each of the 108 x 128 model cells."""
    cols = np.floor((lon - BOUNDS[0]) * 4).astype(int)
    rows = np.floor((lat - BOUNDS[1]) * 4).astype(int)
    if (
        np.any(cols < 0)
        or np.any(cols >= 128)
        or np.any(rows < 0)
        or np.any(rows >= 108)
    ):
        raise ValueError("source pixels outside the declared model bounds")
    indices = rows[:, None] * 128 + cols[None, :]
    return np.bincount(indices[mask], minlength=108 * 128)


def distance_km(record, center):
    x, y, a, b = map(math.radians, (record["lon"], record["lat"], *center))
    separation = (
        math.sin((y - b) / 2) ** 2
        + math.cos(b) * math.cos(y) * math.sin((x - a) / 2) ** 2
    )
    return 6371 * 2 * math.asin(math.sqrt(separation))


def frozen_field(z, prefix, day, july_root):
    if day.startswith("2024-09-"):
        decision = json.loads(z.read(prefix + f"september/B/days/{day}.json"))
        name = Path(decision["field_file"]).name
        payload = z.read(prefix + "september/B/fields/" + name)
        signature = hashlib.sha256(payload).hexdigest()
        if signature != Path(name).stem:
            raise ValueError("Frozen forecast field identity mismatch")
        return decision, json.loads(payload), signature
    if day.startswith("2024-07-"):
        seal = json.loads((july_root / "seal.json").read_bytes())
        entry = seal["days"][day]
        name = entry["field"]
        if Path(name).name != name:
            raise ValueError("Unexpected July filename")
        payload = (july_root / "archive" / name).read_bytes()
        signature = entry["sha256"]
    elif day.startswith("2024-08-"):
        index = json.loads(
            z.read(prefix + "monthly/index.js").split(b"=", 1)[1].strip()[:-1]
        )
        name = index["days"][day]["file"]
        payload = z.read(prefix + "monthly/" + name)
        signature = Path(name).stem.rsplit("-", 1)[-1]
    else:
        raise ValueError("No sealed field for this target month")
    marker = f'(window.OceanRegionalDays ||= {{}})["{day}"]='.encode()
    if (
        not payload.startswith(marker)
        or hashlib.sha256(payload).hexdigest() != signature
    ):
        raise ValueError("Monthly day/field identity mismatch")
    row = json.loads(payload[len(marker) :].strip().removesuffix(b";"))
    chosen = np.frombuffer(
        base64.b64decode(row["valid"], validate=True), dtype="u1"
    ).astype(bool)
    hours = np.frombuffer(base64.b64decode(row["hours"], validate=True), dtype="<f4")
    probability = np.frombuffer(
        base64.b64decode(row["prob"], validate=True), dtype="<f4"
    )
    if chosen.size != 128 * 108 or chosen.sum() != row["count"] or row["day"] != day:
        raise ValueError("Unexpected frozen mask or target")
    field = {
        "cells": np.flatnonzero(chosen).tolist(),
        "model": hours[chosen].tolist(),
        "prob": probability[chosen].tolist(),
    }
    decision = {
        "cutoff": row["cutoff"],
        "input_days": sorted(row["inputs"], reverse=True),
        "areas": {},
    }
    return decision, field, signature


def run(raw, inventory, archive, output, target_day=DAY, july_root=None):
    july_root = (
        july_root or ROOT / "outputs/classroom-source-intake-20261202/july-freeze"
    )
    if (target_day - timedelta(days=6)).month <= 7 and not (
        july_root / "seal.json"
    ).is_file():
        raise ValueError(
            "July target/history labels are isolated until the July predictions have been sealed"
        )
    started = time.perf_counter()
    digest = sha_file(archive)
    receipt = json.loads(
        (
            ROOT / "docs/reports/desktop-demo-2026-12-08/data-notes-release.json"
        ).read_bytes()
    )
    if digest != receipt["zip_sha256"]:
        raise ValueError("Expected classroom package from the 18184 receipt")
    source_days = {r["date"]: r for r in json.loads(inventory.read_bytes())["days"]}
    day = target_day.isoformat()
    source = source_days[day]
    for key in ("gfw", "front", "sst"):
        if (
            source[key]["status"] != "verified"
            or sha_file(raw / source[key]["path"]) != source[key]["sha256"]
        ):
            raise ValueError(f"Unverified pilot input: {key}")

    prefix = "frontend/prototype/data/"
    with ZipFile(archive) as z:
        grid_js = z.read(prefix + "regional/index.js")
        grid = json.loads(grid_js.split(b"=", 1)[1].strip().rstrip(b";"))
        mask = base64.b64decode(grid["ocean"], validate=True)
        if (
            hashlib.sha256(mask).hexdigest()
            != "b66bfeb0acfa5cc600a27dbcaccd876f0281cb1f4c2941449adb9ea8e075fda9"
        ):
            raise ValueError("Unexpected frozen study sea mask")
        eligible_sea = np.flatnonzero(np.frombuffer(mask, dtype=np.uint8))
        decision, field, field_hash = frozen_field(z, prefix, day, july_root)
    forecasts = dict(
        zip(
            field["cells"], zip(field["model"], field["prob"], strict=True), strict=True
        )
    )
    if not set(forecasts).issubset(eligible_sea.tolist()):
        raise ValueError("Frozen forecast contains non-sea cells")
    observed = totals(
        raw / source["gfw"]["path"], day, eligible_sea, source["gfw"]["sha256"]
    )

    codes, lon, lat = exporter.load_window(raw / source["front"]["path"], BOUNDS)
    with xr.open_dataset(raw / source["sst"]["path"]) as dataset:
        if (
            str(dataset.time.values[0])[:10] != day
            or dataset.analysed_sst.attrs["units"].lower() != "kelvin"
        ):
            raise ValueError("NOAA variable date or units mismatch")
        subset = dataset.isel(time=0).sel(lon=slice(118, 150), lat=slice(18, 45))
        if not np.allclose(lon, subset.lon.values) or not np.allclose(
            lat, subset.lat.values
        ):
            raise ValueError("Environment pixel locations differ")
        water = subset["mask"].values == 1
        temps = np.where(water, subset.analysed_sst.values - 273.15, np.nan)
    water_counts = bin_pixels(water, lat, lon)
    sst_counts = bin_pixels(np.isfinite(temps), lat, lon)
    valid_front = codes != exporter.NODATA_CODE
    line = np.isin(codes, exporter.LINE_CODES)
    front_counts = bin_pixels(valid_front, lat, lon)
    line_counts = bin_pixels(line, lat, lon)
    records, counts = [], Counter()
    for idx in eligible_sea:
        cell = int(idx)
        rec = {
            "cell": cell,
            "lon": 118.125 + 0.25 * (cell % 128),
            "lat": 18.125 + 0.25 * (cell // 128),
            "observed_vessel_hours": observed[cell][1] if cell in observed else None,
            "forecast_vessel_hours": forecasts[cell][0] if cell in forecasts else None,
            "activity_probability": forecasts[cell][1] if cell in forecasts else None,
            "noaa_water_pixels": int(water_counts[idx]),
            "sst_valid_pixels": int(sst_counts[idx]),
            "front_valid_pixels": int(front_counts[idx]),
            "front_line_pixels": int(line_counts[idx]),
        }
        records.append(rec)
        for key, flag in {
            "effort_measured": cell in observed,
            "effort_zero": cell in observed and observed[cell][1] == 0,
            "effort_unobserved": cell not in observed,
            "forecast_eligible": cell in forecasts,
            "sst_any_water_reading": sst_counts[idx] > 0,
            "front_any_reading": front_counts[idx] > 0,
        }.items():
            counts[key] += int(flag)
    cases = {}
    for key, center in AREAS.items():
        ranked = [
            (r["forecast_vessel_hours"], distance_km(r, center), r)
            for r in records
            if r["forecast_vessel_hours"] is not None
        ]
        nearby = [(-h, km, r["cell"], r) for h, km, r in ranked if km <= 50]
        if not nearby:
            cases[key] = {
                "center": center,
                "cell": None,
                "status": "no_eligible_grid",
                "history": [],
            }
            continue
        best = min(nearby)[3]
        circle = circle_cells(lon, lat, center)
        nearest_row, nearest_col = (
            np.argmin(abs(lat - best["lat"])),
            np.argmin(abs(lon - best["lon"])),
        )
        if key in decision["areas"]:
            registered = decision["areas"][key]
            chosen = registered["candidate"][0]
            if (
                best["cell"] != chosen["cell"]
                or best["forecast_vessel_hours"] != chosen["hours"]
                or best["activity_probability"] != chosen["prob"]
            ):
                raise ValueError(f"Frozen query sample mismatch: {day} {key}")
        if target_day == DAY:
            cell, hours, n_front = EXPECTED[key]
            if (
                best["cell"] != cell
                or abs(best["observed_vessel_hours"] - hours) > 0.05
                or (
                    n_front is not None
                    and int(np.count_nonzero(line & circle)) != n_front
                )
            ):
                raise ValueError(f"Pilot sample mismatch in {key}")
        sst_point = float(temps[nearest_row, nearest_col])
        cases[key] = {
            **best,
            "center": center,
            "nearest_sst_c": round(sst_point, 2) if math.isfinite(sst_point) else None,
            "circle_front_line_pixels": int(np.count_nonzero(line & circle)),
            "history": [],
        }
    sample_cells = [case["cell"] for case in cases.values() if case["cell"] is not None]
    for offset in range(6, -1, -1):
        d = (target_day - timedelta(days=offset)).isoformat()
        item = source_days[d]["gfw"]
        values = (
            observed
            if offset == 0
            else totals(raw / item["path"], d, sample_cells, item["sha256"])
        )
        for case in cases.values():
            if case["cell"] is None:
                continue
            item_cell = values.get(case["cell"])
            case["history"].append([d, item_cell[1] if item_cell is not None else None])
    grid_stream = io.StringIO(newline="")
    writer = csv.DictWriter(grid_stream, records[0], lineterminator="\n")
    writer.writeheader()
    writer.writerows(records)
    grid_bytes = grid_stream.getvalue().encode()
    report = {
        "date": day,
        "archive_sha256": digest,
        "release": receipt["release"],
        "raw_hashes": {s: source[s]["sha256"] for s in ("gfw", "front", "sst")},
        "sources_inventory_sha256": sha_file(inventory),
        "study_bounds": BOUNDS,
        "static_eligible_sea_cells": len(eligible_sea),
        "counts": counts,
        "grid_sha256": hashlib.sha256(grid_bytes).hexdigest(),
        "field_sha256": field_hash,
        "cutoff": decision["cutoff"],
        "input_days": decision["input_days"],
        "cases": cases,
        "four_layers_processed": True,
        "four_layers_accepted": False,
        "remaining": "Missing effort on static sea cells needs same-day sourcing or validated group estimates. Environment coverage requires native water/nodata review. No publication or external acceptance is inferred.",
    }
    publish_once(output / "cells.csv", grid_bytes)
    publish_once(output / "report.json", serialize(report))
    print(
        json.dumps(
            {
                "elapsed_s": round(time.perf_counter() - started, 2),
                "static_cells": len(eligible_sea),
                "counts": counts,
                "report_sha256": sha_file(output / "report.json"),
                "processed": 1,
                "accepted": 0,
            }
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-root", type=Path, default=ROOT / "data/raw")
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument(
        "--archive",
        type=Path,
        default=ROOT / "outputs/desktop-demo-20261208/Ocean-data-notes.zip",
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--day", type=date.fromisoformat, default=DAY)
    args = parser.parse_args()
    run(args.raw_root, args.inventory, args.archive, args.output, args.day)
