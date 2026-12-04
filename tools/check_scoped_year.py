"""Verify each authorized day's live queries, recording a reproducible digest per day."""
import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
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
    def request(client, path, status=200):
        client.request("GET", path)
        response = client.getresponse()
        raw = response.read()
        require(response.status == status, f"{path}: HTTP {response.status}, expected {status}")
        return json.loads(raw) if status == 200 else None
    def read(path,status=200):
        return request(conn,path,status)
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
        annual = spec.get("authorization") == "annual-regional-2024"
        if annual and not private:
            calendar = [str(date(2024,1,1)+timedelta(days=i)) for i in range(366)]
            require(allowed == calendar, "Annual calendar incomplete")
            require(catalog["examples"] == {day:{k:ref["example"][k] for k in ("lon","lat","radius_km","cell")}
                    for day,ref in spec["days"].items()}, "Public verified area differs")
            for day,cell in (("2024-07-23",6799),("2024-08-06",6799),("2024-09-18",6799)):
                front = read(f"/api/classroom/dates/{day}/cells/{cell}/front-observations")
                require(front["day"]==day and front["cell"]==cell and front["release_id"]==release
                        and front["thermal"]["remaining"]==0 and front["thermal"]["detected"]>0,
                        "Independent thermal observation differs")
            read("/region-products/thermal-observations.json",404)
            read("/api/classroom/dates/2023-12-31/cells/3459/front-observations",404)
        def checked_day(day, get):
            ref = spec["days"][day]
            row = check_day(get, day, ref, release, stage, full_presets=not annual or ref["q76"])
            if annual:
                example = ref["example"]
                actual = check_example(get, day, example, release, stage)
                require(actual == example, "Daily verified area differs from frozen reference")
                row["example"] = actual
                if not private and 3459 in (row["comparison"],row["main"]):
                    front = get(f"/api/classroom/dates/{day}/cells/3459/front-observations")
                    require(front["day"]==day and front["cell"]==3459 and front["release_id"]==release
                            and front["mode"]=="retrospective_only" and front["valid_pixels"]==19
                            and front["total_pixels"]==25 and front["mean"] is not None and front["mean"]>=0,
                            "Missing or inconsistent same-cell intensity")
                    row["cell_3459_front_mean"] = front["mean"]
            wanted = ref.get("query_sha256")
            require(not wanted or row["query_sha256"] == wanted, "Query output differs from private preflight")
            return row
        def batch(days, client):
            valid, failed = {}, {}
            for day in days:
                try:
                    valid[day] = checked_day(day,lambda path:request(client,path))
                except (ValueError, KeyError, TypeError) as error:
                    failed[day] = str(error)
            return valid,failed
        if annual and url.scheme=="https":
            conn.close()
            def https_batch(days):
                client=HTTPSConnection(url.hostname,url.port,timeout=45)
                try: return batch(days,client)
                finally: client.close()
            with ThreadPoolExecutor(max_workers=4) as pool:
                # Adjacent days per client retain the server's date locality.
                for valid,failed in pool.map(https_batch,[allowed[i:i+92] for i in range(0,len(allowed),92)]):
                    results.update(valid)
                    failures.update(failed)
        else:
            results,failures=batch(allowed,conn)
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
        for outside in ("2023-12-31","2025-01-01"):
            read("/api/classroom/dates/"+outside+"/cells/3331",404)
        require(read("/api/frontend/day/2024-08-22")["front"] is not None and
                read("/api/query/demo-effort") is not None, "Prior public examples unavailable")
    finally:
        conn.close()
    return {"utc":datetime.now(timezone.utc).isoformat(), "release_id":release, "stage":stage,
            "days":results, "failed":failures, "eligible_at_10_100":[1,31], "private_routes_denied":True,
            "unpublished_dates_denied": hidden_days}


def complete_cell(detail):
    env = detail["environment"]
    return bool(env and env["water_pixels"] == env["sst_valid_pixels"] > 0 and env["sst_center_c"] is not None
                and env["front_missing_pixels"] == 0 and detail["observed_hours"] is not None
                and len(detail["history"]) == 7 and all(h["status"] == "observed" and h["hours"] is not None for h in detail["history"]))


def check_example(read, day, area, release, stage):
    args = {k:area[k] for k in ("lon","lat","radius_km")}
    path = "/api/classroom/dates/"+day
    q = read(path+"/recommendation?"+urlencode(args))
    p = q["recommendation"]
    if not p:
        return None
    detail = read(path+"/cells/"+str(p["cell"]))
    require(all(row["day"] == day and row["stage"] == stage and row["release_id"] == release for row in (q,detail)), "Stale example")
    require(q["center"] == {"lon":args["lon"],"lat":args["lat"]} and q["radius_km"] == args["radius_km"]
            and p["distance_km"] <= args["radius_km"] and detail["prediction"] == {"hours":p["hours"],"prob":p["prob"]}
            and detail["observed_hours"] == q["observed_hours"] and detail["cutoff"] == q["cutoff"], "Example query differs")
    require([r["date"] for r in detail["history"]] == [str(date.fromisoformat(day)-timedelta(days=i)) for i in range(6,-1,-1)], "Wrong history dates")
    if not complete_cell(detail):
        return None
    return {**args,"cell":p["cell"],"sha256":digest([{k:v for k,v in row.items() if k not in ("release_id","stage")} for row in (q,detail)])}


def check_day(read, day, reference, release, stage, *, full_presets=True):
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
            require(key == "free" or not full_presets, "Missing preset choice")
            continue
        d = endpoint("/cells/"+str(cell))
        require(d["cell"] == cell and d["prediction"] == {"hours":p["hours"],"prob":p["prob"]}
                and d["observed_hours"] == q["observed_hours"] and d["cutoff"] == q["cutoff"]
                and [h["date"] for h in d["history"]] == history_dates, "Inconsistent point or history")
        if key != "free" and full_presets:
            require(complete_cell(d), "Incomplete preset water, front, effort or history")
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
