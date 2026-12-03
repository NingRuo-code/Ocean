"""Trace selected missing effort cells to their pinned original fleet rows on SothisAI."""
import csv
from collections import defaultdict
from decimal import Decimal
import hashlib
import json
from pathlib import Path


def audit(lab, priorities):
    targets = defaultdict(dict)
    for item in priorities["single_item_targets"]:
        if item["layer"] == "effort":
            targets[item["source_day"]][item["cell"]] = item["days"]
    results = []
    for day, cells in sorted(targets.items()):
        checkpoint = lab/"outputs/classroom-20261202/annual-raw-v1"/day[:7]/"checkpoint.json"
        source = json.loads(checkpoint.read_bytes())["jobs"][day+":gfw"]
        raw = lab/"data/raw/fishing-source/v3-zenodo-14982712"/f"fleet-daily-csvs-100-v3-{day}.csv"
        if source["status"] != "verified" or hashlib.sha256(raw.read_bytes()).hexdigest() != source["sha256"]:
            raise ValueError("Unverified school original on " + day)
        selected = {cell:[] for cell in cells}
        neighbors = {cell:{cell + 128*y + x for y in (-1,0,1) for x in (-1,0,1) if x or y} for cell in cells}
        nearby = set.union(*neighbors.values())
        presence = set()
        with raw.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                if row["date"] != day:
                    raise ValueError("Mixed UTC days")
                x, y = float(row["cell_ll_lon"]), float(row["cell_ll_lat"])
                if not (118 <= x < 150 and 18 <= y < 45):
                    continue
                grid = ((round(y*100)-1800)//25)*128 + (round(x*100)-11800)//25
                if grid in selected:
                    selected[grid].append((row["cell_ll_lon"],row["cell_ll_lat"],row["flag"],row["geartype"],
                                           Decimal(row["hours"]),Decimal(row["fishing_hours"])))
                if grid in nearby and float(row["hours"]) > 0:
                    presence.add(grid)
        for cell, rows in selected.items():
            if len({r[:4] for r in rows}) != len(rows) or any(not 0 <= r[5] <= r[4] for r in rows):
                raise ValueError("Duplicate or invalid targeted native row")
            vessel_hours = sum(r[4] for r in rows)
            results.append(dict(day=day, cell=cell, affected_dates=cells[cell], source_sha256=source["sha256"],
                                native_rows=len(rows), vessel_hours=float(vessel_hours) if rows else None,
                                observed_hours=float(sum(r[5] for r in rows)) if vessel_hours > 0 else None,
                                neighboring_cells_with_presence=len(neighbors[cell] & presence)))
    return dict(source_dates=len(targets), cell_days=len(results), affected_dates=len({d for r in results for d in r["affected_dates"]}),
                newly_observed=sum(r["observed_hours"] is not None for r in results), entries=results)


if __name__ == "__main__":
    import argparse
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("priorities",type=Path)
    cli.add_argument("output",type=Path)
    cli.add_argument("--lab",type=Path,default=Path.home()/"ocean-lab")
    args=cli.parse_args()
    receipt=audit(args.lab,json.loads(args.priorities.read_bytes()))
    data=(json.dumps(receipt,sort_keys=True,indent=2)+"\n").encode()
    if args.output.exists():
        if args.output.read_bytes()!=data: raise ValueError("Earlier receipt differs")
    else:
        from tempfile import NamedTemporaryFile
        import os
        with NamedTemporaryFile(dir=args.output.parent,delete=False) as f:
            temp=Path(f.name)
            f.write(data)
        try: os.link(temp,args.output)
        finally: temp.unlink()
    print(receipt["source_dates"],receipt["cell_days"],receipt["affected_dates"],receipt["newly_observed"])
