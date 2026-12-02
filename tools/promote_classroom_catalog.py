"""Verify a private candidate against B7 originals and atomically select a local verified package."""

import argparse
import base64
import csv
import json
import math
import os
import re
import sys
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from atlas_classroom_coverage import OUT, audit as replay_atlas
from audit_classroom_supplemental_pilot import ATLAS as PILOT_ATLAS, replay as replay_supplement
from build_arcgis_pilot_display import DAY as PILOT, PROOF as PILOT_PROOF, build as rebuild_pilot
from build_classroom_period_raster import ATLAS as PERIOD_ATLAS, extend_day, render as render_period
from apply_classroom_effort_transfer import ATLAS as TRANSFER_ATLAS, PROOF as TRANSFER_PROOF, build as rebuild_transfer, transfer
from audit_classroom_pilot import BOUNDS
from build_classroom_display_days import build as rebuild_display
from classroom_source_inventory import locations, sha_file
from ocean_continuation import ROOT, WORK, exclusive, write_json
from package_desktop_demo import WEB, build, digest, unwrap, verify_estimates
from process_classroom_ready import INTAKE, inputs
sys.path.insert(0, str(ROOT/"backend"))
from app.classroom_catalog import verify_classroom_catalog

BASE = ROOT / "outputs/desktop-focus/Ocean-desktop-focus-r1.zip"
JULY_SEAL = INTAKE / "july-freeze/seal.json"
MASK_SHA = "b66bfeb0acfa5cc600a27dbcaccd876f0281cb1f4c2941449adb9ea8e075fda9"
GAPS = {"sst", "effort", "front", "coastal_mask_disagreement"}
CATALOG_FILE = WEB + "data/classroom-dates.js"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def canonical(record):
    return json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def finite(value):
    value = float(value)
    require(math.isfinite(value) and value >= 0, "Invalid effort value")
    return value


def check_cells(rows, ocean, observed, forecast, estimated=None):
    estimated = estimated or {}
    seen = set()
    for row in rows:
        i = int(row["cell"])
        require(i in ocean and i not in seen, "Invalid or duplicate sea grid")
        seen.add(i)
        lon, lat = 118.125+(i%128)/4, 18.125+(i//128)/4
        require(float(row["lon"]) == lon and float(row["lat"]) == lat, "Unexpected grid coordinates")
        water = int(row["noaa_water_pixels"])
        require(0 < water <= 25 and int(row["valid_sst_pixels"]) == water, "Unresolved SST or coastal grid")
        require(int(row["original_front_missing_water_pixels"]) == 0 and
                0 <= int(row["original_front_line_water_pixels"]) <= water, "Unresolved front grid")
        require(row["forecast_status"] == ("eligible" if i in forecast else "rule_ineligible"),
                "Visible prediction eligibility differs from B7")
        if row["observed_hours"] == "":
            require((lon,lat) not in observed and i in estimated and row["display_estimated_hours"] != "" and
                    estimated[i] == (row["estimate_method"],finite(row["display_estimated_hours"])),
                    "Missing effort or estimate without matching visible evidence")
        else:
            require(i not in estimated and row["display_estimated_hours"] == "" and row["estimate_method"] == "" and
                    (lon,lat) in observed and finite(row["observed_hours"]) == observed[(lon,lat)],
                    "Visible measured effort differs from B7")
    require(seen == ocean and forecast <= ocean and estimated.keys() <= ocean, "Coverage does not exhaust the registered sea mask")


def audit_day(archive, day, entry, temp, inventory, registered):
    certificate = entry.get("sources", {}).get("estimate_validation_sha256")
    supplemental = entry.get("sources", {}).get("arcgis_validation_sha256")
    period = entry.get("sources", {}).get("study_raster_validation_sha256")
    if period:
        require(day != PILOT and period == sha_file(INTAKE/"arcgis-effort-census/validated/validation.json"),
                "Unregistered full-period raster validation")
    if supplemental is not None:
        require(day == PILOT and supplemental == sha_file(PILOT_PROOF), "Unexpected pilot supplement")
    use_transfer = day != "2024-09-02" and certificate is not None
    if use_transfer:
        require(sha_file(TRANSFER_PROOF) == certificate, f"{day} unregistered estimate validation")
    folder = (PERIOD_ATLAS if period else PILOT_ATLAS if supplemental else TRANSFER_ATLAS if use_transfer else OUT) / day
    summary_bytes = (folder/"summary.json").read_bytes()
    summary = json.loads(summary_bytes)
    require(summary["date"] == day and summary["domain"] == list(BOUNDS), "B7 date/domain mismatch")
    require(sha_file(folder/"cells.csv") == summary["output_cells_sha256"], "B7 cells digest mismatch")
    gaps = summary["unresolved_grids"]
    require(set(gaps) == GAPS and all(type(n) is int and n == 0 for n in gaps.values()),
            f"{day} unresolved B7 grids: {gaps}")
    clusters = summary["four_neighbour_gap_clusters"]
    require(set(clusters) == GAPS and all(c == {"component_count":0, "largest":[]} for c in clusters.values()),
            "Unresolved B7 gap clusters")
    raw_hashes = {k:sha_file(ROOT/"data/raw"/path) for k,path in locations(day).items() if k in {"gfw","front","sst"}}
    require(raw_hashes == summary["raw_hashes"] and all(inventory[day][k]["status"] == "verified" and
            inventory[day][k]["sha256"] == sha for k,sha in raw_hashes.items()), "B7 source hashes differ")
    original = temp / "original-atlas" / day
    original.mkdir(parents=True)
    replay_atlas(INTAKE/day, original, registered)
    check = original
    if use_transfer:
        check = temp / "transfer-atlas" / day
        check.mkdir(parents=True)
        parent = json.loads(archive.read(entry["products"]["effort"]["file"]))
        require(parent.pop("estimate_validation_sha256", None) == certificate, "Pack estimate proof differs")
        parent.pop("estimated_cells")
        parent.pop("study_raster_validation_sha256",None)
        transfer(day, original, check, parent, json.loads(TRANSFER_PROOF.read_bytes()))
        if period:
            extended = temp/"period-atlas"/day
            extend_day(day,check,extended,parent,period)
            check = extended
    if supplemental:
        check = temp / "pilot-atlas" / day
        check.mkdir(parents=True)
        replay_supplement(original, check, json.loads(archive.read(entry["products"]["effort"]["file"])))
    rebuilt = json.loads((check/"summary.json").read_bytes())
    require(sha_file(check/"cells.csv") == summary["output_cells_sha256"] and summary == rebuilt,
            "Independent B7 replay differs")
    require(summary.get("four_layers_accepted") is True, f"{day} has no B7 acceptance")
    idx = unwrap(archive.read(WEB+"data/regional/index.js"), "window.OceanRegionalArchive=")
    mask = base64.b64decode(idx["ocean"], validate=True)
    require(digest(mask) == MASK_SHA and idx["shape"] == [108,128], "Unregistered ocean mask")
    ocean = {i for i,v in enumerate(mask) if v}
    products = entry["products"]
    require(set(products) == {"effort","sst","front","prediction"}, "Expected four visible day products")
    require(all(digest(archive.read(layer["file"])) == layer["sha256"] for layer in products.values()),
            "Day product digest mismatch")
    effort = json.loads(archive.read(products["effort"]["file"]))
    require(effort["date"] == day and effort["source_sha256"] == raw_hashes["gfw"], "Effort source mismatch")
    verify_estimates(day,effort)
    estimated = {p["cell"]:(p["method"],p["hours"]) for p in effort.get("estimated_cells",[])}
    measured = {(p["lon"],p["lat"]):finite(p["hours"]) for p in effort["cells"]}
    require(len(measured) == len(effort["cells"]), "Duplicate measured effort cell")
    field = archive.read(products["prediction"]["file"])
    b6 = json.loads((INTAKE/"forecast-audit"/(day+".json")).read_bytes())
    require(b6["date"] == day and b6["bit_identical_with_sealed_field"] is True and
            b6["sealed_field_sha256"] == digest(field) and b6["observed_source_sha256"] == raw_hashes["gfw"],
            "B6 forecast or observation identity differs")
    if entry["forecast"] == "monthly":
        row = unwrap(field, f'(window.OceanRegionalDays ||= {{}})["{day}"]=')
        eligible = {i for i,value in enumerate(base64.b64decode(row["valid"],validate=True)) if value}
        model = row["model"]
        require(row["weights_sha256"] == b6["weight_sha256"], "Monthly frozen weights differ")
    else:
        eligible = set(json.loads(field)["cells"])
        model = json.loads((ROOT/"docs/reports/monthly-selection/model.json").read_bytes())
        require(model["weight_sha256"] == b6["weight_sha256"], "September frozen weights differ")
        model = model["model"]
    require(len(eligible) == b6["eligible_cells"], "B6 cell denominator differs")
    with (folder/"cells.csv").open(encoding="utf8",newline="") as stream:
        check_cells(csv.DictReader(stream), ocean, measured, eligible, estimated)
    return dict(b7_sha256=digest(summary_bytes), cells_sha256=summary["output_cells_sha256"], raw_sha256=raw_hashes,
                products=products, model=model, weights_sha256=b6["weight_sha256"], mask_sha256=MASK_SHA,
                domain=list(BOUNDS), sea_cells=len(ocean), forecast_audit_sha256=summary["forecast_audit_sha256"])


def accept(candidate, work):
    with ZipFile(candidate) as archive:
        manifest_bytes = archive.read("release.json")
        manifest = json.loads(manifest_bytes)
        catalog = manifest["desktop_demo"]["catalog"]
        require(catalog["schema"] == "ocean-classroom-dates/v1" and catalog["stage"] == "private-qa",
                "Expected a sealed private QA candidate")
        require(unwrap(archive.read(CATALOG_FILE),"window.OceanClassroomDates=") == catalog,
                "Browser and service calendars differ")
        days = catalog["days"]
        require(days and catalog["default_day"] in days, "Empty candidate or unavailable default date")
        for day in days:
            require(date.fromisoformat(day).isoformat() == day and "2024-07-01" <= day <= "2024-09-30",
                    "Day outside the approved historical study")
        inventory = inputs()
        registered = json.loads((INTAKE/"forecast-audit/receipt.json").read_bytes())
        order = sorted(days, key=lambda day:(day != catalog["default_day"],day))
        accepted = {day:audit_day(archive, day, days[day], work, inventory, registered) for day in order}
    # Regenerate every displayed layer, historical observation, frozen forecast, browser resource
    # and API from checked originals and the pinned parent, including unlisted zip members.
    layers = work / "display"
    has_period = any(v.get("sources",{}).get("study_raster_validation_sha256") for v in days.values())
    has_pilot = any(v.get("sources",{}).get("arcgis_validation_sha256") for v in days.values())
    if has_period:
        require(has_pilot and set(days) == set(json.loads(TRANSFER_PROOF.read_bytes())["days"]) | {PILOT},
                "Unregistered full-period raster scope")
    if has_pilot and not has_period:
        require(set(days) == {PILOT}, "Unregistered supplemental study period")
        parent_dates = set(json.loads(TRANSFER_PROOF.read_bytes())["days"]) | {PILOT}
        for day in sorted(parent_dates - {PILOT}):
            original = work / "original-atlas" / day
            original.mkdir(parents=True)
            replay_atlas(INTAKE/day, original, registered)
        rebuild_display(parent_dates, layers)
    else:
        rebuild_display(days, layers)
    if has_pilot or any(day != "2024-09-02" and v.get("sources",{}).get("estimate_validation_sha256") for day,v in days.items()):
        candidate_layers = work / "replayed-display"
        rebuild_transfer(None, original=layers, display=candidate_layers, atlas=work/"replayed-atlas",
                         parent_atlas=work/"original-atlas")
        layers = candidate_layers
    if has_pilot:
        pilot_layers = work / "supplemental-display"
        rebuild_pilot(layers, pilot_layers)
        if has_period:
            complete = work/"replayed-period"
            rebuilt_period = render_period(base=layers,display=complete,parent_atlas=work/"replayed-atlas",
                atlas=work/"period-render-audit",pilot_display=pilot_layers,pilot_atlas=work/"pilot-atlas")
            require(rebuilt_period and len(rebuilt_period[0])==92,"Incomplete full-period replay")
            layers = complete
        else:
            layers = pilot_layers
    request = {**catalog,"days":{d:{"forecast":v["forecast"]} for d,v in days.items()}}
    source = work/"catalog.json"
    source.write_bytes(canonical(request))
    rebuilt = build(BASE, layers, work/"expected.zip", source, JULY_SEAL if any(d.startswith("2024-07") for d in days) else None)
    require(sha_file(candidate) == rebuilt, "Candidate differs from independent reconstruction from originals")
    return {"schema":"ocean-classroom-acceptance/v1", "candidate_sha256":rebuilt,
            "candidate_release_id":"sha256:"+digest(manifest_bytes), "days":accepted}


def verified_package(candidate, approval, target):
    with ZipFile(candidate) as old, ZipFile(target,"x") as new:
        manifest_bytes = old.read("release.json")
        require(sha_file(candidate) == approval["candidate_sha256"] and
                "sha256:"+digest(manifest_bytes) == approval["candidate_release_id"], "Candidate changed after audit")
        manifest = json.loads(manifest_bytes)
        catalog = manifest["desktop_demo"]["catalog"]
        require(set(catalog["days"]) == set(approval["days"]), "Approved date set differs from candidate")
        catalog["stage"] = "verified"
        catalog["acceptance_sha256"] = digest(canonical(approval))
        updates = {CATALOG_FILE:b"window.OceanClassroomDates="+canonical(catalog)+b";"}
        manifest["desktop_demo"]["acceptance"] = approval
        manifest["files"][CATALOG_FILE] = digest(updates[CATALOG_FILE])
        updates["release.json"] = json.dumps(manifest, sort_keys=True).encode()
        for name in sorted(old.namelist()):
            new.writestr(ZipInfo(name,date_time=(2026,12,2,0,0,0)), updates[name] if name in updates else old.read(name),
                         compress_type=ZIP_DEFLATED)
    return {"archive_sha256":sha_file(target), "release_id":"sha256:"+digest(updates["release.json"])}


def stored(store, ref):
    name = ref["archive_sha256"]
    require(re.fullmatch("[0-9a-f]{64}",name) is not None, "Invalid verified package identity")
    archive = store/(name+".zip")
    require(sha_file(archive) == name, "Verified archive digest mismatch")
    with ZipFile(archive) as source:
        data = source.read("release.json")
        require("sha256:"+digest(data) == ref["release_id"], "Verified release digest mismatch")
        manifest = json.loads(data)
        verify_classroom_catalog(manifest,source.read(CATALOG_FILE))


def select(store, candidate=None):
    store.mkdir(parents=True, exist_ok=True)
    with exclusive(store/".select.lock") as held:
        require(held, "Another verifier owns this release store")
        pointer = store/"verified.json"
        old = json.loads(pointer.read_bytes()) if pointer.exists() else {"current":None,"previous":None}
        if old["current"] and candidate is not None:
            stored(store,old["current"])
        if candidate is None:
            ref = old["previous"]
            require(ref, "No earlier verified release to restore")
        else:
            with TemporaryDirectory(dir=store) as staging:
                work = Path(staging)
                approval = accept(candidate,work)
                generated = work/"accepted.zip"
                ref = verified_package(candidate,approval,generated)
                dest = store/(ref["archive_sha256"]+".zip")
                if not dest.exists():
                    os.link(generated,dest)
        stored(store,ref)
        if ref != old["current"]:
            write_json(pointer,{"current":ref,"previous":old["current"]})
        return ref


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--candidate",type=Path)
    mode.add_argument("--rollback",action="store_true")
    cli.add_argument("--store",type=Path,default=WORK/"verified-packages")
    args=cli.parse_args()
    print(json.dumps(select(args.store, args.candidate)))
