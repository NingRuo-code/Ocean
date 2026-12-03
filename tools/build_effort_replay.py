"""Upgrade the normal public viewer without changing the approved regional data files."""
import argparse
import json
import os
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from build_private_year import digest
from build_public_region import ASSETS, ROOT, WEB, checked, encoded, replace_once, sha

PARENT = "122fa72c460ab0d25920e117786c0a20e28089c33b83c8a349f19dadfa5a1f45"


def replace_text(raw, edits):
    text = raw.decode().replace("\r\n", "\n")
    for before, after in edits:
        text = replace_once(text, before, after)
    return text.encode()


def build(parent, destination):
    if digest(parent) != PARENT or destination.exists():
        raise ValueError("Expected the approved Q76 release and a fresh output path")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
        candidate = Path(folder) / "site.zip"
        with ZipFile(parent) as old, ZipFile(candidate, "x") as output:
            original = old.read("release.json")
            manifest = json.loads(original)
            def write(name, body):
                manifest["files"][name] = sha(body)
                output.writestr(ZipInfo(name), body, compress_type=ZIP_DEFLATED)
            for name, code in list(manifest["files"].items()):
                raw = checked(old.read(name), code)
                if name == "server.py":
                    raw = replace_text(raw, [('app.mount("/", legacy_server.app)',
                        'from effort_replay import create_effort_router\n'
                        'app.include_router(create_effort_router(catalog, read_effort, identity["release_id"]))\n'
                        'app.mount("/", legacy_server.app)')])
                elif name in (WEB+"prototype-workbench.js", WEB+"prototype-effort.js"):
                    raw = (ROOT/name).read_text(encoding="utf8").encode()
                elif name == WEB+"fishing-advice.js":
                    raw = replace_text(raw, [
                        ('const data = await OceanDailyAdvice(', 'const data = await OceanEffortReplay.read('),
                        ('evidenceUrl.searchParams.set("evidence_id", data.evidence_id);',
                         'evidenceUrl.pathname = evidenceUrl.pathname.replace(/[^/]*$/, "");\n'
                         '        evidenceUrl.search = new URLSearchParams({day, lon, lat, radius_km:range, advice:"real"});\n'
                         '        evidenceUrl.hash = "forecast";'),
                    ])
                elif name == WEB+"prototype-data.js":
                    raw = replace_text(raw, [("function ensureFishing(iso) {",
                        'function ensureFishing(iso) {\n    if (window.OceanEffortReplay) { publishLoad("fishing", "scoped-query"); return Promise.resolve(false); }')])
                elif name == WEB+"prototype-fishing.js":
                    raw = replace_text(raw, [
                        ('if (notify === true) {\n      showToast(iso', 'if (notify === true && !window.OceanEffortReplay) {\n      showToast(iso'),
                        ('const readiness = k === "fishing"', 'const readiness = k === "ground" ? "scoped-query" : k === "fishing"'),
                        ('({ partial: "部分覆盖", "local-fallback"', '({ "scoped-query": "按选区汇总", partial: "部分覆盖", "local-fallback"'),
                    ])
                elif name == WEB+"prototype-shell.js":
                    raw = replace_text(raw, [
                        ("const d=await OceanDailyAdvice(", "const d=await (selection.rehearsal ? OceanDailyAdvice : OceanEffortReplay.read)("),
                        ('const glyph = d => d?.verdict', 'const glyph = d => d?.status==="observed"?"go":d?.status==="recorded_zero"?"no":d?.verdict'),
                        ('["输入版本",e?.version]', '["输入版本",e?.version],["统计口径",e?.method==="overlap_uniform"?"原生格与圆的重叠面积分摊":e?.method==="grid_centers"?"圈内有记录的格心累计":null]'),
                        ('$("researchLink").hidden=isolated;', '$("researchLink").hidden=isolated;\n    if (!scope.rehearsal) { $("researchLink").href="#forecast"; $("researchLink").textContent="查看当日努力量"; OceanEffortReplay.showWeek(rows, failures.size); }'),
                        ('[10,20,30].includes(s.radius)', '[10,20,30,50,100].includes(s.radius)'),
                    ])
                elif name == WEB+"index.html":
                    text = raw.decode().replace("捕捞建议", "努力量回放")
                    raw = replace_text(text.encode(), [
                        ("看本周建议", "看本周努力量"),
                        ("每天提前一天给出值得、不建议或暂时无法判断，附一句原因。", "查看每日归档船·小时和记录覆盖。"),
                        ("提前一天给一句结论。", "按日查看作业量。"),
                        ("只用签发截止前已经发布的资料。", "区域预测另列预计与事后实测小时。"),
                        ("建议先封存，保管人授权后才对照作业日志，判断错了也照样记录。", "查看同一选区七天的努力量记录。"),
                        ("签收线为 7 / 5 / 3：七天都要展示，至少五天给出提前一天的明确建议，其中至少三天能用真实作业日志核验。", "逐日核对所选海域的归档记录。"),
                    ])
                if name in (WEB+"index.html", WEB+"prototype-fishing.html"):
                    marker = '<script src="' + ("prototype-shell.js" if name.endswith("index.html") else "prototype-data.js") + '"></script>'
                    raw = replace_text(raw, [(marker, '<script src="effort-replay.js"></script>\n'+marker)])
                write(name, raw)
            for name, source in [("effort_replay.py", "effort_replay.py"), (WEB+"effort-replay.js", "effort-replay.js")]:
                write(name, (ASSETS/source).read_text(encoding="utf8").encode())
            manifest["parent_release_id"] = "sha256:" + sha(original)
            raw = encoded(manifest)
            output.writestr(ZipInfo("release.json"), raw, compress_type=ZIP_DEFLATED)
        os.link(candidate, destination)
    return {"release_id":"sha256:"+sha(raw), "package_sha256":digest(destination), "dates":len(manifest["region_days"])}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("parent", type=Path)
    cli.add_argument("destination", type=Path)
    args = cli.parse_args()
    print(json.dumps(build(args.parent, args.destination)))
