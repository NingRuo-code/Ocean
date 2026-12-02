"""Ocean's anonymous viewer. Start from the root of the assembled release."""
import hashlib
import json
import math
import os
from datetime import date
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.fishing_advice import daily_advice, rehearsal_day
from app.frontend_payload import WindowError, parse_bbox
from app.historical_hotspots import router as hotspot_router
from app.known_cases import create_known_case_router
from app.operational_status import create_status_router
from app.published_months import create_published_router
from app.schemas import ViewportRequest
from app.viewport import (
    _bbox_status, _load_day_payload, _load_sst_payload,
    build_static_prototype_viewport,
)

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "frontend/prototype"
manifest_bytes = (ROOT / "release.json").read_bytes()
manifest = json.loads(manifest_bytes)
for name, digest in manifest["files"].items():
    if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != digest:
        raise RuntimeError(f"Release file mismatch: {name}")
classroom_catalog = manifest.get("desktop_demo", {}).get("catalog", {})
verified_classroom = classroom_catalog.get("stage") == "verified"
effort_context = {}
if verified_classroom:
    from app.classroom_catalog import verify_classroom_catalog
    verify_classroom_catalog(manifest, (WEB / "data/classroom-dates.js").read_bytes())
    for entry in classroom_catalog["days"].values():
        context = list(entry.get("history_sha256",{}).items())
        context.extend((d, metadata["product_sha256"]) for d,metadata in entry.get("forecast_inputs",{}).items())
        for iso, sha in context:
            if manifest["files"].get(f"frontend/prototype/data/effort/{iso}.json")!=sha:
                raise ValueError("Registered historical effort product differs")
            effort_context[iso]=sha

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
identity = {
    "profile": "public-ocean-v2",
    "source_commit": manifest["base_commit"],
    "release_id": "sha256:" + hashlib.sha256(manifest_bytes).hexdigest(),
}
app.state.release_identity = identity
if not verified_classroom and (WEB / "data/monthly/index.js").is_file():
    from app.monthly_plans import create_router as selection_router
    accounts_file = os.environ.get("OCEAN_SELECTION_ACCOUNTS")
    storage = os.environ.get("OCEAN_SELECTION_DB")
    accounts = json.loads(Path(accounts_file).read_bytes()) if accounts_file else {}
    app.include_router(selection_router(WEB / "data/monthly", Path(storage) if storage else None, accounts))
app.include_router(hotspot_router, prefix="/api")
app.include_router(create_known_case_router("/api"))
app.include_router(create_status_router(settings))
app.include_router(create_published_router(), prefix="/api/query/monthly-analysis/published")


if verified_classroom:
    @app.middleware("http")
    async def classroom_read_only(request, call_next):
        if request.method not in {"GET","HEAD","OPTIONS"}:
            return Response(status_code=405, headers={"Allow":"GET, HEAD, OPTIONS"})
        return await call_next(request)


def require_open_day(day):
    if verified_classroom and day.isoformat() not in classroom_catalog["days"]:
        raise HTTPException(404, "所选日期尚未开放")


@app.get("/api/release")
def release():
    return identity


@app.get("/api/classroom/dates")
def classroom_dates(response: Response):
    catalog = manifest.get("desktop_demo", {}).get("catalog")
    if catalog is None:
        raise HTTPException(404, "No classroom date catalog for this release")
    response.headers["Cache-Control"] = "no-store"
    return {**catalog, "release_id": identity["release_id"]}


@app.get("/api/classroom/dates/{day}")
def classroom_day(day: date, response: Response):
    catalog = classroom_dates(response)
    value = catalog["days"].get(day.isoformat())
    if value is None:
        raise HTTPException(404, "所选日期尚未开放")
    return {"day":day, "stage":catalog["stage"], "release_id":identity["release_id"], **value}


@app.get("/api/health")
def health():
    return {"status": "ok", "data_version": identity["release_id"]}


@app.get("/api/fishing-advice/{day}")
def advice(day: date, response: Response, lon: float = Query(124, ge=-180, le=180),
           lat: float = Query(30, ge=-90, le=90),
           radius_km: float = Query(20, gt=0, allow_inf_nan=False), rehearsal: bool = False):
    require_open_day(day)
    response.headers["Cache-Control"] = "no-store"
    return (rehearsal_day if rehearsal else daily_advice)(day, lon, lat, radius_km)


@app.get("/api/viewport")
def viewport(date: date, bbox: str, step: int = Query(ge=1, le=40)):
    require_open_day(date)
    try:
        bounds = parse_bbox(bbox)
    except WindowError as exc:
        raise HTTPException(422, str(exc)) from exc
    if bounds is None:
        raise HTTPException(422, "bbox is required")
    view = build_static_prototype_viewport(ViewportRequest(date=date, bbox=bounds, step=step), WEB / "data")
    day = published_effort(date)
    if day is None:
        return view
    query = view.meta.bbox
    export_status, _ = _bbox_status(query, day["bbox"])
    west, south, east, north = query
    half = day["spatial_resolution_deg"] / 2
    def visible(cell):
        return (cell["lon"] + half > west and cell["lon"] - half < east
                and cell["lat"] + half > south and cell["lat"] - half < north)
    cells = [cell for cell in day["cells"] if visible(cell)]
    view.layers.fishing_effort = {
        "metric": "apparent_fishing_effort", "unit": "fishing_hours",
        "representation": "same_day_grid_cells", "spatialResolutionDeg": 2 * half,
        "source": day["source"], "cells": cells,
    }
    if day.get("estimated_cells"):
        view.layers.fishing_effort["estimated_cells"] = [cell for cell in day["estimated_cells"] if visible(cell)]
        view.layers.fishing_effort["estimate_validation_sha256"] = day["estimate_validation_sha256"]
    support = view.coverage.layers
    if cells:
        support.fishing_effort = "partial"
    else:
        support.fishing_effort = "empty" if export_status == "empty" else "unavailable"
    if cells:
        # Only observed cells contribute spatial support. The enclosing box is
        # used to frame the result; it is not a mask of observed grid cells.
        observed_bounds = [
            max(west, min(c["lon"] for c in cells) - half),
            max(south, min(c["lat"] for c in cells) - half),
            min(east, max(c["lon"] for c in cells) + half),
            min(north, max(c["lat"] for c in cells) + half),
        ]
        previous = view.coverage.covered_bbox
        if previous:
            observed_bounds = [
                min(previous[0], observed_bounds[0]), min(previous[1], observed_bounds[1]),
                max(previous[2], observed_bounds[2]), max(previous[3], observed_bounds[3]),
            ]
        view.coverage.bbox = view.coverage.covered_bbox = observed_bounds
    if view.coverage.covered_bbox:
        status = "partial"
    elif export_status == "empty" and view.meta.status == "empty":
        status = "empty"
    else:
        status = "unavailable"
    view.meta.status = view.coverage.status = status
    view.caveats = [
        "The fishing layer contains same-day observed AIS apparent fishing hours on the published grid.",
        "The covered bounding box is an envelope. Missing records have unknown support; a reported zero is retained.",
    ]
    if day.get("estimated_cells"):
        view.caveats.append("Estimated cells are separate historical display values with a validated method.")
    return view


@lru_cache(maxsize=4)
def published_effort(day: date):
    name = f"frontend/prototype/data/effort/{day.isoformat()}.json"
    if name not in manifest["files"]:
        return None
    record = json.loads((ROOT / name).read_bytes())
    if record.get("date") != day.isoformat() or record.get("source", {}).get("unit") != "fishing_hours":
        raise ValueError("Published effort date or unit conflicts with the requested layer")
    west, south, east, north = record["bbox"]
    resolution = record["spatial_resolution_deg"]
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90 and 0 < resolution <= 180):
        raise ValueError("Invalid published effort grid")
    centers = set()
    for cell in [*record["cells"], *record.get("estimated_cells",[])]:
        lon, lat, hours = cell["lon"], cell["lat"], cell["hours"]
        if not (west <= lon <= east and south <= lat <= north and math.isfinite(hours) and hours >= 0):
            raise ValueError("Invalid published effort cell")
        if (lon, lat) in centers:
            raise ValueError("Duplicate published effort cell")
        centers.add((lon, lat))
    if record.get("estimated_cells"):
        source = json.loads((WEB/"data/effort/provenance.json").read_bytes())
        proof = source.get("daily_provenance",{}).get(day.isoformat(),{}).get("estimate_validation_sha256")
        if not proof or record.get("estimate_validation_sha256") != proof:
            raise ValueError("Display estimates have no matching validation receipt")
        methods={"spatial","temporal"}
        supplement=record.get("arcgis_validation_sha256")
        if supplement:
            if (day.isoformat()!="2024-09-02" or supplement!=source["daily_provenance"][day.isoformat()].get("arcgis_validation_sha256")
                    or len(supplement)!=64):
                raise ValueError("GFW daily raster estimates require their registered validation")
            methods.add("arcgis")
        period = record.get("study_raster_validation_sha256")
        if period:
            declared = source["daily_provenance"][day.isoformat()].get("study_raster_validation_sha256")
            if day.isoformat()=="2024-09-02" or period!=declared or len(period)!=64:
                raise ValueError("Full-study raster estimates require their registered validation")
            methods.add("arcgis")
        for point in record["estimated_cells"]:
            row, col = divmod(point["cell"],128)
            if (point["method"] not in methods or not 0 <= row < 108
                    or (point["lon"],point["lat"]) != (118.125+col/4,18.125+row/4)):
                raise ValueError("Invalid estimated effort location or method")
    return record


if manifest.get("desktop_demo", {}).get("catalog", {}).get("query_api") == "ocean-classroom-query/v1":
    from app.classroom_queries import create_router as classroom_query_router
    app.include_router(classroom_query_router(ROOT, manifest, identity["release_id"], published_effort))


@app.get("/api/fishing/{day}")
def archived_effort(day: date):
    if day.isoformat() not in effort_context:
        require_open_day(day)
    record = published_effort(day)
    if record is None:
        raise HTTPException(404, "No published same-day fishing effort for this date")
    return record


@app.get("/api/frontend/day/{day}")
def archived_layers(day: date):
    require_open_day(day)
    iso = day.isoformat()
    front = _load_day_payload(WEB / "data", iso)
    if front is None:
        raise HTTPException(404, "No archived layers for this date")
    return {"front": front, "sst": _load_sst_payload(WEB / "data", iso)}


@app.get("/api/query/demo-effort")
def demo_effort():
    return Response((ROOT / "stats/effort.json").read_bytes(), media_type="application/json")


# Only paths listed in the verified web asset manifest are served, including after deployment.
class ReleaseFiles(StaticFiles):
    async def get_response(self, path, scope):
        path = "index.html" if path == "." else path.replace("\\", "/")
        if verified_classroom:
            parts = path.split("/")
            if len(parts)==3 and parts[0]=="data" and parts[1] in {"day","sst","effort"}:
                iso = Path(parts[2]).stem
                if iso[:4].isdigit() and iso not in classroom_catalog["days"] and not (parts[1]=="effort" and iso in effort_context):
                    raise HTTPException(404, "所选日期尚未开放")
        if "frontend/prototype/" + path not in manifest["files"]:
            raise HTTPException(404, "Not published")
        return await super().get_response(path, scope)


app.mount("/", ReleaseFiles(directory=WEB))
