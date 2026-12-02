"""Assemble the existing site and the 366-day query dataset for private loopback QA."""
import argparse
import hashlib
import json
import os
import tempfile
import zipfile
from contextlib import nullcontext
from datetime import date, timedelta
from pathlib import Path

from build_public_region import ROOT, R4_SHA, WEB, checked, encoded, environment, replace_once, sha
from school_numeric_months import MonthlyTables


SITE_SHA = "5143e7ebb93132999de33b231747f44ab922e34c03322329881cd9925fa4eb15"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def build(site, r4, school, school_sha, audit, destination):
    if destination.exists():
        raise FileExistsError(destination)
    for path, expected in ((site, SITE_SHA), (r4, R4_SHA)):
        if digest(path) != expected:
            raise ValueError("Unexpected input package " + path.name)
    atlas = json.loads((audit / "period-raster-r4.json").read_bytes())
    if atlas["archive_sha256"] != R4_SHA:
        raise ValueError("Wrong regional audit")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as td:
        path = Path(td) / "candidate.zip"
        if school.is_dir():
            source = nullcontext(MonthlyTables(school, school_sha))
        else:
            if digest(school) != school_sha:
                raise ValueError("School aggregate digest differs")
            source = zipfile.ZipFile(school)
        with (zipfile.ZipFile(site) as web, zipfile.ZipFile(r4) as old, source as incoming,
              zipfile.ZipFile(path, "x") as out):
            site_index = json.loads(web.read("release.json"))
            regional = json.loads(old.read("release.json"))
            new = json.loads(incoming.read("catalog.json"))
            old_days = regional["desktop_demo"]["catalog"]["days"]
            if new["scope"] != "private-regional-aggregates" or len(old_days) != 92 or len(new["days"]) != 274:
                raise ValueError("Unexpected source scope")
            dates = set(old_days) | set(new["days"])
            if dates != {str(date(2024,1,1) + timedelta(days=n)) for n in range(366)}:
                raise ValueError("Overlapping or incomplete year")
            files, products, entries, sources = {}, {}, {}, {}
            def write(name, data):
                code = sha(data)
                if name in files:
                    if files[name] != code:
                        raise ValueError("Conflicting product " + name)
                else:
                    out.writestr(zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED)
                    files[name] = code
                return code
            def product(name, data):
                code = write("region-products/" + name, data)
                products[name] = code
                return {"file": name, "sha256": code}
            for name, checksum in sorted(site_index["files"].items()):
                if name.startswith("region-products/"):
                    continue
                data = checked(web.read(name), checksum)
                if name == "server.py":
                    data = (ROOT / "deploy/private-year/server.py").read_text(encoding="utf8").encode()
                if name == WEB + "region.js":
                    label = 'e.sst_center_c.toFixed(1)+" °C（0.5 °C 分档）"'
                    data = replace_once(data.decode(), label,
                        'e.sst_center_c.toFixed(e.sst_bin_c===0.5?1:2)+" °C"+(e.sst_bin_c===0.5?"（0.5 °C 分档）":"")').encode()
                write(name, data)
            def original(name, expected):
                if regional["files"].get(name) != expected:
                    raise ValueError("Unregistered R4 member " + name)
                return checked(old.read(name), expected)
            for day, entry in sorted(old_days.items()):
                entries[day] = entry
                old_products = entry["products"]
                field = old_products["prediction"]
                product(field["file"], original(field["file"], field["sha256"]))
                if entry["forecast"] == "september":
                    name = WEB + "data/september/B/days/" + day + ".json"
                    product(name, original(name, regional["files"][name]))
                history = dict(entry["history_sha256"])
                history.update({day: old_products["effort"]["sha256"]})
                history.update({d: ref["product_sha256"] for d,ref in entry["forecast_inputs"].items()})
                for when, code in history.items():
                    name = WEB + "data/effort/" + when + ".json"
                    if name not in products:
                        raw = original(name, code)
                        product(name, raw)
                        sources[when] = json.loads(raw)["source_sha256"]
                    if products[name] != code:
                        raise ValueError("Conflicting R4 effort " + when)
                cells = (audit / "coverage-atlas-study-raster-r4" / day / "cells.csv").read_bytes()
                checked(cells, atlas["dates"][day]["cells_sha256"])
                sst = old_products["sst"]
                old_products["query_environment"] = product("environment-" + day + ".json",
                    environment(cells, original(sst["file"], sst["sha256"]), day))
            def read_new(ref, name):
                if ref["file"] != name or new["files"].get(name) != ref["sha256"]:
                    raise ValueError("Unregistered school member " + name)
                return checked(incoming.read(name), ref["sha256"])
            for day, ref in sorted(new["effort"].items()):
                name = WEB + "data/effort/" + day + ".json"
                raw = read_new(ref, name)
                source = json.loads(raw)["source_sha256"]
                if source != ref["source_sha256"] or sources.setdefault(day, source) != source:
                    raise ValueError("Regional original differs on " + day)
                if name not in products:
                    product(name, raw)
            def effort_ref(day):
                name = WEB + "data/effort/" + day + ".json"
                return {"file": name, "sha256": products[name]}
            for day, row in sorted(new["days"].items()):
                prediction = row["prediction"]
                scene = row["environment"]
                product(prediction["file"], read_new(prediction, "annual-forecast/" + day + ".js"))
                product(scene["file"], read_new(scene, "annual-environment/" + day + ".json"))
                for when, code in row["inputs"].items():
                    if sources[when] != code:
                        raise ValueError("Different forecast input " + when)
                history = [str(date.fromisoformat(day) - timedelta(days=i)) for i in range(1,7)]
                entries[day] = {"forecast": "monthly", "products": {"prediction": prediction, "effort": effort_ref(day),
                                 "query_environment": scene}, "history_sha256": {d: effort_ref(d)["sha256"] for d in history},
                                 "forecast_inputs": {d: {"product_sha256": effort_ref(d)["sha256"]} for d in row["inputs"]}}
            desktop = {"catalog": {"days": entries, "stage": "private-qa", "query_api": "ocean-classroom-query/v1"}}
            write("region-products/catalog.json", encoded({"desktop_demo": desktop, "files": products}))
            manifest = encoded({"base_commit": site_index["base_commit"], "parent_package_sha256": SITE_SHA,
                                "school_aggregate_sha256": school_sha, "third_quarter_package": R4_SHA,
                                "desktop_demo": desktop, "files": files})
            out.writestr(zipfile.ZipInfo("release.json"), manifest, compress_type=zipfile.ZIP_DEFLATED)
        os.link(path, destination)
    return {"private_days": len(entries), "sha256": digest(destination), "release_id": "sha256:" + sha(manifest),
            "bytes": destination.stat().st_size}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ("site", "r4", "school", "audit", "output"):
        cli.add_argument("--" + arg, type=Path, required=True)
    cli.add_argument("--school-sha", required=True)
    args = cli.parse_args()
    print(json.dumps(build(args.site,args.r4,args.school,args.school_sha,args.audit,args.output)))
