"""Keep one resumable, low-priority Slurm worker for the 2023 training archive."""
import argparse
import calendar
import fcntl
import getpass
import json
import os
import shlex
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from school_training_month import run


LAB=Path.home()/"ocean-lab"
STATE=LAB/"outputs/training-intake-2023"
NAME="Ocean-training-2023-raw"
MONTHS=(7,8,9,6,1,2,3,4,5,10,11,12)


def counts():
    result={}
    for month in MONTHS:
        path=STATE/f"2023-{month:02d}"/"checkpoint.json"
        data=json.loads(path.read_bytes()) if path.is_file() else {}
        result[month]=sum(len(rows) for rows in data.values())
    return result


def record(event, **fields):
    with (STATE/"queue.jsonl").open("a") as stream:
        line=json.dumps(dict(utc=datetime.now(timezone.utc).isoformat(),event=event,**fields))
        stream.write(line+"\n")
    print(line,flush=True)


def submit(parent=None, previous=None):
    with (STATE/"submission.lock").open("a+") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        jobs=subprocess.check_output(["squeue","-h","-u",getpass.getuser(),"-n",NAME,"-o","%i"],text=True).split()
        active=[job for job in jobs if job!=parent]
        if active or sum(counts().values())==1095:
            record("reused_or_complete",jobs=active)
            return
        cli=["sbatch","--parsable","--partition=cpu_only","--ntasks=1","--cpus-per-task=1","--mem=2G",
             "--time=01:00:00","--nice=5000","--job-name="+NAME,"--chdir="+str(LAB),"--output="+str(STATE/"slurm-%j.log")]
        args=[sys.executable,str(Path(__file__).resolve()),"work"]
        if parent:
            cli.append("--dependency=afterany:"+parent)
            args+=["--previous-count",str(previous)]
        env=LAB/"outputs/classroom-20261202/native-io-v1"
        job=subprocess.check_output(cli,text=True,input="#!/bin/bash\nset -eu\nexport PYTHONNOUSERSITE=1\nexport PYTHONPATH="+shlex.quote(str(env))+"\nexec "+shlex.join(args)+"\n").strip()
        record("submitted",job=job,parent=parent,previous=previous)


def work(previous):
    with (STATE/"year-producer.lock").open("a+") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        done=counts()
        start=sum(done.values())
        if start==1095: return
        if previous is not None and start<=previous:
            record("hold_no_progress",verified=start,parent_start=previous)
            return
        month=next(m for m in MONTHS if done[m]<3*calendar.monthrange(2023,m)[1])
        # Scheduling first preserves the checkpoint across hard time limits or node preemption.
        job=os.environ["SLURM_JOB_ID"]
        submit(parent=job,previous=start)
        record("month_started",job=job,month=month,verified=start)
        run(LAB,month,31,42)
        record("month_checkpoint",job=job,counts=counts())


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=("status","submit","work"))
    p.add_argument("--previous-count",type=int)
    args=p.parse_args()
    os.umask(0o077)
    STATE.mkdir(parents=True,exist_ok=True)
    if args.action=="status":print(json.dumps(counts()))
    elif args.action=="submit":submit()
    else:work(args.previous_count)
