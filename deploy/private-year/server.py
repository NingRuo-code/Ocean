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

front_scope = legacy_server.manifest.get("private_front_scope")
front_scope_days = frozenset(front_scope["days"]) if front_scope is not None else frozenset()
if front_scope is not None and (
        catalog["stage"] != "private-qa" or front_scope["rule"] != "Q77-3459-v1"
        or len(front_scope_days) != 116 or not front_scope_days <= catalog["days"].keys()
        or front_scope["cell"] != 3459 or front_scope["native_center"] != [118.875, 24.975]):
    raise ValueError("Unrecognized private front applicability rule")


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
        result = data.get(str(cell))
    else:
        water = data["water_pixels"][cell]
        temp = data["sst_center_centidegrees_c"][cell]
        result = {"water_pixels": water, "sst_valid_pixels": data["sst_valid_pixels"][cell],
                  "sst_bin_c": 0.01, "sst_center_c": temp / 100 if water and temp != -32768 else None,
                  "front_missing_pixels": data["front_unknown_pixels"][cell],
                  "front_positive_pixels": data["front_line_pixels"][cell]}
    if cell == 3459 and day in front_scope_days:
        if not result or result["water_pixels"] != 20 or result["front_missing_pixels"] != 1:
            raise ValueError("Original footprint differs from the school source evidence")
        return dict(result, front_missing_pixels=0, front_applicable_pixels=19,
                    front_land_excluded_pixels=1, front_original_missing_pixels=1,
                    front_scope_rule=front_scope["rule"])
    return result


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/api/classroom/dates")
def dates():
    return {"days": sorted(catalog["days"]), "release_id": identity["release_id"], "stage": catalog["stage"]}


app.include_router(create_router(root, config, identity["release_id"], read_effort, cell_environment=environment))
app.mount("/", legacy_server.app)
