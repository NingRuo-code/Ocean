"""Prepare verified 0.25-degree aggregates for the private annual query service."""
import argparse
import base64
from datetime import date, timedelta
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import zipfile

import numpy as np

from school_effort_history import encode
from school_period_circles import read_product


def arrays(blob):
    with np.load(io.BytesIO(blob), allow_pickle=False) as archive:
        return {name: archive[name] for name in archive.files}


def monthly_field(day, row, source):
    values = arrays(source)
    cells = values["cell"].astype("i4")
    if len(cells) != row["eligible_cells"] or len(set(cells)) != len(cells) or ((cells < 0) | (cells >= 13824)).any():
        raise ValueError("Invalid candidate indexes on " + day)
    valid = np.zeros(13824, dtype="u1")
    valid[cells] = 1
    obj = {"day": day, "inputs": row["sources"], "cutoff": row["nominal_cutoff"], "shape": [108, 128],
           "valid": base64.b64encode(valid.tobytes()).decode()}
    for key, src in (("hours", "hours"), ("prob", "probability")):
        a = values[src]
        if len(a) != len(cells) or not np.isfinite(a).all() or (a < 0).any() or (key == "prob" and (a > 1).any()):
            raise ValueError("Invalid predicted " + key)
        full = np.zeros(13824, dtype="<f4")
        full[cells] = a
        obj[key] = base64.b64encode(full.tobytes()).decode()
    return f'(window.OceanRegionalDays ||= {{}})["{day}"]='.encode() + encode(obj).rstrip() + b";\n"


def export(lab, output):
    if output.exists():
        raise FileExistsError(output)
    base = lab / "outputs"
    def index(folder):
        return json.loads((folder / "checked.json").read_bytes())
    effort_root = base / "regional-observed-effort-v1"
    env_root = base / "regional-environment-history-v1"
    effort, environment = index(effort_root), index(env_root)
    dates = [(date(2024, 1, 1) + timedelta(days=i)).isoformat() for i in range(366)]
    outside = {d for d in dates if not "2024-07-01" <= d <= "2024-09-30"}
    forecasts = {}
    for name in ("regional-first-half-r7-v1", "regional-autumn-frozen-r7-v1"):
        folder = base / name
        for day, row in index(folder).items():
            if day in forecasts:
                raise ValueError("Duplicate model assignment on " + day)
            forecasts[day] = (folder, row)
    if set(forecasts) != outside:
        raise ValueError("Year requires 182 first-half and 92 fourth-quarter forecasts")
    calendar, observations, checks = {}, {}, {}
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        candidate = Path(temp) / "aggregate.zip"
        with zipfile.ZipFile(candidate, "x") as archive:
            def write(name, blob):
                if name in checks:
                    raise ValueError("Duplicate export member " + name)
                archive.writestr(zipfile.ZipInfo(name), blob, compress_type=zipfile.ZIP_DEFLATED)
                checks[name] = hashlib.sha256(blob).hexdigest()
                return {"file": name, "sha256": checks[name]}
            needed = {str(date.fromisoformat(d) - timedelta(days=i)) for d in outside for i in range(8)}
            for day in sorted(needed):
                row = effort[day]
                source = json.loads(read_product(effort_root, row))
                if source["date"] != day or source["source_sha256"] != row["source_sha256"]:
                    raise ValueError("Misregistered observed effort on " + day)
                data = {"date": day, "source": {"unit": "fishing_hours"}, "source_sha256": row["source_sha256"],
                        "cells": [{"lon": 118.125 + cell % 128 / 4, "lat": 18.125 + (cell // 128) / 4, "hours": hours}
                                  for cell, presence, hours in source["cells"] if presence > 0]}
                if len(data["cells"]) != row["observed_cells"]:
                    raise ValueError("Observed cell count differs on " + day)
                path = "frontend/prototype/data/effort/" + day + ".json"
                observations[day] = dict(write(path, encode(data)), source_sha256=row["source_sha256"])
            for day in sorted(outside):
                folder, model = forecasts[day]
                field = monthly_field(day, model, read_product(folder, model))
                prediction = write("annual-forecast/" + day + ".js", field)
                native = arrays(read_product(env_root, environment[day]))
                keys = ("water_pixels", "sst_valid_pixels", "sst_center_centidegrees_c", "front_unknown_pixels", "front_line_pixels")
                if set(native) != set(keys) or any(native[k].shape != (108,128) for k in keys):
                    raise ValueError("Unexpected environment product on " + day)
                scene = write("annual-environment/" + day + ".json", encode({k: native[k].ravel().tolist() for k in keys}))
                calendar[day] = {"prediction": prediction, "environment": scene, "inputs": model["sources"],
                                 "forecast_product_sha256": model["sha256"], "environment_product_sha256": environment[day]["sha256"]}
            manifest = encode({"scope": "private-regional-aggregates", "days": calendar, "effort": observations,
                               "files": checks})
            archive.writestr(zipfile.ZipInfo("catalog.json"), manifest, compress_type=zipfile.ZIP_DEFLATED)
        with candidate.open("rb") as handle:
            sha = hashlib.file_digest(handle, "sha256").hexdigest()
        os.link(candidate, output)
    print(json.dumps({"private_forecast_days": len(calendar), "aggregate_effort_days": len(observations),
                      "bytes": output.stat().st_size, "sha256": sha}), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--lab", type=Path, default=Path.home() / "ocean-lab")
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    os.umask(0o077)
    export(args.lab, args.output)
