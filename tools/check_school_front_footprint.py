"""Read the two original 5×5 pixel windows for the 3459 recommendation on requested dates."""
import argparse
from datetime import date
import hashlib
import json
from pathlib import Path

import h5py
import numpy as np


def verify(path, expected):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != expected:
        raise ValueError("Source digest differs for " + path.name)


def examine(raw, day, sources):
    compact = day.replace("-", "")
    year = str(date.fromisoformat(day).year)
    front = raw / "front" / year / ("front_location" + compact + ".nc")
    sst = raw / "sst/noaa-ospo-night-originals" / year / (
        compact + "000000-OSPO-L4_GHRSST-SSTfnd-Geo_Polar_Blended_Night-GLOB-v02.0-fv01.0.nc")
    verify(front, sources["front"])
    verify(sst, sources["sst"])
    cell = 3459
    lon = 118 + (cell % 128) * 0.25
    lat = 18 + (cell // 128) * 0.25
    with h5py.File(front, "r") as f, h5py.File(sst, "r") as t:
        start = t.attrs["time_coverage_start"]
        if isinstance(start, bytes):
            start = start.decode("ascii")
        if start[:8] != compact:
            raise ValueError("Unexpected NOAA time")
        if ([list(d.keys()) for d in f["front"].dims] != [["lat"], ["lon"], ["time"]]
                or [list(d.keys()) for d in t["mask"].dims] != [["time"], ["lat"], ["lon"]]):
            raise ValueError("Unexpected NetCDF dimension order")
        slices, axes = [], []
        for name, lower in (("lat", lat), ("lon", lon)):
            native = f[name][:]
            loc = np.flatnonzero((native >= lower) & (native < lower + 0.25))
            if len(loc) != 5 or not np.all(np.diff(loc) == 1):
                raise ValueError("Unexpected original grid")
            section = slice(int(loc[0]), int(loc[-1])+1)
            if not np.allclose(native[section], t[name][section], atol=.0001, rtol=0):
                raise ValueError("Source coordinates differ")
            axes.append(native[section])
            slices.append(section)
        yslice, xslice = slices
        sub = f["front"][yslice, xslice, 0]
        mask = t["mask"][0, yslice, xslice]
        if sub.shape != (5, 5) or mask.shape != (5, 5):
            raise ValueError("Native source grid mismatch")
        gap = (mask == 1) & (sub == -128)
        ys, xs = axes
        coords = [[round(float(xs[x]), 3), round(float(ys[y]), 3)] for y,x in zip(*np.nonzero(gap))]
        return dict(water=int((mask == 1).sum()), unknown_coordinates=coords, sources=sources)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--raw", type=Path, default=Path.home() / "ocean-lab/data/raw")
    args = parser.parse_args()
    inputs = json.loads(args.request.read_bytes())
    rows = {day: examine(args.raw, day, sources) for day, sources in sorted(inputs.items())}
    result = (json.dumps(dict(cell=3459, days=rows), sort_keys=True, indent=2) + "\n").encode()
    if args.output.exists():
        if args.output.read_bytes() != result:
            raise ValueError("Prior receipt differs")
    else:
        import os
        import tempfile
        with tempfile.TemporaryDirectory(dir=args.output.parent) as folder:
            tmp = Path(folder) / "review.json"
            tmp.write_bytes(result)
            os.link(tmp, args.output)
    print(len(rows), len(result), hashlib.sha256(result).hexdigest())
