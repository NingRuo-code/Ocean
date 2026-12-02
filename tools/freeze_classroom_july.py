"""Fit the preregistered, 31-day-earlier R7 window and issue July simulations sequentially."""

import argparse
import base64
import hashlib
import json
import os
import time as timer
from datetime import date, datetime, time, timezone
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import joblib
import numpy as np
import sklearn
from classroom_source_inventory import (
    annual_members,
    locations,
    member_lock,
    sha_file,
    zip_item,
)
from fetch_august_archive_members import publish as publish_file
from monthly_selection import (
    DAY,
    FEATURES,
    ROOT,
    cutoff,
    days,
    encoded,
    fit_activity_window,
    latest_activity,
    model_field,
    predict_activity,
    recorded,
)
from regional_archive import DAY as DAY_PREFIX
from regional_archive import INDEX, atomic_write, checked_member, publish, read_wrapped
from threadpoolctl import threadpool_limits
from verify_august_archive_members import check_member, load_catalog

FIRST = date(2024, 7, 1)
LAST = date(2024, 7, 31)
TRAIN_FIRST = date(2024, 5, 15)
TRAIN_LAST = date(2024, 6, 26)
MODEL = "ocean-lagged-activity-202407/q65-v1"
R7_DIGEST = "802ed324ed8458c87f9230fb03b50bf6723f6c50c7e4bce53b2b097e8c6c1d49"
PROTOCOL = ROOT / "docs/reports/desktop-demo-2026-12-08/july-freeze-protocol.md"
DEFAULT_OUTPUT = ROOT / "outputs/classroom-source-intake-20261202/july-freeze"
RECIPE_FILES = [
    Path(__file__),
    ROOT / "tools/monthly_selection.py",
    ROOT / "tools/evaluate_regional_replay.py",
    ROOT / "tools/regional_archive.py",
]


def json_bytes(obj):
    return (
        json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode()


def immutable(path, data):
    if path.exists():
        if path.read_bytes() != data:
            raise ValueError(f"Existing immutable output differs: {path}")
    else:
        publish_file(path, data)


def registered_day_source(raw, central, target):
    rel = locations(str(target))["gfw"]
    member = zip_item(central, "gfw", rel.name)
    state, digest = check_member(raw, rel, member["raw_bytes"], member["crc32"])
    if state != "matched":
        raise ValueError(f"GFW {target}: {state}")
    return rel, digest


class Inputs:
    def __init__(self, raw, central, first, last):
        self.raw = raw
        self.central = central
        self.first = first
        self.last = last
        self.pins = {}
        self.values = lru_cache(maxsize=48)(self.read)

    def read(self, target):
        if not self.first <= target <= self.last:
            raise ValueError(
                f"Requested activity exceeds this phase's data boundary: {target}"
            )
        rel, digest = registered_day_source(self.raw, self.central, target)
        self.pins[str(target)] = digest
        return recorded((self.raw / rel).parent, target, {rel.name: digest})


def grid():
    header = read_wrapped(ROOT / "frontend/prototype/data/regional/index.js", INDEX)
    raw_mask = base64.b64decode(header["ocean"], validate=True)
    if (
        hashlib.sha256(raw_mask).hexdigest()
        != "b66bfeb0acfa5cc600a27dbcaccd876f0281cb1f4c2941449adb9ea8e075fda9"
        or header["shape"] != [108, 128]
        or header["grid"] != {"lat0": 18.125, "lon0": 118.125, "res": 0.25}
    ):
        raise ValueError("study grid changed")
    return {k: header[k] for k in ("grid", "shape", "ocean", "schema")}, np.frombuffer(
        raw_mask, "u1"
    ).astype(bool)


def freeze_weights(output, raw, central, sea):
    dest = output / "training"
    recipe = {
        "model": MODEL,
        "protocol_sha256": sha_file(PROTOCOL),
        "features": FEATURES,
        "nominal_cutoff_utc": cutoff(FIRST).isoformat(),
        "shift_days": -31,
        "recipe_sha256": {p.name: sha_file(p) for p in RECIPE_FILES},
        "software": {
            "numpy": np.__version__,
            "sklearn": sklearn.__version__,
            "joblib": joblib.__version__,
        },
    }
    if not dest.exists():
        with TemporaryDirectory(dir=output) as tmp:
            stage = Path(tmp) / "training"
            stage.mkdir()
            inputs = Inputs(raw, central, TRAIN_FIRST, TRAIN_LAST)
            with threadpool_limits(limits=1):
                weights, threshold, validation = fit_activity_window(
                    lambda d: model_field(d, inputs.values, sea),
                    inputs.values,
                    shift=-31 * DAY,
                )
            last_used = max(date.fromisoformat(d) for d in inputs.pins)
            available = datetime.combine(last_used + 4 * DAY, time(), timezone.utc)
            if last_used != TRAIN_LAST or available > cutoff(FIRST):
                raise ValueError("training crossed the nominal first forecast cutoff")
            joblib.dump(weights, stage / "model.joblib")
            audit = {
                **recipe,
                "last_training_input": str(last_used),
                "nominal_last_available": available.isoformat(),
                "training_source_sha256": inputs.pins,
                "threshold": threshold,
                "validation": validation,
                "weight_sha256": sha_file(stage / "model.joblib"),
            }
            (stage / "model.json").write_bytes(json_bytes(audit))
            stage.rename(dest)
    audit = json.loads((dest / "model.json").read_bytes())
    if (
        any(audit[k] != v for k, v in recipe.items())
        or sha_file(dest / "model.joblib") != audit["weight_sha256"]
    ):
        raise ValueError(
            "Existing training artifact or recipe differs; use a fresh output directory"
        )
    for pinned_day, expected in audit["training_source_sha256"].items():
        parsed = date.fromisoformat(pinned_day)
        if (
            not TRAIN_FIRST <= parsed <= TRAIN_LAST
            or registered_day_source(raw, central, parsed)[1] != expected
        ):
            raise ValueError(f"Training source mismatch at {parsed}")
    return audit


def freeze(raw, output):
    output.mkdir(parents=True, exist_ok=True)
    with member_lock(output / "production.lock"):
        header, sea = grid()
        central = annual_members("gfw", load_catalog()["sources"]["gfw"])
        audit = freeze_weights(output, raw, central, sea)
        immutable(output / "weights-seal.json", json_bytes(audit))
        weights = joblib.load(output / "training/model.joblib")
        archive = output / "archive"
        header.update(model=MODEL, kind="archive-simulation")
        inputs = Inputs(
            raw, central, latest_activity(FIRST) - 2 * DAY, latest_activity(LAST)
        )
        seals = {}
        with threadpool_limits(limits=1):
            for d in days(FIRST, LAST):
                lag = latest_activity(d)
                lags = [lag - i * DAY for i in range(3)]
                if any(
                    datetime.combine(i + 4 * DAY, time(), timezone.utc) > cutoff(d)
                    for i in lags
                ):
                    raise ValueError(f"Forecast input availability violated for {d}")
                x, valid = model_field(d, inputs.values, sea)
                p, h = predict_activity(weights, x)
                row = {
                    "day": str(d),
                    "model": MODEL,
                    "kind": "archive-simulation",
                    "rule": "lagged-recorded-sea/hours-distance-gridid/v1",
                    "weights_sha256": audit["weight_sha256"],
                    "cutoff": cutoff(d).isoformat(),
                    "inputs": {str(i): inputs.pins[str(i)] for i in lags},
                    "grid": header["grid"],
                    "shape": header["shape"],
                    "valid": encoded(valid, "u1"),
                    "prob": encoded(np.where(valid, p, 0), "<f4"),
                    "hours": encoded(np.where(valid, h, 0), "<f4"),
                    "count": int(valid.sum()),
                }
                publish(archive, header, {str(d): row}, preserve_current=True)
                index = read_wrapped(archive / "index.js", INDEX)
                revisions = index["days"][str(d)]["revisions"]
                if len(revisions) != 1:
                    raise ValueError(
                        f"More than one revision for the same freeze at {d}"
                    )
                path = checked_member(archive, str(d), revisions[0])
                signed = read_wrapped(path, f'{DAY_PREFIX}["{d}"]=')
                if signed != row:
                    raise ValueError(f"Archived prediction differs: {d}")
                seals[str(d)] = {
                    "field": path.name,
                    "sha256": sha_file(path),
                    "cells": row["count"],
                    "cutoff": row["cutoff"],
                    "inputs": row["inputs"],
                }
        manifest = {
            "model": MODEL,
            "weight_sha256": audit["weight_sha256"],
            "weight_seal_sha256": sha_file(output / "weights-seal.json"),
            "index_sha256": sha_file(archive / "index.js"),
            "days": seals,
            "scored_target_labels": 0,
        }
        immutable(output / "seal.json", json_bytes(manifest))
        return {
            "days": len(seals),
            "weights": audit["weight_sha256"],
            "seal_sha256": sha_file(output / "seal.json"),
        }


def wait_for_sources(raw, output, minutes):
    end = timer.monotonic() + 60 * minutes
    output.mkdir(parents=True, exist_ok=True)
    deadline = datetime.now(timezone.utc).timestamp() + 60 * minutes
    required = list(days(TRAIN_FIRST, TRAIN_LAST)) + list(
        days(latest_activity(FIRST) - 2 * DAY, latest_activity(LAST))
    )
    while True:
        missing = [
            str(d)
            for d in sorted(set(required))
            if not (raw / locations(str(d))["gfw"]).is_file()
        ]
        state = {
            "required": len(set(required)),
            "missing": missing,
            "pid": os.getpid(),
            "deadline_utc": datetime.fromtimestamp(deadline, timezone.utc).isoformat(),
            "checked_utc": datetime.now(timezone.utc).isoformat(),
        }
        atomic_write(output / "input-readiness.json", json_bytes(state))
        if not missing:
            return
        remaining = end - timer.monotonic()
        if remaining <= 0:
            raise ValueError(
                f"{len(missing)} GFW files pending; resume the registered intake queue"
            )
        timer.sleep(min(30, remaining))


def check_compatibility(raw, package):
    # Use an August day whose features also lie in August. No July target rows are opened.
    day = date(2024, 8, 22)
    _header, sea = grid()
    central = annual_members("gfw", load_catalog()["sources"]["gfw"])
    inputs = Inputs(raw, central, day - 7 * DAY, day - 5 * DAY)
    path = ROOT / "outputs/monthly-selection/extract-r7/research/model.joblib"
    if sha_file(path) != R7_DIGEST:
        raise ValueError("Unrecognized original R7 weights")
    receipt = json.loads(
        (
            ROOT / "docs/reports/desktop-demo-2026-12-08/data-notes-release.json"
        ).read_bytes()
    )
    if sha_file(package) != receipt["zip_sha256"]:
        raise ValueError("Unrecognized original R7 package")
    with ZipFile(package) as z:
        (member,) = [
            n
            for n in z.namelist()
            if n.startswith(f"frontend/prototype/data/monthly/{day}-")
            and n.endswith(".js")
        ]
        packet = z.read(member)
    if hashlib.sha256(packet).hexdigest() != member[-67:-3]:
        raise ValueError("August simulation reference changed")
    row = json.loads(packet.split(b"]=", 1)[1].strip().rstrip(b";"))
    with threadpool_limits(limits=1):
        x, valid = model_field(day, inputs.values, sea)
        p, h = predict_activity(joblib.load(path), x)
    if (
        row["valid"] != encoded(valid, "u1")
        or row["prob"] != encoded(np.where(valid, p, 0), "<f4")
        or row["hours"] != encoded(np.where(valid, h, 0), "<f4")
    ):
        raise ValueError("Shared model code no longer reproduces archived R7 values")
    return {
        "date": str(day),
        "valid_cells": int(valid.sum()),
        "mask_hours_probability_bit_identical": True,
        "weight_sha256": R7_DIGEST,
        "reference_sha256": member[-67:-3],
        "input_days": sorted(inputs.pins),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-root", type=Path, default=ROOT / "data/raw")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--check-r7", action="store_true")
    parser.add_argument(
        "--wait-minutes",
        type=float,
        default=0,
        help="wait for complete raw inputs; on timeout, leave checksums and existing results intact",
    )
    parser.add_argument(
        "--archive",
        type=Path,
        default=ROOT / "outputs/desktop-demo-20261208/Ocean-data-notes.zip",
    )
    args = parser.parse_args()
    if args.check_r7:
        result = check_compatibility(args.raw_root.resolve(), args.archive)
        immutable(args.output / "r7-compatibility.json", json_bytes(result))
    else:
        wait_for_sources(args.raw_root.resolve(), args.output, args.wait_minutes)
        result = freeze(args.raw_root.resolve(), args.output)
    print(json.dumps(result))
