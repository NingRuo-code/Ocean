"""Rebuild a private one-day pilot display from the R2 parent and the registered GFW tile validation."""
from datetime import date,timedelta
import json
from pathlib import Path

from classroom_source_inventory import sha_file
from ocean_continuation import ROOT,exclusive,write_json
from package_desktop_demo import digest,verify_estimates
from prepare_desktop_demo_layers import compact


DAY="2024-09-02"
BASE=ROOT/"outputs/desktop-demo-20261208/study-all-92-r2"
DEST=BASE.with_name("study-0902-arcgis-r3b")
PROOF=ROOT/"docs/reports/desktop-demo-2026-12-08/arcgis-effort-transfer-validation.json"


def build(base=BASE, destination=DEST):
    history=[str(date.fromisoformat(DAY)-timedelta(days=d)) for d in range(8)]
    source=base/"provenance.json"
    parent=json.loads(source.read_bytes())
    signature=sha_file(PROOF)
    pilot=parent["daily_provenance"][DAY]
    pilot["arcgis_validation_sha256"]=signature
    files=[f"day/{DAY}.js",f"sst/{DAY}.js",*[f"effort/{d}.json" for d in history]]
    jobs={d:parent["effort"]["days"][d] for d in history}
    hashes={}
    with exclusive(destination.parent/(destination.name+".lock")) as held:
        if not held:
            return
        destination.mkdir(exist_ok=True)
        for key in files:
            data=(base/key).read_bytes()
            if digest(data)!=parent["files"][key]:
                raise ValueError(key)
            if key==f"effort/{DAY}.json":
                layer=json.loads(data)
                verify_estimates(DAY,layer)
                for item in json.loads(PROOF.read_bytes())["eligible_estimates"]:
                    cell=item["cell"]
                    y,x=divmod(cell,128)
                    layer["estimated_cells"].append(dict(cell=cell,lon=118.125+x/4,lat=18.125+y/4,
                                                        hours=item["hours"],method="arcgis"))
                layer["estimated_cells"].sort(key=lambda r:r["cell"])
                layer["arcgis_validation_sha256"]=signature
                verify_estimates(DAY,layer)
                data=(compact(layer)+"\n").encode()
                jobs[DAY]["output_sha256"]=digest(data)
            path=destination/key
            path.parent.mkdir(exist_ok=True)
            if path.exists() and path.read_bytes()!=data:
                raise ValueError("Choose a new edition for changed inputs")
            if not path.exists():
                temp=path.with_suffix(".pending")
                temp.write_bytes(data)
                temp.replace(path)
            hashes[key]=digest(data)
        result=dict(status="private_preview",bbox=parent["bbox"],parent_provenance_sha256=sha_file(source),
                    daily_provenance={d:parent["daily_provenance"][d] for d in history},
                    effort={"source":parent["effort"]["source"],"days":jobs},files=hashes)
        path=destination/"provenance.json"
        if path.exists() and json.loads(path.read_bytes())!=result:
            raise ValueError("Choose a new edition for revised provenance")
        if not path.exists():
            write_json(path,result)
        request=destination.parent/"pilot-arcgis-private-request.json"
        write_json(request,dict(schema="ocean-classroom-dates/v1",stage="private-qa",default_day=DAY,
                                days={DAY:{"forecast":"september"}}))
        print(destination,sha_file(path))


if __name__=="__main__":
    build()
