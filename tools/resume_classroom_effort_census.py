"""Resume the full period's GFW positive-pixel inventory from verified native tiles."""
import argparse
from datetime import date, timedelta
import json
import os
import shutil
import subprocess
import time

from classroom_source_inventory import sha_file
from ocean_continuation import ROOT, WORK, exclusive, timestamp, write_json
from process_classroom_ready import INTAKE


QUEUE = INTAKE / "arcgis-effort-census"
PILOT = "2024-09-02"
DAYS = [str(date(2024, 7, 1) + timedelta(days=i)) for i in range(92)]


def run(limit):
    queue_file = QUEUE / "queue.json"
    days = json.loads(queue_file.read_bytes())["days"] if queue_file.exists() else {}
    def save():
        write_json(queue_file, dict(updated=timestamp(), pid=os.getpid(), days=days))

    sampled = [d for d in DAYS if int(d[-2:]) in (4, 8, 12, 16, 20, 24, 28)]
    ordered = dict.fromkeys([PILOT, *sampled, *[d for d in DAYS if d >= "2024-07-31"], *DAYS])
    count = 0
    for day in ordered:
        folder = INTAKE / "arcgis-0902" if day == PILOT else INTAKE / "arcgis-effort-period" / day
        out = folder / "study-effort.json"
        item = days.setdefault(day, {})
        if item.get("sha256") and out.is_file() and sha_file(out) == item["sha256"]:
            continue
        if time.time() < item.get("retry_after", 0):
            continue
        with exclusive(folder / "study-effort.lock") as held:
            if not held:
                continue
            item.update(status="running", start=timestamp(), attempt=item.get("attempt", 0) + 1)
            save()
            try:
                command = [shutil.which("node") or "node", str(ROOT / "tools/check_classroom_arcgis_effort.mjs"),
                           "--day", day, "--study-effort"]
                with (QUEUE / (day + ".log")).open("ab") as log:
                    subprocess.run(command, cwd=ROOT, stdout=log, stderr=log, timeout=600, check=True)
                result = json.loads(out.read_bytes())
                baseline = WORK / "coverage-atlas-transfer-r2" / day / "cells.csv"
                if (result["day"] != day or result["scope"] != "full-study-effort-census"
                        or len(result["tile_sha256"]) != 156 or len(result["cells"]) != 11312
                        or result["baseline_atlas_sha256"] != sha_file(baseline)):
                    raise ValueError("Full study does not match the registered day")
                item.update(status="verified", sha256=sha_file(out), positives=result["positives"],
                            retry_after=0, reason=None)
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                item.update(status="failed", reason=str(error),
                            retry_after=time.time() + min(21600, 300 * 2 ** min(6, item["attempt"])))
            item["end"] = timestamp()
            save()
        count += 1
        if count >= limit:
            break
    good = {d: r for d, r in days.items() if r.get("status") == "verified"}
    print(len(good), "of 92 study dates checked", flush=True)
    if set(good) == set(DAYS):
        proof = ROOT / "docs/reports/desktop-demo-2026-12-08/arcgis-study-period-protocol.md"
        write_json(QUEUE / "complete.json", dict(protocol_sha256=sha_file(proof), days=good,
                   unresolved_cell_days_with_positive_pixels=sum(r["positives"]["unresolved"] for r in good.values())))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=6)
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("limit must be positive")
    with exclusive(QUEUE / "producer.lock") as active:
        if active:
            run(args.limit)
