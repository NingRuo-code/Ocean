"""Apply independently validated retrospective estimates to a new private display edition."""
import argparse
import csv
import json
import shutil
from pathlib import Path

import numpy as np

from atlas_classroom_coverage import OUT, SHAPE, clusters
from classroom_source_inventory import sha_file
from ocean_continuation import ROOT, WORK, exclusive, write_json
from prepare_desktop_demo_layers import compact
from process_classroom_ready import INTAKE


PROOF = ROOT / "docs/reports/desktop-demo-2026-12-08/effort-91-transfer-validation.json"
ORIGINAL = ROOT / "outputs/desktop-demo-20261208/study-all-92-r1"
DISPLAY = ORIGINAL.with_name("study-all-92-r2")
ATLAS = WORK / "coverage-atlas-transfer-r2"


def transfer(day, atlas_src, atlas_dst, layer, proof):
    record = proof["days"][day]
    estimates = INTAKE / "effort-transfer-91" / (day + ".json")
    if sha_file(estimates) != record["sha256"]:
        raise ValueError(f"{day} estimates differ from the monthly validation")
    if layer.get("estimated_cells") or layer.get("estimate_validation_sha256"):
        raise ValueError(f"{day} input already contains estimates")
    candidates = json.loads(estimates.read_bytes())["estimates"]
    pending = {r["cell"]:r for r in candidates}
    if len(pending) != len(candidates) or len(pending) != record["estimated"]:
        raise ValueError(f"{day} estimate counts differ")
    prior = json.loads((atlas_src / "summary.json").read_bytes())
    if (prior["raw_hashes"]["gfw"] != record["raw_sha256"] or
            sha_file(atlas_src / "cells.csv") != prior["output_cells_sha256"]):
        raise ValueError(f"{day} measured source differs")
    observed = {(r["lon"],r["lat"]) for r in layer["cells"]}
    gaps = np.zeros(SHAPE[0] * SHAPE[1], dtype=bool)
    plotted = []
    with (atlas_src/"cells.csv").open(newline="") as source, (atlas_dst/"cells.csv").open("w",newline="") as target:
        reader = csv.DictReader(source)
        writer = csv.DictWriter(target, reader.fieldnames, lineterminator="\n")
        writer.writeheader()
        for row in reader:
            cell = int(row["cell"])
            item = pending.pop(cell, None)
            if item is not None:
                center = (float(row["lon"]), float(row["lat"]))
                if (row["observed_hours"] or row["estimate_method"] or center in observed
                        or item["method"] != "temporal" or item["group"] not in proof["temporal_groups"]
                        or not (item["before"] < day < item["after"]) or not np.isfinite(item["hours"]) or item["hours"] < 0):
                    raise ValueError(f"{day} invalid donor or observed cell {cell}")
                plotted.append(dict(cell=cell, lon=center[0], lat=center[1], hours=item["hours"], method=item["method"]))
                row.update(display_estimated_hours=item["hours"], estimate_method=item["method"])
            gaps[cell] = not row["observed_hours"] and not row["estimate_method"]
            writer.writerow(row)
    if pending or int(gaps.sum()) != record["unresolved"]:
        raise ValueError(f"{day} unresolved cell denominator differs")
    prior["counts"]["estimated_time_additional"] = len(plotted)
    prior["unresolved_grids"]["effort"] = int(gaps.sum())
    prior["four_layers_accepted"] = not any(prior["unresolved_grids"].values())
    prior["four_neighbour_gap_clusters"]["effort"] = clusters(gaps)
    prior["output_cells_sha256"] = sha_file(atlas_dst/"cells.csv")
    prior.update(estimate_validation_sha256=sha_file(PROOF), parent_summary_sha256=sha_file(atlas_src/"summary.json"))
    write_json(atlas_dst/"summary.json",prior)
    layer.update(estimated_cells=sorted(plotted,key=lambda r:r["cell"]),estimate_validation_sha256=sha_file(PROOF))


def build(limit, *, original=ORIGINAL, display=DISPLAY, atlas=ATLAS, parent_atlas=OUT):
    proof = json.loads(PROOF.read_bytes())
    signature = sha_file(PROOF)
    receipt = original / "provenance.json"
    manifest = json.loads(receipt.read_bytes())
    dates = set(manifest["daily_provenance"])
    eligible = set(proof["days"]) | {"2024-09-02"}
    if (len(proof["days"]) != 91 or not dates or not dates <= eligible or
            original == ORIGINAL and dates != eligible):
        raise ValueError("The estimate input and display periods do not match")
    display.mkdir(exist_ok=True)
    atlas.mkdir(exist_ok=True)
    with exclusive(atlas/"build.lock") as held:
        if not held:
            return
        processed = 0
        for key, source_sha in list(manifest["files"].items()):
            src, dst = original/key, display/key
            day = src.stem
            if sha_file(src) != source_sha:
                raise ValueError(f"Source map differs at {key}")
            dst.parent.mkdir(exist_ok=True)
            if not (key.startswith("effort/") and day in dates and day in proof["days"]):
                if not dst.exists():
                    temp = dst.with_suffix(".pending")
                    shutil.copyfile(src,temp)
                    temp.replace(dst)
                if sha_file(dst) != source_sha:
                    raise ValueError(f"Preserved map differs at {key}")
                continue
            target = atlas/day
            target.mkdir(exist_ok=True)
            checkpoint = target/"checkpoint.json"
            if not checkpoint.exists():
                layer = json.loads(src.read_bytes())
                transfer(day,parent_atlas/day,target,layer,proof)
                temp = dst.with_suffix(".pending")
                temp.write_bytes((compact(layer)+"\n").encode())
                temp.replace(dst)
                write_json(checkpoint, dict(date=day, parent_sha256=source_sha, validation_sha256=signature,
                        map_sha256=sha_file(dst), summary_sha256=sha_file(target/"summary.json"),
                        cells_sha256=sha_file(target/"cells.csv")))
                processed += 1
            saved = json.loads(checkpoint.read_bytes())
            if (saved["parent_sha256"] != source_sha or saved["validation_sha256"] != signature or
                    sha_file(dst) != saved["map_sha256"] or sha_file(target/"cells.csv") != saved["cells_sha256"]
                    or sha_file(target/"summary.json") != saved["summary_sha256"]):
                raise ValueError(f"{day} saved estimate edition differs")
            manifest["files"][key] = saved["map_sha256"]
            manifest["effort"]["days"][day]["output_sha256"] = saved["map_sha256"]
            manifest["daily_provenance"][day]["estimate_validation_sha256"] = signature
            if limit and processed >= limit:
                print(f"Checkpointed {processed} new dates")
                return
        if "2024-09-02" in dates:
            pilot = atlas/"2024-09-02"
            pilot.mkdir(exist_ok=True)
            for name in ("cells.csv","summary.json"):
                src, dst = parent_atlas/pilot.name/name, pilot/name
                if not dst.exists():
                    shutil.copyfile(src,dst)
                if sha_file(src) != sha_file(dst):
                    raise ValueError("09-02 independently frozen pilot differs")
        manifest.update(parent_provenance_sha256=sha_file(receipt), build_identity=signature,
                        estimate_edition="91-day temporal transfer; 09-02 original pilot")
        path = display/"provenance.json"
        if path.exists() and json.loads(path.read_bytes()) != manifest:
            raise ValueError("Use a separate output edition")
        if not path.exists():
            write_json(path,manifest)
        print(f"{len(dates)} private days, {sum(proof['days'][d]['estimated'] for d in dates & proof['days'].keys())} additional estimated cells")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("limit must be at least one")
    build(args.limit)
