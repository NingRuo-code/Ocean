"""Build the private classroom viewer from desktop R1 and verified display aggregates."""

import argparse
import hashlib
import json
import os
import re
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
PARENT_SHA256 = "7b5ab17e4d55612ffec90cf8e9768ebf26949811acb25b16fff10dbc4f8eac6e"
WEB = "frontend/prototype/"
VIEWER_FILES = (
    "september.html", "chart-navigation.js", "september.js", "regional-forecast.js",
    "prototype-fishing.js", "prototype-data.js", "prototype-embedded-view.js", "prototype-shell.js",
    "styles/september.css", "styles/regional-forecast.css",
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def pilot_estimates(day, layer):
    receipt = ROOT/"docs/reports/desktop-demo-2026-12-08/effort-temporal-validation.json"
    raw = receipt.read_bytes()
    proof = json.loads(raw)
    if (proof["date"] != day or proof["display_only"] is not True or
            layer.get("estimate_validation_sha256") != digest(raw)):
        raise ValueError(f"{day} estimates have no registered same-day validation")
    expected = {}
    folder = ROOT/"outputs/ocean-continuation/coverage"/day
    for method,filename,key,value in (
        ("temporal","effort-temporal.json","output_sha256","estimated_fishing_hours"),
        ("spatial","effort-fill.json","spatial_sha256","vessel_hours"),
    ):
        data = (folder/filename).read_bytes()
        if digest(data) != proof[key]:
            raise ValueError(f"{day} {method} estimates differ from the holdout receipt")
        for row in json.loads(data)["estimates"]:
            expected[row["cell"]] = (method,row[value])
    if layer.get("arcgis_validation_sha256"):
        source = receipt.with_name("arcgis-effort-transfer-validation.json")
        signed = source.read_bytes()
        supplemental = json.loads(signed)
        domain = json.loads(receipt.with_name("arcgis-effort-0902.json").read_bytes())
        if (domain["day"] != day or supplemental["display_only"] is not True or
                digest(signed) != layer["arcgis_validation_sha256"] or
                supplemental["protocol_sha256"] != digest(receipt.with_name("arcgis-effort-transfer-protocol.md").read_bytes())):
            raise ValueError("ArcGIS estimate validation identity differs")
        for item in supplemental["eligible_estimates"]:
            cell = item["cell"]
            group = supplemental["scores"][item["group"]]
            if (cell in expected or str(cell) not in domain["unresolved_cells_with_activity"] or
                    item["group"] not in supplemental["qualifying_groups"] or set(group)!={"7","8","9"} or
                    not all(m["passed"] and m["mae"]<m["previous_mae"] for m in group.values())):
                raise ValueError(f"Unregistered 09-02 ArcGIS estimate at {cell}")
            expected[cell]=("arcgis",item["hours"])
    return expected


def transfer_estimates(day, layer):
    directory = ROOT/"outputs/classroom-source-intake-20261202/effort-transfer-91"
    proof_bytes = (ROOT/"docs/reports/desktop-demo-2026-12-08/effort-91-transfer-validation.json").read_bytes()
    proof = json.loads(proof_bytes)
    if (digest(proof_bytes) != layer.get("estimate_validation_sha256") or
            (directory/"validation.json").read_bytes() != proof_bytes or day not in proof["days"]):
        raise ValueError(f"{day} estimates have no registered transfer validation")
    registered = proof["days"][day]
    raw = (directory/(day+".json")).read_bytes()
    batch = json.loads(raw)
    if (digest(raw) != registered["sha256"] or registered["date"] != day or batch["date"] != day or
            not batch["raw_sha256"] == registered["raw_sha256"] == proof["source_hashes"][day] == layer["source_sha256"] or
            len(batch["estimates"]) != registered["estimated"]):
        raise ValueError(f"{day} registered estimate products or original observation differ")
    expected = {}
    target = date.fromisoformat(day)
    for row in batch["estimates"]:
        before,after = row["before"],row["after"]
        if (row["group"] not in proof["temporal_groups"] or row["method"] != "temporal" or
                before not in proof["source_hashes"] or after not in proof["source_hashes"] or
                not 1 <= (target-date.fromisoformat(before)).days <= 3 or
                not 1 <= (date.fromisoformat(after)-target).days <= 3 or row["cell"] in expected):
            raise ValueError(f"{day} estimate has unapproved donors, group or method")
        expected[row["cell"]] = ("temporal",row["hours"])
    if "study_raster_validation_sha256" in layer:
        register_period_raster(day, layer, expected)
    return expected


def register_period_raster(day, layer, expected):
    folder = ROOT/"outputs/classroom-source-intake-20261202/arcgis-effort-census"
    proof = (folder/"validated/validation.json").read_bytes()
    scores = json.loads(proof)
    census = json.loads((folder/"complete.json").read_bytes())
    protocol = ROOT/"docs/reports/desktop-demo-2026-12-08/arcgis-study-period-protocol.md"
    registered = scores["dates"][day]
    values = (folder/"validated"/(day+".json")).read_bytes()
    rows = json.loads(values)
    if (day=="2024-09-02" or len(scores["dates"])!=91 or len(census["days"])!=92 or
            layer["study_raster_validation_sha256"]!=digest(proof) or not scores["retrospective_only"] or
            not scores["protocol_sha256"]==rows["protocol_sha256"]==digest(protocol.read_bytes()) or
            registered["sha256"]!=digest(values) or rows["day"]!=day or
            census["days"][day]["sha256"]!=rows["census_sha256"] or
            scores["real_input_sha256"][day]!=layer["source_sha256"] or len(rows["estimates"])!=registered["estimates"]):
        raise ValueError(f"{day} unregistered complete-period raster comparison")
    required = {m+"_"+part for m in ("07","08","09") for part in ("inside","outside")}
    for row in rows["estimates"]:
        cell,key = row["cell"],row["validation_group"]
        group,fold,excluded = key.split("/")
        block = (cell%128)//2 + 64*((cell//128)//2)
        expected_exclusion = day if day in scores["holdout_sha256"] else "all"
        splits = scores["groups"][key]
        if (not group in {"nearshore_low","nearshore_active","offshore_low","offshore_active"} or
                excluded!=expected_exclusion or fold!=str(block%5) or set(splits)!=required or row["method"]!="arcgis" or
                cell in expected or not all(v["passed"] and v["pairs"]>=30 and v["days"]>=5 and v["blocks"]>=8
                and v["mae"]<v["previous_mae"] for v in splits.values())):
            raise ValueError(f"{day} spatial or temporal validation failed at {cell}")
        expected[cell] = ("arcgis",row["hours"])


def verify_estimates(day, layer):
    if not layer.get("estimated_cells") and not any(layer.get(k) for k in
            ("estimate_validation_sha256","arcgis_validation_sha256","study_raster_validation_sha256")):
        return
    expected = pilot_estimates(day,layer) if day == "2024-09-02" else transfer_estimates(day,layer)
    observed = {(p["lon"],p["lat"]) for p in layer["cells"]}
    actual = {}
    for row in layer.get("estimated_cells",[]):
        cell = row["cell"]
        center = (118.125+(cell%128)/4,18.125+(cell//128)/4)
        if center != (row["lon"],row["lat"]) or center in observed or cell in actual:
            raise ValueError(f"{day} invalid or overlapping estimate {cell}")
        actual[cell] = (row["method"],row["hours"])
    if actual != expected:
        raise ValueError(f"{day} estimates differ from validated spatial/temporal groups")


def verified_layers(directory):
    evidence = (directory / "provenance.json").read_bytes()
    sources = json.loads(evidence)
    if not sources.get("files"):
        raise ValueError("The layer manifest contains no files")
    audit = json.loads((ROOT / "docs/reports/desktop-demo-2026-12-08/effort-summary.json").read_bytes())
    members = {WEB + "data/effort/provenance.json": evidence}
    for name, expected_digest in sources["files"].items():
        match = re.fullmatch(r"(day|sst|effort)/(\d{4}-\d\d-\d\d)\.(js|json)", name)
        field = re.fullmatch(r"monthly/(\d{4}-\d\d-\d\d)-([a-f0-9]{64})\.js", name)
        if not field and (not match or (match[1] == "effort") != (match[3] == "json")):
            raise ValueError(f"Unexpected layer path: {name}")
        day = date.fromisoformat(field[1] if field else match[2]).isoformat()
        if field and field[2] != expected_digest:
            raise ValueError(f"Monthly filename must identify its contents: {name}")
        if match and match[1] == "effort" and day in audit["raw_sha256_by_day"]:
            if sources["effort"]["days"][day]["sha256"] != audit["raw_sha256_by_day"][day]:
                raise ValueError(f"Daily effort source differs from the existing audit: {day}")
        data = (directory / name).read_bytes()
        if digest(data) != expected_digest:
            raise ValueError(f"Display aggregate differs from its source manifest: {name}")
        if match and match[1] == "effort":
            effort = json.loads(data)
            certified = sources.get("daily_provenance",{}).get(day,{}).get("estimate_validation_sha256")
            if effort.get("estimate_validation_sha256") != certified:
                raise ValueError(f"Estimate identity differs from day provenance: {day}")
            supplemental = sources.get("daily_provenance",{}).get(day,{}).get("arcgis_validation_sha256")
            if effort.get("arcgis_validation_sha256")!=supplemental or (supplemental and day!="2024-09-02"):
                raise ValueError(f"Unregistered supplemental estimate identity for {day}")
            period = sources.get("daily_provenance",{}).get(day,{}).get("study_raster_validation_sha256")
            if effort.get("study_raster_validation_sha256")!=period or (period and day=="2024-09-02"):
                raise ValueError(f"Unexpected full-study estimate identity for {day}")
            verify_estimates(day,effort)
        members[WEB + "data/" + name] = data
    return members


def unwrap(data, prefix):
    source = data.decode().strip()
    if not source.startswith(prefix):
        raise ValueError("Unexpected archive wrapper")
    return json.loads(source[len(prefix):].rstrip(";"))


def preview_catalog(request, layers, base, july_seal=None):
    stage = request.get("stage")
    if request.get("schema") != "ocean-classroom-dates/v1" or stage not in {"preview", "private-qa"}:
        raise ValueError("Build a preview or private-qa candidate; generate its verified release with tools/promote_classroom_catalog.py")
    days = request["days"]
    if not days or request["default_day"] not in days:
        raise ValueError("Provide at least one date and a matching default")
    entries = {}
    provenance = json.loads(layers[WEB + "data/effort/provenance.json"])
    if july_seal:
        receipt = json.loads((ROOT / "docs/reports/desktop-demo-2026-12-08/july-freeze-receipt.json").read_bytes())
        seal_bytes = july_seal.read_bytes()
        if digest(seal_bytes) != receipt["seal_sha256"]:
            raise ValueError("July seal differs from the registered Q65 receipt")
        seal = json.loads(seal_bytes)
    with ZipFile(base) as parent:
        index_name = WEB + "data/monthly/index.js"
        archive = unwrap(parent.read(index_name), "window.OceanMonthlyArchive=")
        extended = False
        for day, spec in sorted(days.items()):
            if date.fromisoformat(day).isoformat() != day:
                raise ValueError(f"Invalid ISO date: {day}")
            adapter = spec["forecast"]
            if adapter == "september":
                row_name = WEB + f"data/september/B/days/{day}.json"
                row = json.loads(parent.read(row_name))
                if row["day"] != day or row["experiment"] != "B":
                    raise ValueError(f"Prediction identity differs for {day}")
                field = row["field_file"]
                if not re.fullmatch(r"\.\./fields/[a-f0-9]{64}\.json", field):
                    raise ValueError(f"Invalid prediction field reference for {day}")
                field_name = WEB + "data/september/B/" + field.removeprefix("../")
                forecast = parent.read(field_name)
                if digest(forecast) != Path(field_name).stem:
                    raise ValueError(f"Prediction field digest differs for {day}")
            elif adapter == "monthly":
                if day.startswith("2024-07-"):
                    if not july_seal:
                        raise ValueError("A July classroom day requires the registered Q65 seal")
                    frozen = seal["days"][day]
                    spec = {**spec, "field": frozen["field"]}
                    if not re.fullmatch(re.escape(day) + "-[a-f0-9]{64}\\.js", spec["field"]):
                        raise ValueError("Invalid sealed July field path")
                    contents = (july_seal.parent / "archive" / spec["field"]).read_bytes()
                    if digest(contents) != frozen["sha256"]:
                        raise ValueError(f"July field differs from its seal: {day}")
                    layers[WEB + "data/monthly/" + spec["field"]] = contents
                field = spec.get("field") or archive["days"].get(day, {}).get("file")
                if not field:
                    raise ValueError(f"No monthly field for {day}")
                if not re.fullmatch(re.escape(day) + r"-[a-f0-9]{64}\.js", field):
                    raise ValueError(f"Invalid monthly archive reference for {day}")
                field_name = WEB + "data/monthly/" + field
                forecast = layers.get(field_name)
                if forecast is None:
                    forecast = parent.read(field_name)
                if digest(forecast) != field[-67:-3]:
                    raise ValueError(f"Monthly field digest differs for {day}")
                row = unwrap(forecast, f'(window.OceanRegionalDays ||= {{}})["{day}"]=')
                if day.startswith("2024-07-") and (
                    row["weights_sha256"] != seal["weight_sha256"] or row["model"] != seal["model"]
                    or row["inputs"] != frozen["inputs"] or row["cutoff"] != frozen["cutoff"]
                ):
                    raise ValueError(f"July field identity differs from its Q65 seal: {day}")
                target = date.fromisoformat(day)
                expected_inputs = {(target-timedelta(days=i)).isoformat() for i in (5,6,7)}
                if row["day"] != day or set(row["inputs"]) != expected_inputs or not re.fullmatch("[0-9a-f]{64}",row["weights_sha256"]):
                    raise ValueError(f"Monthly input or weight identity differs for {day}")
                if row["grid"] != archive["grid"] or row["shape"] != archive["shape"]:
                    raise ValueError(f"Grid differs from the regional viewer for {day}")
                if spec.get("field"):
                    item = archive["days"].get(day,{})
                    archive["days"][day] = {**item,"file":field,"count":row["count"],
                        "revisions":sorted(set(item.get("revisions",[])) | {field})}
                    extended = True
            else:
                raise ValueError(f"Unsupported forecast adapter: {adapter}")
            products = {}
            for kind, filename in [("front", f"day/{day}.js"), ("sst", f"sst/{day}.js"), ("effort", f"effort/{day}.json")]:
                path = WEB + "data/" + filename
                if path not in layers:
                    raise ValueError(f"No verified {kind} file for {day}")
                products[kind] = {"file":path, "sha256":digest(layers[path])}
            products["prediction"] = {"file":field_name, "sha256":digest(forecast)}
            entries[day] = {"forecast":adapter, "products":products}
            if adapter == "september" and stage == "private-qa":
                entries[day]["archive_revision"] = digest(parent.read(WEB+"data/september/B/site-seal.json"))
                entries[day]["version"] = row["version"]
                entries[day]["lead_days"] = row["lead_days"]
            if stage == "private-qa":
                target = date.fromisoformat(day)
                history = {}
                for offset in range(7):
                    iso = (target - timedelta(days=offset)).isoformat()
                    history_file = WEB + f"data/effort/{iso}.json"
                    if history_file not in layers:
                        raise ValueError(f"Missing history for {day}: {iso}")
                    history[iso] = digest(layers[history_file])
                entries[day]["history_sha256"] = history
                inputs = {}
                for iso, raw_hash in sorted(row["inputs"].items()):
                    name = WEB + f"data/effort/{iso}.json"
                    metadata = provenance["effort"]["days"].get(iso)
                    if not metadata or metadata["sha256"] != raw_hash or name not in layers:
                        raise ValueError(f"Missing original forecast evidence for {day}: {iso}")
                    inputs[iso] = {"source_sha256":raw_hash, "product_sha256":digest(layers[name])}
                entries[day]["forecast_inputs"] = inputs
            info = provenance if provenance.get("date") == day else provenance.get("daily_provenance", {}).get(day)
            if info:
                entries[day]["sources"] = {
                    "bbox":info.get("bbox"),
                    "sst_product":info["sst"].get("product"),
                    "sst_file":info["sst"].get("url"),
                    "front_file":info["front"].get("record"),
                    "front_counts":{area:case["front_line_cells"] for area,case in info.get("cases",{}).items()
                                    if area in ("main","comparison") and case.get("radius_km")==50 and "front_line_cells" in case},
                }
                if info.get("estimate_validation_sha256"):
                    entries[day]["sources"]["estimate_validation_sha256"] = info["estimate_validation_sha256"]
                if info.get("arcgis_validation_sha256"):
                    entries[day]["sources"]["arcgis_validation_sha256"] = info["arcgis_validation_sha256"]
                if info.get("study_raster_validation_sha256"):
                    entries[day]["sources"]["study_raster_validation_sha256"] = info["study_raster_validation_sha256"]
            if adapter == "monthly":
                entries[day].update(model=row["model"], weights_sha256=row["weights_sha256"])
        if extended:
            layers[index_name] = ("window.OceanMonthlyArchive="+json.dumps(archive,separators=(",", ":"))+";\n").encode()
        sample = json.loads(parent.read(WEB+"data/september/B/samples.json"))
        areas = {k:{"lon":v["lon"],"lat":v["lat"]} for k,v in sample["areas"].items()
                 if re.fullmatch(r"(low|mid|high)\d{2}",k)}
        if len(areas) != 36:
            raise ValueError("Expected 36 registered research circles")
    catalog = {"schema":request["schema"], "stage":stage,"default_day":request["default_day"],
               "days":entries, "research_areas":areas}
    if stage == "private-qa":
        catalog["query_api"] = "ocean-classroom-query/v1"
    return catalog


def build(base, layers, output, catalog=None, july_seal=None):
    if digest(base.read_bytes()) != PARENT_SHA256:
        raise ValueError("Expected the verified desktop R1 archive")
    updates = verified_layers(layers)
    for name in VIEWER_FILES:
        updates[WEB + name] = (ROOT / WEB / name).read_bytes()
    home = (ROOT / WEB / "index.html").read_text(encoding="utf8")
    if home.count("<!-- monthly-member-module -->") != 1 or home.count("<head>") != 1:
        raise ValueError("Missing classroom home insertion points")
    home = home.replace("<head>", '<head><meta name="ocean-monthly" content="enabled"><meta name="ocean-september" content="enabled">')
    updates[WEB + "index.html"] = home.replace("<!-- monthly-member-module -->", '<script src="selection-plans.js"></script>').encode()
    if catalog:
        dates = preview_catalog(json.loads(catalog.read_bytes()), updates, base, july_seal)
        data = json.dumps(dates, sort_keys=True, separators=(",", ":")).encode()
        updates[WEB + "data/classroom-dates.js"] = b"window.OceanClassroomDates=" + data + b";"
        updates[WEB + "classroom-calendar.js"] = (ROOT / WEB / "classroom-calendar.js").read_bytes()
        updates[WEB + "classroom-query.js"] = (ROOT / WEB / "classroom-query.js").read_bytes()
        updates[WEB + "selection-plans.js"] = (ROOT / WEB / "selection-plans.js").read_bytes()
        updates[WEB + "styles/classroom-calendar.css"] = (ROOT / WEB / "styles/classroom-calendar.css").read_bytes()
        scripts = b'<link rel="stylesheet" href="styles/classroom-calendar.css"><script src="data/classroom-dates.js"></script><script src="classroom-calendar.js"></script><script src="classroom-query.js"></script>'
        for name in ("index.html", "september.html"):
            updates[WEB + name] = updates[WEB + name].replace(b"<head>", b"<head>" + scripts, 1)
    updates["server.py"] = (ROOT / "deploy/public-v2/server.py").read_bytes()
    if catalog:
        for name in ("backend/app/classroom_catalog.py", "backend/app/classroom_queries.py"):
            updates[name] = (ROOT / name).read_bytes()
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(base) as parent, TemporaryDirectory(dir=output.parent) as staging:
        manifest = json.loads(parent.read("release.json"))
        manifest["desktop_demo"] = {"parent_zip_sha256": PARENT_SHA256, "date": "2024-09-02"}
        if catalog:
            manifest["desktop_demo"]["date"] = dates["default_day"]
            manifest["desktop_demo"]["catalog"] = dates
        manifest["files"].update({name: digest(data) for name, data in updates.items()})
        updates["release.json"] = json.dumps(manifest, sort_keys=True).encode()
        archive = Path(staging) / "demo.zip"
        with ZipFile(archive, "w") as candidate:
            for name in sorted(set(parent.namelist()) | updates.keys()):
                data = updates[name] if name in updates else parent.read(name)
                member = ZipInfo(name, date_time=(2026, 12, 2, 0, 0, 0))
                candidate.writestr(member, data, compress_type=ZIP_DEFLATED)
        fingerprint = digest(archive.read_bytes())
        try:
            os.link(archive, output)
        except FileExistsError:
            if digest(output.read_bytes()) != fingerprint:
                raise FileExistsError(f"Choose a new output path for this revision: {output}") from None
    return fingerprint


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("layers", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--catalog", type=Path, help="Limit this preview to the listed dates and verify their four day products")
    parser.add_argument("--july-seal", type=Path, help="Registered Q65 July seal.json, alongside its archive directory")
    args = parser.parse_args()
    print(build(args.base, args.layers, args.output, args.catalog, args.july_seal))
