"""Verify each authorized day's live queries, recording a reproducible digest per day."""
import argparse
import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPConnection, HTTPSConnection
from pathlib import Path
from urllib.parse import urlencode, urlsplit


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify(base, spec, release, private=False):
    url = urlsplit(base)
    if url.scheme == "https":
        conn = HTTPSConnection(url.hostname, url.port, timeout=30)
    elif url.scheme == "http" and url.hostname == "127.0.0.1":
        conn = HTTPConnection(url.hostname, url.port, timeout=30)
    else:
        raise ValueError("Use HTTPS or a loopback stage")
    def read(path, status=200):
        conn.request("GET", path)
        response = conn.getresponse()
        raw = response.read()
        require(response.status == status, f"{path}: HTTP {response.status}, expected {status}")
        return json.loads(raw) if status == 200 else None
    stage = "private-qa" if private else "scoped-public"
    results, failures = {}, {}
    try:
        identity = read("/api/release")
        require(identity["release_id"] == release and identity["profile"] == (
            "private-year-qa" if private else "public-ocean-v2"), "Release/profile differs")
        require(read("/api/health")["data_version"] == release, "Health version differs")
        catalog = read("/api/classroom/dates")
        allowed = sorted(spec["days"])
        require(catalog["stage"] == stage and catalog["release_id"] == release, "Date catalog version differs")
        require((len(catalog["days"]) == 366 and set(allowed) <= set(catalog["days"])) if private
                else catalog["days"] == allowed, "Date scope differs")
        for day in allowed:
            try:
                row = check_day(read, day, spec["days"][day], release, stage)
                wanted = spec["days"][day].get("query_sha256")
                require(not wanted or row["query_sha256"] == wanted, "Query output differs from private preflight")
                results[day] = row
            except (ValueError, KeyError, TypeError) as error:
                failures[day] = str(error)
        prefix = "/api/classroom/dates/2024-09-02"
        require(read(prefix+"/cells/70")["observed_hours"] == 0, "Observed zero changed")
        unknown, estimate = read(prefix+"/cells/0"), read(prefix+"/cells/292")
        require(unknown["observed_hours"] is None and unknown["estimated_hours"] is None
                and estimate["observed_hours"] is None and estimate["estimated_hours"] == .6423, "Missing/estimate changed")
        read(prefix+"/recommendation?lon=119&lat=25&radius_km=1000", 422)
        for path in ("/region-products/catalog.json", "/data/september/B/days/2024-09-02.json",
                     "/annual-forecast/2024-01-01.js", "/data/effort/2024-09-02.json",
                     "/api/selection/archive", "/api/selection/plans"):
            read(path,404)
        hidden_days = 0
        if not private:
            visible = set(allowed)
            for offset in range((date(2025, 1, 1) - date(2024, 1, 1)).days):
                day = (date(2024, 1, 1) + timedelta(days=offset)).isoformat()
                if day in visible:
                    continue
                path = "/api/classroom/dates/" + day
                read(path + "/cells/3459", 404)
                read(path + "/recommendation?lon=119.125&lat=24.875&radius_km=50", 404)
                hidden_days += 1
        require(read("/api/frontend/day/2024-08-22")["front"] is not None and
                read("/api/query/demo-effort") is not None, "Prior public examples unavailable")
    finally:
        conn.close()
    return {"utc":datetime.now(timezone.utc).isoformat(), "release_id":release, "stage":stage,
            "days":results, "failed":failures, "eligible_at_10_100":[1,31], "private_routes_denied":True,
            "unpublished_dates_denied": hidden_days}


def check_day(read, day, reference, release, stage):
    prefix = "/api/classroom/dates/"+day
    evidence = []
    def endpoint(path):
        row = read(prefix+path)
        require(row["day"] == day and row["release_id"] == release and row["stage"] == stage, "Stale query")
        evidence.append({k:v for k,v in row.items() if k not in ("release_id","stage")})
        return row
    def circle(lon, lat, radius):
        q = endpoint("/recommendation?"+urlencode(dict(lon=lon,lat=lat,radius_km=radius)))
        require(q["center"] == dict(lon=lon,lat=lat) and q["radius_km"] == radius, "Query geometry differs")
        p = q["recommendation"]
        require((p is None and q["status"] == "no_candidate" and q["eligible_count"] == 0)
                or (p is not None and q["status"] == "ok" and q["eligible_count"] > 0
                    and p["distance_km"] <= radius+1e-9), "Inconsistent selection")
        return q
    history_dates = [(date.fromisoformat(day)-timedelta(days=i)).isoformat() for i in range(6,-1,-1)]
    cells = []
    for key, x, y in (("comparison",119.125,24.875),("main",124,30),("free",119.375,24.875)):
        q = circle(x,y,50)
        p = q["recommendation"]
        cell = p["cell"] if p else None
        cells.append(cell)
        if key in reference:
            require(cell == reference[key], "Source recommendation differs for "+key)
        if cell is None:
            require(key == "free", "Missing preset choice")
            continue
        d = endpoint("/cells/"+str(cell))
        require(d["cell"] == cell and d["prediction"] == {"hours":p["hours"],"prob":p["prob"]}
                and d["observed_hours"] == q["observed_hours"] and d["cutoff"] == q["cutoff"]
                and [h["date"] for h in d["history"]] == history_dates, "Inconsistent point or history")
        if key != "free":
            e = d["environment"]
            require(e and e["water_pixels"] == e["sst_valid_pixels"] > 0 and e["sst_center_c"] is not None
                    and e["front_missing_pixels"] == 0 and d["observed_hours"] is not None
                    and all(h["status"] == "observed" and h["hours"] is not None for h in d["history"]),
                    "Incomplete preset water, front, effort or history")
            if day == "2024-09-02":
                require((round(p["hours"],2),round(d["observed_hours"],2)) == (
                    (677.80,1032.02) if key == "comparison" else (329.06,305.53)), "Pilot value differs")
    counts = [circle(119.125,24.875,r)["eligible_count"] for r in (10,20,30,50,100)]
    require(counts == sorted(counts), "Radius counts decrease")
    if day == "2024-09-02":
        require((counts[0],counts[-1]) == (1,31), "Pilot radius counts differ")
    empty = circle(149.9,44.9,10)
    return {"comparison":cells[0],"main":cells[1],"free":cells[2],"radius_counts":counts,
            "outer_corner_count":empty["eligible_count"],"query_sha256":digest(evidence)}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("base")
    cli.add_argument("spec",type=Path)
    cli.add_argument("release")
    cli.add_argument("--private",action="store_true")
    cli.add_argument("--output",type=Path)
    args = cli.parse_args()
    result = verify(args.base,json.loads(args.spec.read_bytes()),args.release,args.private)
    raw = json.dumps(result,indent=2)+"\n"
    if args.output:
        args.output.write_text(raw,encoding="utf8")
    else:
        print(raw)
    raise SystemExit(bool(result["failed"]))
