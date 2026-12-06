"""Move chart interaction modes to the public shell's shared scope toolbar."""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from build_private_year import digest
from build_public_region import ROOT, WEB, checked, encoded, replace_once, sha

PARENT = "7ca2e995b72c5487dc7e08f1cea398d7a1e0fa1308d9044e690259003a2e8bdf"
TOOLBAR_CSS = ROOT / "deploy/public-v2/shared-chart/click-toolbar.css"


def toolbar_html(html):
    old_button = '<button class="btn" id="scopeToggle">更换海域</button>'
    label = '<label class="chart-action">单击海图 '
    start = html.index(old_button + label)
    end = html.index("</label>", start)
    mode_select = html[start + len(old_button + label):end]
    html = replace_once(html, old_button + label + mode_select + "</label>", "")
    toolbar = ('        <label class="btn chart-click-mode" for="region-action">\n'
               '          <svg class="i" aria-hidden="true" viewBox="0 0 24 24">'
               '<path d="m5 3 14 10-7 1-3 7z"/></svg>\n'
               '          <span class="chart-click-caption">单击海图</span> '
               + mode_select + '</label>\n')
    scope = '        <button type="button" class="btn scope-shortcut"'
    return replace_once(html, scope, toolbar + scope)


def build(parent, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(parent) as source, TemporaryDirectory(dir=output.parent) as tmp:
        manifest = json.loads(checked(source.read("release.json"), PARENT))
        files = manifest["files"]

        def read(name):
            return checked(source.read(WEB + name), files[WEB + name]).decode()

        # Only the public embedded map shares this toolbar. The standalone workbench
        # retains its diagnostics; a failed embedded request can still offer retry.
        inner = replace_once(read("prototype-fishing.html"), "<style>", """<style>
  html[data-embedded="map"] #loadStatus:has(#retryData[hidden]) { display: none; }
  html[data-embedded="map"] #loadStatusText {
    position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%);
  }
""")
        shell = replace_once(read("prototype-shell.js"), '$("scopeToggle").onclick=', "")
        old_frame = files[WEB + "prototype-fishing.html"][:16]
        shell = replace_once(shell, "embedded=map&v=" + old_frame, "embedded=map&v=" + sha(inner.encode())[:16])
        usability = replace_once(read("ocean-usability.js"), "  $('scopeToggle').textContent='设置海域';", "")
        guide = replace_once(read("ocean-guide.html"), "，或在海况地图上直接点选中心。",
                             "。在海图或区域预测页，从顶栏“单击海图”选择“设置观测中心”后点图；"
                             "选择“查看图层”可读取当地海况，区域预测还可选择“查看海格”。")
        html = toolbar_html(read("index.html"))
        assets = {"prototype-shell.js": shell, "ocean-usability.js": usability,
                  "styles/ocean-shell.css": read("styles/ocean-shell.css") + "\n" + TOOLBAR_CSS.read_text(encoding="utf8")}
        for name, content in assets.items():
            html = replace_once(html, name + "?v=" + files[WEB + name][:16], name + "?v=" + sha(content.encode())[:16])
        assets.update({"index.html": html, "prototype-fishing.html": inner, "ocean-guide.html": guide})
        updates = {WEB + name: content.encode() for name, content in assets.items()}
        staged = Path(tmp) / "site.zip"
        with ZipFile(staged, "x") as target:
            for name, pin in files.items():
                data = checked(source.read(name), pin)
                if name in updates:
                    data = updates[name]
                    files[name] = sha(data)
                target.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
            manifest.update(parent_release_id="sha256:" + PARENT, parent_package_sha256=digest(parent))
            release = encoded(manifest)
            target.writestr(ZipInfo("release.json"), release, compress_type=ZIP_DEFLATED)
        os.link(staged, output)
    return "sha256:" + sha(release)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parent", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(build(args.parent, args.output))
