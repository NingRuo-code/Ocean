"""Add server-side circle queries and their weekly display to the accepted 366-day release."""
import argparse
import json
import os
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from build_private_year import digest
from build_public_region import ASSETS, ROOT, WEB, checked, encoded, replace_once, sha

PARENT = "877b40c3d3d8e841b9cf7b1e9bc0d0224d88b3143cd8323ced758df5b272eac5"
PREFIX = "region-products/front-strength/"


def build(parent, grids, output):
    if digest(parent) != PARENT:
        raise ValueError("Expected the verified annual effort release")
    index_raw = (grids/"index.json").read_bytes()
    index = json.loads(index_raw)
    days = [(date(2024,1,1)+timedelta(days=i)).isoformat() for i in range(366)]
    if (sorted(index["days"]) != days or index["provenance"]["archive_md5"] != "112dff8eda6e1ad114c9573f4dd28ef0"
            or len(index["longitude"]) != 640 or len(index["latitude"]) != 540):
        raise ValueError("Unexpected source catalog")
    output.parent.mkdir(exist_ok=True,parents=True)
    with ZipFile(parent) as base, TemporaryDirectory(dir=output.parent) as tmp:
        previous = base.read("release.json")
        manifest = json.loads(previous)
        if manifest["effort_days"] != days:
            raise ValueError("Unexpected effort calendar")
        files = manifest["files"]
        staged = Path(tmp)/"candidate.zip"
        with ZipFile(staged,"x") as target:
            def put(name,data):
                target.writestr(ZipInfo(name),data,compress_type=ZIP_DEFLATED)
                files[name] = sha(data)
            for name, checksum in list(files.items()):
                data = checked(base.read(name),checksum)
                if name == "server.py":
                    source = replace_once(data.decode(),"from effort_replay import create_effort_router",
                        "from effort_replay import create_effort_router\nfrom front_strength import reader as front_reader")
                    data = replace_once(source,'(root / "annual-effort-circle.json").read_bytes())))',
                        '(root / "annual-effort-circle.json").read_bytes()), read_front=front_reader(root / "front-strength")))').encode()
                elif name == "effort_replay.py":
                    data = (ASSETS/name).read_text(encoding="utf8").encode()
                elif name == WEB+"prototype-shell.js":
                    before = 'const bars=$("bars");bars.replaceChildren();'
                    after = '\n  }\n  async function refresh('
                    old = data.decode()
                    source = (ROOT/name).read_text(encoding="utf8")
                    chart = source.split(before,1)[1].split(after,1)[0]
                    data = replace_once(old, before+old.split(before,1)[1].split(after,1)[0]+after,
                                        before+chart+after).encode()
                elif name == WEB+"index.html":
                    old_caption = "单位 °C/100 km。缺测和不可读取的日期单独标注。"
                    source = (ROOT/name).read_text(encoding="utf8")
                    caption = source.split('id="bars"></div>',1)[1].split('<p class="small">',1)[1].split("</p>",1)[0]
                    data = replace_once(data.decode(),old_caption,caption).encode()
                put(name,data)
            put("front_strength.py",(ASSETS/"front_strength.py").read_text(encoding="utf8").encode())
            put(PREFIX+"index.json",index_raw)
            for day in days:
                raw = (grids/(day+".bin")).read_bytes()
                if len(raw) != 540*640:
                    raise ValueError("Incomplete regional input on "+day)
                put(PREFIX+day+".bin",raw)
            manifest.update(front_strength_days=days,parent_release_id="sha256:"+sha(previous))
            release = encoded(manifest)
            target.writestr(ZipInfo("release.json"),release,compress_type=ZIP_DEFLATED)
        os.link(staged,output)
    return {"release_id":"sha256:"+sha(release),"package_sha256":digest(output),"front_days":len(days),
            "effort_days":len(manifest["effort_days"]),"prediction_days":len(manifest["region_days"])}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("parent","grids","output"):
        cli.add_argument(name,type=Path)
    args = cli.parse_args()
    print(json.dumps(build(args.parent,args.grids,args.output)))
