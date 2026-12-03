"""Add only verified effort aggregates to the public site from the school year package."""
import argparse
import json
import math
import os
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from build_private_year import digest
from build_public_region import ASSETS, ROOT, WEB, checked, encoded, replace_once, sha

PUBLIC = "cc2408f99fc82b7550a0820c9be8a5306a4986ca79ec95b1e25092e5fa2c22ec"
SCHOOL = "4f0ac58e31b2d986abc06260365c0adfe5c3fc3ad82e58c943bc88931bda17c7"
YEAR = [(date(2024,1,1)+timedelta(days=i)).isoformat() for i in range(366)]
CIRCLE = "annual-effort-circle.json"


def build(parent, school, circle_file, output):
    if digest(parent) != PUBLIC or digest(school) != SCHOOL:
        raise ValueError("Unexpected source release")
    circle_bytes = circle_file.read_bytes()
    circle = json.loads(circle_bytes)
    if [row["date"] for row in circle["days"]] != YEAR:
        raise ValueError("Incomplete daily fixed-circle coverage")
    if circle["geometry"] != {"center":[124,30],"radius_km":20} or circle["allocation"] != "overlap_uniform":
        raise ValueError("Changed fixed-circle scope")
    output.parent.mkdir(parents=True,exist_ok=True)
    with ZipFile(parent) as old, ZipFile(school) as annual, TemporaryDirectory(dir=output.parent) as temp:
        previous = old.read("release.json")
        manifest = json.loads(previous)
        files = manifest["files"]
        school_files = json.loads(annual.read("release.json"))["files"]
        reference = json.loads(old.read("docs/reports/ocean-central20-august-record-footprint.json"))
        august = {r["date"]:r for r in reference["days"]}
        if len(august) != 31:
            raise ValueError("Expected the independent August reference")
        candidate = Path(temp)/"release.zip"
        with ZipFile(candidate,"x") as target:
            def put(name, data):
                target.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
                files[name] = sha(data)
            for name, checksum in list(files.items()):
                data = checked(old.read(name),checksum)
                if name == "server.py":
                    raw = data.decode()
                    before = 'create_effort_router(catalog, read_effort, identity["release_id"])'
                    after = 'create_effort_router(catalog, read_effort, identity["release_id"], json.loads((root / "' + CIRCLE + '").read_bytes()))'
                    data = replace_once(raw,before,after).encode()
                elif name == "effort_replay.py" or name == WEB+"effort-replay.js":
                    data = (ASSETS/Path(name).name).read_text(encoding="utf8").encode()
                elif name == WEB+"prototype-workbench.js":
                    data = (ROOT/name).read_text(encoding="utf8").encode()
                elif name == WEB+"prototype-shell.js":
                    raw = replace_once(data.decode(),"scope.rehearsal?drillWeek:realWeek;",
                                       "scope.rehearsal?drillWeek:OceanEffortReplay.week(scope.day);")
                    raw = replace_once(raw,'$("ctxDate").value=day;',
                                       'OceanEffortReplay.dateBounds($("ctxDate"),view==="forecast" && !scope.rehearsal);\n    $("ctxDate").value=day;')
                    raw = replace_once(raw,'md(selection.day)+" 的建议…"','md(selection.day)+(selection.rehearsal?" 的建议…":" 的努力量…")')
                    data = raw.encode()
                elif name == WEB+"index.html":
                    period = '<meta name="ocean-effort-period" content="'+YEAR[0]+','+YEAR[-1]+'">'
                    page = replace_once(data.decode(),'</head>',period+'\n</head>')
                    data = replace_once(page,"查看每日归档船·小时和记录覆盖。","查看 2024 全年每日归档船·小时和记录覆盖。").encode()
                put(name,data)
            for row in circle["days"]:
                day = row["date"]
                name = "region-products/"+WEB+"data/effort/"+day+".json"
                data = checked(annual.read(name),school_files[name])
                product = json.loads(data)
                if (product["date"] != day or product["source"]["unit"] != "fishing_hours"
                        or product["source_sha256"] != row["source_sha256"]):
                    raise ValueError("Effort identity mismatch on "+day)
                observed, zeros = row["observed_cells"], row["zero_record_cells"]
                hours = row["reported_hours"]
                if not (0 <= zeros <= observed <= 1252 and row["absent_cells"] == 1252-observed
                        and ((hours is None and observed == 0) or
                             (observed and hours is not None and math.isfinite(hours) and hours >= 0))):
                    raise ValueError("Invalid native coverage on "+day)
                if day in august and any(row[k] != august[day][k] for k in
                        ("source_sha256","reported_hours","observed_cells","absent_cells","zero_record_cells")):
                    raise ValueError("Independent August source differs on "+day)
                if name not in files:
                    put(name,data)
                elif files[name] != school_files[name]:
                    raise ValueError("Earlier published product differs on "+day)
            put("region-products/"+CIRCLE,circle_bytes)
            manifest.update(effort_days=YEAR,parent_release_id="sha256:"+sha(previous))
            release = encoded(manifest)
            target.writestr(ZipInfo("release.json"), release, compress_type=ZIP_DEFLATED)
        os.link(candidate,output)
    return dict(release_id="sha256:"+sha(release),package_sha256=digest(output),effort_days=len(YEAR),
                prediction_days=len(manifest["region_days"]),circle_sha256=sha(circle_bytes))


if __name__ == "__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    for name in ("parent","school","circle","output"):
        cli.add_argument(name,type=Path)
    args=cli.parse_args()
    print(json.dumps(build(args.parent,args.school,args.circle,args.output)))
