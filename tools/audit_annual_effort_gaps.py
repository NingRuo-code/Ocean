"""Check native UTC fleet records for missing annual recommendation histories."""
import argparse
import io
import json
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

from build_public_region import ROOT, checked
from classroom_source_inventory import annual_members, locations, zip_item
from fetch_august_archive_members import member_bytes, publish
from verify_august_archive_members import load_catalog


def run(priorities, products, output, fetch):
    targets = defaultdict(set)
    for entry in priorities["days"].values():
        for layer, when, cell in entry["missing"]:
            if layer == "effort":
                targets[when].add(cell)
    output.mkdir(exist_ok=True, parents=True)
    archive = load_catalog()["sources"]["gfw"]
    members = annual_members("gfw", archive)
    def audit_one(day):
        cells = targets[day]
        dest = output / (day+".json")
        product = json.loads((products/(day+".json")).read_bytes())
        if product["date"] != day or product["source"]["unit"] != "fishing_hours":
            raise ValueError("Wrong effort product")
        pin = product["source_sha256"]
        if dest.exists():
            saved = json.loads(dest.read_bytes())
            if saved["source_sha256"] != pin or sorted(map(int,saved["targets"])) != sorted(cells):
                raise ValueError("Prior audit differs")
            return True
        path = ROOT / "data/raw" / locations(day)["gfw"]
        if path.exists():
            raw = checked(path.read_bytes(), pin)
        elif fetch:
            raw = checked(member_bytes("gfw",archive,zip_item(members,"gfw",path.name),path.name,whole_range=True),pin)
            publish(path,raw)
        else:
            return False
        with io.BytesIO(raw) as stream:
            table = pd.read_csv(stream,usecols=["date","cell_ll_lon","cell_ll_lat","hours","fishing_hours","flag","geartype"])
        if not table["date"].eq(day).all():
            raise ValueError("Mixed native UTC dates")
        region = table.loc[table.cell_ll_lon.between(118,150,inclusive="left") & table.cell_ll_lat.between(18,45,inclusive="left")].copy()
        region["cell"] = (((region.cell_ll_lat*100).round().astype(int)-1800)//25)*128 + ((region.cell_ll_lon*100).round().astype(int)-11800)//25
        if region.duplicated(["cell_ll_lon","cell_ll_lat","flag","geartype"]).any() or not region.fishing_hours.between(0,region.hours).all():
            raise ValueError("Invalid or duplicate native stratum")
        totals = region.groupby("cell").agg(rows=("hours","size"),presence=("hours","sum"),effort=("fishing_hours","sum"))
        observed = {int((v["lat"]-18)*4)*128+int((v["lon"]-118)*4):v["hours"] for v in product["cells"]}
        controls = [next((c for c,h in observed.items() if h>0),None),next((c for c,h in observed.items() if h==0),None)]
        for c in controls:
            if c is not None and (c not in totals.index or totals.at[c,"presence"]<=0 or abs(totals.at[c,"effort"]-observed[c])>.001):
                raise ValueError("Observed control disagrees on "+day)
        results = {}
        for cell in sorted(cells):
            if cell in observed:
                raise ValueError("Input target already recorded")
            row = totals.loc[cell] if cell in totals.index else None
            results[cell] = {"native_rows":int(row.rows) if row is not None else 0,
                             "observed_hours":float(row.effort) if row is not None and row.presence>0 else None}
        publish(dest,json.dumps({"date":day,"source_sha256":pin,"controls":controls,"targets":results}).encode())
        return True
    with ThreadPoolExecutor(max_workers=3 if fetch else 1) as pool:
        verified = sum(pool.map(audit_one,sorted(targets)))
    print("source days",len(targets),"verified",verified,"pending",len(targets)-verified)


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("priorities","products","output"):
        p.add_argument(name,type=Path)
    p.add_argument("--fetch",action="store_true")
    args=p.parse_args()
    run(json.loads(args.priorities.read_bytes()),args.products,args.output,args.fetch)
