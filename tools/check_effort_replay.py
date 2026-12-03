"""Check the two published effort geometries against their own source aggregates."""
import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen


def run(base, directory):
    def read(path):
        with urlopen(base.rstrip("/") + path, timeout=20) as response:
            return json.load(response)
    def query(day, lon, lat, radius):
        row = read("/api/effort-replay/" + day + "?" + urlencode(dict(lon=lon, lat=lat, radius_km=radius)))
        assert row["release_id"] == release and row["date"] == day and row["area"] == {"center":[lon,lat],"radius_km":radius}
        return row
    release = read("/api/release")["release_id"]
    dates = read("/api/classroom/dates")["days"]
    archive = json.loads((directory / "docs/reports/ocean-central20-august-record-footprint.json").read_bytes())
    week = {}
    for source in archive["days"]:
        day = source["date"]
        if not "2024-08-22" <= day <= "2024-08-28":
            continue
        row = query(day, 124, 30, 20)
        e = row["evidence"]
        assert (e["reported_hours"], e["recorded_cells"], e["zero_record_cells"], e["absent_cells"]) == (
            source["reported_hours"],source["observed_cells"],source["zero_record_cells"],source["absent_cells"])
        assert e["method"] == "overlap_uniform" and e["source_sha256"] == source["source_sha256"]
        week[day] = e["reported_hours"]
    assert len(week) == 7
    def km(x1, y1, x2, y2):
        a = math.sin(math.radians(y1-y2)/2)**2 + math.cos(math.radians(y1))*math.cos(math.radians(y2))*math.sin(math.radians(x1-x2)/2)**2
        return 6371.0088 * 2 * math.asin(math.sqrt(a))
    checked = 0
    for day in dates:
        path = directory / ("region-products/frontend/prototype/data/effort/" + day + ".json")
        product = json.loads(path.read_bytes())
        for lon, lat in ((119.125,24.875),(124,30)):
            e = query(day,lon,lat,50)["evidence"]
            points = [p for p in product["cells"] if km(p["lon"],p["lat"],lon,lat) <= 50]
            vals = [p["hours"] for p in points]
            assert e["method"] == "grid_centers" and e["recorded_cells"] == len(vals)
            assert e["zero_record_cells"] == vals.count(0)
            assert abs(e["reported_hours"] - sum(vals)) < 1e-7 if vals else e["reported_hours"] is None
            checked += 1
    states = {}
    for cell, expected in [(0,"unknown"),(70,"recorded_zero"),(292,"estimate_only")]:
        x, y = 118.125+cell%128/4, 18.125+(cell//128)/4
        row = query("2024-09-02",x,y,10)
        assert row["status"] == expected
        states[str(cell)] = {"status":row["status"], "observed":row["evidence"]["reported_hours"],
                             "estimated":row["evidence"]["estimated_hours"]}
    if (directory/"region-products/annual-effort-circle.json").is_file():
        assert query("2024-08-27",124,30,10)["status"] == "no_grid_center"
        assert query("2024-07-01",119.125,24.875,50)["evidence"]["method"] == "grid_centers"
    else:
        assert query("2024-08-27",124,30,10)["status"] == "fixed_circle_only"
        assert query("2024-07-01",119.125,24.875,50)["status"] == "date_unavailable"
    small = query("2024-10-17",122.625,39.375,10)
    assert small["status"] == "observed" and small["evidence"]["reported_hours"] == 0.0008
    assert small["verdict"] == "0.0008 船·小时"
    return {"utc":datetime.now(timezone.utc).isoformat(),"release_id":release,"dates":len(dates),
            "verified_circle_queries":checked,"week":week,"controls":states,"small_positive":small["evidence"]["reported_hours"]}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("base")
    cli.add_argument("directory",type=Path)
    cli.add_argument("receipt",type=Path)
    args=cli.parse_args()
    result=run(args.base,args.directory)
    args.receipt.write_text(json.dumps(result,indent=2)+"\n",encoding="utf8")
    print(result["release_id"],result["verified_circle_queries"])
