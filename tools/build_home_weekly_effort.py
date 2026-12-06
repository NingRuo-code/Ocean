"""Build the overview's seven-day effort chart on the approved public AI release."""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from build_ai_analysis import replace_block
from build_private_year import digest
from build_public_region import ROOT, WEB, checked, encoded, replace_once, sha

PARENT = "449c83051e88e082bfa84e5d3d195477107c3036735a1a01fccee3cfe2894e63"
ASSETS = ROOT / "deploy/public-v2/home"


def build(parent, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(parent) as source, TemporaryDirectory(dir=output.parent) as temp:
        manifest = json.loads(checked(source.read("release.json"), PARENT))
        files = manifest["files"]
        def read(name):
            return checked(source.read(WEB + name), files[WEB + name]).decode()

        html = replace_once(read("index.html"), '<div class="card week">', '<div class="card week effort-week">')
        html = replace_once(html, '<h3 id="homeWeekTitle">本周回放</h3>',
                            '<header><h3 id="homeWeekTitle">七日努力量</h3><span class="effort-unit" id="homeWeekUnit">船·小时</span></header>')
        html = replace_once(html, '<div class="day-grid" id="homeDays">', '<div class="effort-days" id="homeDays">')
        shell = replace_block(read("prototype-shell.js"), "  function dayButtons() {", "  function showFront(",
                              (ASSETS / "weekly-effort.js").read_text(encoding="utf8") + "\n  function showFront(")
        shell = replace_once(shell, '$("homeWeekTitle").textContent=isolated?"这一周的活动记录 · 隔离演练":"这一周的活动记录";',
                             'if (view === "home") renderHomeEffort(week(), isolated);')
        css = read("styles/ocean-shell.css") + "\n" + (ASSETS / "weekly-effort.css").read_text(encoding="utf8")
        updates = {}
        for name, content, old_length in [("prototype-shell.js", shell, 16), ("styles/ocean-shell.css", css, 12)]:
            payload = content.encode()
            html = replace_once(html, name + "?v=" + files[WEB+name][:old_length], name + "?v=" + sha(payload)[:16])
            updates[WEB+name] = payload
        updates[WEB+"index.html"] = html.encode()

        stage = Path(temp) / "site.zip"
        with ZipFile(stage, "x") as dest:
            for name, pin in files.items():
                original = checked(source.read(name), pin)
                payload = updates.get(name, original)
                dest.writestr(ZipInfo(name), payload, compress_type=ZIP_DEFLATED)
                if name in updates:
                    files[name] = sha(payload)
            manifest.update(parent_release_id="sha256:"+PARENT, parent_package_sha256=digest(parent))
            release = encoded(manifest)
            dest.writestr(ZipInfo("release.json"), release, compress_type=ZIP_DEFLATED)
        os.link(stage, output)
    return "sha256:" + sha(release)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parent", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(build(args.parent, args.output))
