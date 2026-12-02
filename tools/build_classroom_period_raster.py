"""Build the private 92-day raster edition and its per-cell audits from validated sources."""
import csv
import json
from pathlib import Path

import numpy as np

from apply_classroom_effort_transfer import ATLAS as R2_ATLAS, DISPLAY as R2_DISPLAY
from atlas_classroom_coverage import SHAPE, clusters
from audit_classroom_supplemental_pilot import ATLAS as PILOT_ATLAS
from build_arcgis_pilot_display import DAY as PILOT, DEST as PILOT_DISPLAY
from classroom_source_inventory import sha_file
from ocean_continuation import ROOT, WORK, exclusive, write_json
from package_desktop_demo import build as package, digest, verify_estimates
from prepare_desktop_demo_layers import compact
from resume_classroom_effort_census import QUEUE


DISPLAY = R2_DISPLAY.with_name("study-period-raster-r4")
ATLAS = WORK / "coverage-atlas-study-raster-r4"
ARCHIVE = DISPLAY.parent / "Ocean-query-92-raster-r4.zip"
FINAL = WORK / "period-raster-r4.json"


def immutable(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if digest(data) != sha_file(path):
            raise ValueError(f"Choose a new edition for changed inputs at {path}")
        return
    pending = path.with_suffix(".pending")
    pending.write_bytes(data)
    pending.rename(path)


def extend_day(day, source, target, record, proof_sha):
    parent = json.loads((source/"summary.json").read_bytes())
    values = json.loads((QUEUE/"validated"/(day+".json")).read_bytes())
    if values["parent_cells_sha256"] != parent["output_cells_sha256"] or sha_file(source/"cells.csv") != parent["output_cells_sha256"]:
        raise ValueError(f"{day} R2 parent differs")
    additions = {r["cell"]:r["hours"] for r in values["estimates"]}
    remaining = np.zeros(np.prod(SHAPE), dtype=bool)
    target.mkdir(parents=True,exist_ok=True)
    output = target / "cells.csv"
    pending = output.with_suffix(".pending")
    with (source/"cells.csv").open(newline="") as stream, pending.open("w", newline="") as sink:
        rows = csv.DictReader(stream)
        writer = csv.DictWriter(sink,rows.fieldnames,lineterminator="\n")
        writer.writeheader()
        for row in rows:
            cell = int(row["cell"])
            if cell in additions:
                if row["observed_hours"] or row["estimate_method"]:
                    raise ValueError(f"Retrospective estimate replaces existing evidence {day}/{cell}")
                hours = additions.pop(cell)
                row.update(estimate_method="arcgis",display_estimated_hours=hours)
                record["estimated_cells"].append(dict(cell=cell,lon=float(row["lon"]),lat=float(row["lat"]),hours=hours,method="arcgis"))
            remaining[cell] = not row["observed_hours"] and not row["estimate_method"]
            writer.writerow(row)
    if additions or int(remaining.sum()) != values["parent_unresolved"]-len(values["estimates"]):
        raise ValueError(f"{day} gap denominator differs")
    if output.exists():
        if sha_file(output)!=sha_file(pending):
            raise ValueError("Existing raster coverage evidence differs")
        pending.unlink()
    else:
        pending.rename(output)
    record["study_raster_validation_sha256"] = proof_sha
    record["estimated_cells"].sort(key=lambda r:r["cell"])
    verify_estimates(day,record)
    parent["counts"]["estimated_arcgis_additional"] = len(values["estimates"])
    parent["unresolved_grids"]["effort"] = int(remaining.sum())
    parent["four_neighbour_gap_clusters"]["effort"] = clusters(remaining)
    parent["four_layers_accepted"] = not any(parent["unresolved_grids"].values())
    parent.update(parent_summary_sha256=sha_file(source/"summary.json"),output_cells_sha256=sha_file(output),
                  study_raster_validation_sha256=proof_sha)
    immutable(target/"summary.json",(json.dumps(parent,ensure_ascii=False,indent=2)+"\n").encode())
    return parent


def render(*, base=R2_DISPLAY, display=DISPLAY, parent_atlas=R2_ATLAS, atlas=ATLAS,
           pilot_display=PILOT_DISPLAY, pilot_atlas=PILOT_ATLAS):
    proof_path = QUEUE / "validated/validation.json"
    if not (QUEUE/"complete.json").is_file() or not proof_path.is_file():
        print("Waiting for registered full-study census and spatial validation")
        return
    proof = json.loads(proof_path.read_bytes())
    if len(proof["dates"])!=91:
        print("Waiting for all 91 transfer reports")
        return
    proof_sha = sha_file(proof_path)
    parent_path = base / "provenance.json"
    manifest = json.loads(parent_path.read_bytes())
    days = {}
    with exclusive(atlas/"production.lock") as active:
        if not active:
            return
        for key, signature in list(manifest["files"].items()):
            data = (base/key).read_bytes()
            if digest(data) != signature:
                raise ValueError(f"Incorrect R2 parent {key}")
            day = Path(key).stem
            if key.startswith("effort/") and day in {*proof["dates"],PILOT}:
                target = atlas/day
                if day == PILOT:
                    data = (pilot_display/key).read_bytes()
                    layer = json.loads(data)
                    verify_estimates(day,layer)
                    pilot_proof = json.loads((pilot_display/"provenance.json").read_bytes())
                    if digest(data)!=pilot_proof["files"][key]:
                        raise ValueError("Pilot display differs from its seal")
                    manifest["daily_provenance"][day]["arcgis_validation_sha256"] = layer["arcgis_validation_sha256"]
                    for name in ("cells.csv","summary.json"):
                        immutable(target/name,(pilot_atlas/day/name).read_bytes())
                    checked = json.loads((target/"summary.json").read_bytes())
                else:
                    layer = json.loads(data)
                    verify_estimates(day,layer)
                    checked = extend_day(day,parent_atlas/day,target,layer,proof_sha)
                    manifest["daily_provenance"][day]["study_raster_validation_sha256"] = proof_sha
                    data = (compact(layer)+"\n").encode()
                days[day] = dict(summary_sha256=sha_file(target/"summary.json"), cells_sha256=checked["output_cells_sha256"],
                                 unresolved=checked["unresolved_grids"], additional=checked["counts"]["estimated_arcgis_additional"])
                manifest["files"][key] = digest(data)
                manifest["effort"]["days"][day]["output_sha256"] = digest(data)
            immutable(display/key,data)
        manifest.update(parent_provenance_sha256=sha_file(parent_path),study_raster_validation_sha256=proof_sha)
        immutable(display/"provenance.json",(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n").encode())
        if len(days)!=92:
            raise ValueError("Incomplete raster edition")
        return days,proof_sha


def build():
    with exclusive(WORK/"private-period-raster-package.lock") as held:
        if not held:
            return
        result = render()
        if result is None:
            return
        days,proof_sha = result
        sha = package(ROOT/"outputs/desktop-focus/Ocean-desktop-focus-r1.zip",DISPLAY,ARCHIVE,
                      DISPLAY.parent/"all-92-private-request.json",QUEUE.parent/"july-freeze/seal.json")
        write_json(FINAL,dict(archive=str(ARCHIVE.relative_to(ROOT)),archive_sha256=sha,dates=days,
                              proof_sha256=proof_sha,added=sum(r["additional"] for r in days.values()),
                              remaining=sum(r["unresolved"]["effort"] for r in days.values()),
                              four_layers_accepted=0,published=0))
        print(sha,len(days))


if __name__ == "__main__":
    build()
