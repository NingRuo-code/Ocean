"""Verify published circle means, native coverage and non-public grid access over HTTP."""
import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPConnection, HTTPSConnection
from pathlib import Path
from urllib.parse import urlencode,urlsplit


def verify(base,release,controls):
    origin = urlsplit(base)
    if origin.scheme != "https" and (origin.scheme,origin.hostname) != ("http","127.0.0.1"):
        raise ValueError("Check an HTTPS site or a local candidate")
    connection = HTTPSConnection if origin.scheme == "https" else HTTPConnection
    days = [(date(2024,1,1)+timedelta(days=i)).isoformat() for i in range(366)]
    if sorted(controls["days"]) != days:
        raise ValueError("Reference calendar is incomplete")

    def get(conn,path,status=200):
        conn.request("GET",path)
        resp = conn.getresponse()
        raw = resp.read()
        if resp.status != status:
            raise RuntimeError(f"Unexpected HTTP {resp.status} for {path}")
        return json.loads(raw) if status==200 else None

    def check_days(batch):
        conn = connection(origin.netloc,timeout=45)
        tested = 0
        try:
            for day in batch:
                # Three user circles on every date, plus land, boundary and free-point controls monthly.
                areas = controls["areas"] if day.endswith("-18") else controls["areas"][:3]
                for i,(x,y,km) in enumerate(areas):
                    params = urlencode({"lon":x,"lat":y,"radius_km":km})
                    row = get(conn,"/api/effort-replay/"+day+"?"+params)
                    front = row["retrospective_front"]
                    s = front["statistics"]
                    observation = [s["pixel_count"],s["valid_pixel_count"],round(s["mean"],8) if s["mean"] is not None else None]
                    expected=controls["days"][day][i]
                    if (row["date"] != day or row["release_id"] != release or row["area"]!={"center":[x,y],"radius_km":km}
                        or observation != expected or s["missing_pixel_count"] != expected[0]-expected[1]
                        or front["status"] != ("available" if expected[1] else "no_valid_pixels")
                        or front["unit"]!="degC/100 km" or front["mode"]!="retrospective_only"
                        or len(front["source_sha256"])!=64 or front["strict_issuance_eligible"]):
                        raise ValueError(f"Query disagrees with source on {day} at {x},{y}/{km}")
                    tested+=1
        finally:
            conn.close()
        return tested

    conn=connection(origin.netloc,timeout=30)
    try:
        if get(conn,"/api/release")["release_id"] != release:
            raise RuntimeError("Wrong release")
        get(conn,"/region-products/front-strength/2024-08-22.bin",404)
        assert get(conn,"/api/effort-replay/2025-01-01")["retrospective_front"]["status"]=="missing_day"
        assert get(conn,"/api/effort-replay/2024-08-22?lon=1&lat=1")["retrospective_front"]["status"]=="outside_scope"
    finally:
        conn.close()
    with ThreadPoolExecutor(max_workers=3) as pool:
        total=sum(pool.map(check_days,[days[i::3] for i in range(3)]))
    return dict(utc=datetime.now(timezone.utc).isoformat(),release_id=release,dates=len(days),circles=total,
                fixed_circle_days_with_values=sum(bool(row[0][1]) for row in controls["days"].values()))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("base")
    cli.add_argument("release")
    cli.add_argument("controls",type=Path)
    cli.add_argument("--output",type=Path)
    args = cli.parse_args()
    result = json.dumps(verify(args.base,args.release,json.loads(args.controls.read_bytes())),indent=2)
    if args.output:
        args.output.write_text(result+"\n",encoding="utf8")
    print(result)
