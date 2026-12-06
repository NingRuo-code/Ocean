"""Build the 20/50/100 km chart preview from the reviewed unified replay release."""
import argparse
import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
import json

from build_public_region import ROOT, WEB, checked, encoded, replace_once, sha

PARENT = "e1016633dbe4fadca78620ede8980b183d58ca66d55a36195261ff7b7c00f287"
RADII = (20, 50, 100)


def patches(src):
    def read(name):
        return src.read(WEB + name).decode().replace("\r\n", "\n")

    chart = read("prototype-fishing.js")
    ring = (ROOT/"deploy/public-v2/shared-chart/query-rings.js").read_text(encoding="utf8")
    start, end = chart.index("  function ring(stage)"), chart.index("  function draw(stage)")
    chart = chart[:start] + ring.replace("CHART_RADII", json.dumps(RADII)) + chart[end:]
    # Fit all reference rings on entering the regional view, even for a smaller query.
    chart = replace_once(chart, "radius/111.195+.125", f"Math.max({max(RADII)},radius)/111.195+.125")
    inner = replace_once(read("prototype-fishing.html"), "prototype-fishing.js?v=e7530066cc3d",
                         "prototype-fishing.js?v="+sha(chart.encode())[:16])

    shell = replace_once(read("prototype-shell.js"), "embedded=map&v=78baea7a82e0",
                         "embedded=map&v="+sha(inner.encode())[:16])
    shell = replace_once(shell, "f.radius.value=scope.radius;", """
    // Display an old link's exact radius until the visitor explicitly replaces it.
    f.radius.querySelector("option[data-legacy]")?.remove();
    if (![...f.radius.options].some(option => Number(option.value) === scope.radius)) {
      const legacy = new Option(scope.radius+" km（原选区）", String(scope.radius));
      legacy.hidden = true;
      legacy.dataset.legacy = "";
      f.radius.add(legacy);
    }
    f.radius.value=scope.radius;""")
    region = replace_once(read("region.js"), "fields.radius.value=50;", "")
    html = read("index.html")
    options = lambda values: "".join(f'<option value="{km}">{km} km</option>' for km in values)
    html = replace_once(html, options((10,20,30,50,100)), options(RADII))
    for old, name, content in [("dfa74828cb7a", "region.js", region),
                               ("29485ad8e3c278de", "prototype-shell.js", shell)]:
        html = replace_once(html, name+"?v="+old, name+"?v="+sha(content.encode())[:16])
    return {WEB+name: data.encode() for name,data in (
        ("index.html",html), ("region.js",region), ("prototype-shell.js",shell),
        ("prototype-fishing.html",inner), ("prototype-fishing.js",chart))}


def build(parent, output):
    with parent.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != PARENT:
            raise ValueError("Expected the approved unified replay ZIP")
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(parent) as src, TemporaryDirectory(dir=output.parent) as tmp:
        previous = src.read("release.json")
        manifest = json.loads(previous)
        updates = patches(src)
        staged = Path(tmp) / "candidate.zip"
        with ZipFile(staged, "x") as dest:
            for name, pin in manifest["files"].items():
                raw = checked(src.read(name), pin)
                raw = updates.get(name, raw)
                dest.writestr(ZipInfo(name), raw, compress_type=ZIP_DEFLATED)
                manifest["files"][name] = sha(raw)
            manifest.update(parent_release_id="sha256:"+sha(previous),parent_package_sha256=PARENT)
            release = encoded(manifest)
            dest.writestr(ZipInfo("release.json"), release, compress_type=ZIP_DEFLATED)
        os.link(staged, output)
    return "sha256:"+sha(release)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parent", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(build(args.parent,args.output))
