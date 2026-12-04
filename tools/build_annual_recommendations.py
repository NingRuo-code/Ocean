"""Expand the accepted public site to the individually checked frozen 2024 dates."""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from build_private_year import digest
from build_public_region import ROOT, WEB, checked, encoded, replace_once, sha
from prepare_annual_recommendations import FROZEN, YEAR

PARENT = "4f9236f7208d3759b51c49cc369f1c9d87297e6057bb44bb6e063231a40ba0cd"
SCHOOL = "4f0ac58e31b2d986abc06260365c0adfe5c3fc3ad82e58c943bc88931bda17c7"
ASSETS = ROOT/"deploy/public-v2/shared-chart"


def thermal_observations(directory):
    manifest = json.loads(checked((directory/"manifest.json").read_bytes(),
                          "c7114c866364f988c4938138af611a2ebb369980be8ff19a3bf77c3477b2736b"))
    if manifest["r4_archive_sha256"] != "a9efce77af138ac32b064981d39e139f6369b4dc074c1c387039f2e386a61bff":
        raise ValueError("Wrong original regional dataset")
    rows = {}
    for day, ref in manifest["dates"].items():
        receipt = json.loads(checked((directory/(day+".json")).read_bytes(),ref["sha256"]))
        if receipt["date"] != day:
            raise ValueError("Thermal observation date mismatch")
        rows[day] = {cell:dict(detected=v["independent_detected"],negative=v["independent_valid_negative"],
                               remaining=v["remaining"],source="NOAA ACSPO L3S v2.81",doi="10.5067/GHLDY-3S281")
                     for cell,v in receipt["cells"].items() if v["independent_detected"] or v["independent_valid_negative"]}
    return rows


def build(site, annual, spec, thermal, output):
    if digest(site)!=PARENT or digest(annual)!=SCHOOL or spec["source_release"]!=FROZEN:
        raise ValueError("Unexpected parent package")
    if spec["authorization"]!="annual-regional-2024" or sorted(spec["days"])!=YEAR:
        raise ValueError("Wrong authorized dates")
    output.parent.mkdir(parents=True,exist_ok=True)
    with ZipFile(site) as parent, ZipFile(annual) as year, TemporaryDirectory(dir=output.parent) as tmp:
        previous = parent.read("release.json")
        old = json.loads(previous)
        source = json.loads(checked(year.read("release.json"),FROZEN.split(":")[1]))
        config_path = "region-products/catalog.json"
        config = json.loads(checked(year.read(config_path),source["files"][config_path]))
        catalog = config["desktop_demo"]["catalog"]
        if sorted(catalog["days"])!=YEAR or catalog["stage"]!="private-qa":
            raise ValueError("Unexpected frozen catalog")
        q76 = json.loads((ROOT/"docs/reports/desktop-demo-2026-12-08/public-query-dates-q76.json").read_bytes())["days"]
        if sorted(q76)!=old["region_days"] or sorted(d for d,r in spec["days"].items() if r["q76"])!=sorted(q76):
            raise ValueError("Previous approved selection differs")
        for day, row in spec["days"].items():
            for code in (row["query_sha256"],row["example"]["sha256"]):
                if len(bytes.fromhex(code))!=32: raise ValueError("Invalid verification digest")
            if day in q76 and row["query_sha256"]!=q76[day]["query_sha256"]:
                raise ValueError("Previously approved query differs")
        examples = {d:{k:r["example"][k] for k in ("lon","lat","radius_km","cell")} for d,r in spec["days"].items()}
        catalog.update(stage="scoped-public",examples=examples)
        staged = Path(tmp)/"release.zip"
        files = {}
        with ZipFile(staged,"x") as dest:
            def write(name,data):
                if name in files: raise ValueError("Duplicate member "+name)
                dest.writestr(ZipInfo(name),data,compress_type=ZIP_DEFLATED)
                files[name]=sha(data)
            for name, pin in sorted(old["files"].items()):
                body = checked(parent.read(name),pin)
                if name==config_path: continue
                if name=="server.py":
                    s=replace_once(body.decode(),'{"days": sorted(catalog["days"]),','{"days": sorted(catalog["days"]), "examples": catalog["examples"],')
                    body=replace_once(s,'app.mount("/", legacy_server.app)','from cell_fronts import create_front_router\napp.include_router(create_front_router(root, catalog, identity["release_id"]))\napp.mount("/", legacy_server.app)').encode()
                elif name==WEB+"index.html":
                    s=body.decode()
                    start=s.index('<section class="view wide" data-view="region"')
                    end=s.index("</section>",start)+len("</section>")
                    body=(s[:start]+(ASSETS/"footer.html").read_text(encoding="utf8").strip()+s[end:]).encode()
                elif name==WEB+"region.js":
                    body=(ASSETS/"region.js").read_text(encoding="utf8").encode()
                elif name==WEB+"prototype-fishing.js":
                    body=replace_once(body.decode(),"regionalDays=new Set("+json.dumps(old["region_days"])+")",
                                      "regionalDays=new Set("+json.dumps(YEAR)+")").encode()
                write(name,body)
            # These are registered query inputs under the server-only root. No raw or private site members are copied.
            for relative, pin in sorted(config["files"].items()):
                name="region-products/"+relative
                if source["files"][name]!=pin: raise ValueError("Invalid school catalog "+relative)
                if name in files:
                    if files[name]!=pin: raise ValueError("Different regional product "+relative)
                else:
                    write(name,checked(year.read(name),pin))
            write(config_path,encoded(config))
            write("region-products/thermal-observations.json",encoded(thermal))
            write("cell_fronts.py",(ASSETS/"cell_fronts.py").read_text(encoding="utf8").encode())
            old.update(region_days=YEAR,parent_package_sha256=PARENT,parent_release_id="sha256:"+sha(previous),
                       query_receipt_sha256=sha(encoded(spec)),files=files)
            manifest=encoded(old)
            dest.writestr(ZipInfo("release.json"),manifest,compress_type=ZIP_DEFLATED)
        os.link(staged,output)
    return {"days":len(YEAR),"release_id":"sha256:"+sha(manifest),"package_sha256":digest(output),"bytes":output.stat().st_size}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("site","annual","spec","thermal","output"): p.add_argument(key,type=Path)
    args=p.parse_args()
    print(json.dumps(build(args.site,args.annual,json.loads(args.spec.read_bytes()),thermal_observations(args.thermal),args.output)))
