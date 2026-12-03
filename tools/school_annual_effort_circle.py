"""Summarize the fixed 20 km circle from the verified native daily fleet archives."""
import argparse
import calendar
import csv
import hashlib
import io
import json
import math
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile
import os

def day_summary(task):
    day, raw_dir, expected, fractions = task
    path = raw_dir / ("fleet-daily-csvs-100-v3-" + day + ".csv")
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
        if digest.hexdigest() != expected:
            raise ValueError("Unexpected original on " + day)
        stream.seek(0)
        records = csv.reader(io.TextIOWrapper(stream,encoding="utf-8-sig",newline=""))
        header = next(records)
        daycol,xcol,ycol,flag,gear,present,effort = [header.index(k) for k in
            ("date","cell_ll_lon","cell_ll_lat","flag","geartype","hours","fishing_hours")]
        cells, identities = {}, set()
        for row in records:
            if row[daycol] != day:
                raise ValueError("Mixed source dates on " + day)
            y = float(row[ycol])
            if not 29.7 <= y <= 30.3:
                continue
            key = (float(row[xcol]), y)
            if key not in fractions:
                continue
            identity = (key, row[flag], row[gear])
            hours = float(row[effort])
            if identity in identities or not 0 <= hours <= float(row[present]):
                raise ValueError("Invalid native record on " + day)
            identities.add(identity)
            cells.setdefault(key, []).append(hours)
    sums = {k:math.fsum(v) for k,v in cells.items()}
    return dict(date=day, source_sha256=expected, observed_cells=len(cells),
                zero_record_cells=sum(v == 0 for v in sums.values()), absent_cells=len(fractions)-len(cells),
                reported_hours=round(math.fsum(v*fractions[k] for k,v in sums.items()),8) if cells else None)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("weights", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--lab", type=Path, default=Path.home()/"ocean-lab")
    cli.add_argument("--workers", type=int, default=1)
    cli.add_argument("--month", type=int, choices=range(1,13))
    args = cli.parse_args()
    fractions = {(x,y):v for x,y,v in json.loads(args.weights.read_bytes())}
    if len(fractions) != 1252 or not all(0 < v <= 1.00000001 for v in fractions.values()):
        raise ValueError("Unexpected native geometry")
    raw = args.lab/"data/raw/fishing-source/v3-zenodo-14982712"
    tasks = []
    for month in ([args.month] if args.month else range(1,13)):
        month_id = "2024-%02d" % month
        checkpoint = json.loads((args.lab/"outputs/classroom-20261202/annual-raw-v1"/month_id/"checkpoint.json").read_bytes())
        for daynum in range(1,calendar.monthrange(2024,month)[1]+1):
            day = date(2024,month,daynum).isoformat()
            gfw = checkpoint["jobs"][day+":gfw"]
            if gfw["status"] != "verified":
                raise ValueError("Unverified original on " + day)
            tasks.append((day,raw,gfw["sha256"],fractions))
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        days = list(pool.map(day_summary,tasks))
    payload = dict(geometry={"center":[124,30],"radius_km":20}, allocation="overlap_uniform",
                   weights_sha256=hashlib.sha256(args.weights.read_bytes()).hexdigest(), days=days)
    encoded = (json.dumps(payload, sort_keys=True, separators=(",",":"))+"\n").encode()
    if args.output.exists():
        if args.output.read_bytes() != encoded:
            raise ValueError("Different existing result")
    else:
        with NamedTemporaryFile(dir=args.output.parent,delete=False) as tmp:
            tmp.write(encoded)
        try:
            os.link(tmp.name,args.output)
        finally:
            os.unlink(tmp.name)
    print(len(days), hashlib.sha256(encoded).hexdigest())


if __name__ == "__main__":
    main()
