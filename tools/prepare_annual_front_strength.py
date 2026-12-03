"""Verify the Xing V1 annual archive, crop native codes and derive independent query controls."""
import argparse
import hashlib
import io
import json
from datetime import date, timedelta
from pathlib import Path
from zipfile import ZipFile

import h5py
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "docs/reports/ocean-public-retrospective-front-2024-08.json"
MD5 = "112dff8eda6e1ad114c9573f4dd28ef0"
YEAR = [date(2024, 1, 1) + timedelta(days=i) for i in range(366)]
CONTROLS = [(124,30,20), (124,30,50), (119.125,24.875,50), (118.125,40.125,10),
            (149.975,44.975,100), (124.025,30.025,30)]


def source_axes(src):
    axes = []
    for key, origin, count in (("lon",118,640), ("lat",18,540)):
        a = src[key][:]
        i = int(np.searchsorted(a, origin))
        sub = a[i:i+count]
        if not np.allclose(sub, origin+.025+np.arange(count)*.05, atol=2e-5, rtol=0):
            raise ValueError("Unexpected source coordinates for "+key)
        axes.append((slice(i,i+count), sub.astype(float)))
    return axes


def circle_masks(xs, ys):
    lon, lat = np.meshgrid(np.radians(xs),np.radians(ys))
    masks = []
    for x,y,radius in CONTROLS:
        x, y = np.radians([x,y])
        h = np.sin((lat-y)/2)**2 + np.cos(y)*np.cos(lat)*np.sin((lon-x)/2)**2
        masks.append(np.where(2*6371*np.arcsin(np.sqrt(h)) <= radius))
    return masks


def write_json(path, data):
    path.write_text(json.dumps(data, allow_nan=False, sort_keys=True, separators=(",",":"))+"\n", encoding="utf8")


def prepare(archive, output):
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "md5").hexdigest() != MD5:
            raise ValueError("Publisher archive digest differs")
    ref = json.loads(REFERENCE.read_bytes())
    provenance = {k:ref[k] for k in ("source","source_version","source_publication_date","license","attribution",
                                      "unit","mode","time_verified","strict_issuance_eligible")}
    provenance.update(archive_md5=MD5, aggregation="mean_of_valid_native_centers_in_region")
    index = {"days":{}, "provenance":provenance}
    controls = {"areas":CONTROLS, "days":{}}
    output.mkdir(parents=True,exist_ok=True)
    masks = None
    with ZipFile(archive) as src:
        expected = [f"front_intensity_{day:%Y%m%d}.nc" for day in YEAR]
        if sorted(src.namelist()) != expected:
            raise ValueError("Annual archive must contain one original per calendar day")
        for day, name in zip(YEAR, expected):
            raw = src.read(name)
            digest = hashlib.sha256(raw).hexdigest()
            iso = day.isoformat()
            with h5py.File(io.BytesIO(raw)) as nc:
                field = nc["frontal_intensity"]
                if (field.shape != (3600,7200,1) or field.dtype != np.int8 or
                    field.attrs["units"] != b"circC/100km" or field.attrs["missing_value"] != b"-128" or
                    b"10.^((double(frontal_intensity)+100)/100)-1" not in field.attrs["frontal intensity"] or
                    nc["time"][0] != day.toordinal()+366):
                    raise ValueError("Unexpected field encoding or source day on "+iso)
                (sx,xs),(sy,ys) = source_axes(nc)
                if masks is None:
                    index.update(longitude=xs.tolist(), latitude=ys.tolist())
                    masks = circle_masks(xs,ys)
                elif not (np.array_equal(index["longitude"],xs) and np.array_equal(index["latitude"],ys)):
                    raise ValueError("Native grid changed on "+iso)
                grid = field[sy,sx,0]
                if np.any((grid < -100) & (grid != -128)):
                    raise ValueError("Unexpected negative intensity on "+iso)
                checks = []
                for mask in masks:
                    v = grid[mask]
                    vals = 10.**((v[v != -128].astype(float)+100)/100)-1
                    checks.append([len(v),len(vals),round(float(np.mean(vals)),8) if len(vals) else None])
                if iso in ref["days"]:
                    old = ref["days"][iso]
                    if digest != old["sha256"] or checks[0] != [old["pixel_count"],old["valid_pixel_count"],round(old["mean"],8)]:
                        raise ValueError("Previously published circle disagrees on "+iso)
                (output/(iso+".bin")).write_bytes(grid.tobytes())
                controls["days"][iso] = checks
                index["days"][iso] = digest
    write_json(output/"index.json",index)
    write_json(output/"controls.json",controls)


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive",type=Path)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    prepare(args.archive,args.output)
