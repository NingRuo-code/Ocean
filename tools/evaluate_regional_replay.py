"""Paired retrospective evaluation on GFW cells with reported vessel hours."""

import argparse
import base64
import hashlib
import io
import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from regional_archive import DAY, INDEX, checked_member, read_wrapped
from sklearn.metrics import average_precision_score

FREEZE = (
    Path(__file__).resolve().parents[1]
    / "docs/reports/regional-eight-20261129/evaluation-inputs.json"
)


def recorded(directory, day, pins):
    path = directory / f"fleet-daily-csvs-100-v3-{day}.csv"
    hours = np.zeros(108 * 128)
    effort = np.zeros_like(hours)
    cols = ["date", "cell_ll_lon", "cell_ll_lat", "hours", "fishing_hours"]
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != pins[path.name]:
        raise ValueError(f"Evaluation input changed: {path}")
    for frame in pd.read_csv(io.BytesIO(raw), usecols=cols, chunksize=200000):
        if not frame.date.eq(str(day)).all():
            raise ValueError(f"Wrong date in {path}")
        region = frame[
            frame.cell_ll_lat.between(18, 45, inclusive="left")
            & frame.cell_ll_lon.between(118, 150, inclusive="left")
        ]
        ids = (
            np.floor((region.cell_ll_lat - 18) * 4) * 128
            + np.floor((region.cell_ll_lon - 118) * 4)
        ).astype(int)
        for column, total in (("hours", hours), ("fishing_hours", effort)):
            values = region[column].to_numpy()
            if not np.isfinite(values).all() or (values < 0).any():
                raise ValueError(f"Invalid {column} in {path}")
            total += np.bincount(ids, weights=values, minlength=total.size)
    return hours, effort


def km(lat, lon, other_lat, other_lon):
    rad = np.pi / 180
    a = (
        np.sin((other_lat - lat) * rad / 2) ** 2
        + np.cos(lat * rad)
        * np.cos(other_lat * rad)
        * np.sin((other_lon - lon) * rad / 2) ** 2
    )
    return 12742 * np.arcsin(np.sqrt(np.clip(a, 0, 1)))


def fraction(n, d):
    return float(n / d) if d else None


def compare_day(row, sea, previous, current):
    valid = np.frombuffer(base64.b64decode(row["valid"]), "u1").astype(bool)
    prob, hours = [
        np.frombuffer(base64.b64decode(row[k]), "<f4") for k in ("prob", "hours")
    ]
    prev_hours, prev_effort = previous
    target_hours, target_effort = current
    observed = sea & (target_hours > 0)
    paired = observed & valid
    positive = target_effort > 0
    new = observed & positive & (prev_effort == 0)
    zero = new & (prev_hours > 0)
    ids = np.flatnonzero(paired)
    ranks = np.arange(len(valid))
    lat, lon = 18.125 + (ranks // 128) * 0.25, 118.125 + (ranks % 128) * 0.25
    dist = km(30, 124, lat, lon)
    details = {}
    for name, score, estimate in [
        ("fishing_spot", prob, hours),
        ("previous_effort", prev_effort, prev_effort),
        ("binary_persistence", (prev_effort > 0).astype(float), None),
    ]:
        alarm = valid & ((score >= 0.31) if name == "fishing_spot" else (score > 0))
        # ids arrive in grid order; stable sorting fixes tied ranks for every method.
        top = ids[np.argsort(-score[ids], kind="stable")[:50]]
        eligible = np.flatnonzero(valid)
        operational = eligible[np.argsort(-score[eligible], kind="stable")[:50]]
        hit = int((alarm & positive & paired).sum())
        count = int((alarm & paired).sum())
        truth = int((positive & paired).sum())
        local_score = score if estimate is None else estimate
        local_ids = np.flatnonzero(valid & (dist <= 30) & (local_score > 0))
        ordered = local_ids[
            np.lexsort((local_ids, dist[local_ids], -local_score[local_ids]))
        ]
        picks: list[int] = []
        for idx in ordered:
            if all(km(lat[idx], lon[idx], lat[p], lon[p]) >= 30 for p in picks):
                picks.append(idx)
            if len(picks) == 3:
                break
        p = np.array(picks, dtype=int)
        details[name] = {
            "ap": float(average_precision_score(positive[ids], score[ids]))
            if truth
            else None,
            "true_positives": hit,
            "alerts": count,
            "positives": truth,
            "precision": fraction(hit, count),
            "recall": fraction(hit, truth),
            "top50_hits": int(positive[top].sum()),
            "top50_count": len(top),
            "top50_new": int(new[top].sum()),
            "operational_top50": {
                "alerts": len(operational),
                "confirmed_hits": int((observed & positive)[operational].sum()),
                "recorded_zero": int((observed & ~positive)[operational].sum()),
                "unknown": int((~observed)[operational].sum()),
                "new_hits": int(new[operational].sum()),
            },
            "new_hits": int((alarm & new).sum()),
            "new_recall": fraction((alarm & new).sum(), new.sum()),
            "new_display_recall": fraction((alarm & new).sum(), (new & valid).sum()),
            "confirmed_zero_new_hits": int((alarm & zero).sum()),
            "confirmed_zero_new_recall": fraction((alarm & zero).sum(), zero.sum()),
            "mae": float(np.abs(estimate[ids] - target_effort[ids]).mean())
            if estimate is not None and len(ids)
            else None,
            "both_days_recorded_mae": float(
                np.abs(
                    estimate[paired & (prev_hours > 0)]
                    - target_effort[paired & (prev_hours > 0)]
                ).mean()
            )
            if estimate is not None and (paired & (prev_hours > 0)).any()
            else None,
            "nearby_returned": len(p),
            "nearby_observed": int(observed[p].sum()),
            "nearby_hits": int((positive[p] & observed[p]).sum()),
        }
    return {
        "model_sea": int(sea.sum()),
        "target_recorded": int(observed.sum()),
        "unknown": int((sea & ~observed).sum()),
        "paired": len(ids),
        "both_days_recorded": int((paired & (prev_hours > 0)).sum()),
        "new": int(new.sum()),
        "new_displayed": int((new & valid).sum()),
        "new_excluded": int((new & ~valid).sum()),
        "confirmed_zero_new": int(zero.sum()),
        "methods": details,
    }


def evaluate(archive, effort, output, inputs=FREEZE):
    pins = json.loads(inputs.read_bytes())
    catalog = read_wrapped(archive / "index.js", INDEX)
    mask = base64.b64decode(catalog["ocean"], validate=True)
    if (
        catalog["shape"] != [108, 128]
        or catalog["grid"] != {"lat0": 18.125, "lon0": 118.125, "res": 0.25}
        or len(mask) != 108 * 128
        or hashlib.sha256(mask).hexdigest() != pins["ocean_sha256"]
    ):
        raise ValueError(
            "Evaluation grid or ocean mask differs from registered support"
        )
    sea = np.frombuffer(mask, "u1").astype(bool)
    days = {}
    previous_day = previous = None
    for key, revision in sorted(pins["predictions"].items()):
        d = date.fromisoformat(key)
        previous_name = f"fleet-daily-csvs-100-v3-{d - timedelta(days=1)}.csv"
        path = checked_member(archive, key, revision)
        row = read_wrapped(path, f'{DAY}["{key}"]=')
        if row["inputs"].get(previous_name) != pins["effort"][previous_name]:
            raise ValueError(f"Baseline and forecast use different inputs on {key}")
        if previous_day != d - timedelta(days=1):
            previous = recorded(effort, d - timedelta(days=1), pins["effort"])
        current = recorded(effort, d, pins["effort"])
        days[key] = compare_day(row, sea, previous, current)
        days[key]["sources"] = {
            "field": revision,
            "previous_csv_sha256": pins["effort"][previous_name],
            "target_csv_sha256": pins["effort"][f"fleet-daily-csvs-100-v3-{d}.csv"],
        }
        previous_day, previous = d, current
    output.write_text(
        json.dumps(
            {
                "scope": "retrospective GFW recorded subset",
                "days": days,
                "full_observation_support": None,
                "day_ahead": None,
            },
            indent=2,
        ),
        encoding="utf8",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("effort", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--inputs",
        type=Path,
        default=FREEZE,
        help="Frozen dates, revisions, activity CSVs and model sea mask",
    )
    args = parser.parse_args()
    evaluate(args.archive, args.effort, args.output, args.inputs)
