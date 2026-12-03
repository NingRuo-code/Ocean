"""Build the anonymous regional site from the exact day list cleared by live QA."""
import argparse
import json
import os
import tempfile
import zipfile
from pathlib import Path

from build_private_year import SITE_SHA, digest
from build_public_region import ROOT, WEB, checked, encoded, sha


def build(annual, site, eligibility, spec, destination):
    if destination.exists():
        raise FileExistsError(destination)
    if digest(annual) != eligibility["package_sha256"] or digest(site) != SITE_SHA:
        raise ValueError("Unverified parent package")
    selected = sorted(spec["days"])
    approved = set(eligibility["public_days"]) | set(eligibility["possible_additional_dates"])
    if (spec.get("authorization") != "Q76" or set(selected) - approved or
            not set(eligibility["public_days"]) <= set(selected) or spec["source_release"] != eligibility["private_release"]):
        raise ValueError("Selection outside the approved scope")
    for row in spec["days"].values():
        if len(bytes.fromhex(row["query_sha256"])) != 32:
            raise ValueError("Missing live daily check")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as td:
        temp = Path(td)/"public.zip"
        with zipfile.ZipFile(annual) as year, zipfile.ZipFile(site) as parent, zipfile.ZipFile(temp,"x") as out:
            files = {}
            def write(name, raw):
                if name in files:
                    raise ValueError("Duplicate archive member "+name)
                files[name] = sha(raw)
                out.writestr(zipfile.ZipInfo(name),raw,compress_type=zipfile.ZIP_DEFLATED)
            ymanifest = year.read("release.json")
            if "sha256:"+sha(ymanifest) != spec["source_release"]:
                raise ValueError("Private release identity differs")
            originals = json.loads(ymanifest)["files"]
            def annual_member(name):
                return checked(year.read(name), originals[name])
            source = json.loads(annual_member("region-products/catalog.json"))
            old = json.loads(parent.read("release.json"))
            for name, checksum in sorted(old["files"].items()):
                if name.startswith("region-products/"):
                    continue
                body = checked(parent.read(name),checksum)
                if name == "server.py":
                    body = (ROOT/"deploy/private-year/server.py").read_text(encoding="utf8").encode()
                elif name == WEB+"region.js":
                    body = annual_member(name)
                write(name,body)
            entries, refs = {}, {}
            for day in selected:
                entry = source["desktop_demo"]["catalog"]["days"][day]
                entries[day] = entry
                for key in ("prediction","query_environment"):
                    item = entry["products"][key]
                    refs[item["file"]] = item["sha256"]
                if entry["forecast"] == "september":
                    name = WEB+"data/september/B/days/"+day+".json"
                    refs[name] = source["files"][name]
                efforts = {**entry["history_sha256"],day:entry["products"]["effort"]["sha256"]}
                efforts.update({d:r["product_sha256"] for d,r in entry["forecast_inputs"].items()})
                for when, code in efforts.items():
                    name = WEB+"data/effort/"+when+".json"
                    if refs.setdefault(name,code) != code:
                        raise ValueError("Conflicting effort version "+when)
            for name, code in sorted(refs.items()):
                if source["files"].get(name) != code:
                    raise ValueError("Source catalog differs "+name)
                path = "region-products/"+name
                write(path,checked(annual_member(path),code))
            catalog = {"stage":"scoped-public","days":entries,"query_api":"ocean-classroom-query/v1"}
            write("region-products/catalog.json",encoded({"desktop_demo":{"catalog":catalog},"files":refs}))
            manifest = encoded({"base_commit":old["base_commit"],"parent_package_sha256":SITE_SHA,
                                "region_days":selected,"query_receipt_sha256":sha(encoded(spec)),"files":files})
            out.writestr(zipfile.ZipInfo("release.json"),manifest,compress_type=zipfile.ZIP_DEFLATED)
        os.link(temp,destination)
    return {"days":len(selected),"release_id":"sha256:"+sha(manifest),"package_sha256":digest(destination),
            "bytes":destination.stat().st_size}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("annual","site","eligibility","spec","output"):
        parser.add_argument("--"+arg,type=Path,required=True)
    args=parser.parse_args()
    print(json.dumps(build(args.annual,args.site,json.loads(args.eligibility.read_bytes()),
                           json.loads(args.spec.read_bytes()),args.output)))
