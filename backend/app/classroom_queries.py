"""Anonymous queries over the product versions selected by the release catalog."""

import json
import math
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path as FilePath

from fastapi import APIRouter, HTTPException, Path, Query, Response

from .monthly_plans import distance, eligible, separated, wrapped_json


def center(cell):
    return 118.125 + (cell % 128) / 4, 18.125 + (cell // 128) / 4


def create_router(root: FilePath, manifest, release_id, read_effort, *, cell_environment=None):
    router = APIRouter(prefix="/api/classroom/dates")
    catalog = manifest["desktop_demo"]["catalog"]
    files = manifest["files"]  # server startup verifies these against the actual bytes.

    def identity(day, response):
        iso = day.isoformat()
        if iso not in catalog["days"]:
            raise HTTPException(404, "所选日期尚未开放")
        response.headers["Cache-Control"] = "no-store"
        return {"day": iso, "stage": catalog["stage"], "release_id": release_id}

    def asset(name, expected):
        if not expected or files.get(name) != expected or not (root / name).resolve().is_relative_to(root):
            raise ValueError("Classroom product differs from its release catalog")
        return (root / name).read_bytes()

    @lru_cache(maxsize=4)
    def forecast(iso):
        entry = catalog["days"][iso]
        ref = entry["products"]["prediction"]
        raw = asset(ref["file"], ref["sha256"])
        if entry["forecast"] == "monthly":
            row = wrapped_json(raw, f'(window.OceanRegionalDays ||= {{}})["{iso}"]=')
            if row["day"] != iso:
                raise ValueError("Monthly field date mismatch")
            points = {p["id"]: (p["hours"], p["probability"]) for p in eligible(row, 0, 0, 21000)}
        elif entry["forecast"] == "september":
            name = f"frontend/prototype/data/september/B/days/{iso}.json"
            row = json.loads(asset(name, files.get(name)))
            expected = "../fields/" + ref["sha256"] + ".json"
            if row["day"] != iso or row["experiment"] != "B" or row["field_file"] != expected:
                raise ValueError("September field identity mismatch")
            field = json.loads(raw)
            cells, hours, probs = field["cells"], field["model"], field["prob"]
            if len(cells) != len(set(cells)) or not len(cells) == len(hours) == len(probs):
                raise ValueError("September field dimensions are inconsistent")
            points = dict(zip(cells, zip(hours, probs)))
            if any(not 0 <= c < 13824 or not math.isfinite(h) or h < 0 or not 0 <= p <= 1
                   for c, (h, p) in points.items()):
                raise ValueError("Invalid September field value")
        else:
            raise ValueError("Unknown classroom forecast schema")
        return points, {"prediction_sha256": ref["sha256"], "inputs": row["inputs"], "cutoff": row["cutoff"]}

    @lru_cache(maxsize=12)
    def effort(iso, expected):
        name = f"frontend/prototype/data/effort/{iso}.json"
        if not expected:
            return None
        if files.get(name) != expected:
            raise ValueError("Effort digest differs from the catalog")
        record = read_effort(date.fromisoformat(iso))
        if not record:
            raise ValueError("No effort product for catalog date")
        observed = {}
        for point in record["cells"]:
            col = (point["lon"] - 118.125) * 4
            row = (point["lat"] - 18.125) * 4
            if not (col.is_integer() and row.is_integer() and 0 <= col < 128 and 0 <= row < 108):
                raise ValueError("Observation outside the classroom cell grid")
            observed[int(128 * row + col)] = point["hours"]
        return observed, {p["cell"]: p for p in record.get("estimated_cells", [])}, record["source_sha256"]

    @router.get("/{day}/effort-map")
    def effort_map(day: date, response: Response, bbox: str | None = Query(default=None)):
        result = identity(day, response)
        ref = catalog["days"][result["day"]]["products"]["effort"]
        observations = effort(result["day"], ref["sha256"])
        if observations is None:
            raise HTTPException(404, "该日暂无活动记录")
        bounds=[118.,18.,150.,45.]
        if bbox is not None:
            try:
                bounds=[float(x) for x in bbox.split(',')]
                if (len(bounds)!=4 or not all(math.isfinite(x) for x in bounds)
                        or not (118<=bounds[0]<bounds[2]<=150 and 18<=bounds[1]<bounds[3]<=45)):
                    raise ValueError()
            except ValueError:
                raise HTTPException(422,'活动显示范围无效')
        x0=max(0,math.ceil((bounds[0]-118.125)*4));x1=min(127,math.floor((bounds[2]-118.125)*4))
        y0=max(0,math.ceil((bounds[1]-18.125)*4));y1=min(107,math.floor((bounds[3]-18.125)*4))
        cells=[]
        for y in range(y0,y1+1):
            for x in range(x0,x1+1):
                cell=y*128+x
                if cell in observations[0]:
                    cells.append({'cell':cell,'lon':center(cell)[0],'lat':center(cell)[1],
                                  'hours':observations[0][cell]})
        return {**result, "bbox": bounds, "resolution_deg": .25,
                "unit": "fishing_hours", "source": "Global Fishing Watch v3.0.0",
                "source_sha256": observations[2], "cells": cells,
                "coverage": "Only recorded cells; absent cells remain unknown"}

    def observe(day, expected, cell, source=None):
        data = effort(day, expected)
        if data is None:
            return {"date": day, "hours": None, "status": "unavailable"}
        if source and data[2] != source:
            raise ValueError("Frozen forecast input differs from the source of observations")
        value = data[0].get(cell)
        return {"date": day, "hours": value, "status": "missing" if value is None else "observed"}

    @router.get("/{day}/recommendation")
    def recommendation(day: date, response: Response, lon: float = Query(ge=-180, le=180),
                       lat: float = Query(ge=-90, le=90), radius_km: float = Query(gt=0, allow_inf_nan=False)):
        result = identity(day, response)
        iso = result["day"]
        if cell_environment is not None and (
            not (118 <= lon < 150 and 18 <= lat < 45) or radius_km not in (10, 20, 30, 50, 100)
        ):
            raise HTTPException(422, "请选择当前研究海域与已开放半径")
        points, metadata = forecast(iso)
        observed = effort(iso, catalog["days"][iso]["products"]["effort"]["sha256"])[0]
        circle = (lon, lat)
        candidates = []
        for cell, (hours, prob) in points.items():
            xy = center(cell)
            km = distance(circle, xy)
            if km <= radius_km + 1e-9:
                candidates.append({"id": cell, "lon": xy[0], "lat": xy[1], "km": km, "hours": hours, "prob": prob})
        best = separated(candidates)[:1]
        recommended = None
        actual = None
        if best:
            p = best[0]
            recommended = {"cell": p["id"], "distance_km": p["km"], "lon": p["lon"], "lat": p["lat"],
                           "hours": p["hours"], "prob": p["prob"]}
            actual = observed.get(p["id"])
        known = [observed[p["id"]] for p in candidates if p["id"] in observed]
        public_metadata = {"cutoff": metadata["cutoff"]} if cell_environment else metadata
        return {**result, **public_metadata, "center": {"lon": lon, "lat": lat}, "radius_km": radius_km,
                "status": "ok" if best else "no_candidate", "recommendation": recommended,
                "eligible_count": len(candidates), "observed_count": len(known), "observed_hours": actual,
                "observed_rank": None if actual is None else 1 + sum(x > actual for x in known),
                "observed_tie": actual is not None and known.count(actual) > 1}

    if cell_environment is not None:
        @router.get("/{day}/chart-observations")
        def chart_observations(day: date, response: Response, lon: float = Query(ge=118, lt=150),
                               lat: float = Query(ge=18, lt=45), radius_km: int = Query()):
            result = identity(day, response)
            if radius_km not in (10, 20, 30, 50, 100):
                raise HTTPException(422, "请选择已开放的半径")
            iso = result["day"]
            measured = effort(iso, catalog["days"][iso]["products"]["effort"]["sha256"])[0]
            dy = radius_km / 110
            dx = dy / math.cos(math.radians(lat + dy))
            rows = []
            for j in range(max(0, math.floor((lat-dy-18)*4)), min(108, math.ceil((lat+dy-18)*4))):
                for i in range(max(0, math.floor((lon-dx-118)*4)), min(128, math.ceil((lon+dx-118)*4))):
                    cell = 128*j+i
                    x, y = center(cell)
                    if distance((lon, lat), (x, y)) <= radius_km + 1e-9:
                        rows.append({"cell": cell, "lon": x, "lat": y, "observed_hours": measured.get(cell),
                                     "environment": cell_environment(iso, cell)})
            return {**result, "lon": lon, "lat": lat, "radius_km": radius_km, "cells": rows}

    @router.get("/{day}/cells/{cell}")
    def cell_detail(day: date, response: Response, cell: int = Path(ge=0, lt=13824)):
        result = identity(day, response)
        iso = result["day"]
        entry = catalog["days"][iso]
        points, metadata = forecast(iso)
        today = entry["products"]["effort"]["sha256"]
        measured, estimated, _ = effort(iso, today)
        predicted = points.get(cell)
        estimate = estimated.get(cell, {})
        history = []
        for offset in range(6, -1, -1):
            when = (day - timedelta(days=offset)).isoformat()
            expected = today if when == iso else entry.get("history_sha256", {}).get(when)
            history.append(observe(when, expected, cell))
        inputs = []
        for when, source in sorted(metadata["inputs"].items()):
            ref = entry.get("forecast_inputs", {}).get(when, {})
            inputs.append(observe(when, ref.get("product_sha256"), cell, source))
        lon, lat = center(cell)
        details = {"cutoff": metadata["cutoff"], "environment": cell_environment(iso, cell)} if cell_environment else metadata
        return {**result, **details, "cell": cell, "lon": lon, "lat": lat,
                "prediction": {"hours": predicted[0], "prob": predicted[1]} if predicted else None,
                "observed_hours": measured.get(cell), "estimated_hours": estimate.get("hours"),
                "estimate_method": estimate.get("method"), "history": history, "input_observations": inputs,
                "source": "Global Fishing Watch", "unit": "fishing_hours"}

    return router
