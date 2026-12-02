"""Count native thermal-front evidence inside each incomplete classroom grid cell."""

import csv
import json
from collections import Counter, defaultdict

from classroom_source_inventory import sha_file
from ocean_continuation import WORK, exclusive, write_json
from regional_archive import atomic_write
from resume_classroom_acspo_period import OUT, PILOT

TARGET = WORK / "thermal-cell-evidence-v2"
ATLAS = WORK / "coverage-atlas-study-raster-r4"
NEGATIVE = "fully_valid_no_detection"
POSITIVE = "contained_front_detected"


def checked_pixels(report, detail):
    counts = defaultdict(Counter)
    seen = set()
    with detail.open(newline="") as stream:
        for row in csv.DictReader(stream):
            x, y = float(row["lon"]), float(row["lat"])
            px, py = round((x - 118.025) * 20), round((y - 18.025) * 20)
            cell = int(row["model_cell"])
            if (
                (px, py) in seen
                or not (0 <= px < 640 and 0 <= py < 540)
                or abs(x - 118.025 - px / 20) > 0.00001
                or abs(y - 18.025 - py / 20) > 0.00001
                or cell != py // 5 * 128 + px // 5
                or row["xing_code"] != "-128"
            ):
                raise ValueError("Original front gap coordinate or identity differs")
            seen.add((px, py))
            coverage = int(row["qualified_001deg_units_out_of_25"])
            positive = int(row["positive_001deg_units"])
            contained = int(row["fully_contained_positive_002deg_pixels"])
            if not (0 <= contained * 4 <= positive <= coverage <= 25):
                raise ValueError("Invalid native subpixel footprint")
            state = (
                POSITIVE
                if contained
                else NEGATIVE
                if coverage == 25 and positive == 0
                else "unresolved"
            )
            if row["acspo_state"] != state:
                raise ValueError("Thermal classification differs from measured support")
            counts[cell][state] += 1
    total = sum(counts.values(), Counter())
    if (
        dict(total) != report["gap_all"]["states"]
        or len(seen) != report["gap_all"]["pixels"]
    ):
        raise ValueError("Thermal pixel denominator differs")
    return counts


def record_day(day, queue, sealed):
    source = OUT.parent / "acspo-front" if day == PILOT else OUT / day
    proof = source / "receipt.json"
    if sha_file(proof) != queue["sha256"]:
        raise ValueError(f"{day} thermal report changed")
    report = json.loads(proof.read_bytes())
    detail = source / report["pixel_table"]
    if report["date"] != day or sha_file(detail) != report["pixel_table_sha256"]:
        raise ValueError(f"{day} thermal pixel table changed")
    atlas = ATLAS / day
    if (
        sha_file(atlas / "summary.json") != sealed["summary_sha256"]
        or sha_file(atlas / "cells.csv") != sealed["cells_sha256"]
    ):
        raise ValueError(f"{day} sealed R4 table changed")
    summary = json.loads((atlas / "summary.json").read_bytes())
    if (
        summary["date"] != day
        or summary["raw_hashes"]["front"] != report["original_source_sha256"]
        or summary["raw_hashes"]["sst"] != report["noaa_water_source_sha256"]
    ):
        raise ValueError(f"{day} source identity mismatch")
    counts = checked_pixels(report, detail)
    records = {}
    with (atlas / "cells.csv").open(newline="") as stream:
        for row in csv.DictReader(stream):
            cell = int(row["cell"])
            states = counts.pop(cell, Counter())
            missing = int(row["original_front_missing_water_pixels"])
            if missing != sum(states.values()):
                raise ValueError(f"{day} grid {cell} gap denominator differs")
            if missing:
                records[cell] = {
                    "water_pixels": int(row["noaa_water_pixels"]),
                    "original_xing_lines": int(row["original_front_line_water_pixels"]),
                    "original_missing": missing,
                    "independent_detected": states[POSITIVE],
                    "independent_valid_negative": states[NEGATIVE],
                    "remaining": states["unresolved"],
                }
    if counts or len(records) != sealed["unresolved"]["front"]:
        raise ValueError(f"{day} original incomplete grid count differs")
    return {
        "date": day,
        "scope": "private independent thermal-front support, original Xing retained",
        "r4_cells_sha256": sealed["cells_sha256"],
        "thermal_receipt_sha256": queue["sha256"],
        "pixel_table_sha256": report["pixel_table_sha256"],
        "original_incomplete_grids": len(records),
        "newly_complete_thermal_support": sum(
            row["remaining"] == 0 for row in records.values()
        ),
        "remaining_native_pixels": sum(row["remaining"] for row in records.values()),
        "cells": records,
    }


def run():
    rows = json.loads((OUT / "queue.json").read_bytes())["days"]
    edition = json.loads((WORK / "period-raster-r4.json").read_bytes())
    index_path = TARGET / "manifest.json"
    existing = (
        json.loads(index_path.read_bytes())["dates"] if index_path.exists() else {}
    )
    for day, row in sorted(rows.items()):
        if row["status"] != "verified":
            continue
        path = TARGET / (day + ".json")
        item = existing.get(day)
        if (
            item
            and item["thermal_receipt_sha256"] == row["sha256"]
            and item["r4_cells_sha256"] == edition["dates"][day]["cells_sha256"]
        ):
            if sha_file(path) != item["sha256"]:
                raise ValueError(f"{day} registered thermal grid evidence changed")
            continue
        result = record_day(day, row, edition["dates"][day])
        matches = path.exists() and json.loads(path.read_bytes()) == json.loads(
            json.dumps(result)
        )
        if item:
            previous = TARGET / "versions" / day / (item["sha256"] + ".json")
            if not previous.exists() and sha_file(path) == item["sha256"]:
                previous.parent.mkdir(parents=True, exist_ok=True)
                atomic_write(previous, path.read_bytes())
            if not previous.exists() or sha_file(previous) != item["sha256"]:
                raise ValueError(f"{day} previous thermal decision cannot be verified")
            if not matches and sha_file(path) != item["sha256"]:
                raise ValueError(f"{day} unexpected unregistered thermal decision")
        elif path.exists() and not matches:
            raise ValueError(f"{day} interrupted output differs")
        if not matches:
            write_json(path, result)
        existing[day] = {key: val for key, val in result.items() if key != "cells"}
        existing[day]["sha256"] = sha_file(path)
        write_json(
            index_path,
            {"r4_archive_sha256": edition["archive_sha256"], "dates": existing},
        )
    print(len(existing), "days with original and independent thermal coverage")


if __name__ == "__main__":
    with exclusive(TARGET / "producer.lock") as acquired:
        if acquired:
            run()
