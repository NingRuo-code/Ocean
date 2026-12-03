"""Independently read the 2023 originals and their regional training products on SothisAI."""
import argparse
import hashlib
import json
import math
import os
import tempfile
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import numpy as np


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_product(directory, row):
    path = (directory/row["file"]).resolve()
    if not path.is_relative_to(directory.resolve()) or digest(path) != row["sha256"]:
        raise ValueError("Regional product digest differs: " + row["file"])
    return path


def audit(lab):
    outputs = lab/"outputs"
    raw = lab/"data/raw"
    effort = outputs/"regional-observed-effort-v1"
    scene = outputs/"regional-environment-history-v1"
    records = [json.loads((folder/"checked.json").read_bytes()) for folder in (effort,scene)]
    rows = {}
    for month in range(1,13):
        checkpoint = outputs/"training-intake-2023"/f"2023-{month:02}"/"checkpoint.json"
        for day, row in json.loads(checkpoint.read_bytes()).items():
            if day[:7] != f"2023-{month:02}" or day in rows:
                raise ValueError("Conflicting source date " + day)
            rows[day] = row
    expected = [(date(2023,1,1)+timedelta(days=i)).isoformat() for i in range(365)]
    if sorted(rows) != expected:
        raise ValueError("Incomplete training calendar")
    totals = Counter()
    days = {}
    for day in expected:
        compact = day.replace("-","")
        paths = {"gfw":raw/"fishing-source/v3-zenodo-14982712"/f"fleet-daily-csvs-100-v3-{day}.csv",
                 "front":raw/"front/2023"/f"front_location{compact}.nc",
                 "sst":raw/"sst/noaa-ospo-night-originals/2023"/
                       (compact+"000000-OSPO-L4_GHRSST-SSTfnd-Geo_Polar_Blended_Night-GLOB-v02.0-fv01.0.nc")}
        originals = {k:digest(path) for k,path in paths.items()}
        if originals != {k:v["sha256"] for k,v in rows[day].items()}:
            raise ValueError("Original mismatch on "+day)
        for k,path in paths.items():
            totals[k+"_bytes"] += path.stat().st_size
        ob, env = (index[day] for index in records)
        point = json.loads(check_product(effort,ob).read_bytes())
        cells = point["cells"]
        zeros = sum(hours == 0 for _,_,hours in cells)
        if (ob["source_sha256"] != originals["gfw"] or point["source_sha256"] != originals["gfw"]
                or point["date"] != day or point["columns"] != ["cell","vessel_hours","fishing_hours"]
                or len(cells) != len({c for c,_,_ in cells}) or len(cells) != ob["observed_cells"]
                or zeros != ob["observed_zero"] or any(not (0 <= c < 13824 and math.isfinite(v) and
                math.isfinite(h) and v > 0 and 0 <= h <= v+.001) for c,v,h in cells)):
            raise ValueError("Effort provenance or measurement mismatch on "+day)
        if env["sources"] != {k:originals[k] for k in ("sst","front")}:
            raise ValueError("Environmental provenance mismatch on "+day)
        with np.load(check_product(scene,env),allow_pickle=False) as field:
            water, valid, missing, line, temp = (field[k].astype("i4") for k in
                ("water_pixels","sst_valid_pixels","front_unknown_pixels","front_line_pixels","sst_center_centidegrees_c"))
            if (any(x.shape != (108,128) for x in (water,valid,missing,line,temp))
                    or np.any((water < 0) | (water > 25) | (valid < 0) | (valid > water))
                    or np.any((missing < 0) | (line < 0) | (line+missing > water))
                    or np.any((water == 0) & (temp != -32768))):
                raise ValueError("Environmental grid mismatch on "+day)
        days[day] = {"sources":originals,"observed_effort":ob["sha256"],"environment":env["sha256"],
                     "observed_cells":len(cells),"observed_zero":zeros}
        totals["observed_cell_days"] += len(cells)
        totals["observed_zero_cell_days"] += zeros
        if day.endswith("-01"):
            print(day,flush=True)
    return {"scope":"private 2023 regional training inputs","days":days,"counts":dict(totals),
            "verified_originals":3*len(days),"verified_regional_files":2*len(days)}


if __name__ == "__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--lab",type=Path,default=Path.home()/"ocean-lab")
    cli.add_argument("--output",type=Path,required=True)
    args=cli.parse_args()
    data=json.dumps(audit(args.lab),sort_keys=True,indent=2).encode()+b"\n"
    with tempfile.TemporaryDirectory(dir=args.output.parent) as temp:
        out=Path(temp)/"verified.json"
        out.write_bytes(data)
        if args.output.exists():
            if args.output.read_bytes()!=data:
                raise ValueError("Preserve the earlier verified receipt")
        else:
            os.link(out,args.output)
    print(len(data),hashlib.sha256(data).hexdigest(),flush=True)
