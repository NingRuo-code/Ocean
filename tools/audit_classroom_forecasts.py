"""Reproduce frozen candidates from cutoff inputs, then audit them on observed GFW labels."""

import argparse
import json
from collections import Counter
from datetime import date
from pathlib import Path
from zipfile import ZipFile

import joblib
import numpy as np
from audit_classroom_pilot import AREAS, frozen_field
from classroom_source_inventory import annual_members, member_lock, sha_file
from evaluate_regional_replay import km
from freeze_classroom_july import (
    DEFAULT_OUTPUT,
    R7_DIGEST,
    Inputs,
    grid,
    immutable,
    json_bytes,
)
from monthly_selection import (
    DAY,
    ROOT,
    cutoff,
    days,
    latest_activity,
    model_field,
    predict_activity,
)
from threadpoolctl import threadpool_limits
from verify_august_archive_members import load_catalog


def score(y, hours, probability, baseline):
    active = y > 0
    bins = np.minimum((probability * 10).astype(int), 9)
    calibration = []
    for i in range(10):
        mask = bins == i
        calibration.append(
            {
                "n": int(mask.sum()),
                "positives": int(active[mask].sum()),
                "sum_probability": float(probability[mask].sum()),
            }
        )
    return {
        "n": len(y),
        "observed_zero": int((~active).sum()),
        "sum_absolute_error": float(np.abs(y - hours).sum()),
        "baseline_sum_absolute_error": float(np.abs(y - baseline).sum()),
        "sum_brier": float(np.square(probability - active).sum()),
        "baseline_sum_brier": float(
            np.square((baseline > 0).astype(float) - active).sum()
        ),
        "calibration_deciles": calibration,
    }


def summarize(records):
    totals = Counter()
    buckets = [Counter() for _ in range(10)]
    for row in records:
        metrics = row["paired_scores"]
        totals.update({k: v for k, v in metrics.items() if k != "calibration_deciles"})
        for current, partial in zip(
            buckets, metrics["calibration_deciles"], strict=True
        ):
            current.update(partial)
    n = totals["n"]
    if not n:
        raise ValueError("No paired observed samples")
    return {
        "dates": len(records),
        "observed_forecast_pairs": n,
        "paired_true_zero": totals["observed_zero"],
        "model_mae_vessel_hours": totals["sum_absolute_error"] / n,
        "persistence_mae_vessel_hours": totals["baseline_sum_absolute_error"] / n,
        "model_brier": totals["sum_brier"] / n,
        "binary_persistence_brier": totals["baseline_sum_brier"] / n,
        "expected_calibration_error_10_bins": sum(
            abs(c["sum_probability"] - c["positives"]) for c in buckets
        )
        / n,
        "calibration_deciles": [dict(c) for c in buckets],
    }


def audit_day(z, july, d, sea, source, weights, weight_sha, distances):
    day = str(d)
    decision, field, signature = frozen_field(z, "frontend/prototype/data/", day, july)
    lag = latest_activity(d)
    lag_dates = [lag - offset * DAY for offset in range(3)]
    if (
        decision["input_days"] != [str(v) for v in lag_dates]
        or decision["cutoff"] != cutoff(d).isoformat()
    ):
        raise ValueError(f"Input dates or cutoff mismatch for {day}")
    x, valid = model_field(d, source.values, sea)
    p, hours = predict_activity(weights, x)
    ids = np.asarray(field["cells"], dtype=int)
    if (
        not np.array_equal(ids, np.flatnonzero(valid))
        or not np.array_equal(hours[ids].astype("<f4"), field["model"])
        or not np.array_equal(p[ids].astype("<f4"), field["prob"])
    ):
        raise ValueError(f"Frozen predictions differ at {day}")
    # Keep the same float32 scores that the historical UI uses to break ranking ties.
    predicted = hours.astype("<f4").astype(float)
    probability = p.astype("<f4").astype(float)
    choices = {}
    for area, dist in distances.items():
        nearby = ids[dist[ids] <= 50]
        top = (
            int(nearby[np.lexsort((nearby, dist[nearby], -predicted[nearby]))[0]])
            if nearby.size
            else None
        )
        if area in decision["areas"]:
            previous = decision["areas"][area]["candidate"]
            if top != (previous[0]["cell"] if previous else None):
                raise ValueError(f"Original first choice differs for {day} in {area}")
        choices[area] = {
            "center_lon_lat": AREAS[area],
            "radius_km": 50,
            "candidates": int(nearby.size),
            "cell": top,
            "expected_vessel_hours": float(predicted[top]) if top is not None else None,
            "activity_probability": float(probability[top])
            if top is not None
            else None,
            "status": "selected" if top is not None else "no_eligible_grid",
        }

    # This is the first target-day read in each evaluation. Estimates are never score inputs.
    presence, observed = source.values(d)
    supported = sea & (presence > 0)
    paired = valid & supported
    baseline = source.values(lag)[1]
    for current in choices.values():
        cell = current["cell"]
        history = []
        if cell is not None:
            for hday in days(d - 6 * DAY, d):
                hh, ee = source.values(hday)
                history.append([str(hday), float(ee[cell]) if hh[cell] > 0 else None])
        current["same_cell_seven_days"] = history
        current["history_observed_days"] = sum(x[1] is not None for x in history)
    return {
        "date": day,
        "cutoff": decision["cutoff"],
        "source_hashes": {str(v): source.pins[str(v)] for v in lag_dates},
        "observed_source_sha256": source.pins[day],
        "history_source_hashes": {
            str(v): source.pins[str(v)]
            for v in days(d - 6 * DAY, d)
            if str(v) in source.pins
        },
        "weight_sha256": weight_sha,
        "sealed_field_sha256": signature,
        "bit_identical_with_sealed_field": True,
        "eligible_cells": int(valid.sum()),
        "static_sea_cells": int(sea.sum()),
        "observed_cells": int(supported.sum()),
        "eligible_missing_labels": int((valid & ~supported).sum()),
        "observed_without_forecast": int((supported & ~valid).sum()),
        "added_candidates_against_sealed_field": 0,
        "removed_candidates_against_sealed_field": 0,
        "rule": "expected vessel hours descending, distance ascending, grid ID ascending",
        "paired_scores": score(
            observed[paired], predicted[paired], probability[paired], baseline[paired]
        ),
        "queries": choices,
    }


def audit(raw, july, package, output):
    report_dir = ROOT / "docs/reports/desktop-demo-2026-12-08"
    reference = json.loads((report_dir / "july-freeze-receipt.json").read_bytes())
    release = json.loads((report_dir / "data-notes-release.json").read_bytes())
    if (
        sha_file(july / "seal.json") != reference["seal_sha256"]
        or sha_file(package) != release["zip_sha256"]
    ):
        raise ValueError("The signed reference inputs differ")
    model_paths = {
        "july": (july / "training/model.joblib", reference["weight_sha256"]),
        "august_september": (
            ROOT / "outputs/monthly-selection/extract-r7/research/model.joblib",
            R7_DIGEST,
        ),
    }
    models = {}
    for key, (path, digest) in model_paths.items():
        if sha_file(path) != digest:
            raise ValueError(f"Unrecognized weights: {key}")
        models[key] = joblib.load(path), digest
    _, sea = grid()
    axis = np.arange(sea.size)
    centers = {
        name: km(lat, lon, 18.125 + (axis // 128) * 0.25, 118.125 + (axis % 128) * 0.25)
        for name, (lon, lat) in AREAS.items()
    }
    first, last = date(2024, 7, 1), date(2024, 9, 30)
    central = annual_members("gfw", load_catalog()["sources"]["gfw"])
    inputs = Inputs(raw, central, first - 7 * DAY, last)
    results = []
    with ZipFile(package) as z, threadpool_limits(limits=1):
        for d in days(first, last):
            weights, version = models["july" if d.month == 7 else "august_september"]
            row = audit_day(z, july, d, sea, inputs, weights, version, centers)
            immutable(output / f"{d}.json", json_bytes(row))
            results.append(row)
    slices = {
        "july": results[:31],
        "august": results[31:62],
        "september": results[62:],
        "all": results,
    }
    receipt = {
        "scope": "post-freeze observed-only verification; private processing",
        "eligibility": "frozen static sea and positive GFW presence at D-5",
        "score": "same-date true observed fishing hours on eligible cells with GFW presence > 0",
        "baseline": "observed D-5 fishing hours; for occurrence use D-5 fishing hours > 0",
        "calibration_bins": "[0,0.1), ..., [0.9,1]; predictions weighted by eligible observed pairs",
        "fields_bit_identical": len(results),
        "weights": {k: v[1] for k, v in models.items()},
        "source_file_count": len(inputs.pins),
        "source_hashes": inputs.pins,
        "scores": {k: summarize(v) for k, v in slices.items()},
        "per_day_sha256": {
            r["date"]: sha_file(output / (r["date"] + ".json")) for r in results
        },
        "selected_cases": {
            k: {
                "no_eligible_days": sum(
                    r["queries"][k]["cell"] is None for r in results
                ),
                "seven_observed_days": sum(
                    r["queries"][k]["history_observed_days"] == 7 for r in results
                ),
                "partial_history_days": sum(
                    r["queries"][k]["cell"] is not None
                    and r["queries"][k]["history_observed_days"] < 7
                    for r in results
                ),
            }
            for k in AREAS
        },
    }
    immutable(output / "receipt.json", json_bytes(receipt))
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-root", type=Path, default=ROOT / "data/raw")
    parser.add_argument("--july", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--package",
        type=Path,
        default=ROOT / "outputs/desktop-demo-20261208/Ocean-data-notes.zip",
    )
    parser.add_argument(
        "--output", type=Path, default=DEFAULT_OUTPUT.parent / "forecast-audit"
    )
    args = parser.parse_args()
    with member_lock(args.output / ".producer.lock"):
        report = audit(args.raw_root, args.july, args.package, args.output)
        print(
            json.dumps(
                {
                    "date_fields": report["fields_bit_identical"],
                    "receipt": sha_file(args.output / "receipt.json"),
                }
            )
        )
