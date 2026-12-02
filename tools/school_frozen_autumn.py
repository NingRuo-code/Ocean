"""Run private historical forecasts for 2024 outside the previously sealed demonstration quarter."""
import argparse
import hashlib
import io
import json
import os
import sys
import tempfile
import zipfile
from datetime import date
from functools import lru_cache
from pathlib import Path

from school_effort_history import encode, pins, producer, publish
from school_environment_history import study_mask


WEIGHTS = "802ed324ed8458c87f9230fb03b50bf6723f6c50c7e4bce53b2b097e8c6c1d49"
REFERENCE = "a6f3187f39651189347011ed34b4ded80e8835acddb8830aaebc40ad7fdf82a3"
VERSION = "regional-autumn-frozen-r7-v1"
FIRST_HALF = "regional-first-half-r7-v1"
PROTOCOL = "3745e47d8fdf7b55d3fc384387023d9586094266dfd95339f44f6abd67d60566"


def bundle(output, weights, index):
    model = weights.read_bytes()
    if hashlib.sha256(model).hexdigest() != WEIGHTS:
        raise ValueError("Unrecognized frozen weights")
    modules = ("school_frozen_autumn", "school_effort_history", "school_environment_history",
               "audit_desktop_demo_effort", "check_september_raw_cells", "monthly_selection",
               "evaluate_regional_replay", "regional_archive")
    with zipfile.ZipFile(output, "x") as archive:
        for name in sorted(modules):
            path = Path(__file__).with_name(name + ".py")
            archive.writestr(zipfile.ZipInfo(path.name), path.read_text(encoding="utf8").encode(),
                             compress_type=zipfile.ZIP_DEFLATED)
        for name, data in (("study-mask.bin", study_mask(index)), ("weights.joblib", model),
                           ("__main__.py", b"from school_frozen_autumn import main\nmain()\n")):
            archive.writestr(zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED)
    print(hashlib.sha256(output.read_bytes()).hexdigest())


def first_half_weights(lab, output, available, activity, sea):
    import joblib
    from monthly_selection import DAY, cutoff, fit_activity_window, model_field
    text = (lab / "annual-historical-forecast-protocol.md").read_text(encoding="utf8").encode()
    if hashlib.sha256(text).hexdigest() != PROTOCOL:
        raise ValueError("First-half training protocol differs")
    seal = output / "training"
    if not seal.exists():
        used = {}
        def training_input(day):
            if not date(2023, 11, 15) <= day <= date(2023, 12, 27):
                raise ValueError("Input crosses the registered training window: " + str(day))
            used[str(day)] = available[str(day)]
            return activity(day)
        with tempfile.TemporaryDirectory(dir=output) as temp:
            stage = Path(temp) / "training"
            stage.mkdir()
            weights, threshold, metrics = fit_activity_window(
                lambda d: model_field(d, training_input, sea), training_input, shift=-213 * DAY)
            if min(used) != "2023-11-15" or max(used) != "2023-12-27":
                raise ValueError("Unexpected training boundary")
            model = stage / "model.joblib"
            joblib.dump(weights, model)
            audit = {"protocol": PROTOCOL, "sources": used, "shift_days": -213, "threshold": threshold,
                     "validation": metrics, "weight_sha256": hashlib.sha256(model.read_bytes()).hexdigest(),
                     "first_cutoff": cutoff(date(2024, 1, 1)).isoformat(), "target_period_labels_used": 0}
            (stage / "seal.json").write_bytes(encode(audit))
            stage.rename(seal)
    audit = json.loads((seal / "seal.json").read_bytes())
    blob = (seal / "model.joblib").read_bytes()
    if (audit["protocol"] != PROTOCOL or hashlib.sha256(blob).hexdigest() != audit["weight_sha256"]
            or audit["target_period_labels_used"] != 0 or any(available[d] != s for d, s in audit["sources"].items())):
        raise ValueError("Existing first-half seal differs from the fixed inputs")
    return joblib.load(io.BytesIO(blob)), audit["weight_sha256"]


def run(lab, first_half=False):
    import joblib
    import numpy as np
    import sklearn
    from evaluate_regional_replay import recorded
    from monthly_selection import DAY, cutoff, days, latest_activity, model_field, predict_activity
    from threadpoolctl import threadpool_limits

    if sklearn.__version__ != "1.7.2":
        raise ValueError("Frozen inference requires scikit-learn 1.7.2")
    with zipfile.ZipFile(sys.argv[0]) as kit:
        blob = kit.read("weights.joblib")
    if hashlib.sha256(blob).hexdigest() != WEIGHTS:
        raise ValueError("Frozen weights differ")
    weights = None if first_half else joblib.load(io.BytesIO(blob))
    sea = np.frombuffer(study_mask(), np.uint8).astype(bool)
    archive = lab / "data/raw/fishing-source/v3-zenodo-14982712"
    available = pins(lab)
    file_pins = {f"fleet-daily-csvs-100-v3-{d}.csv": digest for d, digest in available.items()}
    output = lab / "outputs" / (FIRST_HALF if first_half else VERSION)
    output.mkdir(parents=True, exist_ok=True)

    @lru_cache(maxsize=10)
    def activity(day):
        return recorded(archive, day, file_pins)

    def field(day):
        x, valid = model_field(day, activity, sea)
        probability, hours = predict_activity(weights, x)
        result = (np.flatnonzero(valid).astype("<u2"), hours[valid].astype("<f4"), probability[valid].astype("<f4"))
        if not all(np.isfinite(a).all() for a in result) or (result[1] < 0).any() or ((result[2] < 0) | (result[2] > 1)).any():
            raise ValueError("Invalid forecast values on " + str(day))
        return result

    with producer(output), threadpool_limits(1):
        comparison = {}
        if not first_half:
            reference = field(date(2024, 9, 2))
            signature = hashlib.sha256(b"".join(a.tobytes() for a in reference)).hexdigest()
            if signature != REFERENCE or len(reference[0]) != 2517:
                raise ValueError("School predictions differ from the archived 09-02 field: " + signature)
            comparison = {"reference_cells": 2517, "reference_sha256": signature}
        index = output / "checked.json"
        rows = json.loads(index.read_bytes()) if index.exists() else {}
        added = 0
        first, last, weight_sha = date(2024, 10, 1), date(2024, 12, 31), WEIGHTS
        if first_half:
            weights, weight_sha = first_half_weights(lab, output, available, activity, sea)
            first, last = date(2024, 1, 1), date(2024, 6, 30)
        for day in days(first, last):
            lag = latest_activity(day)
            inputs = [str(lag - i * DAY) for i in range(3)]
            if not all(d in available for d in inputs):
                continue
            provenance = {d: available[d] for d in inputs}
            if str(day) in rows:
                row = rows[str(day)]
                if (row["sources"] != provenance or row["weights"] != weight_sha or
                        hashlib.sha256((output / row["file"]).read_bytes()).hexdigest() != row["sha256"]):
                    raise ValueError("Previously checked inputs or output changed for " + str(day))
                continue
            cells, hours, probability = field(day)
            buffer = io.BytesIO()
            np.savez_compressed(buffer, cell=cells, hours=hours, probability=probability)
            data = buffer.getvalue()
            digest = hashlib.sha256(data).hexdigest()
            name = str(day) + "-" + digest + ".npz"
            path = output / name
            if path.exists() and path.read_bytes() != data:
                raise ValueError("Existing private field conflicts on " + str(day))
            if not path.exists():
                publish(path, data)
            rows[str(day)] = {"file": name, "sha256": digest, "weights": weight_sha, "sources": provenance,
                              "nominal_cutoff": cutoff(day).isoformat(), "eligible_cells": len(cells)}
            publish(index, encode(rows))
            added += 1
        print(json.dumps({"private_days": len(rows), "added": added, "target_day_labels_scored": 0,
                          "weight_sha256": weight_sha, **comparison}), flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--bundle", type=Path)
    cli.add_argument("--weights", type=Path)
    cli.add_argument("--study-index", type=Path)
    cli.add_argument("--lab", type=Path, default=Path.home() / "ocean-lab")
    cli.add_argument("--first-half", action="store_true", help="Fit or reuse the preregistered pre-January weights")
    args = cli.parse_args()
    if args.bundle:
        if not args.weights or not args.study_index:
            cli.error("Building requires pinned --weights and --study-index")
        return bundle(args.bundle, args.weights, args.study_index)
    os.umask(0o077)
    run(args.lab, args.first_half)


if __name__ == "__main__":
    main()
