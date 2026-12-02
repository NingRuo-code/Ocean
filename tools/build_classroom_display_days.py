"""Build private classroom map layers from the verified source and cell receipts."""

import argparse
from contextlib import contextmanager
import hashlib
import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np

from audit_classroom_pilot import BOUNDS
from atlas_classroom_coverage import estimates
from classroom_source_inventory import locations, sha_file
from ocean_continuation import ROOT, exclusive, write_json
from prepare_desktop_demo_layers import compact, exporter, fishing_layer, temperature_layer
from process_classroom_ready import INTAKE, inputs


def source_file(day, kind, inventory):
    record = inventory[day][kind]
    path = ROOT / "data/raw" / locations(day)[kind]
    if record["status"] != "verified" or sha_file(path) != record["sha256"]:
        raise ValueError(f"{day} {kind} needs a verified original")
    return path, record


def environment(stage, day, report, inventory):
    front_path, front_input = source_file(day, "front", inventory)
    sst_path, sst_input = source_file(day, "sst", inventory)
    if any(inventory[day][k]["sha256"] != report["raw_hashes"][k] for k in ("front","sst","gfw")):
        raise ValueError(f"{day} source hashes changed since its four-layer audit")
    codes, lon, lat = exporter.load_window(front_path, BOUNDS)
    sst, _, slon, slat, meta = temperature_layer(sst_path, day, BOUNDS)
    if codes.shape != (540,640) or not np.allclose(lon,slon) or not np.allclose(lat,slat):
        raise ValueError(f"{day} environment grids do not align")
    front = exporter.build_day_payload(day,codes,lon,lat,source_file=front_path.name,
                                       tolerance_km=6.0,min_length_km=20.0)
    front.update(has_sst=True, product=exporter.PRODUCT)
    for folder, variable, payload in (("day","OF_DATA_DAYS",front),("sst","OF_DATA_SST",sst)):
        name = "window." + variable
        body = f'{name} = {name} || {{}};\n{name}["{day}"] = {compact(payload)};\n'
        exporter.write_js(stage/folder/(day+".js"),body,source=payload["product"]["citation"])
    cases = {
        name: {**case, "radius_km":50, "front_line_cells":case["circle_front_line_pixels"]}
        for name, case in report["cases"].items() if case.get("cell") is not None
    }
    return {
        "date":day,"bbox":BOUNDS,"cases":cases,
        "front":{"file":front_path.name,"record":exporter.PRODUCT["url"],
                 "license":exporter.PRODUCT["license"],"sha256":front_input["sha256"]},
        "sst":{"file":sst_path.name,"sha256":sst_input["sha256"],**meta},
        "grid_sha256":report["grid_sha256"],"prediction_field_sha256":report["field_sha256"],
    }


@contextmanager
def display_stage(output):
    # This sibling directory inherits the same Windows ACL as the final product.
    stage=output.parent/("."+output.name+"-incoming")
    stage.mkdir(exist_ok=True)
    yield stage


def build(dates, output):
    dates = sorted({date.fromisoformat(day) for day in dates})
    # The seven observed history values end at D. The oldest model input is D-7.
    history = sorted({(day-timedelta(days=i)).isoformat() for i in range(8) for day in dates})
    inventory = inputs()
    manifest = json.loads((ROOT/"docs/reports/september-selection/sources.json").read_bytes())
    attribution = {"name":"Global Fishing Watch","product":manifest["product"],"dataset":manifest["archive"],
                   "version":manifest["version"],"unit":"fishing_hours","url":manifest["record_url"],
                   "license":"CC BY-NC 4.0","attribution":"Global Fishing Watch, Global AIS-based Apparent Fishing Effort Dataset, v3.0.0"}
    output.parent.mkdir(parents=True,exist_ok=True)
    with exclusive(output.parent/(output.name+".lock")) as acquired:
        if not acquired:
            raise RuntimeError("Another producer owns this display batch")
        dependencies=[Path(__file__),Path(exporter.__file__),Path(__file__).with_name("prepare_desktop_demo_layers.py"),
                      Path(__file__).with_name("atlas_classroom_coverage.py")]
        identity=hashlib.sha256(compact({"scripts":[sha_file(p) for p in dependencies],
            "reports":[sha_file(INTAKE/d.isoformat()/"report.json") for d in dates],
            "history":[inventory[d]["gfw"]["sha256"] for d in history]}).encode()).hexdigest()
        if output.is_dir():
            saved=json.loads((output/"provenance.json").read_bytes())
            if saved.get("build_identity")!=identity or any(sha_file(output/k)!=v for k,v in saved["files"].items()):
                raise ValueError("Existing display batch differs; choose a new version")
            return len(saved["files"])
        with display_stage(output) as stage:
            checkpoint=output.parent/(output.name+".checkpoint.json")
            state=json.loads(checkpoint.read_bytes()) if checkpoint.exists() else {
                "identity":identity,"daily":{},"effort":{},"files":{}}
            if state["identity"]!=identity:
                raise ValueError("Partial batch belongs to another input or code version")
            for name, sha in state["files"].items():
                if sha_file(stage/name)!=sha:
                    raise ValueError(f"Saved display checkpoint differs at {name}")
            daily = state["daily"]
            for target in dates:
                day = target.isoformat()
                if day in daily:
                    continue
                folder = INTAKE/day
                report = json.loads((folder/"report.json").read_bytes())
                if (report["date"]!=day or not report["four_layers_processed"]
                        or list(BOUNDS)!=report["study_bounds"] or sha_file(folder/"cells.csv")!=report["grid_sha256"]):
                    raise ValueError(f"{day} has no matching private cell audit")
                daily[day] = environment(stage,day,report,inventory)
                for name in (f"day/{day}.js",f"sst/{day}.js"):
                    state["files"][name]=sha_file(stage/name)
                write_json(checkpoint,state)
            effort = state["effort"]
            (stage/"effort").mkdir(exist_ok=True)
            for day in history:
                if day in effort:
                    continue
                path, record = source_file(day,"gfw",inventory)
                layer = fishing_layer(path,day,attribution,record,BOUNDS)
                if day in daily:
                    spatial, temporal = estimates(day)
                    observed = {(p["lon"],p["lat"]) for p in layer["cells"]}
                    display = []
                    for cell in sorted(set(spatial)|set(temporal)):
                        row, col = divmod(cell,128)
                        lon, lat = BOUNDS[0]+col/4+0.125, BOUNDS[1]+row/4+0.125
                        if (lon,lat) in observed:
                            raise ValueError(f"{day} estimate overlaps an observed cell")
                        method = "spatial" if cell in spatial else "temporal"
                        value = spatial[cell] if cell in spatial else temporal[cell]
                        display.append({"cell":cell,"lon":lon,"lat":lat,"hours":value,"method":method})
                    layer["estimated_cells"] = display
                    if display:
                        proof = ROOT/"docs/reports/desktop-demo-2026-12-08/effort-temporal-validation.json"
                        layer["estimate_validation_sha256"] = sha_file(proof)
                        daily[day]["estimate_validation_sha256"] = sha_file(proof)
                dest = stage/"effort"/(day+".json")
                dest.write_bytes((compact(layer)+"\n").encode())
                effort[day] = {"sha256":record["sha256"],"output_sha256":sha_file(dest),
                               "supported_grid_cells":layer["cell_count"],"recorded_zero_cells":layer["coverage"]["recorded_zero_cells"]}
                state["files"][f"effort/{day}.json"]=effort[day]["output_sha256"]
                write_json(checkpoint,state)
            files = {p.relative_to(stage).as_posix():sha_file(p) for p in sorted(stage.glob("*/*"))}
            info = {"status":"private_preview","build_identity":identity,"bbox":BOUNDS,"daily_provenance":daily,
                    "effort":{"source":attribution,"days":effort},"files":files}
            write_json(stage/"provenance.json",info)
            if files!=state["files"]:
                raise ValueError("Unexpected files in staged display batch")
            stage.rename(output)
    return len(files)


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dates",nargs="*")
    parser.add_argument("--all-92",action="store_true")
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    if bool(args.dates)==args.all_92:
        parser.error("Select explicit dates or --all-92")
    days=[(date(2024,7,1)+timedelta(days=i)).isoformat() for i in range(92)] if args.all_92 else args.dates
    print(build(days,args.output))
