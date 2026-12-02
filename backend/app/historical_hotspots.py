"""Read the two immutable teammate exports. No training or latest-file lookup."""

import base64
import hashlib
import json
from datetime import date
from pathlib import Path

from fastapi import APIRouter, HTTPException

router = APIRouter(prefix="/historical-hotspots")
ROOT = Path(__file__).with_name("prediction_fixtures")
ARCHIVE = {
    "2020-01-18": ("hotspots-2020-01-18.json", "7a84d12bcec4f95166ff2ef73561de2d96115dc89e72f914e67f56d48ab40d87"),
    "2020-12-31": ("hotspots-2020-12-31.json", "a42f0439b9322a1c2e42c76d99c479a99b4a9f8deda41cbc27e2e358990d1efe"),
}
GRID = dict(lon0=118, lat0=18, dlon=.05, dlat=.05, nx=640, ny=540)


def read_field(day, raw, expected_digest):
    field = json.loads(raw)
    expected = {
        "source_date": day, "schema_version": "ocean-fishing-ground-field/v3",
        "encoding": "base64-uint8", "grid": GRID, "quantization": 255,
        "label": "apparent_fishing_effort_hours_gt_0", "display_threshold": .24,
    }
    if not isinstance(field, dict) or any(field.get(k) != v for k, v in expected.items()):
        raise ValueError("Unexpected archived field header")
    decoded = base64.b64decode(field["encoded"], validate=True)
    if len(decoded) != GRID["nx"] * GRID["ny"] or hashlib.sha256(raw).hexdigest() != expected_digest:
        raise ValueError("Invalid archived field")
    return {**expected, "encoded": field["encoded"], "sha256": expected_digest,
            "evaluation_resolution_deg": .25, "observation_mask": None,
            "scope": "historical_activity_snapshot"}


@router.get("")
def catalog():
    return {"dates": sorted(ARCHIVE)}


@router.get("/{day}")
def archived_field(day: date):
    key = day.isoformat()
    if key not in ARCHIVE:
        raise HTTPException(404, "No archived activity field for this day")
    name, digest = ARCHIVE[key]
    try:
        return read_field(key, (ROOT / name).read_bytes(), digest)
    except (KeyError, ValueError, OSError, TypeError) as error:
        raise HTTPException(503, "Archived activity field unavailable") from error
