"""Consume verified source checkpoints into private per-date four-layer audits."""
import argparse
from datetime import date, timedelta
import json
from pathlib import Path
import time

from audit_classroom_pilot import run
from classroom_source_inventory import locations, sha_file
from ocean_continuation import ROOT, ARCHIVE, WORK, exclusive, refresh_counts, timestamp, write_json


INTAKE = ROOT / "outputs/classroom-source-intake-20261202"


def inputs():
    snapshot = json.loads((INTAKE/"initial.json").read_bytes())
    days = {row["date"]:row for row in snapshot["days"]}
    for directory in ("july-training-inputs","window62","july-rest"):
        checkpoint = INTAKE/directory/"checkpoint.json"
        if not checkpoint.is_file():
            continue
        for key, job in json.loads(checkpoint.read_bytes())["jobs"].items():
            if job["status"] != "verified":
                continue
            day, source = key.split(":")
            days[day][source].update(status="verified",sha256=job["sha256"],
                                     path=locations(day)[source].as_posix())
    return days


def process(limit):
    status_path = WORK/"processing.json"
    state = json.loads(status_path.read_bytes()) if status_path.exists() else {"jobs":{}}
    days = inputs()
    july_sealed = (INTAKE/"july-freeze/seal.json").exists()
    # Cumulative release order; technical generation may advance privately.
    order = ["2024-09-02"] + sorted(d for d in days if "2024-07-31" <= d <= "2024-09-30")
    order += sorted(d for d in days if "2024-07-01" <= d < "2024-07-31")
    count = 0
    for day in dict.fromkeys(order):
        target = date.fromisoformat(day)
        history = [(target-timedelta(days=i)).isoformat() for i in range(7)]
        if min(history)<"2024-08-01" and not july_sealed:
            continue
        if any(days[d]["gfw"]["status"]!="verified" for d in history):
            continue
        if any(days[day][source]["status"]!="verified" for source in ("front","sst")):
            continue
        out = INTAKE/day
        previous = state["jobs"].get(day,{})
        if previous.get("retry_after",0)>time.time():
            continue
        with exclusive(out/".produce.lock") as held:
            if not held:
                continue
            report = out/"report.json"
            if report.is_file():
                old = json.loads(report.read_bytes())
                if (old["date"]==day and old["four_layers_processed"] and
                        sha_file(out/"cells.csv")==old["grid_sha256"] and
                        all(old["raw_hashes"][k]==days[day][k]["sha256"] for k in ("sst","gfw","front"))):
                    continue
                raise ValueError(f"Published private checkpoint changed: {day}; allocate a new version")
            attempt = previous.get("attempt",0)+1
            job = {"attempt":attempt,"started":timestamp(),"status":"running"}
            state["jobs"][day]=job
            write_json(status_path,state)
            try:
                source = out/"source-snapshot.json"
                write_json(source,{"days":[days[d] for d in sorted(history)]})
                run(ROOT/"data/raw",source,ARCHIVE,out,target)
                job.update(status="processed",report_sha256=sha_file(report))
            except (OSError, ValueError, KeyError, RuntimeError) as error:
                job.update(status="failed",reason=str(error),retry_after=time.time()+min(86400,900*2**min(attempt-1,7)))
            job["ended"]=timestamp()
            write_json(status_path,state)
            refresh_counts()
            count+=1
            if count>=limit:
                break
    refresh_counts()


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--limit",type=int,default=8)
    args=p.parse_args()
    if args.limit<=0:
        p.error("Choose a positive job count")
    with exclusive(WORK/"audit-queue.lock") as held:
        if held:
            process(args.limit)
