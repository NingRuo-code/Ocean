"""Checkpoint the private 09-02 inputs used by the Ocean classroom pipeline."""
import argparse
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import socket
import subprocess
import tempfile
import time
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "outputs/ocean-continuation"
RECEIPT = ROOT / "docs/reports/desktop-demo-2026-12-08/data-notes-release.json"
ARCHIVE = ROOT / "outputs/desktop-demo-20261208/Ocean-data-notes.zip"
DAY = "2024-09-02"
PREFIX = "frontend/prototype/data/"
PRODUCTS = {
    "effort": f"effort/{DAY}.json",
    "temperature": f"sst/{DAY}.js",
    "front": f"day/{DAY}.js",
    "prediction": f"september/B/days/{DAY}.json",
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def timestamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        stream.write((json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode())
        stream.flush()
        os.fsync(stream.fileno())
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def exclusive(path):
    """OS releases the byte-range lock even after a worker is interrupted."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            yield False
            return
        yield True


def product(archive, files, name):
    def read(member):
        data = archive.read(PREFIX + member)
        if digest(data) != files[PREFIX + member]:
            raise ValueError(f"Archive member failed validation: {member}")
        return data

    member = PRODUCTS[name]
    data = read(member)
    if member.endswith(".js"):
        payload = data.decode().split(f'["{DAY}"] = ', 1)[1].strip().removesuffix(";")
        value = json.loads(payload)
    else:
        value = json.loads(data)
    if value.get("date", value.get("day")) != DAY:
        raise ValueError(f"Wrong day in {member}")
    record = {"source_member": member, "sha256": digest(data)}
    if name == "prediction":
        field = "september/B/fields/" + PurePosixPath(value["field_file"]).name
        model = json.loads(read(field))
        if len({len(model[k]) for k in ("cells", "prob", "model", "baseline")}) != 1:
            raise ValueError("Prediction field arrays are not aligned")
        record.update(field=field, field_sha256=files[PREFIX + field], cells=len(model["cells"]),
                      input_days=value["input_days"], cutoff=value["cutoff"])
    elif name == "effort":
        cells = value["cells"]
        if len({(p["lon"], p["lat"]) for p in cells}) != value["cell_count"]:
            raise ValueError("Duplicate or missing observed cells")
        record.update(cells=len(cells), raw_sha256=value["source_sha256"],
                      observed_zero=sum(p["hours"] == 0 for p in cells))
    else:
        grid = value["grid"]
        quality = value.get("stats", value.get("quality"))
        missing = quality.get("missing_cells", quality.get("nodata_cells"))
        if quality["valid_cells"] + missing != grid["nx"] * grid["ny"]:
            raise ValueError(f"Inconsistent grid accounting for {name}")
        record.update(valid_pixels=quality["valid_cells"], missing_pixels=missing, grid=grid)
    return record


def run(limit, trigger):
    reference = json.loads(RECEIPT.read_bytes())
    revision = reference["release"].split(":")[-1]
    folder = WORK / "staging" / revision / DAY
    statefile = WORK / "worker.json"
    pid = os.getpid()
    with exclusive(WORK / "production.lock") as held:
        if not held:
            print("A producer is running; no changes made.")
            return
        state = json.loads(statefile.read_bytes()) if statefile.exists() else {}
        if state and state["release"] != revision:
            raise ValueError("Use a new state file for another release")
        if time.time() < state.get("retry_after", 0):
            print("Waiting for recorded retry time.")
            return
        state.update(release=revision, host=socket.gethostname(), pid=pid, trigger=trigger,
                     started=timestamp(), code_sha256=digest(Path(__file__).read_bytes()),
                     input_sha256=reference["zip_sha256"], task="B1/B3/B4/B6",
                     next_command="python tools/ocean_continuation.py run")
        checkpoints = state.setdefault("verified", {})
        event = {"start": timestamp(), "pid": pid, "trigger": trigger, "new": [], "reused": []}
        try:
            pending = []
            for name in PRODUCTS:
                if name in checkpoints:
                    if digest((folder / (name + ".json")).read_bytes()) != checkpoints[name]:
                        raise ValueError(f"Invalid saved product receipt: {name}")
                    event["reused"].append(name)
                else:
                    pending.append(name)
            if pending:
                if digest(ARCHIVE.read_bytes()) != reference["zip_sha256"]:
                    raise ValueError("Archive differs from accepted candidate")
                with ZipFile(ARCHIVE) as archive:
                    manifest = archive.read("release.json")
                    if digest(manifest) != revision:
                        raise ValueError("Release identity mismatch")
                    files = json.loads(manifest)["files"]
                    for name in pending[:limit]:
                        receipt = folder / (name + ".json")
                        content = product(archive, files, name)
                        if receipt.exists():
                            if json.loads(receipt.read_bytes()) != content:
                                raise ValueError(f"Orphan receipt differs: {name}")
                        else:
                            write_json(receipt, content)
                        checkpoints[name] = digest(receipt.read_bytes())
                        state["last_success"] = name
                        event["new"].append(name)
                        write_json(statefile, state)
            state.update(status="staged" if len(checkpoints) == len(PRODUCTS) else "partial",
                         failures=0, retry_after=0, failure=None)
        except Exception as exc:
            attempts = state.get("failures", 0) + 1
            state.update(status="failed", failures=attempts, failure=str(exc),
                         retry_after=time.time() + min(86400, 60 * 2 ** min(attempts, 10)))
            raise
        finally:
            state["ended"] = timestamp()
            event.update(end=state["ended"], status=state["status"] if "status" in state else "interrupted")
            write_json(statefile, state)
            with (WORK / "runs.jsonl").open("a", encoding="utf8") as log:
                log.write(json.dumps(event) + "\n")
        print(json.dumps(event))


def development_lease(action, owner):
    """A crashed editor loses its lease after 35 minutes. Live editors renew it."""
    lease = WORK / "development.json"
    with exclusive(WORK / "development.lock") as held:
        if not held:
            raise SystemExit("Another session is acquiring the development lease")
        current = json.loads(lease.read_bytes()) if lease.exists() else {}
        old_owner = current.get("owner")
        live = time.time() < current.get("expires", 0)
        if old_owner != owner and (live or action == "release"):
            raise SystemExit("Another development session owns this checkout")
        now = time.time()
        write_json(lease, {"owner": owner, "host":socket.gethostname(), "action":action,
                           "renewed":timestamp(), "expires": now if action=="release" else now+35*60})
        print(f"Developer lease {action}: {owner}")


def resume_intake(window, start, end):
    runtime = ROOT / "outputs/regional-eight-20261129/test-env/Scripts/python.exe"
    evidence = ROOT / "outputs/classroom-source-intake-20261202"
    if not runtime.is_file():
        raise RuntimeError("The verified data-processing interpreter is unavailable")
    location = evidence / window
    with exclusive(location / "producer.lock") as available:
        if not available:
            print(f"{window}: an active producer owns this queue")
            return
        checkpoint=location/"checkpoint.json"
        if checkpoint.is_file():
            from datetime import date
            from classroom_source_inventory import locations, sha_file
            state=json.loads(checkpoint.read_bytes())
            jobs=state["jobs"]
            goal=((date.fromisoformat(end)-date.fromisoformat(start)).days+1)*3
            if len(jobs)==goal and all(row["status"]=="verified" for row in jobs.values()):
                seal=location/"verified-input-stats.json"
                old=json.loads(seal.read_bytes()) if seal.is_file() else {}
                stamps={}
                for key,row in jobs.items():
                    day,source=key.split(":")
                    path=ROOT/"data/raw"/locations(day)[source]
                    if not path.is_file():
                        break
                    stat=path.stat()
                    stamp=[row["sha256"],stat.st_size,stat.st_mtime_ns]
                    if old.get(key)!=stamp and sha_file(path)!=row["sha256"]:
                        break
                    stamps[key]=stamp
                if len(stamps)==goal:
                    if old!=stamps:
                        write_json(seal,stamps)
                    return
    command = [str(runtime), str(ROOT/"tools/resume_classroom_intake.py"),
               "--first",start,"--last",end,"--state",str(location),"--max-downloads","12"]
    subprocess.run(command,cwd=ROOT,check=True)


def resume_pretraining_sources():
    evidence = ROOT/"outputs/classroom-source-intake-20261202"
    target = evidence/"july-training-inputs"
    with exclusive(target/"producer.lock") as available:
        if not available:
            print("The July training source queue already has a live producer.")
            return
    runtime = ROOT/"outputs/regional-eight-20261129/test-env/Scripts/python.exe"
    subprocess.run([str(runtime),str(ROOT/"tools/resume_classroom_intake.py"),
                    "--first","2024-05-15","--last","2024-06-26","--sources","gfw",
                    "--state",str(target),"--max-downloads","12"],cwd=ROOT,check=True)


def resume_processing():
    runtime = ROOT/"outputs/regional-eight-20261129/test-env/Scripts/python.exe"
    subprocess.run([str(runtime),str(ROOT/"tools/process_classroom_ready.py"),"--limit","12"],
                   cwd=ROOT,check=True)
    if (ROOT/"outputs/classroom-source-intake-20261202/forecast-audit/receipt.json").is_file():
        subprocess.run([str(runtime),str(ROOT/"tools/atlas_classroom_coverage.py"),"--limit","24"],
                       cwd=ROOT,check=True)


def scheduled_work():
    with exclusive(WORK/"scheduler.lock") as active:
        if active:
            scheduled_queue()


def scheduled_queue():
    # Separate locks belong to the receipt consumer and to each disjoint raw queue.
    # A long network read must not prevent processing already verified days.
    jobs = {"cell-audits":resume_processing,
            "raw-62":lambda:resume_intake("window62","2024-07-31","2024-09-30"),
            "raw-july-rest":lambda:resume_intake("july-rest","2024-07-01","2024-07-30")}
    if len(list((ROOT/"outputs/classroom-source-intake-20261202").glob("2024-??-??/report.json")))==92:
        jobs["private-display"]=resume_display
    if not (ROOT/"outputs/classroom-source-intake-20261202/july-freeze/seal.json").exists():
        jobs["july-prerequisites"]=resume_pretraining_sources
    comparison = ROOT/"outputs/classroom-source-intake-20261202/arcgis-effort-period"
    if (comparison/"queue.json").exists() and not (comparison/"validation.json").exists():
        runtime = ROOT/"outputs/regional-eight-20261129/test-env/Scripts/python.exe"
        jobs["arcgis-holdouts"]=lambda:subprocess.run([str(runtime),str(ROOT/"tools/resume_classroom_arcgis.py"),
                                                      "--limit","6"],cwd=ROOT,check=True)
    census = comparison.with_name("arcgis-effort-census")
    if (census/"queue.json").exists() and not (census/"complete.json").exists():
        runtime = ROOT/"outputs/regional-eight-20261129/test-env/Scripts/python.exe"
        jobs["arcgis-study-effort"] = lambda:subprocess.run(
            [str(runtime),str(ROOT/"tools/resume_classroom_effort_census.py"),"--limit","12"],cwd=ROOT,check=True)
    if (census/"queue.json").exists():
        proof = census/"validated/validation.json"
        if not proof.exists() or len(json.loads(proof.read_bytes())["dates"]) != 91:
            runtime = ROOT/"outputs/regional-eight-20261129/test-env/Scripts/python.exe"
            jobs["arcgis-spatial-validation"] = lambda:subprocess.run(
                [str(runtime),str(ROOT/"tools/validate_classroom_effort_census.py")],cwd=ROOT,check=True)
        elif not (WORK/"period-raster-r4.json").exists():
            runtime = ROOT/"outputs/regional-eight-20261129/test-env/Scripts/python.exe"
            jobs["private-raster-package"] = lambda:subprocess.run(
                [str(runtime),str(ROOT/"tools/build_classroom_period_raster.py")],cwd=ROOT,check=True)
    fronts = comparison.with_name("acspo-period-v2")
    if (fronts/"queue.json").exists() and (WORK/"period-raster-r4.json").exists():
        verified_fronts = {d:r["sha256"] for d,r in json.loads((fronts/"queue.json").read_bytes())["days"].items()
                           if r["status"]=="verified"}
        cell_index = WORK/"thermal-cell-evidence-v2/manifest.json"
        compared = json.loads(cell_index.read_bytes())["dates"] if cell_index.exists() else {}
        def update_priority():
            interpreter = ROOT/"outputs/regional-eight-20261129/test-env/Scripts/python.exe"
            dates=json.loads((WORK/"period-raster-r4.json").read_bytes())["dates"]
            if any(compared.get(d,{}).get("thermal_receipt_sha256")!=sha or
                   compared.get(d,{}).get("r4_cells_sha256")!=dates[d]["cells_sha256"]
                   for d,sha in verified_fronts.items()):
                subprocess.run([str(interpreter),str(ROOT/"tools/audit_classroom_thermal_cells.py")],cwd=ROOT,check=True)
            subprocess.run([str(interpreter),str(ROOT/"tools/classroom_date_priority.py")],cwd=ROOT,check=True)
        jobs["thermal-grid-coverage"] = update_priority
    if (fronts/"queue.json").exists() and not any((fronts/p).exists() for p in ("complete.json","completed-review.json")):
        runtime = ROOT/"outputs/regional-eight-20261129/test-env/Scripts/python.exe"
        jobs["thermal-front-comparison"] = lambda:subprocess.run(
            [str(runtime),str(ROOT/"tools/resume_classroom_acspo_period.py"),"--limit","6"],cwd=ROOT,check=True)
    checkpoint=WORK/"scheduled-steps.json"
    state=json.loads(checkpoint.read_bytes()) if checkpoint.exists() else {}
    started=timestamp()
    running={}
    failed=[]
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        for name,job in jobs.items():
            old=state.get(name,{})
            if old.get("retry_after",0)>time.time():
                continue
            state[name]={**old,"status":"running","started":started,"pid":os.getpid()}
            running[name]=pool.submit(job)
        write_json(checkpoint,state)
        for name,future in running.items():
            record=state[name]
            try:
                future.result()
                record.update(status="ok",last_success=timestamp(),retry_after=0,consecutive_failures=0)
            except Exception as error:
                failures=record.get("consecutive_failures",0)+1
                record.update(status="failed",reason=str(error),consecutive_failures=failures,
                              retry_after=time.time()+min(21600,300*2**min(failures,6)))
                failed.append(name)
            record["ended"]=timestamp()
            write_json(checkpoint,state)
    with (WORK/"scheduler-rounds.jsonl").open("a",encoding="utf8") as journal:
        journal.write(json.dumps(dict(start=started,end=timestamp(),pid=os.getpid(),failed=failed,
                                      states={n:state.get(n) for n in jobs}))+"\n")
    if failed:
        raise RuntimeError("Scheduled steps failed: "+", ".join(failed))


def resume_display():
    runtime=ROOT/"outputs/regional-eight-20261129/test-env/Scripts/python.exe"
    output=ROOT/"outputs/desktop-demo-20261208/study-all-92-r1"
    with exclusive(output.parent/(output.name+".lock")) as available:
        if not available:
            return
    subprocess.run([str(runtime),str(ROOT/"tools/build_classroom_display_days.py"),"--all-92",
                    "--output",str(output)],cwd=ROOT,check=True)


def refresh_counts():
    project = WORK/"project.json"
    if not project.exists():
        return
    with exclusive(WORK/"project.lock") as held:
        if not held:
            return
        state = json.loads(project.read_bytes())
        processed = {}
        root = ROOT/"outputs/classroom-source-intake-20261202"
        for report in root.glob("2024-??-??/report.json"):
            raw = report.read_bytes()
            item = json.loads(raw)
            cells = report.with_name("cells.csv")
            if (item["date"] == report.parent.name and item["four_layers_processed"]
                    and item["static_eligible_sea_cells"] == 11312 and cells.is_file()
                    and digest(cells.read_bytes()) == item["grid_sha256"]):
                processed[item["date"]] = {"sha256":digest(raw),"file":str(report.relative_to(ROOT))}
        state["processed"] = processed
        counters = {}
        for scope, start, end in (("pilot",DAY,DAY),("62","2024-07-31","2024-09-30"),
                                  ("92","2024-07-01","2024-09-30")):
            counters[scope] = {}
            for key in ("processed","four_layers_accepted","released","external_verified"):
                counters[scope][key] = sum(start <= day <= end for day in state[key])
        state.update(counts=counters, updated=timestamp())
        write_json(project,state)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["run", "status", "summary", "claim", "release"])
    parser.add_argument("--limit", type=int, choices=range(1, 5), default=4)
    parser.add_argument("--trigger", default="interactive")
    parser.add_argument("--owner", help="Unique ID of this coordinated development session")
    args = parser.parse_args()
    if args.action == "run":
        run(args.limit, args.trigger)
        refresh_counts()
        if args.trigger == "windows-task":
            scheduled_work()
    elif args.action in ("claim", "release"):
        if not args.owner:
            parser.error("--owner is required")
        development_lease(args.action,args.owner)
    elif args.action == "summary":
        refresh_counts()
        print(json.dumps(json.loads((WORK/"project.json").read_bytes())["counts"]))
    else:
        print((WORK / "worker.json").read_text(encoding="utf8"))
