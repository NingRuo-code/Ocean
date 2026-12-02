"""Evaluate quality-screened ACSPO thermal fronts against original Xing masks and coastal gaps."""

import argparse
import csv
import io
import json
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import xarray as xr
from audit_classroom_pilot import BOUNDS, exporter
from classroom_source_inventory import locations, sha_file
from fetch_classroom_acspo import BASE, FIELDS, identity
from freeze_classroom_july import grid, immutable, json_bytes
from monthly_selection import ROOT

PROTOCOL = ROOT / "docs/reports/desktop-demo-2026-12-08/acspo-front-protocol.md"


def rollup(valid, front):
    """Use exact 0.01 degree overlap areas, and require a contained positive for presence."""
    rows, cols = valid.shape
    if rows % 5 or cols % 5:
        raise ValueError("Each tile must align to both source grids")

    def counts(mask):
        fine = np.repeat(np.repeat(mask, 2, axis=0), 2, axis=1)
        return fine.reshape(rows * 2 // 5, 5, cols * 2 // 5, 5).sum(
            axis=(1, 3), dtype=np.int16
        )

    iy = np.arange(rows) * 2
    ix = np.arange(cols) * 2
    contained = (
        ((iy // 5 == (iy + 1) // 5)[:, None]) & ((ix // 5 == (ix + 1) // 5)[None, :])
    )
    valid_subunits = counts(valid)
    positive = counts(valid & front)
    interior = counts(valid & front & contained) // 4
    state = np.zeros(valid_subunits.shape, dtype="u1")
    state[(valid_subunits == 25) & (positive == 0)] = 1
    state[interior > 0] = 2
    return state, valid_subunits, positive, interior


def quality(data):
    f = data["sst_front_position"]
    q = data["quality_level"]
    flags = data["l2p_flags"]
    blend = data["l3s_flags"]
    invalid = 2 | 4 | 256 | 1024 | 2048 | 8192 | 16384 | 32768
    base = (
        (q == 5)
        & (data["sst_count"] > 0)
        & (flags != 32767)
        & ((flags.astype("u2") & invalid) == 0)
        & (blend != -32768)
        & ((blend & 15) > 0)
        & np.isin(f, [0, 1])
    )
    t = data["sst_dtime"]
    m = data["measurement_dtime"]
    timed = (t >= -43200) & (t < 43200) & (m >= -43200) & (m < 43200)
    return base & timed, base


def compare(state, original, mask):
    ref = np.isin(original, exporter.LINE_CODES)
    table = {
        name: {
            key: int((mask & (ref == r) & (state == s)).sum())
            for key, s in (("unresolved", 0), ("negative", 1), ("present", 2))
        }
        for name, r in (("xing_original_line", True), ("xing_original_non_line", False))
    }
    p = table["xing_original_line"]
    n = table["xing_original_non_line"]

    def ratio(a, b):
        return a / b if b else None

    return {
        "counts": table,
        "location_unresolved": int((mask & (state == 0)).sum()),
        "clear_footprint_precision_against_xing": ratio(
            p["present"], p["present"] + n["present"]
        ),
        "clear_footprint_recall_against_xing": ratio(
            p["present"], p["present"] + p["negative"]
        ),
    }


def audit(day, raw, acspo, output, reference=None):
    parent = ROOT / "outputs/classroom-source-intake-20261202"
    if reference is None:
        retrospective = json.loads(
            (parent / "front-crosscheck" / f"crosscheck-{day}.json").read_bytes()
        )
        prev = parent / "front-crosscheck" / retrospective["pixel_table"]
    else:
        retrospective, prev = reference
    paths = locations(str(day))
    location = raw / paths["front"]
    sst = raw / paths["sst"]
    if (
        sha_file(location) != retrospective["provenance"]["location_sha256"]
        or sha_file(sst) != retrospective["provenance"]["sst_sha256"]
    ):
        raise ValueError("Original field changed")
    original, lon, lat = exporter.load_window(location, BOUNDS)
    with xr.open_dataset(sst) as ds:
        water = (
            ds["mask"].isel(time=0).sel(lon=slice(118, 150), lat=slice(18, 45)).values
            == 1
        )
    _, sea = grid()
    ids = (
        np.floor((lat[:, None] - 18) * 4) * 128 + np.floor((lon[None, :] - 118) * 4)
    ).astype(int)
    tiles = []
    tile_proof = []
    qc = Counter()
    offset = {"sst_dtime": [], "measurement_dtime": []}
    for i in range(6):
        bounds = [118, 18 + 4.5 * i, 150, 18 + 4.5 * (i + 1)]
        fn = "acspo-" + "-".join(f"{v:g}" for v in bounds) + ".nc"
        path = acspo / str(day) / fn
        meta = json.loads(path.with_suffix(".json").read_bytes())
        if sha_file(path) != meta["sha256"] or meta["bounds"] != bounds:
            raise ValueError("Unverified ACSPO slice")
        identity(path.read_bytes(), day, bounds)
        tile_proof.append(
            {
                "sha256": meta["sha256"],
                "url": meta["url"],
                "bytes": meta["bytes"],
                "bounds": bounds,
            }
        )
        with xr.open_dataset(path, decode_cf=False) as d:
            fields = {k: d[k].isel(time=0).values[::-1] for k in FIELDS}
        ok, base = quality(fields)
        tiles.append(rollup(ok, fields["sst_front_position"] == 1))
        qc.update(
            {
                "original_002deg_pixels": int(ok.size),
                "ql5": int((fields["quality_level"] == 5).sum()),
                "qualifying_before_utc_test": int(base.sum()),
                "excluded_by_utc": int((base & ~ok).sum()),
                "qualifying_within_target_utc_day": int(ok.sum()),
                "qualifying_native_positives": int(
                    (ok & (fields["sst_front_position"] == 1)).sum()
                ),
            }
        )
        for k, observed_times in offset.items():
            if ok.any():
                observed_times.extend(
                    [float(fields[k][ok].min()), float(fields[k][ok].max())]
                )
    state, support, positive, interior = (
        np.concatenate(arrs) for arrs in zip(*tiles, strict=True)
    )
    if state.shape != original.shape:
        raise ValueError("Native comparison shapes differ")
    if sha_file(prev) != retrospective["pixel_table_sha256"]:
        raise ValueError("Original gap table changed")
    cases = []
    states = ("unresolved", "fully_valid_no_detection", "contained_front_detected")
    with prev.open(encoding="utf-8") as f:
        for rec in csv.DictReader(f):
            if rec["in_frozen_sea_mask"] != "True":
                continue
            x = float(rec["lon"])
            y = float(rec["lat"])
            j = round((x - 118.025) / 0.05)
            k = round((y - 18.025) / 0.05)
            if not (
                original[k, j] == -128
                and water[k, j]
                and sea[ids[k, j]]
                and int(rec["model_cell"]) == ids[k, j]
            ):
                raise ValueError("Original pixel or spatial mask mismatch")
            cases.append(
                {
                    "lon": x,
                    "lat": y,
                    "model_cell": int(rec["model_cell"]),
                    "xing_code": -128,
                    "gshhg_center": rec["gshhg_center"],
                    "footprint_crosses_shore": rec[
                        "footprint_intersects_marine_shoreline"
                    ]
                    == "True",
                    "acspo_state": states[state[k, j]],
                    "qualified_001deg_units_out_of_25": int(support[k, j]),
                    "positive_001deg_units": int(positive[k, j]),
                    "fully_contained_positive_002deg_pixels": int(interior[k, j]),
                }
            )
    if len(cases) != 521:
        raise ValueError("Pilot gap cohort changed")
    detail = io.StringIO(newline="")
    writer = csv.DictWriter(detail, cases[0].keys(), lineterminator="\n")
    writer.writeheader()
    writer.writerows(cases)
    pixels = output / "original-521-with-acspo.csv"
    immutable(pixels, detail.getvalue().encode())
    day_time = datetime.combine(day, datetime.min.time(), timezone.utc) + timedelta(
        hours=12
    )
    ranges = {
        k: [(day_time + timedelta(seconds=s)).isoformat() for s in (min(v), max(v))] if v else []
        for k, v in offset.items()
    }

    def tally(sel):
        rows = [r for r in cases if sel(r)]
        return {
            "pixels": len(rows),
            "states": dict(Counter(r["acspo_state"] for r in rows)),
            "no_qualified_spatial_support": sum(
                r["qualified_001deg_units_out_of_25"] == 0 for r in rows
            ),
            "mixed_or_partial_support": sum(
                0 < r["qualified_001deg_units_out_of_25"] < 25 for r in rows
            ),
        }

    match = water & sea[ids] & (original != -128)
    report = {
        "date": str(day),
        "schema": "ocean-acspo-original-gap-comparison/v1",
        "scope": "independent historical thermal-front source candidate",
        "product": "L3S_LEO_DY-STAR-v2.81",
        "doi": "10.5067/GHLDY-3S281",
        "reference_utc": day_time.isoformat(),
        "qualifying_measurement_time_ranges_utc": ranges,
        "quality_counts": dict(qc),
        "bounds": BOUNDS,
        "protocol_sha256": sha_file(PROTOCOL),
        "license": meta["license"],
        "attribution": meta["attribution"],
        "tiles": tile_proof,
        "original_source_sha256": retrospective["provenance"]["location_sha256"],
        "noaa_water_source_sha256": retrospective["provenance"]["sst_sha256"],
        "original_gap_list_sha256": sha_file(prev),
        "gap_all": tally(lambda r: True),
        "gap_marine_center": tally(lambda r: r["gshhg_center"] == "marine"),
        "gap_land_center": tally(lambda r: r["gshhg_center"] == "land"),
        "gap_inland_water_center": tally(lambda r: r["gshhg_center"] == "inland_water"),
        "gap_marine_without_coast_crossing": tally(
            lambda r: r["gshhg_center"] == "marine" and not r["footprint_crosses_shore"]
        ),
        "comparison_in_original_observed_noaa_water_frozen_sea": compare(
            state, original, match
        ),
        "pixel_table": pixels.name,
        "pixel_table_sha256": sha_file(pixels),
        "source_limits": "Footprints use nominal grid edges. ACSPO binary thermal fronts have no Xing warm/cold zone or side classification. Keep original records and uncertainties. Nominal product day is separate from highest-weight satellite measurement time.",
    }
    immutable(output / "receipt.json", json_bytes(report))
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--day", type=date.fromisoformat, default=date(2024, 9, 2))
    p.add_argument("--raw-root", type=Path, default=ROOT / "data/raw")
    p.add_argument("--acspo-root", type=Path, default=BASE)
    p.add_argument(
        "--output",
        type=Path,
        default=ROOT / "outputs/classroom-source-intake-20261202/acspo-front",
    )
    args = p.parse_args()
    r = audit(args.day, args.raw_root, args.acspo_root, args.output)
    print(
        json.dumps(
            {
                k: r[k]
                for k in (
                    "gap_all",
                    "gap_marine_center",
                    "comparison_in_original_observed_noaa_water_frozen_sea",
                )
            }
        )
    )
