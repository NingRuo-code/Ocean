"""Join the sealed September pilot's hours and the native C3S mask to the original cell audit."""
from collections import Counter
import csv
import json
from zipfile import ZipFile

import numpy as np

from atlas_classroom_coverage import OUT, SHAPE, clusters
from build_arcgis_pilot_display import DAY, PROOF
from classroom_source_inventory import sha_file
from ocean_continuation import ROOT, WORK, exclusive, write_json
from package_desktop_demo import digest, verify_estimates
from process_classroom_ready import INTAKE


ATLAS = WORK / "coverage-atlas-arcgis-r3b"
REPORTS = ROOT / "docs/reports/desktop-demo-2026-12-08"


def replay(source, output, layer):
    verify_estimates(DAY, layer)
    if layer.get("arcgis_validation_sha256") != sha_file(PROOF):
        raise ValueError("Unexpected pilot supplemental certificate")
    additions = {row["cell"]: row["hours"] for row in layer["estimated_cells"] if row["method"] == "arcgis"}
    estimates = {row["cell"]: (row["method"], row["hours"]) for row in layer["estimated_cells"]}
    measured = {(row["lon"], row["lat"]): row["hours"] for row in layer["cells"]}
    if len(measured) != len(layer["cells"]):
        raise ValueError("Duplicate observed grid position")
    prior = json.loads((source / "summary.json").read_bytes())
    mask_receipt = REPORTS / "c3s-front-mask-92.json"
    mask = json.loads(mask_receipt.read_bytes())
    native = INTAKE / "c3s-mask/front-gaps-92.csv"
    if (sha_file(native) != mask["native_csv_sha256"] or sha_file(source / "cells.csv") != prior["output_cells_sha256"]
            or prior["raw_hashes"]["front"] != mask["days"][DAY]["original_sha256"]
            or prior["raw_hashes"]["sst"] != mask["days"][DAY]["noaa_sha256"]):
        raise ValueError("Source or pilot cell identity differs")
    classified = Counter()
    with native.open(newline="") as stream:
        for pixel in csv.DictReader(stream):
            if pixel["day"] == DAY:
                if (pixel["noaa_mask"], pixel["c3s_mask"], pixel["xing_code"]) != ("1", "2", "-128"):
                    raise ValueError("Unexpected native mask or original front code")
                classified[int(pixel["cell"])] += 1
    if classified.total() != mask["days"][DAY]["original_missing"]:
        raise ValueError("C3S comparison denominator differs")
    gaps = np.zeros(np.prod(SHAPE), dtype=bool)
    with (source / "cells.csv").open(newline="") as stream, (output / "cells.csv").open("w", newline="") as target:
        rows = csv.DictReader(stream)
        writer = csv.DictWriter(target, [*rows.fieldnames, "c3s_land_original_front_missing_pixels"], lineterminator="\n")
        writer.writeheader()
        for row in rows:
            cell = int(row["cell"])
            count = classified.pop(cell, 0)
            if count != int(row["original_front_missing_water_pixels"]):
                raise ValueError(f"Front classification mismatch at {cell}")
            row["c3s_land_original_front_missing_pixels"] = count
            position = float(row["lon"]), float(row["lat"])
            display = estimates.pop(cell, None)
            observed = measured.pop(position, None)
            original = float(row["observed_hours"]) if row["observed_hours"] else None
            if original != observed:
                raise ValueError(f"Observed hours changed at {cell}")
            if cell in additions:
                if original is not None or row["estimate_method"]:
                    raise ValueError(f"Supplement overwrites prior evidence at {cell}")
                row.update(estimate_method="arcgis", display_estimated_hours=additions[cell])
            current = (row["estimate_method"], float(row["display_estimated_hours"])) if row["estimate_method"] else None
            if current != display:
                raise ValueError(f"Visible retrospective estimate differs at {cell}")
            gaps[cell] = observed is None and current is None
            writer.writerow(row)
    if estimates or classified:
        raise ValueError("Supplemental source rows outside the registered grid")
    prior["counts"]["display_observed_outside_frozen_mask"] = len(measured)
    prior["counts"]["estimated_arcgis_additional"] = len(additions)
    prior["unresolved_grids"]["effort"] = int(gaps.sum())
    prior["four_neighbour_gap_clusters"]["effort"] = clusters(gaps)
    prior["four_layers_accepted"] = not any(prior["unresolved_grids"].values())
    prior.update(parent_summary_sha256=sha_file(source / "summary.json"), output_cells_sha256=sha_file(output / "cells.csv"),
                 arcgis_validation_sha256=sha_file(PROOF), c3s_classification_sha256=sha_file(mask_receipt))
    write_json(output / "summary.json", prior)


def build():
    release = json.loads((REPORTS / "arcgis-pilot-r3b.json").read_bytes())
    archive = ROOT / release["zip"]
    if sha_file(archive) != release["archive_sha256"]:
        raise ValueError("Pilot archive identity differs")
    with ZipFile(archive) as sealed:
        manifest = sealed.read("release.json")
        if "sha256:" + digest(manifest) != release["release_id"]:
            raise ValueError("Running pilot release differs")
        ref = json.loads(manifest)["desktop_demo"]["catalog"]["days"][DAY]["products"]["effort"]
        data = sealed.read(ref["file"])
        if digest(data) != ref["sha256"]:
            raise ValueError("Pilot effort bytes differ")
    with exclusive(ATLAS / (DAY + ".lock")) as held:
        if not held:
            return
        staging = ATLAS / (".incoming-" + DAY)
        staging.mkdir(exist_ok=True)
        replay(OUT / DAY, staging, json.loads(data))
        target = ATLAS / DAY
        if target.exists():
            if any(sha_file(target / n) != sha_file(staging / n) for n in ("summary.json", "cells.csv")):
                raise ValueError("Use a new edition for changed evidence")
        else:
            staging.rename(target)
        print((target / "summary.json").resolve(), sha_file(target / "summary.json"))


if __name__ == "__main__":
    build()
