"""Query a region and its same-cell history from the private school daily products."""
import argparse
import hashlib
import io
import json
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

import numpy as np

from evaluate_regional_replay import km
from school_effort_history import encode, publish


PRESETS = ((119.125, 24.875), (124.0, 30.0))


def read_product(folder, row):
    path = (folder / row["file"]).resolve()
    if not path.is_relative_to(folder.resolve()):
        raise ValueError("Product path outside release")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != row["sha256"]:
        raise ValueError("Changed product " + path.name)
    return data


def selected(field, center, radius):
    cells, hours, probability = field["cell"].astype("i4"), field["hours"], field["probability"]
    if (len(set(cells)) != len(cells) or not len(cells) == len(hours) == len(probability)
            or np.any((cells < 0) | (cells >= 13824)) or not np.isfinite(hours).all() or (hours < 0).any()
            or not np.isfinite(probability).all() or np.any((probability < 0) | (probability > 1))):
        raise ValueError("Invalid private forecast field")
    lon = 118.125 + cells % 128 / 4
    lat = 18.125 + (cells // 128) / 4
    distances = km(center[1], center[0], lat, lon)
    within = np.flatnonzero(distances <= radius + 1e-9)
    if not within.size:
        return {"eligible_cells": 0, "recommendation": None}
    index = within[np.lexsort((cells[within], np.round(distances[within], 9), -hours[within]))[0]]
    return {"eligible_cells": len(within), "recommendation": {
        "cell": int(cells[index]), "lon": float(lon[index]), "lat": float(lat[index]),
        "forecast_hours": float(hours[index]), "probability": float(probability[index])}}


def query(lab, first, last, centers, radius):
    base = lab / "outputs"
    effort = base / "regional-observed-effort-v1"
    env = base / "regional-environment-history-v1"
    models = (base / "regional-first-half-r7-v1", base / "regional-autumn-frozen-r7-v1")
    def catalog(folder):
        path = folder / "checked.json"
        return json.loads(path.read_bytes()) if path.exists() else {}
    observed, environment = catalog(effort), catalog(env)
    forecasts = {day: (folder, row) for folder in models for day, row in catalog(folder).items()}
    @lru_cache(maxsize=10)
    def observations(day):
        if day not in observed:
            return None
        row = observed[day]
        values = json.loads(read_product(effort, row))
        if (values["date"] != day or values["source_sha256"] != row["source_sha256"] or
                values["columns"] != ["cell", "vessel_hours", "fishing_hours"]):
            raise ValueError("Effort product identity mismatch")
        return {cell: hours for cell, presence, hours in values["cells"] if presence > 0}
    days = {}
    for offset in range((last - first).days + 1):
        day = first + timedelta(days=offset)
        iso = day.isoformat()
        if "2024-07-01" <= iso <= "2024-09-30":
            days[iso] = {"status": "existing_private_R4"}
            continue
        if iso not in forecasts or iso not in environment or iso not in observed:
            days[iso] = {"status": "waiting_for_products"}
            continue
        folder, forecast = forecasts[iso]
        rows = []
        with np.load(io.BytesIO(read_product(folder, forecast))) as field, np.load(
                io.BytesIO(read_product(env, environment[iso]))) as scene:
            for center in centers:
                result = selected(field, center, radius)
                rows.append(dict(result, center=center, radius_km=radius, qualified=False))
                point = result["recommendation"]
                if point is None:
                    continue
                cell = point["cell"]
                history = []
                for back in range(6, -1, -1):
                    when = (day - timedelta(days=back)).isoformat()
                    values = observations(when)
                    hours = values.get(cell) if values is not None else None
                    status = "source_unavailable" if values is None else ("unknown" if hours is None else "observed")
                    history.append({"day": when, "hours": hours, "status": status})
                data = {key: int(scene[key].flat[cell]) for key in scene.files}
                water = data["water_pixels"]
                sst = data["sst_center_centidegrees_c"]
                missing = data["front_unknown_pixels"]
                point.update(observed_hours=history[-1]["hours"], history=history, water_pixels=water,
                             sst_valid_pixels=data["sst_valid_pixels"], center_sst_c=None if sst == -32768 else sst / 100,
                             front_unknown_pixels=missing, front_line_pixels=data["front_line_pixels"])
                rows[-1]["qualified"] = bool(water and data["sst_valid_pixels"] == water and sst != -32768
                                              and not missing and all(h["hours"] is not None for h in history))
        days[iso] = {"status": "queried", "forecast_sha256": forecast["sha256"],
                     "cutoff": forecast["nominal_cutoff"], "circles": rows}
    return {"scope": "private selected cells and their histories", "days": days}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--lab", type=Path, default=Path.home() / "ocean-lab")
    cli.add_argument("--first", type=date.fromisoformat, required=True)
    cli.add_argument("--last", type=date.fromisoformat, required=True)
    cli.add_argument("--center", nargs=2, type=float, action="append", metavar=("LON", "LAT"))
    cli.add_argument("--radius-km", type=int, choices=(10, 20, 30, 50, 100), default=50)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    centers = args.center or PRESETS
    if not date(2024, 1, 1) <= args.first <= args.last <= date(2024, 12, 31):
        cli.error("Use the 2024 product year")
    if any(not (118 <= lon < 150 and 18 <= lat < 45) for lon, lat in centers):
        cli.error("Select a center in the current study area")
    body = encode(query(args.lab, args.first, args.last, centers, args.radius_km))
    if args.output.exists() and args.output.read_bytes() != body:
        cli.error("Use a new receipt path for changed inputs")
    if not args.output.exists():
        publish(args.output, body)
    rows = json.loads(body)["days"].values()
    print(json.dumps({"queried": sum(r["status"] == "queried" for r in rows),
                      "both_selected_cells_complete": sum(r["status"] == "queried" and
                          all(c["qualified"] for c in r["circles"]) for r in rows),
                      "sha256": hashlib.sha256(body).hexdigest()}))
