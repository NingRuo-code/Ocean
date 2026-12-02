"""Reproduce the frozen August activity-only day-ahead simulation (never a live issue)."""

import argparse
import base64
import csv
import hashlib
import json
import tempfile
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import (
    HistGradientBoostingClassifier,
    HistGradientBoostingRegressor,
)
from sklearn.isotonic import IsotonicRegression
from sklearn.metrics import brier_score_loss, mean_absolute_error

from evaluate_regional_replay import km, recorded
from regional_archive import (
    DAY as DAY_PREFIX,
    INDEX,
    atomic_write,
    checked_member,
    publish,
    read_wrapped,
    wrapped,
)

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data/raw/fishing-source/v3-zenodo-14982712"
REPORT = ROOT / "docs/reports/monthly-selection"
MODEL = "ocean-lagged-activity-202408/v1"
PROTOCOL_SHA256 = "c5375947c22a90b06211f7ea28414d23429f07242f5a2e7502c2af710deac651"
AREAS = {"main": (124, 30), "comparison": (119.125, 24.875)}
DAY = timedelta(days=1)
FEATURES = [
    f"{channel}_lag{lag}"
    for lag in (5, 6, 7)
    for channel in ("log_effort", "log_vessel_hours", "has_record")
]


def days(first, last):
    while first <= last:
        yield first
        first += DAY


def cutoff(target):
    return datetime.combine(target - DAY, time(12), UTC)


def latest_activity(target):
    return (cutoff(target) - timedelta(hours=72)).date() - DAY


def registered_protocol(path):
    # The signed workstation copy had LF paragraphs and a final CRLF.
    # Git checkouts normalize line endings. Reconstruct and verify the exact frozen bytes.
    text = path.read_text(encoding="utf8")
    if text.endswith("\n"):
        raw = (text[:-1] + "\r\n").encode()
        if hashlib.sha256(raw).hexdigest() == PROTOCOL_SHA256:
            return raw
    raise ValueError("The registered protocol text differs from the frozen version")


def describe_sources(row):
    fields = {}
    for day, digest in row["inputs"].items():
        start = datetime.combine(date.fromisoformat(day), time(), UTC)
        fields[day] = dict(
            version="fleet-daily-csvs-100-v3",
            sha256=digest,
            coverage_start=start.isoformat(),
            coverage_end=(start + DAY).isoformat(),
            nominal_available_at=(start + 4 * DAY).isoformat(),
            archive_published_date="2025-03-11",
            published_at=None,
            acquired_at=None,
            computed_at=None,
            stored_at=None,
            contemporary_distribution_receipt=None,
            daily_observation_mask=None,
        )
    row["activity_fields"] = fields
    if row["day"] == "2024-08-22":
        row["environment_evidence"] = dict(
            source="NOAA RTOFS 92.8",
            cycle="2024-08-20T00:00:00Z",
            noon_inputs_available_by="2024-08-20T12:23:06Z",
            noon_valid_at="2024-08-22T12:00:00Z",
            first_valid_hour="2024-08-22T00:00:00Z",
            last_valid_hour="2024-08-22T23:00:00Z",
            verified_hourly_headers=24,
            recorded_spatial_overlap=2309,
            published_at=None,
            acquired_at=None,
            computed_at=None,
            stored_at=None,
            source_inventory="docs/reports/rtofs-20240822/hourly-inventory.json",
        )
    return row


def encoded(array, dtype):
    return base64.b64encode(np.asarray(array, dtype=dtype).tobytes()).decode()


def save_json(path, value):
    atomic_write(
        path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False).encode()
    )


def paired_score(scores, locations, truth, observed):
    best = (
        float(truth[locations[observed[locations]]].max())
        if observed[locations].any()
        else None
    )
    rows = []
    for name, ranked in scores.items():
        first = int(ranked[0]) if len(ranked) else None
        actual = float(truth[first]) if first is not None and observed[first] else None
        rows.append(dict(method=name, cell=first, actual=actual, best=best))
    if len(locations) < 2:
        reason = "single_candidate" if len(locations) else "no_candidate"
    elif sum(observed[locations]) < 2:
        reason = "insufficient_observations"
    elif any(r["cell"] is None for r in rows):
        reason = "missing_prediction"
    elif any(r["actual"] is None for r in rows):
        reason = "unobserved_choice"
    else:
        reason = "paired"
    for r in rows:
        r.update(
            status=reason,
            loss=best - r["actual"] if reason == "paired" else None,
            hit=int(best == r["actual"]) if reason == "paired" else None,
        )
    return rows


def run(pins_path, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise FileExistsError(f"Choose a new immutable run directory: {output}")
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        staging = Path(tmp) / "run"
        staging.mkdir()
        build_run(pins_path, staging)
        staging.rename(output)


def model_field(d, activity, sea):
    lag = latest_activity(d)
    channels = []
    for offset in range(3):
        h, e = activity(lag - offset * DAY)
        channels.extend((np.log1p(e), np.log1p(h), h > 0))
    return np.column_stack(channels), sea & (activity(lag)[0] > 0)


def predict_activity(weights, x):
    classifier, hours_model, calibrator = weights
    return calibrator.predict(classifier.predict_proba(x)[:, 1]), np.maximum(0, hours_model.predict(x))


def fit_activity_window(field, activity, shift=timedelta(0)):
    def sample(start, end):
        xx, yy = [], []
        for d in days(start, end):
            x, valid = field(d)
            h, e = activity(d)
            mask = valid & (h > 0)
            xx.append(x[mask])
            yy.append(e[mask])
        return np.concatenate(xx), np.concatenate(yy)

    def period(start, end):
        return sample(start + shift, end + shift)

    x, y = period(date(2024, 6, 22), date(2024, 7, 6))
    classifier = HistGradientBoostingClassifier(
        max_iter=60, random_state=42, early_stopping=False
    ).fit(x, y > 0)
    hours_model = HistGradientBoostingRegressor(
        max_iter=60, random_state=42, early_stopping=False
    ).fit(x, y)
    x, y = period(date(2024, 7, 11), date(2024, 7, 14))
    calibrator = IsotonicRegression(out_of_bounds="clip").fit(
        classifier.predict_proba(x)[:, 1], y > 0
    )

    weights = classifier, hours_model, calibrator

    x, y = period(date(2024, 7, 19), date(2024, 7, 21))
    p, _ = predict_activity(weights, x)

    def f1(t):
        return 2 * ((p >= t) & (y > 0)).sum() / max(1, (p >= t).sum() + (y > 0).sum())

    threshold = float(max(np.arange(0.05, 1, 0.05), key=f1))
    x, y = period(date(2024, 7, 26), date(2024, 7, 27))
    p, h = predict_activity(weights, x)
    return weights, threshold, dict(
        validation_samples=len(y),
        validation_brier=brier_score_loss(y > 0, p),
        validation_mae=mean_absolute_error(y, h),
        baseline_mae=mean_absolute_error(y, np.expm1(x[:, 0])),
    )


def build_run(pins_path, output):
    pins = json.loads(pins_path.read_bytes())
    source = read_wrapped(ROOT / "frontend/prototype/data/regional/index.js", INDEX)
    if source["grid"] != {"lat0": 18.125, "lon0": 118.125, "res": 0.25} or source[
        "shape"
    ] != [108, 128]:
        raise ValueError("Unexpected grid")
    sea_bytes = base64.b64decode(source["ocean"], validate=True)
    if (
        hashlib.sha256(sea_bytes).hexdigest()
        != "b66bfeb0acfa5cc600a27dbcaccd876f0281cb1f4c2941449adb9ea8e075fda9"
    ):
        raise ValueError("Unexpected sea support")
    sea = np.frombuffer(sea_bytes, "u1").astype(bool)
    last = date(2024, 8, 31)
    arrays = {}

    def activity(d):
        if d not in arrays:
            arrays[d] = recorded(RAW, d, pins)
        return arrays[d]

    def field(d):
        return model_field(d, activity, sea)

    weights, threshold, validation = fit_activity_window(field, activity)
    weight = output / "model.joblib"
    joblib.dump(weights, weight)
    digest = hashlib.sha256(weight.read_bytes()).hexdigest()
    audit = dict(
        model=MODEL,
        protocol_sha256=hashlib.sha256(
            registered_protocol(REPORT / "protocol.md")
        ).hexdigest(),
        inputs_sha256=hashlib.sha256(pins_path.read_bytes()).hexdigest(),
        features=FEATURES,
        threshold=threshold,
        weight_sha256=digest,
        **validation,
    )
    save_json(output / "model.json", audit)
    header = {k: source[k] for k in ("grid", "shape", "ocean", "schema")}
    header.update(model=MODEL, kind="archive-simulation")
    idx = np.arange(len(sea))
    lat = 18.125 + 0.25 * (idx // 128)
    lon = 118.125 + 0.25 * (idx % 128)
    matrix, frozen, report = [], {}, []
    for d in days(date(2024, 8, 1), last):
        lag = latest_activity(d)
        x, valid = field(d)
        p, h = predict_activity(weights, x)
        base = activity(lag)[1]
        inputs = {
            str(lag - i * DAY): pins[f"fleet-daily-csvs-100-v3-{lag - i * DAY}.csv"]
            for i in range(3)
        }
        row = dict(
            day=str(d),
            model=MODEL,
            rule="lagged-recorded-sea/hours-distance-gridid/v1",
            weights_sha256=digest,
            cutoff=cutoff(d).isoformat(),
            inputs=inputs,
            grid=header["grid"],
            shape=header["shape"],
            valid=encoded(valid, "u1"),
            prob=encoded(np.where(valid, p, 0), "<f4"),
            hours=encoded(np.where(valid, h, 0), "<f4"),
            count=int(valid.sum()),
        )
        archive = output / "archive"
        publish(archive, header, {str(d): row})
        revision = f"{d}-{hashlib.sha256(wrapped(f'{DAY_PREFIX}["{d}"]=', row)).hexdigest()}.js"
        checked_member(archive, str(d), revision)
        matrix.append(
            dict(
                day=str(d),
                cutoff=row["cutoff"],
                latest_activity=str(lag),
                inputs=inputs,
                simulation=revision,
                strict_activity="no_contemporaneous_version_or_coverage",
                environment="RTOFS noon verified" if d.day == 22 else "not_verified",
                environment_used=False,
                activity_source="doi:10.5281/zenodo.14982712",
            )
        )
        for area, (cx, cy) in AREAS.items():
            dist = km(cy, cx, lat, lon)
            loc = idx[valid & (dist <= 50)]
            choices = {}
            for name, estimate in (("candidate", h.astype("<f4")), ("baseline", base)):
                order = loc[np.lexsort((loc, dist[loc], -estimate[loc]))]
                picks = []
                for cell in order:
                    if all(
                        km(lat[cell], lon[cell], lat[j], lon[j]) >= 30 for j in picks
                    ):
                        picks.append(int(cell))
                    if len(picks) == 3:
                        break
                choices[name] = picks
            values = {
                name: [float(arr[i]) for i in choices[name]]
                for name, arr in (("candidate", h.astype("<f4")), ("baseline", base))
            }
            frozen[str(d), area] = loc, choices, revision, values
    save_json(output / "matrix.json", [describe_sources(r) for r in matrix])
    save_json(
        output / "decisions.json",
        [
            dict(
                day=d,
                area=a,
                eligible=loc.tolist(),
                choices=choices,
                revision=rev,
                expected=values,
            )
            for (d, a), (loc, choices, rev, values) in frozen.items()
        ],
    )
    # Read target observations for scoring only after all simulated choices are saved.
    for (key, area), (loc, choices, rev, values) in frozen.items():
        d = date.fromisoformat(key)
        actual_h, actual_e = activity(d)
        for r in paired_score(choices, loc, actual_e, actual_h > 0):
            method = r["method"]
            report.append(
                dict(
                    day=key,
                    area=area,
                    lon=AREAS[area][0],
                    lat=AREAS[area][1],
                    radius_km=50,
                    mode="archive-simulation",
                    cutoff=cutoff(d).isoformat(),
                    revision=rev,
                    observed_sha256=pins[f"fleet-daily-csvs-100-v3-{key}.csv"],
                    eligible=len(loc),
                    observable=int((actual_h[loc] > 0).sum()),
                    picks=json.dumps(choices[method]),
                    expected_hours=values[method][0] if values[method] else None,
                    candidate_hours=json.dumps(values[method]),
                    **r,
                )
            )
    with (output / "monthly.csv").open("w", encoding="utf8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(report[0]))
        writer.writeheader()
        writer.writerows(report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pins", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.pins, args.output)
