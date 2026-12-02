"""Continue the registered NOAA thermal-front crosscheck by date, reusing verified slices."""

import argparse
import csv
import io
import json
import os
import time
from datetime import date

from audit_classroom_acspo import audit
from classroom_source_inventory import sha_file
from fetch_classroom_acspo import BASE
from fetch_classroom_acspo_historical import extract
from freeze_classroom_july import immutable
from ocean_continuation import ROOT, exclusive, timestamp, write_json
from process_classroom_ready import INTAKE
from resume_classroom_effort_census import DAYS, PILOT

OUT = INTAKE / "acspo-period-v2"
TILES = BASE / "seconds-v2"
FIRST = ("2024-07-31", "2024-08-31", "2024-09-01")
REPORTS = ROOT / "docs/reports/desktop-demo-2026-12-08"


def recovery_condition(row):
    reason = row.get("reason") or ""
    if any(code in reason for code in ("401 Client Error", "403 Client Error")):
        return "Resume after NOAA access has changed for this source and date"
    if row.get("method") == "star" and "404 Client Error" in reason and any(
        f.get("method") == "ncei" and "404 Client Error" in (f.get("reason") or "") for f in row.get("failures", [])
    ):
        return "Resume after a NOAA archive lists the source date"
    return None


def repeated_transport_failure(row, provider):
    """Try the other registered archive after two transport errors on this one."""
    def interrupted(item):
        reason = item.get("reason") or ""
        return item.get("method") == provider and any(
            name in reason for name in (
                "ProxyError", "ReadTimeout", "ConnectionResetError", "RemoteDisconnected",
                "502 Server Error", "503 Server Error", "504 Server Error",
            )
        )
    history = row.get("failures") or []
    return interrupted(row) and bool(history) and interrupted(history[-1])


def first_transport_fallback(row):
    return repeated_transport_failure(row, "ncei") and not any(
        failure.get("method") == "star" for failure in row.get("failures", [])
    )


def run(limit):
    checkpoint = OUT / "queue.json"
    entries = json.loads(checkpoint.read_bytes())["days"] if checkpoint.exists() else {}
    native = INTAKE / "c3s-mask/front-gaps-92.csv"
    period = json.loads((REPORTS / "c3s-front-mask-92.json").read_bytes())
    if sha_file(native) != period["native_csv_sha256"]:
        raise ValueError("Native front gap cohort differs")

    def save():
        write_json(
            checkpoint, {"updated": timestamp(), "pid": os.getpid(), "days": entries}
        )

    old = INTAKE / "acspo-front/receipt.json"
    original = json.loads(old.read_bytes())
    pilot = REPORTS / "acspo-front-0902-receipt.json"
    pilot_reference = json.loads(pilot.read_bytes())
    if (
        sha_file(old) != pilot_reference["machine_receipt_sha256"]
        or original["date"] != PILOT
        or original["gap_all"] != pilot_reference["gap_all"]
        or sha_file(old.parent / original["pixel_table"])
        != original["pixel_table_sha256"]
    ):
        raise ValueError("Prior ACSPO pilot no longer matches the registered evidence")
    verified_pilot = {
        "status": "verified",
        "sha256": sha_file(old),
        "states": original["gap_all"]["states"],
        "reused": True,
    }
    if entries.get(PILOT) != verified_pilot:
        entries[PILOT] = verified_pilot
        save()
    processed = 0
    for day in dict.fromkeys([*FIRST, *DAYS]):
        if day == PILOT:
            continue
        if day not in FIRST:
            if any(entries.get(d, {}).get("status") != "verified" for d in FIRST):
                break
            usable = sum(
                n
                for d in FIRST
                for k, n in entries[d]["states"].items()
                if k != "unresolved"
            )
            if not usable:
                write_json(
                    OUT / "completed-review.json",
                    {
                        "reason": "No additional supported footprint in three initial dates",
                        "days": entries,
                    },
                )
                return
        target = OUT / day
        row = entries.setdefault(day, {})
        proof = target / "receipt.json"
        if row.get("sha256") and proof.exists() and sha_file(proof) == row["sha256"]:
            if sha_file(target / "original-521-with-acspo.csv") != row["pixels_sha256"]:
                raise ValueError("Verified pixel detail changed")
            continue
        previous_error = row.get("reason") or ""
        recovery = recovery_condition(row)
        if recovery:
            availability = OUT / "available" / (day + ".json")
            revision = sha_file(availability) if availability.is_file() else None
            if row.get("availability_revision") == revision:
                if row.get("resume_condition") != recovery:
                    row["resume_condition"] = recovery
                    save()
                continue
            row["availability_revision"] = revision
            row.pop("resume_condition", None)
            row["retry_after"] = 0
        ncei_missing = (
            row.get("method") == "ncei" and "404 Client Error" in previous_error
        )
        switch_archive = row.get("status") == "failed" and (
            ncei_missing
            or first_transport_fallback(row)
            or (
                "No verified NOAA HTTP slice" in previous_error
                and row.get("method") not in ("ncei", "star")
            )
        )
        if time.time() < row.get("retry_after", 0) and not switch_archive:
            continue
        target.mkdir(exist_ok=True)
        if ncei_missing or repeated_transport_failure(row, "ncei"):
            method = "star"
        elif row.get("method") == "star":
            method = "ncei" if repeated_transport_failure(row, "star") or "404 Client Error" in previous_error else "star"
        elif day in ("2024-08-31", "2024-09-01"):
            method = "star"
        else:
            method = "ncei"
        if previous_error:
            row.setdefault("failures", []).append(
                {
                    "at": row.get("end"),
                    "method": row.get("method", "erddap"),
                    "reason": previous_error,
                }
            )
        row.update(
            status="running",
            start=timestamp(),
            attempt=row.get("attempt", 0) + 1,
            method=method,
        )
        save()
        try:
            table = io.StringIO(newline="")
            writer = csv.writer(table, lineterminator="\n")
            writer.writerow(
                [
                    "lon",
                    "lat",
                    "model_cell",
                    "gshhg_center",
                    "footprint_intersects_marine_shoreline",
                    "in_frozen_sea_mask",
                ]
            )
            with native.open(newline="") as stream:
                for r in csv.DictReader(stream):
                    if r["day"] == day:
                        writer.writerow(
                            [
                                r["lon"],
                                r["lat"],
                                r["cell"],
                                r["gshhg_centre"],
                                r["shore_intersection"],
                                "True",
                            ]
                        )
            positions = target / "original-gaps.csv"
            immutable(positions, table.getvalue().encode())
            audit_source = period["days"][day]
            reference = {
                "pixel_table_sha256": sha_file(positions),
                "provenance": {
                    "sst_sha256": audit_source["noaa_sha256"],
                    "location_sha256": audit_source["original_sha256"],
                },
            }
            when = date.fromisoformat(day)
            extract(when, TILES, method, BASE)
            result = audit(
                when, ROOT / "data/raw", TILES, target, (reference, positions)
            )
            row.update(
                status="verified",
                sha256=sha_file(proof),
                pixels_sha256=result["pixel_table_sha256"],
                states=result["gap_all"]["states"],
                retry_after=0,
                reason=None,
            )
        except (ValueError, OSError, RuntimeError) as error:
            row.update(
                status="failed",
                reason=str(error),
                retry_after=time.time() + min(21600, 300 * 2 ** min(6, row["attempt"])),
            )
        row["end"] = timestamp()
        save()
        processed += 1
        if processed >= limit:
            break
    count = sum(r.get("status") == "verified" for r in entries.values())
    if count == 92:
        complete = OUT / "complete.json"
        result = {"protocol_sha256": sha_file(REPORTS / "acspo-period-protocol.md"), "days": entries}
        if not complete.exists() or json.loads(complete.read_bytes()) != result:
            write_json(complete, result)
    print(count, "of 92 dates with independent thermal-front evidence", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=3)
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("limit must be positive")
    with exclusive(OUT / "producer.lock") as active:
        if active:
            run(args.limit)
