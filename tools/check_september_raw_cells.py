"""Independently reconstruct September CSV observation cells from GFW's raw daily tables."""

import argparse
import csv
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs/reports/september-selection"
ZERO = Decimal(0)


def compare(number, expected):
    if expected is None:
        assert number == ""
    else:
        assert math.isclose(float(number), float(expected), rel_tol=0, abs_tol=1e-6)


def within_circle(cell, lon, lat):
    x = math.radians(118.125 + 0.25 * (cell % 128))
    y = math.radians(18.125 + 0.25 * (cell // 128))
    lat, lon = math.radians(lat), math.radians(lon)
    cosine = math.sin(lat)*math.sin(y) + math.cos(lat)*math.cos(y)*math.cos(x-lon)
    return 6371 * math.acos(min(1, max(-1, cosine))) <= 50


def aggregate(path, day, cells):
    totals = {cell: [ZERO, ZERO] for cell in cells}
    with path.open(newline="", encoding="utf-8") as stream:
        reader = csv.reader(stream)
        header = next(reader)
        di, xi, yi, hi, fi = (header.index(col) for col in
                              ("date", "cell_ll_lon", "cell_ll_lat", "hours", "fishing_hours"))
        for row in reader:
            assert row[di] == day
            lon, lat = float(row[xi]), float(row[yi])
            if not (118 <= lon < 150 and 18 <= lat < 45):
                continue
            # GFW 100th-degree WGS84 lower-left coordinates, in integer hundredths.
            x = (round(lon * 100) - 11800) // 25
            y = (round(lat * 100) - 1800) // 25
            tally = totals.get(128 * y + x)
            if tally is not None:
                tally[0] += Decimal(row[hi])
                tally[1] += Decimal(row[fi])
    return {cell: value for cell, (support, value) in totals.items() if support > 0}


def audit(site):
    rows = []
    missing = None
    metadata = json.loads((DOC / "sources.json").read_bytes())
    sources = {m["utc_day"]: m for m in metadata["members"]}
    for experiment in ("A", "B"):
        registered = json.loads((DOC / f"prediction-seal-{experiment}.json").read_bytes())
        assert json.loads((site / experiment / "prediction-seal.json").read_bytes()) == registered
        with (site / experiment / "monthly.csv").open(encoding="utf8", newline="") as f:
            for row in csv.DictReader(f):
                if row["day"] in ("2024-09-01", "2024-09-15", "2024-09-30") and row["area"] in ("main", "comparison"):
                    rows.append(row)
                if row["status"] == "unobserved_choice" and missing is None:
                    missing = row
    assert len(rows) == 12 and missing is not None
    if missing not in rows:
        rows.append(missing)
    cases = []
    for day in sorted({r["day"] for r in rows}):
        relevant = [r for r in rows if r["day"] == day]
        src = sources[day]
        path = ROOT / src["path"]
        with path.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        assert digest == src["sha256"]
        union = {cell for row in relevant for cell in json.loads(row["valid_cells"])}
        observed = aggregate(path, day, union)
        for row in relevant:
            assert row["target_sha"] == digest
            cells = json.loads(row["valid_cells"])
            field = site / row["experiment"] / "fields" / (row["field_sha"] + ".json")
            field_bytes = field.read_bytes()
            assert hashlib.sha256(field_bytes).hexdigest() == row["field_sha"]
            all_cells = json.loads(field_bytes)["cells"]
            assert set(cells) == {c for c in all_cells if within_circle(c, float(row["lon"]), float(row["lat"]))}
            expected = {c: observed[c] for c in cells if c in observed}
            reported = dict(zip(json.loads(row["observed_cells"]), json.loads(row["observed_hours"]), strict=True))
            assert set(reported) == set(expected)
            for c in expected:
                compare(reported[c], expected[c])
            best = max(expected.values(), default=None)
            compare(row["best"], best)
            actual = {}
            for method in ("model", "baseline"):
                picks = json.loads(row[f"{method}_picks"])
                selected = picks[0]["cell"] if picks else None
                actual[method] = expected.get(selected)
                compare(row[f"{method}_actual"], actual[method])
            paired = len(cells) >= 2 and len(expected) >= 2 and None not in actual.values()
            assert paired == (row["status"] == "paired")
            for method, value in actual.items():
                compare(row[f"{method}_loss"], best-value if paired else None)
            cases.append({"day": day, "area": row["area"], "experiment": row["experiment"],
                          "cells_checked": len(cells), "observed": len(expected), "zero_on_support": sum(v==0 for v in expected.values()),
                          "missing": sorted(set(cells)-set(expected)), "status": row["status"], "source_sha256": digest})
    return {"schema": "independent-gfw-raw-cell-comparison/v1", "cases": cases,
            "hour_tolerance": 1e-6, "method": "stdlib CSV, native 0.01-degree integer coordinates, decimal vessel-hour sums"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(audit(args.site), indent=2)+"\n", encoding="utf8")
