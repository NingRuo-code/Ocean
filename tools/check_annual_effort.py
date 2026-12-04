"""Compare the live day's three effort summaries with independent school-product totals."""
import argparse
import hashlib
import json
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPConnection, HTTPSConnection
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from zipfile import ZipFile

DAYS = [(date(2024,1,1)+timedelta(days=i)).isoformat() for i in range(366)]
AREAS = ((124,30,20),(124,30,50),(119.125,24.875,50))


def daily_hash(rows):
    return hashlib.sha256(json.dumps(rows,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def within(x, y, lon, lat, km):
    a = (math.sin(math.radians(lat-y)/2)**2 + math.cos(math.radians(lat))*math.cos(math.radians(y))
         * math.sin(math.radians(lon-x)/2)**2)
    return 6371.0088*2*math.asin(math.sqrt(a)) <= km


def controls(school_zip, circle_file):
    fixed = {r["date"]:r for r in json.loads(circle_file.read_bytes())["days"]}
    expected = {}
    with ZipFile(school_zip) as z:
        for day in DAYS:
            row = fixed[day]
            stats = [[row["reported_hours"],row["observed_cells"],row["zero_record_cells"],row["absent_cells"]]]
            product = json.loads(z.read("region-products/frontend/prototype/data/effort/"+day+".json"))
            for lon,lat,km in AREAS[1:]:
                values = [p["hours"] for p in product["cells"] if within(p["lon"],p["lat"],lon,lat,km)]
                stats.append([round(math.fsum(values),8) if values else None,len(values),values.count(0),None])
            expected[day] = daily_hash([row["source_sha256"],stats])
    return expected


def verify(base, release, expected, regional_days=None):
    site = urlsplit(base)
    if site.scheme != "https" and (site.scheme,site.hostname) != ("http","127.0.0.1"):
        raise ValueError("Use HTTPS or local staging")
    def connection():
        c = HTTPSConnection if site.scheme == "https" else HTTPConnection
        return c(site.hostname,site.port,timeout=30)
    def read(conn,path,code=200):
        conn.request("GET",path)
        response=conn.getresponse()
        data=response.read()
        if response.status != code:
            raise ValueError(f"{path}: {response.status}")
        return json.loads(data) if code==200 else None
    conn=connection()
    try:
        calendar=read(conn,"/api/effort-dates")
        if calendar!={"days":DAYS,"unit":"fishing_hours","release_id":release} or sorted(expected)!=DAYS:
            raise ValueError("Unexpected effort calendar")
        regional=read(conn,"/api/classroom/dates")["days"]
        if (regional_days is None and len(regional)!=130) or (regional_days is not None and regional!=sorted(regional_days)):
            raise ValueError("Prediction scope changed")
        for day in ("2023-12-31","2025-01-01"):
            if read(conn,"/api/effort-replay/"+day)["status"]!="date_unavailable":
                raise ValueError("Unreleased effort date")
        for path in ("/region-products/annual-effort-circle.json","/data/effort/2024-07-01.json",
                     "/api/classroom/dates/2023-12-31/cells/3459"):
            read(conn,path,404)
        read(conn,"/api/classroom/dates/2024-07-01/cells/3459",200 if "2024-07-01" in (regional_days or ()) else 404)
    finally:
        conn.close()
    def verify_days(days):
        conn=connection()
        result={}
        try:
            for day in days:
                rows=[]
                hashes=set()
                for i,(lon,lat,km) in enumerate(AREAS):
                    query=urlencode(dict(lon=lon,lat=lat,radius_km=km))
                    r=read(conn,"/api/effort-replay/"+day+"?"+query)
                    e=r["evidence"]
                    if (r["release_id"]!=release or r["date"]!=day or r["area"]!={"center":[lon,lat],"radius_km":km}
                            or e["method"]!=("overlap_uniform" if i==0 else "grid_centers") or e["unit"]!="fishing_hours"):
                        raise ValueError("Stale or mismatched response on "+day)
                    hours=e["reported_hours"]
                    rows.append([round(hours,8) if hours is not None else None,e["recorded_cells"],e["zero_record_cells"],e["absent_cells"]])
                    hashes.add(e["source_sha256"])
                if len(hashes)!=1 or daily_hash([hashes.pop(),rows])!=expected[day]:
                    raise ValueError("Source totals differ on "+day)
                result[day]=rows[0][0]
        finally:
            conn.close()
        return result
    fixed={}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for batch in pool.map(verify_days,[DAYS[i:i+122] for i in range(0,366,122)]):
            fixed.update(batch)
    return dict(utc=datetime.now(timezone.utc).isoformat(),release_id=release,verified_dates=len(fixed),
                verified_circles=len(fixed)*len(AREAS),fixed_positive=sum(v is not None and v>0 for v in fixed.values()),
                fixed_zero=sum(v==0 for v in fixed.values()),fixed_no_rows=sum(v is None for v in fixed.values()),
                samples={day:fixed[day] for day in ("2024-01-01","2024-02-29","2024-07-01","2024-08-22","2024-12-31")})


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    commands=cli.add_subparsers(dest="action",required=True)
    make=commands.add_parser("reference")
    make.add_argument("school",type=Path)
    make.add_argument("circle",type=Path)
    check=commands.add_parser("verify")
    check.add_argument("base")
    check.add_argument("release")
    check.add_argument("reference",type=Path)
    check.add_argument("--regional-spec",type=Path,help="Approved regional query dates for this release")
    cli.add_argument("--output",type=Path)
    args=cli.parse_args()
    result=(controls(args.school,args.circle) if args.action=="reference"
            else verify(args.base,args.release,json.loads(args.reference.read_bytes()),
                        json.loads(args.regional_spec.read_bytes())["days"] if args.regional_spec else None))
    raw=json.dumps(result,sort_keys=True,indent=2)+"\n"
    if args.output:args.output.write_text(raw,encoding="utf8",newline="\n")
    else:print(raw)
