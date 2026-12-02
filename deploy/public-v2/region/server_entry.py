"""Assemble the existing anonymous application and its independently scoped queries."""
import json
from functools import lru_cache

from fastapi import FastAPI

import legacy_server
from app.classroom_queries import create_router


root = legacy_server.ROOT / "region-products"
config = json.loads((root / "catalog.json").read_bytes())
identity = legacy_server.identity
days = config["desktop_demo"]["catalog"]["days"]


def read_effort(day):
    data = json.loads((root / "frontend/prototype/data/effort" / f"{day}.json").read_bytes())
    if data["date"] != str(day) or data["source"]["unit"] != "fishing_hours":
        raise ValueError("Effort identity mismatch")
    return data


@lru_cache(maxsize=4)
def environmental_rows(day):
    return json.loads((root / f"environment-{day}.json").read_bytes())


def environment(day, cell):
    return environmental_rows(day).get(str(cell))


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/api/classroom/dates")
def catalog():
    return {"days": sorted(days), "release_id": identity["release_id"], "stage": "scoped-public"}


app.include_router(create_router(root, config, identity["release_id"], read_effort, cell_environment=environment))
app.mount("/", legacy_server.app)
