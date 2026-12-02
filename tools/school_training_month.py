"""Run a capacity-checked, resumable month on school persistent storage."""
import argparse
import calendar
import hashlib
import json
import os
import sys
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path

from classroom_source_inventory import annual_members, fetch, locations, member_lock, sha_file
from intake_training_effort import catalog, run as load_effort
from resume_classroom_intake import save
from verify_august_archive_members import check_member, load_catalog


def run(lab, month, limit, minutes, received_only=False):
    code = Path(__file__).resolve().parents[1]
    for name, digest in json.loads((code/"sha256.json").read_bytes()).items():
        if sha_file(code/name) != digest: raise ValueError("Mismatched kit file "+name)
    root=lab/"data/raw"
    state=lab/"outputs/training-intake-2023"
    folder=state/f"2023-{month:02d}"
    folder.mkdir(parents=True,exist_ok=True)
    with member_lock(folder/"producer.lock"):
        inventory=catalog(state)
        first=date(2023,month,1)
        days=[first+timedelta(days=i) for i in range(calendar.monthrange(2023,month)[1])]
        if received_only:
            days=[day for day in days if (state/"verified"/(str(day)+".json")).is_file()]
        path=folder/"checkpoint.json"
        records=json.loads(path.read_bytes()) if path.exists() else {}
        # Use allocated blocks on the account mount, so a shared df reading cannot pass the capacity gate.
        fronts=annual_members("front",load_catalog()["sources"]["front"])
        needed=256*1024**2
        for day in days:
            iso=str(day)
            if iso not in records or len(records[iso])!=3:
                if not (root/locations(iso)["gfw"]).is_file():
                    needed+=inventory[iso]["raw_bytes"]
                needed+=fronts["front_location/"+locations(iso)["front"].name].file_size+40*1024**2
        with tempfile.TemporaryFile(dir=folder) as probe:
            os.posix_fallocate(probe.fileno(),0,needed)
            os.fsync(probe.fileno())
            if os.fstat(probe.fileno()).st_blocks*512<needed: raise OSError("Insufficient allocated storage")
        deadline=time.monotonic()+minutes*60
        completed=0
        for day in days:
            iso=str(day)
            row=records.setdefault(iso,{})
            if len(row)==3 and all((root/locations(iso)[s]).is_file() and
                                    sha_file(root/locations(iso)[s])==r["sha256"] for s,r in row.items()):
                continue
            receipt=state/"verified"/(iso+".json")
            if receipt.is_file():
                record=json.loads(receipt.read_bytes())
                item=inventory[iso]
                relative=locations(iso)["gfw"]
                status,sha=check_member(root,relative,item["raw_bytes"],item["crc32"])
                if (status!="matched" or sha!=record["sha256"] or record["day"]!=iso
                        or record["file"]!=relative.as_posix() or record["bytes"]!=item["raw_bytes"]
                        or record["crc32"]!=item["crc32"]):
                    raise ValueError("Deposited member conflicts with its publisher directory on "+iso)
            else:
                load_effort(root,state,iso,iso,1)
                record=json.loads(receipt.read_bytes())
            row["gfw"]=record
            save(path,records)
            for source in ("front","sst"):
                row[source]=fetch(root,source,day)
                save(path,records)
            completed+=1
            print(iso,"verified",list(row),flush=True)
            if completed>=limit or time.monotonic()>=deadline: break
        result=dict(month=first.strftime("%Y-%m"),verified_products=sum(len(r) for r in records.values()),
                    complete_days=sum(len(r)==3 for r in records.values()),capacity_probe=needed,
                    job=os.getenv("SLURM_JOB_ID"),pid=os.getpid())
        save(folder/"status.json",result)
        print(json.dumps(result),flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--lab",type=Path,default=Path.home()/"ocean-lab")
    p.add_argument("--month",type=int,choices=range(1,13),required=True)
    p.add_argument("--limit",type=int,default=31)
    p.add_argument("--minutes",type=int,default=43)
    p.add_argument("--received-only",action="store_true",help="Load the environment for independently deposited GFW originals")
    args=p.parse_args()
    if min(args.limit,args.minutes)<1: p.error("Positive limits required")
    os.umask(0o077)
    run(args.lab,args.month,args.limit,args.minutes,args.received_only)
