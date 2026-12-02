"""Finish the registered pre-January input window and seal first-half predictions on Slurm."""
import argparse
from datetime import date, datetime, timedelta, timezone
import fcntl
import getpass
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import time


LAB = Path.home() / "ocean-lab"
STATE = LAB / "outputs/prejanuary-training-2023"
PYTHON = Path.home() / "anaconda3/bin/python"
KIT = LAB / "Ocean-annual-frozen-v2.pyz"
KIT_SHA = "fcdcb98cc644324742e9b6d465e5479d07416430d8a24f00c0541d6d8edaf4d9"
INTAKE = LAB / "kits/training-b4ae844b/tools/intake_training_effort.py"
NAME = "Ocean-first-half-inputs"
FIRST = date(2023, 11, 15)
DAYS = [(FIRST + timedelta(days=i)).isoformat() for i in range(47)]


def log(action, **data):
    row = {"utc": datetime.now(timezone.utc).isoformat(), "action": action, **data}
    with (STATE / "first-half-events.jsonl").open("a") as stream:
        stream.write(json.dumps(row) + "\n")
    print(row, flush=True)


def checked():
    return {d for d in DAYS if (STATE / "verified" / (d + ".json")).is_file()}


def submit(delay, parent=None, initial=None):
    with (STATE / "first-half-submit.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        active = subprocess.check_output(["squeue", "-h", "-u", getpass.getuser(), "-n", NAME, "-o", "%i"], text=True).split()
        if any(j != parent for j in active) or (STATE / "first-half-complete.json").is_file():
            log("existing_or_complete", jobs=active)
            return
        args = [str(PYTHON), str(Path(__file__).resolve()), "work"]
        cli = ["sbatch", "--parsable", "--partition=cpu_only", "--nice=5000", "--time=01:00:00", "--ntasks=1",
               "--cpus-per-task=1", "--mem=3G", "--job-name=" + NAME, "--chdir=" + str(LAB),
               "--output=" + str(STATE / "slurm-%j.log")]
        if delay:
            cli.append("--begin=now+" + str(delay) + "minutes")
        if parent:
            cli.append("--dependency=afterany:" + parent)
            args.extend(["--previous", str(initial)])
        result = subprocess.run(cli, input="#!/bin/bash\nexec " + shlex.join(args) + "\n",
                                capture_output=True, text=True)
        if result.returncode and "QOSMaxSubmitJobPerUserLimit" in result.stderr:
            log("waiting_for_submission_slot", parent=parent, reason="QOSMaxSubmitJobPerUserLimit")
            return
        result.check_returncode()
        job = result.stdout.strip()
        log("submitted", job=job, parent=parent, delay_minutes=delay)


def work(previous):
    if (STATE / "first-half-complete.json").is_file():
        log("finished_input_batch")
        return
    initial = len(checked())
    if previous is not None and initial <= previous and initial < len(DAYS):
        log("paused_after_no_progress", checked=initial, previous=previous)
        return
    if hashlib.sha256(KIT.read_bytes()).hexdigest() != KIT_SHA:
        raise ValueError("Inference kit identity differs")
    if initial < len(DAYS):
        with (STATE / "intake.lock").open("a+") as check:
            try:
                fcntl.flock(check, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                log("existing_source_producer", checked=initial)
                submit(25, os.environ["SLURM_JOB_ID"], initial)
                return
    env = dict(os.environ, PYTHONNOUSERSITE="1", PYTHONPATH=str(LAB / "outputs/classroom-20261202/native-io-v1"))
    deadline = time.monotonic() + 42 * 60
    if initial < len(DAYS):
        # A pre-registered successor can recover if Slurm terminates a slow transfer at the time limit.
        submit(2, os.environ["SLURM_JOB_ID"], initial)
    for day in DAYS:
        if day in checked():
            continue
        subprocess.run([str(PYTHON), str(INTAKE), "--raw", str(LAB / "data/raw"), "--state", str(STATE),
                        "--first", day, "--last", day, "--limit", "1"], env=env, check=True)
        if time.monotonic() >= deadline:
            break
    count = len(checked())
    if count < len(DAYS):
        log("input_checkpoint", checked=count)
        return
    runtime = LAB / "outputs/frozen-runtime-r7"
    env.update(PYTHONPATH=os.pathsep.join(map(str, (runtime / "cp312-slurm", runtime / "pure"))),
               OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
    reply = json.loads(subprocess.check_output([str(PYTHON), "-S", str(KIT), "--first-half"], text=True, env=env))
    if reply["private_days"] != 182 or reply["target_day_labels_scored"]:
        raise ValueError("First-half private date or scoring scope differs")
    path = STATE / "first-half-complete.json"
    with path.with_suffix(".tmp").open("w") as stream:
        json.dump(reply, stream)
        stream.flush()
        os.fsync(stream.fileno())
    path.with_suffix(".tmp").replace(path)
    log("completed", **reply)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("submit", "work"))
    parser.add_argument("--delay-minutes", type=int, default=0)
    parser.add_argument("--previous", type=int)
    args = parser.parse_args()
    os.umask(0o077)
    STATE.mkdir(parents=True, exist_ok=True)
    if args.action == "submit":
        submit(args.delay_minutes)
    else:
        work(args.previous)
