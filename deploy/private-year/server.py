"""Serve the annual query catalog with the audience fixed by the release manifest."""
import json
from functools import lru_cache

from fastapi import FastAPI

import legacy_server
from app.classroom_queries import create_router


root = legacy_server.ROOT / "region-products"
config = json.loads((root / "catalog.json").read_bytes())
catalog = config["desktop_demo"]["catalog"]
identity = legacy_server.identity
if catalog["stage"] == "private-qa":
    if catalog["days"] != legacy_server.manifest["desktop_demo"]["catalog"]["days"]:
        raise ValueError("Private annual catalog mismatch")
    identity["profile"] = "private-year-qa"
elif catalog["stage"] != "scoped-public" or sorted(catalog["days"]) != legacy_server.manifest.get("region_days"):
    raise ValueError("Unrecognized public date scope")


def read_effort(day):
    data = json.loads((root / f"frontend/prototype/data/effort/{day}.json").read_bytes())
    if data["date"] != str(day) or data["source"]["unit"] != "fishing_hours":
        raise ValueError("Effort identity mismatch")
    return data


@lru_cache(maxsize=4)
def scene(day):
    name = catalog["days"][day]["products"]["query_environment"]["file"]
    return json.loads((root / name).read_bytes())


def environment(day, cell):
    data = scene(day)
    if "water_pixels" not in data:
        return data.get(str(cell))
    water = data["water_pixels"][cell]
    temp = data["sst_center_centidegrees_c"][cell]
    return {"water_pixels": water, "sst_valid_pixels": data["sst_valid_pixels"][cell],
            "sst_bin_c": 0.01, "sst_center_c": temp / 100 if water and temp != -32768 else None,
            "front_missing_pixels": data["front_unknown_pixels"][cell],
            "front_positive_pixels": data["front_line_pixels"][cell]}


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/api/classroom/dates")
def dates():
    return {"days": sorted(catalog["days"]), "release_id": identity["release_id"], "stage": catalog["stage"]}


app.include_router(create_router(root, config, identity["release_id"], read_effort, cell_environment=environment))
app.mount("/", legacy_server.app)
