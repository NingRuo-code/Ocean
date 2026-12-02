"""Prepare private regional environment products outside the already-audited demonstration quarter."""
import argparse
import base64
import hashlib
import io
import json
import os
import sys
import tempfile
import time
import zipfile
from functools import lru_cache
from pathlib import Path
from shutil import copyfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/scripts"))
from school_effort_history import encode, producer, publish

VERSION = "regional-environment-history-v1"
MASK_SHA = "b66bfeb0acfa5cc600a27dbcaccd876f0281cb1f4c2941449adb9ea8e075fda9"


@lru_cache(maxsize=1)
def study_mask(index_path=None):
    if sys.argv[0].endswith(".pyz"):
        with zipfile.ZipFile(sys.argv[0]) as package:
            mask = package.read("study-mask.bin")
    else:
        index = (index_path or ROOT / "frontend/prototype/data/regional/index.js").read_bytes()
        row = json.loads(index.removeprefix(b"window.OceanRegionalArchive=").strip().removesuffix(b";"))
        mask = base64.b64decode(row["ocean"], validate=True)
    if hashlib.sha256(mask).hexdigest() != MASK_SHA:
        raise ValueError("Frozen study mask differs")
    return mask


def regional_arrays(sst, front, day):
    import numpy as np
    import xarray as xr
    import export_prototype_data as exporter
    codes, lon, lat = exporter.load_window(front, (118, 18, 150, 45))
    with xr.open_dataset(sst, decode_times=False) as ds:
        if ds.attrs["time_coverage_start"][:8] != day.replace("-", "") or ds.analysed_sst.attrs["units"] != "kelvin":
            raise ValueError("Unexpected NOAA day or units")
        region = ds.sel(lon=slice(118, 150), lat=slice(18, 45)).isel(time=0)
        if (codes.shape != (540, 640) or not np.allclose(lon, region.lon.values, atol=.0001, rtol=0)
                or not np.allclose(lat, region.lat.values, atol=.0001, rtol=0)):
            raise ValueError("Source pixel positions differ")
        mask = np.frombuffer(study_mask(), dtype=np.uint8).reshape(108, 128)
        water = (region["mask"].values == 1) & mask.repeat(5, axis=0).repeat(5, axis=1).astype(bool)
        temp = region.analysed_sst.values - 273.15
    valid = water & np.isfinite(temp)
    def counts(active):
        return active.reshape(108, 5, 128, 5).sum(axis=(1, 3), dtype=np.uint8)
    center = np.full((108, 128), -32768, dtype="<i2")
    ok = valid[2::5, 2::5]
    center[ok] = np.rint(temp[2::5, 2::5][ok] * 100).astype("<i2")
    return {"water_pixels": counts(water), "sst_valid_pixels": counts(valid),
            "sst_center_centidegrees_c": center, "front_unknown_pixels": counts(water & (codes == exporter.NODATA_CODE)),
            "front_line_pixels": counts(water & np.isin(codes, exporter.LINE_CODES))}


def compute(raw, output, day, sources, previous=None):
    import numpy as np
    from datetime import date
    year = str(date.fromisoformat(day).year)
    compact = day.replace("-", "")
    files = {"sst": raw / "sst/noaa-ospo-night-originals" / year /
             (compact + "000000-OSPO-L4_GHRSST-SSTfnd-Geo_Polar_Blended_Night-GLOB-v02.0-fv01.0.nc"),
             "front": raw / "front" / year / ("front_location" + compact + ".nc")}
    identity = hashlib.sha256(encode(sources)).hexdigest()
    path = output / year / (day + "-" + identity + ".npz")
    if previous and previous["sources"] == sources and path.is_file():
        if hashlib.sha256(path.read_bytes()).hexdigest() != previous["sha256"]:
            raise ValueError("Checked output changed: " + day)
        return previous, False
    for name, file in files.items():
        with file.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != sources[name]:
                raise ValueError("Unmatched source: " + str(file))
    arrays = regional_arrays(files["sst"], files["front"], day)
    buf = io.BytesIO()
    np.savez_compressed(buf, **arrays)
    data = buf.getvalue()
    if path.exists() and path.read_bytes() != data:
        raise ValueError("Conflicting research product")
    if not path.exists():
        publish(path, data)
    water, unknown = arrays["water_pixels"], arrays["front_unknown_pixels"]
    return {"file": path.relative_to(output).as_posix(), "sha256": hashlib.sha256(data).hexdigest(),
            "sources": sources, "water_cells": int((water > 0).sum()),
            "sst_incomplete_water_cells": int((arrays["sst_valid_pixels"] < water).sum()),
            "front_incomplete_water_cells": int((unknown > 0).sum()),
            "front_observed_nondetection_cells": int(((water > 0) & (unknown == 0) & (arrays["front_line_pixels"] == 0)).sum())}, True


def run(lab, minutes, limit):
    output = lab / "outputs" / VERSION
    output.mkdir(parents=True, exist_ok=True)
    with producer(output):
        sources = {}
        for p in sorted((lab / "outputs/classroom-20261202/annual-raw-v1").glob("2024-??/checkpoint.json")):
            for key, row in json.loads(p.read_bytes())["jobs"].items():
                day, source = key.split(":")
                if source in ("sst", "front") and row["status"] == "verified" and not "2024-07-01" <= day <= "2024-09-30":
                    sources.setdefault(day, {})[source] = row["sha256"]
        for p in sorted((lab / "outputs/training-intake-2023").glob("2023-??/checkpoint.json")):
            for day, row in json.loads(p.read_bytes()).items():
                if day.startswith("2023-") and "sst" in row and "front" in row:
                    sources[day] = {source: row[source]["sha256"] for source in ("sst", "front")}
        state = output / "checked.json"
        records = json.loads(state.read_bytes()) if state.exists() else {}
        start = time.monotonic()
        added = 0
        for day, pins in sorted(sources.items()):
            if len(pins) != 2:
                continue
            row, new = compute(lab / "data/raw", output, day, pins, records.get(day))
            if new:
                records[day] = row
                publish(state, encode(records))
                added += 1
            if added >= limit or time.monotonic() - start >= minutes * 60:
                break
        print(json.dumps({"new_dates": added, "checked_dates": len(records), "job": os.getenv("SLURM_JOB_ID")}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--study-index", type=Path, help="Private frozen regional index used when building the kit")
    parser.add_argument("--lab", type=Path, default=Path.home() / "ocean-lab")
    parser.add_argument("--minutes", type=int, default=45)
    parser.add_argument("--limit", type=int, default=274)
    args = parser.parse_args()
    if args.bundle:
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "study-mask.bin").write_bytes(study_mask(args.study_index))
            for name in ("school_environment_history", "school_effort_history", "audit_desktop_demo_effort", "check_september_raw_cells"):
                copyfile(Path(__file__).with_name(name + ".py"), folder / (name + ".py"))
            copyfile(ROOT / "backend/scripts/export_prototype_data.py", folder / "export_prototype_data.py")
            with zipfile.ZipFile(args.bundle, "x") as archive:
                for path in sorted(folder.iterdir()):
                    content = path.read_text(encoding="utf8").encode() if path.suffix == ".py" else path.read_bytes()
                    archive.writestr(zipfile.ZipInfo(path.name), content, compress_type=zipfile.ZIP_DEFLATED)
                archive.writestr(zipfile.ZipInfo("__main__.py"), "from school_environment_history import main\nmain()\n")
        print(hashlib.sha256(args.bundle.read_bytes()).hexdigest())
        return
    if args.limit < 1 or args.minutes < 1:
        parser.error("Positive run limits required")
    os.umask(0o077)
    run(args.lab, args.minutes, args.limit)


if __name__ == "__main__":
    main()
