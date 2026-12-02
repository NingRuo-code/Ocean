"""Acquire checked NOAA ACSPO L3S-LEO slices, preserving the exact requested daily grid."""

import argparse
import hashlib
import io
import json
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import quote

import numpy as np
import requests
import xarray as xr
from classroom_source_inventory import member_lock, sha_file
from freeze_classroom_july import immutable, json_bytes
from monthly_selection import ROOT
from regional_archive import atomic_write

SERVICES = (
    "https://oceanwatch.pifsc.noaa.gov/erddap/griddap/ACSPO_LEO_L3S",
    "https://coastwatch.noaa.gov/erddap/griddap/noaacwLEOACSPOSSTL3SCDaily",
    "https://cwcgom.aoml.noaa.gov/erddap/griddap/noaacwLEOACSPOSSTL3SCDaily",
)
FIELDS = (
    "sst_front_position",
    "quality_level",
    "sst_count",
    "l2p_flags",
    "l3s_flags",
    "sst_dtime",
    "measurement_dtime",
)
BASE = ROOT / "data/raw/front-acspo/2024"


def query(day, bounds):
    x0, y0, x1, y1 = bounds
    section = f"[({day}T12:00:00Z)][({y1 - 0.01:.2f}):1:({y0 + 0.01:.2f})][({x0 + 0.01:.2f}):1:({x1 - 0.01:.2f})]"
    return quote(",".join(k + section for k in FIELDS), safe=",():-")


def identity(data, day, bounds):
    if not data.startswith((b"CDF", b"\x89HDF")):
        raise ValueError("Response is not NetCDF")
    x0, y0, x1, y1 = bounds
    with xr.open_dataset(io.BytesIO(data), decode_cf=False) as ds:
        if (
            ds.attrs["id"] != "L3S_LEO_DY-STAR-v2.81"
            or "free and open" not in ds.attrs["license"]
        ):
            raise ValueError("Unrecognized product or use terms")
        if (
            not set(FIELDS) <= set(ds.data_vars)
            or ds.time.size != 1
            or "1970-01-01" not in ds.time.attrs["units"]
        ):
            raise ValueError("Missing data variables or time axis")
        dt = datetime.fromtimestamp(float(ds.time.values[0]), timezone.utc)
        if dt.isoformat() != f"{day}T12:00:00+00:00":
            raise ValueError("No exact date in provider response")
        lon = np.arange(round((x1 - x0) * 50)) * 0.02 + x0 + 0.01
        lat = y1 - 0.01 - np.arange(round((y1 - y0) * 50)) * 0.02
        if not np.allclose(lon, ds.longitude, rtol=0, atol=0.00003) or not np.allclose(
            lat, ds.latitude, rtol=0, atol=0.00003
        ):
            raise ValueError(
                "Returned grid does not exactly cover the requested centres"
            )
        if (
            int(ds.sst_front_position.attrs["_FillValue"]) != -128
            or ds.sst_front_position.attrs["valid_max"] != 1
            or "best_quality" not in ds.quality_level.attrs["flag_meanings"]
            or ds.sst_dtime.attrs["units"] != "seconds"
        ):
            raise ValueError("Unexpected product flags")
        return {
            "product": ds.attrs["id"],
            "shape": [int(ds.latitude.size), int(ds.longitude.size)],
            "time": dt.isoformat(),
            "license": ds.attrs["license"],
            "attribution": "GHRSST and NOAA/NESDIS/STAR; NOAA CoastWatch/OceanWatch",
            "doi": "10.5067/GHLDY-3S281",
            "fields": list(FIELDS),
        }


def fetch(day, bounds, root, seconds):
    tag = "-".join(f"{b:g}" for b in bounds)
    path = root / str(day) / f"acspo-{tag}.nc"
    meta = path.with_suffix(".json")
    pending = path.with_suffix(".pending")
    with member_lock(path.with_suffix(".lock")):
        if path.is_file() and not meta.is_file() and pending.is_file():
            staged = json.loads(pending.read_bytes())
            if sha_file(path) != staged["sha256"] or staged["bounds"] != bounds:
                raise ValueError("Interrupted receipt does not match the saved slice")
            identity(path.read_bytes(), day, bounds)
            immutable(meta, json_bytes(staged))
        if meta.is_file():
            source = json.loads(meta.read_bytes())
            if sha_file(path) != source["sha256"]:
                raise ValueError("Registered slice changed")
            identity(path.read_bytes(), day, bounds)
            pending.unlink(missing_ok=True)
            return source
        errors = []
        for svc in SERVICES:
            url = svc + ".nc?" + query(day, bounds)
            try:
                with requests.get(url, timeout=(8, seconds), stream=True) as resp:
                    resp.raise_for_status()
                    buf = io.BytesIO()
                    for chunk in resp.iter_content(262144):
                        buf.write(chunk)
                        if buf.tell() > 75_000_000:
                            raise ValueError("Unexpectedly large slice")
                data = buf.getvalue()
                proof = identity(data, day, bounds)
            except (requests.RequestException, ValueError, KeyError, OSError) as exc:
                errors.append([svc, str(exc).split("?")[0][:180]])
                continue
            proof.update(
                url=url,
                bounds=bounds,
                bytes=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
            )
            atomic_write(pending, json_bytes(proof))
            immutable(path, data)
            immutable(meta, json_bytes(proof))
            pending.unlink(missing_ok=True)
            return proof
        raise RuntimeError(f"No verified NOAA HTTP slice: {errors}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--day", type=date.fromisoformat, default=date(2024, 9, 2))
    p.add_argument("--bounds", nargs=4, type=float)
    p.add_argument("--root", type=Path, default=BASE)
    p.add_argument("--timeout", type=float, default=40)
    args = p.parse_args()
    tiles = (
        [args.bounds]
        if args.bounds
        else [[118, 18 + 4.5 * i, 150, 18 + 4.5 * (i + 1)] for i in range(6)]
    )
    for bounds in tiles:
        if not (
            118 <= bounds[0] < bounds[2] <= 150 and 18 <= bounds[1] < bounds[3] <= 45
        ):
            p.error("choose a rectangle inside the R7 geographic window")
        result = fetch(args.day, bounds, args.root, args.timeout)
        print(
            json.dumps({k: result[k] for k in ("bounds", "shape", "sha256")}),
            flush=True,
        )
