"""Verify the deployed private year against the school's dated queries and the sealed R4 results."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen


def check(base, school, quarter, expected):
    def get(path):
        with urlopen(base.rstrip("/") + path, timeout=25) as stream:
            return json.load(stream)
    catalog = get("/api/classroom/dates")
    identity = get("/api/release")
    if (identity["profile"] != "private-year-qa" or identity["release_id"] != expected
            or catalog["stage"] != "private-qa" or catalog["release_id"] != expected
            or catalog["days"] != sorted(school["days"]) or len(catalog["days"]) != 366):
        raise ValueError("Private service identity or annual scope mismatch")
    checked = {"days": 0, "circles": 0, "selected_histories": 0, "school_history_rows": 0, "no_candidate": 0}
    boundary = {}
    for day in catalog["days"]:
        row = school["days"][day]
        compiled = []
        for i, (key, lon, lat) in enumerate((("comparison",119.125,24.875), ("main",124,30))):
            route = "/api/classroom/dates/" + day
            query = get(route + "/recommendation?" + urlencode({"lon": lon, "lat":lat, "radius_km":50}))
            if query["day"] != day or query["release_id"] != expected:
                raise ValueError("Stale date or version " + day)
            choice = query["recommendation"]
            cell = choice["cell"] if choice else None
            if row["status"] == "queried":
                spec = row["circles"][i]
                point = spec["recommendation"]
                target = point["cell"] if point else None
                if query["eligible_count"] != spec["eligible_cells"] or query["cutoff"] != row["cutoff"]:
                    raise ValueError("Candidate count or cutoff differs on " + day)
            else:
                point = None
                target = quarter["days"][day][key]
            if cell != target:
                raise ValueError("Unexpected recommended cell on " + day + " " + key)
            compiled.append(cell)
            checked["circles"] += 1
            if cell is None:
                checked["no_candidate"] += 1
                continue
            detail = get(route + "/cells/" + str(cell))
            if (detail["release_id"] != expected or detail["day"] != day or detail["cell"] != cell
                    or len(detail["history"]) != 7 or detail["observed_hours"] != query["observed_hours"]):
                raise ValueError("Inconsistent private detail on " + day)
            if point:
                history = [(r["day"],r["hours"]) for r in point["history"]]
                env = detail["environment"]
                if (history != [(r["date"],r["hours"]) for r in detail["history"]]
                        or choice["hours"] != point["forecast_hours"] or choice["prob"] != point["probability"]
                        or detail["observed_hours"] != point["observed_hours"] or env["sst_center_c"] != point["center_sst_c"]
                        or env["water_pixels"] != point["water_pixels"] or env["sst_valid_pixels"] != point["sst_valid_pixels"]
                        or env["front_missing_pixels"] != point["front_unknown_pixels"]
                        or env["front_positive_pixels"] != point["front_line_pixels"]):
                    raise ValueError("Deployed values differ from school at " + day + " " + str(cell))
                checked["school_history_rows"] += 7
            checked["selected_histories"] += 1
        if day[5:] in {"01-01","02-29","06-30","07-01","07-31","08-01","08-31","09-01","09-02","09-30","10-01","12-31"}:
            boundary[day] = compiled
        checked["days"] += 1
    for path in ("/api/classroom/dates/2025-01-01/recommendation?lon=124&lat=30&radius_km=50",
                 "/region-products/catalog.json", "/annual-forecast/2024-01-01.js"):
        try:
            get(path)
        except HTTPError as e:
            if e.code != 404:
                raise
        else:
            raise ValueError("Unexpected out-of-scope read " + path)
    return {"recorded_utc":datetime.now(timezone.utc).isoformat(), "stage":"private-qa","release_id":expected,
            **checked, "boundary_cells":boundary}


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("base")
    p.add_argument("school", type=Path)
    p.add_argument("quarter", type=Path)
    p.add_argument("release")
    args=p.parse_args()
    print(json.dumps(check(args.base, json.loads(args.school.read_bytes()),
                           json.loads(args.quarter.read_bytes()), args.release), ensure_ascii=False))
