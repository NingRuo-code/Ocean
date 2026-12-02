"""Bounded, explicitly synthetic local experiment. Real holdouts never enter this module."""

import hashlib
import math
import platform
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from statistics import fmean

from .analysis_support import content_id
from .prediction_labels import activity_label

SAMPLE = "cc0-local-model-comparison/v1"
METHOD = "local-model-comparison/v1"
TRAIN_END = date(2024, 7, 15)
VALID_START = date(2024, 7, 23)
LEADS = (1, 2, 3)
DAY = timedelta(days=1)
PARAMS = {
    "ridge_alpha": 1.0,
    "trees": 12,
    "depth": 2,
    "seed": 42,
    "history_days": 3,
    "minimum_days": 2,
    "max_age": 3,
    "seasonal_half_window": 7,
    "seasonal_min_years": 2,
}
VERSION = "1.7.2"
# lon/lat of the lower left, full cell area and area inside the 20 km circle.
# WGS84 LAEA, from the registered MetricPlane cell-circle intersection.
NATIVE_CELLS = (
    (124.79, 30.20, 1.067402151807, 1.067402151807),
    (124.79, 30.21, 1.067295859105, 1.067295859105),
    (124.80, 30.20, 1.067402151804, 0.811081271124),
    (124.80, 30.21, 1.067295859102, 0.743850821960),
)


@dataclass(frozen=True)
class Observation:
    day: date
    available: datetime
    hours: float
    exposure: float
    sst: float
    front: float


def calendar(start, end):
    return (start + n * DAY for n in range((end - start).days + 1))


def sample_records(unit=None):
    records = {}
    for year in (2022, 2023, 2024):
        for d in calendar(date(year, 6, 1), date(year, 8, 10)):
            # Independent authored calendar. No source measurements or held-out files.
            k = (d - date(2020, 1, 1)).days + (0 if unit is None else 19 * (unit + 1))
            if k % 29 == 0:
                continue
            front = (k % 11) / 10
            sst = 20 + 2 * math.sin(k / 12)
            e = 4 + k % 4 if unit is None else NATIVE_CELLS[unit][2]
            h = 0 if k % 9 == 0 else e * (1 + k % 5 + front)
            available = datetime.combine(d + (2 if k % 7 == 0 else 1) * DAY, time(6), UTC)
            records[d] = Observation(d, available, h, e, sst, front)
    return records


def environment():
    try:
        import numpy
        import scipy
        import sklearn

        return {
            "sklearn": sklearn.__version__,
            "numpy": numpy.__version__,
            "scipy": scipy.__version__,
            "python": platform.python_version(),
        }
    except ImportError as exc:
        raise ValueError("Local prediction dependencies unavailable") from exc


def identity(records):
    try:
        code = {
            name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
            for name in ("owner_prediction.py", "prediction_development.py", "prediction_labels.py")
        }
    except OSError as exc:
        raise ValueError("Development source revision unavailable") from exc
    return content_id(
        {
            "sample": SAMPLE,
            "source_sha256": code,
            "method": METHOD,
            "parameters": PARAMS,
            "geometry": [124.6, 30.2, 20],
            "native_cells": NATIVE_CELLS,
            "cutoff": "12:00 UTC",
            "train_end": str(TRAIN_END),
            "validation_start": str(VALID_START),
            "environment": environment(),
            "data": [
                dict(asdict(r), day=r.day.isoformat(), available=r.available.isoformat())
                for r in records.values()
            ],
        }
    )


def target(row):
    if row is None:
        return None
    return activity_label(row.hours, row.exposure, support_verified=True)["intensity"]


def inputs(records, day):
    issue = datetime.combine(day, time(12), UTC)
    history = [
        records[d]
        for d in calendar(day - PARAMS["history_days"] * DAY, day - DAY)
        if d in records and records[d].available <= issue and target(records[d]) is not None
    ]
    if not history:
        return None
    latest = history[-1]
    return {
        "last": latest,
        "mean": fmean(target(r) for r in history)
        if len(history) >= PARAMS["minimum_days"]
        else None,
        "days": [r.day.isoformat() for r in history],
        "features": [target(latest), latest.sst, (day - latest.day).days, latest.front],
    }


def same_season(left, right):
    delta = abs((left.replace(year=2000) - right.replace(year=2000)).days)
    return min(delta, 366 - delta) <= PARAMS["seasonal_half_window"]


def seasonal(records, target_day):
    observations = [
        r
        for r in records.values()
        if r.day.year < target_day.year
        and r.available <= datetime.combine(TRAIN_END, time(12), UTC)
        and same_season(r.day, target_day)
        and target(r) is not None
    ]
    if len({r.day.year for r in observations}) < PARAMS["seasonal_min_years"]:
        return None
    return sum(r.hours for r in observations) / sum(r.exposure for r in observations)


def split_evidence(members, lead, records, first_validation):
    # Include the earliest validation input as well as labels in the overlap check.
    first_input = first_validation - PARAMS["history_days"] * DAY
    cutoff = datetime.combine(TRAIN_END, time(12), UTC)
    target_days = [date.fromisoformat(d) + lead * DAY for d in members]
    if not target_days or any(
        d > TRAIN_END or d >= first_input or records[d].available > cutoff for d in target_days
    ):
        raise ValueError("Overlapping support or unavailable training label")
    return {
        "role": "synthetic_time_validation",
        "train_cutoff": cutoff.isoformat(),
        "last_training_target": max(target_days).isoformat(),
        "first_validation_input": first_input.isoformat(),
        "separation_days": (first_input - max(target_days)).days - 1,
        "grouping": "same_issue_shared_circle_and_overlapping_days",
        "final_holdout_access": False,
    }


def estimator(name):
    from sklearn.ensemble import GradientBoostingRegressor
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    return (
        make_pipeline(StandardScaler(), Ridge(alpha=PARAMS["ridge_alpha"]))
        if name == "ridge"
        else GradientBoostingRegressor(
            n_estimators=PARAMS["trees"],
            max_depth=PARAMS["depth"],
            random_state=PARAMS["seed"],
            n_iter_no_change=None,
        )
    )


def fit(records, lead, native=False):
    x, y, members = [], [], []
    cutoff = datetime.combine(TRAIN_END, time(12), UTC)
    for d in calendar(min(records), TRAIN_END):
        target_day = d + lead * DAY
        observed = records.get(target_day)
        if d > TRAIN_END or target(observed) is None or observed.available > cutoff:
            continue
        features = inputs(records, d)
        if features is not None:
            x.append(features["features"])
            y.append(target(observed))
            members.append(d.isoformat())
    models = {}
    split_evidence(members, lead, records, VALID_START)
    for name in ("ridge",) if native else ("ridge", "tree"):
        for front in (True,) if native else (False, True):
            model = estimator(name)
            width = 4 if front else 3
            model.fit([row[:width] for row in x], y)
            models[name + ("_front" if front else "_base")] = (model, width)
    training_id = content_id(
        {
            "issues": members,
            "lead": lead,
            "x": x,
            "y": y,
            "method": METHOD,
            "parameters": PARAMS,
            "environment": environment(),
            "native_grid": native,
        }
    )
    return models, members, training_id


def model_card(models):
    """Store numeric parameters in the frozen run, readable without an executable model file."""
    artifacts = {}
    for name, (model, width) in models.items():
        if name.startswith("ridge"):
            scaler, ridge = model.steps[0][1], model.steps[1][1]
            state = {
                "kind": "ridge",
                "mean": scaler.mean_.tolist(),
                "scale": scaler.scale_.tolist(),
                "coef": ridge.coef_.tolist(),
                "intercept": float(ridge.intercept_),
            }
        else:
            trees = []
            for estimator in model.estimators_[:, 0]:
                tree = estimator.tree_
                trees.append(
                    {
                        "left": tree.children_left.tolist(),
                        "right": tree.children_right.tolist(),
                        "feature": tree.feature.tolist(),
                        "threshold": tree.threshold.tolist(),
                        "value": tree.value[:, 0, 0].tolist(),
                    }
                )
            state = {
                "kind": "gradient_boosting",
                "initial": float(model.init_.constant_.item()),
                "learning_rate": model.learning_rate,
                "trees": trees,
            }
        artifacts[name] = {"width": width, "state": state, "model_id": content_id(state)}
    return artifacts


def estimates(models, features, normal):
    values = {"persistence": None, "recent_mean": None, "seasonal": normal, **dict.fromkeys(models)}
    if features is not None:
        values.update(persistence=target(features["last"]), recent_mean=features["mean"])
        for name, (model, width) in models.items():
            values[name] = float(model.predict([features["features"][:width]])[0])
    return values


def grouped_interval(groups, exchangeable):
    """Resample whole declared blocks, preserving each block's paired count and sum."""
    if len(groups) < 2:
        return None, "single_contiguous_validation_block" if groups else "no_paired_group"
    if not exchangeable:
        return None, "exchangeability_unverified"
    import numpy as np
    from scipy.stats import bootstrap

    sums = np.array([sum(v) for v in groups.values()])
    counts = np.array([len(v) for v in groups.values()])
    if np.allclose(sums / counts, sums[0] / counts[0], atol=0, rtol=0):
        return None, "constant_group_gain"

    def weighted_gain(block_sums, block_counts, axis):
        return block_sums.sum(axis=axis) / block_counts.sum(axis=axis)

    interval = bootstrap(
        (sums, counts),
        weighted_gain,
        paired=True,
        method="percentile",
        confidence_level=1 - 0.05 / 6,
        n_resamples=4096,
        random_state=PARAMS["seed"],
    )
    return [float(interval.confidence_interval.low), float(interval.confidence_interval.high)], None


def loss_summary(rows, *, exchangeable=False):
    """Equal-weight target days. A missing prediction never becomes zero loss."""
    labels = [r for r in rows if r["truth"] is not None]
    summary = {}
    for model in rows[0]["estimates"]:
        errors = [
            r["estimates"][model] - r["truth"] for r in labels if r["estimates"][model] is not None
        ]
        summary[model] = {
            "n": len(errors),
            "mae": fmean(map(abs, errors)) if errors else None,
            "rmse": math.sqrt(fmean(e * e for e in errors)) if errors else None,
        }
    pairs = {}
    for model in ("ridge", "tree"):
        deltas = []
        paired_base, paired_front = [], []
        groups = {}
        for r in labels:
            base, front = (r["estimates"][model + s] for s in ("_base", "_front"))
            if base is not None and front is not None:
                paired_base.append(abs(base - r["truth"]))
                paired_front.append(abs(front - r["truth"]))
                delta = paired_base[-1] - paired_front[-1]
                deltas.append(delta)
                groups.setdefault(r["block"], []).append(delta)
        interval, reason = grouped_interval(groups, exchangeable)
        pairs[model] = {
            "paired": len(deltas),
            "base_mae": fmean(paired_base) if deltas else None,
            "front_mae": fmean(paired_front) if deltas else None,
            "mae_gain": fmean(deltas) if deltas else None,
            "groups": len(groups),
            "interval": interval,
            "reason": reason,
        }
    return {"issued": len(rows), "valid_labels": len(labels), "metrics": summary, "paired": pairs}


def native_distribution(day):
    cells = []
    for unit, (lon, lat, area, inside) in enumerate(NATIVE_CELLS):
        item = {"lon": lon, "lat": lat, "area_km2": area, "overlap_km2": inside, "leads": []}
        # The last cell's activity support is unknown throughout this fixture.
        if unit != 3:
            records = sample_records(unit)
            features = inputs(records, day)
            for lead in LEADS:
                models, _, fit_id = fit(records, lead, native=True)
                if features:
                    model, width = models["ridge_front"]
                    intensity = float(model.predict([features["features"][:width]])[0])
                    item["leads"].append(
                        {
                            "lead": lead,
                            "fit_id": fit_id,
                            "intensity": intensity,
                            "hours": intensity * inside,
                        }
                    )
        cells.append(item)
    aggregates = []
    for lead in LEADS:
        eligible = [(cell, row) for cell in cells for row in cell["leads"] if row["lead"] == lead]
        e = sum(cell["overlap_km2"] for cell, _ in eligible)
        h = sum(row["hours"] for _, row in eligible)
        aggregates.append(
            {
                "lead": lead,
                "area_time": e,
                "hours": h if e else None,
                "intensity": h / e if e else None,
            }
        )
    return {
        "scope": "synthetic_0.01_degree_partial_circle",
        "method": "ridge_front",
        "cell_degrees": 0.01,
        "cells": cells,
        "supported_aggregates": aggregates,
    }


def experiment(day, records):
    env = environment()
    if env["sklearn"] != VERSION:
        raise ValueError("Unsupported scikit-learn version")
    results = []
    for lead in LEADS:
        models, train, training_id = fit(records, lead)
        rows = []
        for issue in calendar(VALID_START, day):
            target_day = issue + lead * DAY
            features = inputs(records, issue)
            normal = seasonal(records, target_day)
            values = estimates(models, features, normal)
            prediction = {
                "issue": str(issue),
                "target": str(target_day),
                "estimates": values,
                "features_id": content_id(
                    {
                        "issue": str(issue),
                        "lead": lead,
                        "seasonal": normal,
                        "values": features["features"] if features else None,
                        "history_dates": features["days"] if features else [],
                        "mean": features["mean"] if features else None,
                    }
                ),
            }
            rows.append(
                {
                    **prediction,
                    "block": "same-circle-contiguous-summer-2024",
                    "prediction_id": content_id({"fit": training_id, **prediction}),
                    "truth": target(records.get(target_day)),
                }
            )
        last = rows[-1]
        normal = last["estimates"]["seasonal"]
        last["relative_to_seasonal"] = {
            k: (v / normal - 1 if v is not None and normal and normal > 0 else None)
            for k, v in last["estimates"].items()
        }
        results.append(
            {
                "lead": lead,
                "fit_count": len(train),
                "split": split_evidence(train, lead, records, VALID_START),
                "train_members": train,
                "models": model_card(models),
                "fit_id": training_id,
                "forecasts": rows,
                "evaluation": loss_summary(rows),
            }
        )
    features = inputs(records, day)
    return {
        "scope": "synthetic_development_validation",
        "environment": env,
        "parameters": PARAMS,
        "postprocessing": "raw_prediction_no_clipping",
        "evaluation_weighting": "equal_per_issue_within_lead",
        "train_until": str(TRAIN_END),
        "validation_from": str(VALID_START),
        "features": ["activity_lag", "sst_lag", "age_days", "front_lag"],
        "history_dates": features["days"] if features else [],
        "leads": results,
        "spatial": native_distribution(day),
    }
