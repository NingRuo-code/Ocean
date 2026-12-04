"""Verify the frozen annual query service and find a fully observed example circle per UTC day."""
import argparse
import json
from datetime import date, timedelta
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

from check_scoped_year import check_day, check_example, require

ROOT = Path(__file__).resolve().parents[1]
FROZEN = "sha256:cb4e04bb02e8ead4422c2f6511dc79a2ba538fbd0e712a86649341af6fc9d2e0"
YEAR = [(date(2024,1,1)+timedelta(days=i)).isoformat() for i in range(366)]


def reference_areas():
    # The order is geographical, independent of predicted or observed hours.
    preferred = [(123.125,27.875),(119.125,24.875),(124,30)]
    grid = [(118.125+.5*i,18.375+.5*j) for i in range(64) for j in range(54)]
    grid.sort(key=lambda p: ((p[0]-123.125)*.884)**2+(p[1]-27.875)**2)
    for lon,lat in dict.fromkeys(preferred+grid):
        yield {"lon":lon,"lat":lat,"radius_km":50}


def prepare(base, priorities, output):
    u=urlsplit(base)
    require(u.scheme=="http" and u.hostname=="127.0.0.1","Use a loopback frozen service")
    old=json.loads((ROOT/"docs/reports/desktop-demo-2026-12-08/public-query-dates-q76.json").read_bytes())
    conn=HTTPConnection(u.hostname,u.port,timeout=30)
    def read(path):
        conn.request("GET",path)
        response=conn.getresponse()
        raw=response.read()
        require(response.status==200,path+" HTTP "+str(response.status))
        return json.loads(raw)
    days={}
    try:
        identity=read("/api/release")
        require(identity["profile"]=="private-year-qa" and identity["release_id"]==FROZEN, "Unexpected reference")
        require(read("/api/classroom/dates")["days"]==YEAR and sorted(priorities["days"])==YEAR,"Wrong annual dates")
        areas=list(reference_areas())
        for day in YEAR:
            circles=priorities["days"][day]["circles"]
            ref={k:circles[k]["cell"] for k in ("main","comparison")}
            q76=day in old["days"]
            result=check_day(read,day,ref,FROZEN,"private-qa",full_presets=q76)
            if q76:
                require(result["query_sha256"]==old["days"][day]["query_sha256"],"Existing public result changed on "+day)
            for area in areas:
                example=check_example(read,day,area,FROZEN,"private-qa")
                if example:
                    break
            require(example is not None,"No complete example on "+day)
            days[day]={**{k:result[k] for k in ("main","comparison","free","query_sha256")},"q76":q76,"example":example}
    finally:
        conn.close()
    output.write_text(json.dumps({"authorization":"annual-regional-2024","source_release":FROZEN,"days":days},indent=2)+"\n",encoding="utf8")
    print("Verified frozen dates and complete examples:",len(days))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("base")
    p.add_argument("priorities",type=Path)
    p.add_argument("output",type=Path)
    args=p.parse_args()
    prepare(args.base,json.loads(args.priorities.read_bytes()),args.output)
