"""Measure the gaps on every eligible study cell and their four-neighbour clusters."""

import argparse
import csv
import json
from pathlib import Path

import numpy as np
from scipy.ndimage import find_objects, label
import xarray as xr

from audit_classroom_pilot import BOUNDS
from classroom_source_inventory import locations, sha_file
from ocean_continuation import ROOT, WORK, exclusive, write_json
from prepare_desktop_demo_layers import exporter
from process_classroom_ready import INTAKE


SHAPE = (108,128)
OUT = WORK/"coverage-atlas"


def count_pixels(mask):
    return mask.reshape(108,5,128,5).sum(axis=(1,3)).reshape(-1)


def clusters(mask):
    components, total = label(mask.reshape(SHAPE))
    sizes = np.bincount(components.ravel(), minlength=total+1)
    slices = find_objects(components)
    ranked = sorted(range(1,total+1),key=lambda i:(-sizes[i],i))
    largest = []
    for index in ranked[:10]:
        rows, cols = slices[index-1]
        largest.append({"cells":int(sizes[index]),"bounds":[118+cols.start/4,18+rows.start/4,
                                                            118+cols.stop/4,18+rows.stop/4]})
    return {"component_count":int(total),"largest":largest}


def estimates(day):
    if day!="2024-09-02":
        return {},{}
    folder = WORK/"coverage"/day
    validation = json.loads((ROOT/"docs/reports/desktop-demo-2026-12-08/effort-temporal-validation.json").read_bytes())
    spatial_path, temporal_path = folder/"effort-fill.json", folder/"effort-temporal.json"
    if sha_file(spatial_path)!=validation["spatial_sha256"] or sha_file(temporal_path)!=validation["output_sha256"]:
        raise ValueError("Effort fill differs from the independently checked candidates")
    space = json.loads(spatial_path.read_bytes())["estimates"]
    time = json.loads(temporal_path.read_bytes())["estimates"]
    return ({r["cell"]:r["vessel_hours"] for r in space},
            {r["cell"]:r["estimated_fishing_hours"] for r in time})


def audit(folder, out, forecast_receipts):
    day = folder.name
    report = json.loads((folder/"report.json").read_bytes())
    if sha_file(folder/"cells.csv")!=report["grid_sha256"]:
        raise ValueError(f"{day} private cell evidence differs")
    field = INTAKE/"forecast-audit"/(day+".json")
    if sha_file(field)!=forecast_receipts["per_day_sha256"][day]:
        raise ValueError(f"{day} prediction evidence differs")
    b6 = json.loads(field.read_bytes())
    if not b6["bit_identical_with_sealed_field"] or b6["sealed_field_sha256"]!=report["field_sha256"]:
        raise ValueError(f"{day} eligibility was not reproduced")
    sources = locations(day)
    sst, front = (ROOT/"data/raw"/sources[k] for k in ("sst","front"))
    if sha_file(sst)!=report["raw_hashes"]["sst"] or sha_file(front)!=report["raw_hashes"]["front"]:
        raise ValueError(f"{day} environment input differs")
    codes, lon, lat = exporter.load_window(front, BOUNDS)
    with xr.open_dataset(sst) as dataset:
        region = dataset.isel(time=0).sel(lon=slice(118,150),lat=slice(18,45))
        if not np.allclose(region.lon.values,lon) or not np.allclose(region.lat.values,lat):
            raise ValueError("Front and SST native grid centres differ")
        water = region["mask"].values==1
        temperature = region.analysed_sst.values - 273.15
    water_count = count_pixels(water)
    temperature_count = count_pixels(water & np.isfinite(temperature) & (temperature>-5) & (temperature<45))
    front_missing = count_pixels(water & (codes==exporter.NODATA_CODE))
    front_lines = count_pixels(water & np.isin(codes,exporter.LINE_CODES))
    spatial, temporal = estimates(day)
    selected = {}
    masks = {name:np.zeros(108*128,dtype=bool) for name in ("sst","effort","front","coastal_mask_disagreement")}
    counts = dict(sea_cells=0,water_grids=0,water_pixels=0,sst_valid_pixels=0,front_missing_water_pixels=0,
                  front_measured_line_pixels=0,original_positive=0,original_zero=0,estimated_spatial=0,
                  estimated_time_additional=0,forecast_eligible=0,forecast_rule_ineligible=0,
                  front_complete_no_line=0,front_complete_with_line=0)
    with (folder/"cells.csv").open(newline="",encoding="utf8") as stream, (out/"cells.csv").open("w",newline="",encoding="utf8") as dst:
        writer=csv.writer(dst,lineterminator="\n")
        writer.writerow(["cell","lon","lat","noaa_water_pixels","valid_sst_pixels","original_front_missing_water_pixels",
                         "original_front_line_water_pixels","observed_hours","display_estimated_hours","estimate_method","forecast_status"])
        for item in csv.DictReader(stream):
            i=int(item["cell"])
            if not 0<=i<108*128 or i in selected:
                raise ValueError("Invalid or duplicate static cell")
            selected[i]=True
            w,t,f,lines=map(int,(water_count[i],temperature_count[i],front_missing[i],front_lines[i]))
            obs=item["observed_vessel_hours"]
            method,value="",None
            if obs:
                if i in spatial or i in temporal:
                    raise ValueError("Measured cell has an estimate")
                counts["original_zero" if float(obs)==0 else "original_positive"]+=1
            elif i in spatial:
                method,value="spatial",spatial[i]
                counts["estimated_spatial"]+=1
            elif i in temporal:
                method,value="temporal",temporal[i]
                counts["estimated_time_additional"]+=1
            masks["effort"][i]=not obs and value is None
            masks["sst"][i]=t<w
            masks["front"][i]=f>0
            masks["coastal_mask_disagreement"][i]=w==0
            eligible=bool(item["forecast_vessel_hours"])
            counts["forecast_eligible" if eligible else "forecast_rule_ineligible"]+=1
            counts["sea_cells"]+=1
            counts["water_grids"]+=w>0
            counts["water_pixels"]+=w
            counts["sst_valid_pixels"]+=t
            counts["front_missing_water_pixels"]+=f
            counts["front_measured_line_pixels"]+=lines
            if w and not f:
                counts["front_complete_with_line" if lines else "front_complete_no_line"]+=1
            writer.writerow([i,item["lon"],item["lat"],w,t,f,lines,obs,value,method,"eligible" if eligible else "rule_ineligible"])
    if counts["sea_cells"]!=11312 or counts["forecast_eligible"]!=b6["eligible_cells"]:
        raise ValueError("Static mask or prediction eligibility count differs")
    unresolved={key:int(mask.sum()) for key,mask in masks.items()}
    write_json(out/"summary.json",{"date":day,"domain":BOUNDS,"counts":counts,
        "unresolved_grids":unresolved,
        "four_neighbour_gap_clusters":{k:clusters(v) for k,v in masks.items()},
        "raw_hashes":report["raw_hashes"],"forecast_audit_sha256":sha_file(field),
        "input_cells_sha256":report["grid_sha256"],"output_cells_sha256":sha_file(out/"cells.csv"),
        "script_sha256":sha_file(Path(__file__)),"four_layers_accepted":not any(unresolved.values())})


def ready(limit):
    evidence = json.loads((INTAKE/"forecast-audit/receipt.json").read_bytes())
    OUT.mkdir(parents=True,exist_ok=True)
    examined = 0
    for path in sorted(INTAKE.glob("2024-??-??/report.json"),key=lambda p:(p.parent.name!="2024-09-02",p.parent.name)):
        folder=path.parent
        target=OUT/folder.name
        with exclusive(OUT/(folder.name+".lock")) as held:
            if not held:
                continue
            if target.exists():
                old=json.loads((target/"summary.json").read_bytes())
                if old["output_cells_sha256"]!=sha_file(target/"cells.csv") or old["input_cells_sha256"]!=json.loads(path.read_bytes())["grid_sha256"]:
                    raise ValueError(f"{folder.name} stored coverage differs")
                continue
            # Keep workspace ACL inheritance on Windows for the scheduler and session.
            stage=OUT/(".incoming-"+folder.name)
            stage.mkdir(exist_ok=True)
            audit(folder,stage,evidence)
            stage.rename(target)
        examined+=1
        if examined>=limit:
            break
    print(examined)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit",type=int,default=92)
    args=parser.parse_args()
    if args.limit<1:
        parser.error("limit must be positive")
    ready(args.limit)
