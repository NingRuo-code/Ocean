"""Export daily fishing effort for August–September and 2 September's environment.

Run with the project Python environment. The raw front, NOAA OSPO nighttime SST,
and GFW daily files named below are independent of the sealed September forecast.
"""

import argparse
import csv
import hashlib
import json
import math
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import xarray as xr

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/scripts"))
import export_prototype_data as exporter

DAY = "2024-09-02"
BBOX = (116, 22, 128, 34)
OUT = ROOT / "outputs/desktop-demo-20261208/layers"
FRONT_FILE = Path("front/2024/front_location20240902.nc")
NOAA_FILE = Path("sst/noaa-ospo-night-originals/2024") / (
    "20240902000000-OSPO-L4_GHRSST-SSTfnd-Geo_Polar_Blended_Night-GLOB-v02.0-fv01.0.nc"
)
NOAA_URL = "https://coastwatch.noaa.gov/data/pub0012/coastwatch/sst_blended/sst5km/night/ghrsst_ospo/2024/"
NOAA_SHA256 = "85bb6596b0a28aed415b3ce3f40012b9f891645d045b9d25ed2d6a6cfab491ab"
CASES = {
    "comparison": {
        "center": [119.125, 24.875],
        "cell": 3331,
        "cell_center": [118.875, 24.625],
    },
    "main": {"center": [124.0, 30.0], "cell": 6168, "cell_center": [124.125, 30.125]},
}


def verified_file(path, expected_hash):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != expected_hash:
        raise ValueError(f"Source differs from the registered original: {path}")
    return {"file": path.name, "bytes": path.stat().st_size, "sha256": expected_hash}


def fishing_layer(path, day, source, raw_info, bbox=BBOX):
    by_cell = defaultdict(lambda: [Decimal(0), Decimal(0)])
    selected_rows = 0
    with path.open(encoding="utf-8", newline="") as stream:
        rows = csv.reader(stream)
        header = next(rows)
        day_i, lon_i, lat_i, vessel_i, effort_i = map(
            header.index,
            ("date", "cell_ll_lon", "cell_ll_lat", "hours", "fishing_hours"),
        )
        for row in rows:
            if row[day_i] != day:
                raise ValueError("GFW row belongs to a different UTC day")
            lon, lat = float(row[lon_i]), float(row[lat_i])
            if bbox[0] <= lon < bbox[2] and bbox[1] <= lat < bbox[3]:
                # GFW identifies 0.01-degree cells by their lower-left corners.
                col, line = round(lon * 100) // 25, round(lat * 100) // 25
                sums = by_cell[col, line]
                sums[0] += Decimal(row[vessel_i])
                sums[1] += Decimal(row[effort_i])
                selected_rows += 1
    cells = [
        {"lon": col / 4 + 0.125, "lat": line / 4 + 0.125, "hours": float(effort)}
        for (col, line), (vessel_hours, effort) in sorted(by_cell.items())
        if vessel_hours > 0
    ]
    return {
        "date": day,
        "version": source["version"],
        "bbox": bbox,
        "spatial_resolution_deg": 0.25,
        "source": source,
        "source_sha256": raw_info["sha256"],
        "cell_count": len(cells),
        "total_hours": round(math.fsum(c["hours"] for c in cells), 4),
        "cells": cells,
        "coverage": {
            "source_resolution_deg": 0.01,
            "source_rows_in_window": selected_rows,
            "supported_grid_cells": len(cells),
            "recorded_zero_cells": sum(c["hours"] == 0 for c in cells),
            "rule": "A cell is supported if its summed vessel-presence hours are positive. "
            "A supported zero is a recorded zero; other cells are unknown. "
            "The export bbox describes the display window.",
        },
    }


def export_effort_day(job):
    raw, stage, member, source = job
    day = member["utc_day"]
    path = raw / Path(member["path"]).relative_to("data/raw")
    info = verified_file(path, member["sha256"])
    layer = fishing_layer(path, day, source, info)
    data = (compact(layer) + "\n").encode()
    output = stage / "effort" / f"{day}.json"
    output.write_bytes(data)
    return day, {
        **info,
        "member_crc32": member["crc32"],
        "source_rows_in_window": layer["coverage"]["source_rows_in_window"],
        "supported_grid_cells": layer["cell_count"],
        "recorded_zero_cells": layer["coverage"]["recorded_zero_cells"],
        "total_hours": layer["total_hours"],
        "output_sha256": hashlib.sha256(data).hexdigest(),
    }


def temperature_layer(path, day=DAY, bbox=BBOX):
    # The provider's NetCDF stores kelvin. The display exporter bins degrees Celsius.
    with xr.open_dataset(path) as dataset:
        if (
            dataset.attrs["id"] != "Geo_Polar_Blended_Night-OSPO-L4-GLOB-v1.0"
            or str(dataset.time.values[0])[:10] != day
            or dataset.analysed_sst.attrs["units"].lower() != "kelvin"
        ):
            raise ValueError("Unexpected NOAA product, date or temperature unit")
        window = dataset.isel(time=0).sel(
            lon=slice(bbox[0], bbox[2]), lat=slice(bbox[1], bbox[3])
        )
        lon, lat = window.lon.values, window.lat.values
        values = np.where(
            window["mask"].values == 1, window.analysed_sst.values - 273.15, np.nan
        )
        sst = exporter.build_sst_payload(day, values, lon, lat, source_file=path.name)
        metadata = {
            "url": NOAA_URL + path.name,
            "product": dataset.attrs["id"],
            "license": dataset.attrs["license"],
            "analysis_utc": str(dataset.time.values[0]),
            "coverage_start": dataset.attrs["time_coverage_start"],
            "coverage_end": dataset.attrs["time_coverage_end"],
            "created": dataset.attrs["date_created"],
            "unit_conversion": "Decoded analysed_sst in kelvin minus 273.15; water mask == 1.",
            "display_bin_degC": sst["bin_c"],
        }
    return sst, values, lon, lat, metadata


def circle_cells(lon, lat, center):
    lon0, lat0 = np.radians(center)
    x, y = np.radians(np.meshgrid(lon, lat))
    haversine = (
        np.sin((y - lat0) / 2) ** 2
        + np.cos(y) * np.cos(lat0) * np.sin((x - lon0) / 2) ** 2
    )
    return 2 * 6371 * np.arcsin(np.sqrt(haversine)) <= 50


def build(raw, output, workers):
    gfw_manifest = json.loads(
        (ROOT / "docs/reports/september-selection/sources.json").read_bytes()
    )
    members = {m["utc_day"]: m for m in gfw_manifest["members"]}
    effort_days = [
        (date(2024, 8, 1) + timedelta(days=i)).isoformat() for i in range(61)
    ]
    effort_source = {
        "name": "Global Fishing Watch",
        "product": gfw_manifest["product"],
        "dataset": gfw_manifest["archive"],
        "version": gfw_manifest["version"],
        "unit": "fishing_hours",
        "url": gfw_manifest["record_url"],
        "license": "CC BY-NC 4.0",
        "attribution": "Global Fishing Watch, Global AIS-based Apparent Fishing Effort Dataset, v3.0.0",
    }
    front_info = verified_file(
        raw / FRONT_FILE,
        "8c978cfa669bd89020de17cd8e09a0cf05f206f84a95ff0ba02735d39356b48d",
    )
    sst_info = verified_file(raw / NOAA_FILE, NOAA_SHA256)

    codes, lon, lat = exporter.load_window(raw / FRONT_FILE, BBOX)
    front = exporter.build_day_payload(
        DAY,
        codes,
        lon,
        lat,
        source_file=FRONT_FILE.name,
        tolerance_km=6.0,
        min_length_km=20.0,
    )
    sst, temperatures, sst_lon, sst_lat, sst_metadata = temperature_layer(
        raw / NOAA_FILE
    )
    if not (
        len(lon) == len(lat) == 240
        and np.allclose(lon, sst_lon)
        and np.allclose(lat, sst_lat)
    ):
        raise ValueError(
            "The two 0.05-degree fields do not match the demonstration window"
        )
    front["has_sst"] = True
    front["product"] = exporter.PRODUCT
    cases = {}
    for area, case in CASES.items():
        mask = circle_cells(lon, lat, case["center"])
        center_lon, center_lat = case["cell_center"]
        col, row = (
            int(np.argmin(abs(lon - center_lon))),
            int(np.argmin(abs(lat - center_lat))),
        )
        water = mask & np.isfinite(temperatures)
        cases[area] = {
            **case,
            "radius_km": 50,
            "environment_grid_centers_in_circle": int(mask.sum()),
            "front_valid_cells": int((mask & (codes != exporter.NODATA_CODE)).sum()),
            "front_line_cells": int((mask & np.isin(codes, exporter.LINE_CODES)).sum()),
            "sst_valid_water_cells": int(water.sum()),
            "sst_range_c": [
                round(float(temperatures[water].min()), 2),
                round(float(temperatures[water].max()), 2),
            ],
            "nearest_sst_c": round(float(temperatures[row, col]), 2),
            "nearest_front_code": int(codes[row, col]),
        }
    with TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp) / "layers"
        for directory, variable, product in (
            ("day", "OF_DATA_DAYS", front),
            ("sst", "OF_DATA_SST", sst),
        ):
            assignment = f"window.{variable}"
            js = f'{assignment} = {assignment} || {{}};\n{assignment}["{DAY}"] = {compact(product)};\n'
            source = product["product"]["citation"]
            exporter.write_js(stage / directory / f"{DAY}.js", js, source=source)
        (stage / "effort").mkdir()
        jobs = [(raw, stage, members[day], effort_source) for day in effort_days]
        with ProcessPoolExecutor(max_workers=workers) as pool:
            daily_effort = dict(pool.map(export_effort_day, jobs))
        effort = json.loads((stage / "effort" / f"{DAY}.json").read_bytes())
        for case in cases.values():
            observed = next(
                c
                for c in effort["cells"]
                if [c["lon"], c["lat"]] == case["cell_center"]
            )
            case["recorded_fishing_hours"] = observed["hours"]
        files = {
            file.relative_to(stage).as_posix(): hashlib.sha256(
                file.read_bytes()
            ).hexdigest()
            for file in sorted(stage.glob("*/*"))
        }
        evidence = {
            "date": DAY,
            "bbox": BBOX,
            "use": "Historical display and retrospective verification",
            "front": {
                **front_info,
                "record": exporter.PRODUCT["url"],
                "license": exporter.PRODUCT["license"],
                "archive": "front_location.zip",
                "member": "front_location/" + FRONT_FILE.name,
                "member_crc32": "6952b442",
                "central_directory_sha256": gfw_manifest["front_archive"][
                    "directory_sha256"
                ],
                "quality": front["quality"],
            },
            "sst": {**sst_info, **sst_metadata, "stats": sst["stats"]},
            "effort": {
                "source": effort_source,
                "archive_url": gfw_manifest["archive_url"],
                "support_rule": effort["coverage"]["rule"],
                "days": daily_effort,
            },
            "cases": cases,
            "files": files,
        }
        (stage / "provenance.json").write_bytes(
            (
                json.dumps(evidence, ensure_ascii=False, indent=2, allow_nan=False)
                + "\n"
            ).encode()
        )
        if not output.exists():
            try:
                stage.rename(output)
                return evidence
            except OSError:
                if not output.is_dir():
                    raise
        expected = {*files, "provenance.json"}
        existing = {
            p.relative_to(output).as_posix() for p in output.rglob("*") if p.is_file()
        }
        if existing != expected:
            raise ValueError(
                "Existing export has a different file list; choose a new output directory"
            )
        for path in expected:
            if (output / path).read_bytes() != (stage / path).read_bytes():
                raise ValueError(
                    f"Existing export differs at {path}; choose a new output directory"
                )
    return evidence


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-root", type=Path, default=ROOT / "data/raw")
    parser.add_argument("--output", type=Path, default=OUT)
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("--workers must be positive")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    print(compact(build(args.raw_root, args.output, args.workers)["cases"]))
