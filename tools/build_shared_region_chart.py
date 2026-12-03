"""Attach the approved recommendation row to the public chart without repackaging private inputs."""
import argparse
import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from build_private_year import digest
from build_public_region import ASSETS, ROOT, WEB, checked, encoded, replace_once, sha

SOURCE = ASSETS.parent / "shared-chart"
PARENT = "3773803be4e0f47113fd7b6a77f3a4f49a776e178fe7cc1a9df0d5e5b4d5bb1c"


def patch_html(html):
    html = replace_once(html, (ASSETS / "panel.html").read_text(encoding="utf8").strip(),
                        (SOURCE / "footer.html").read_text(encoding="utf8").strip())
    picker = ('<label class="chart-action">单击海图 <select id="region-action">'
              '<option value="center">设观测中心</option><option value="probe">查看图层</option>'
              '<option value="cell">查看海格</option></select></label>')
    html = replace_once(html, '更换海域</button></div>', '更换海域</button>'+picker+'</div>')
    html = replace_once(html, '<span id="hotspotStatus" role="status"></span>',
                        '<span id="hotspotStatus" role="status"></span><span id="chartScopeStatus" role="status"></span>'
                        '<button type="button" class="btn" id="chartScopeRetry" hidden>重读圈内格点</button>'
                        '<button type="button" class="btn" id="waterCenter" hidden>移至有海温海域</button>')
    html = replace_once(html, '<div class="float map-ctrl">',
                        '<aside id="region-inspect" class="float region-only" aria-live="polite" hidden>'
                        '<button class="btn" aria-label="关闭海格详情">关闭</button><div></div></aside>\n'
                        '          <div class="float map-ctrl">')
    html = replace_once(html, '<h2>当前海域</h2>', '<h2>当前海域</h2><label>选区<select name="area">'
                        '<option value="free">自由选点</option><option value="comparison">对照圈</option>'
                        '<option value="main">主圈</option></select></label>')
    html = replace_once(html, '<option value="30">30 km</option></select>',
                        '<option value="30">30 km</option><option value="50">50 km</option>'
                        '<option value="100">100 km</option></select>')
    return replace_once(html, '<script src="prototype-shell.js"></script>\n<script src="region.js"></script>',
                        '<script src="region.js"></script>\n<script src="prototype-shell.js"></script>')


def patch_shell(js):
    pairs = [
        ('  let hotspotRequest', '  const isChart=()=>view==="map" || view==="region";\n  let hotspotRequest'),
        ('const day=view==="map" ?', 'const day=isChart() ?'),
        ('    url.hash=view;', '    for(const key of ["day","lon","lat","area","radius"]) url.searchParams.delete("region_"+key);\n    url.hash=view;'),
        ('function changeScope(next,fromMap=false)', 'function changeScope(next,fromMap=false,keepCamera=false)'),
        ('    scope=merged;writeUrl();', '    OceanPublicRegion.choose(next,scope);\n    scope=isChart()?OceanPublicRegion.dailyScope(merged):merged;writeUrl();'),
        ('if(!fromMap && view==="map") map()?.apply(scope);', 'if(!fromMap && isChart()) map()?.apply(scope,keepCamera);\n    OceanPublicRegion.activate(view,scope,changeScope,false,keepCamera);'),
        ('scope=readScope();view=next;', 'const previous=view;\n    scope=OceanPublicRegion.enter(next,readScope(),validScope);view=next;'),
        ('section.hidden=section.dataset.view!==view;', 'section.hidden=section.dataset.view!==view && !(isChart() && section.dataset.view==="map");'),
        ('if(view==="map"){\n      const frame', 'if(isChart()){\n      const frame'),
        ('    moduleFrame?.remove();', '    OceanPublicRegion.activate(view,scope,changeScope,previous!=="map");\n    moduleFrame?.remove();'),
        ('engine.intensity(alpha);layerSync();syncHotspots(true);', 'engine.intensity(alpha);layerSync();syncHotspots(true);if(view==="region")OceanPublicRegion.paint();'),
        ('if(view==="map"&&detail.source', 'if(isChart()&&detail.source'),
        ('f.radius.value=scope.radius;$("scopeDialog")', 'f.radius.value=scope.radius;OceanPublicRegion.dialog();$("scopeDialog")'),
        ('  $("hotspotRetry").onclick=', '  $("chartScopeRetry").onclick=()=>map()?.region.load(scope,true);\n  $("hotspotRetry").onclick='),
    ]
    for anchor, replacement in pairs:
        js = replace_once(js, anchor, replacement)
    return js


def patch_map(js, manifest):
    js = replace_once(js, 'const q = xy(state.lon, state.lat);\n  if (!globeMode()) {',
                      'const q = xy(state.lon, state.lat);\n  if (!regionChartOverlay.ring(svg) && !globeMode()) {')
    js = replace_once(js, '  drawProbeMark(stage);', '  drawProbeMark(stage);\n  regionChartOverlay.draw(stage);')
    js = replace_once(js, '  drawLand(stage);', '  regionChartOverlay.observations(stage);\n  drawLand(stage);')
    js = replace_once(js, '$("mapEmpty").hidden = ok;', '$("mapEmpty").hidden = ok || !!regionChartOverlay.nonblocking();')
    js = replace_once(js, '  if (hotspot) return hotspot;',
                      '  if (hotspot) return hotspot;\n  const observation=regionChartOverlay.probe(lon,lat);\n  if(observation)return observation;')
    js = replace_once(js, '    if (state.pickOrigin) {\n      setOrigin(g[0]',
                      '    if (regionChartOverlay.click(...g)) return;\n    if (state.pickOrigin) {\n      setOrigin(g[0]')
    js = replace_once(js,'  centerOn(state.lon, state.lat);\n  showToast((source',
                      '  if (source!=="chart-click") centerOn(state.lon, state.lat);\n  showToast((source')
    native = sorted(Path(k).stem for k in manifest["files"] if k.startswith(WEB+"data/day/") and k.endswith(".js"))
    overlay = (SOURCE / "map-overlay.js").read_text(encoding="utf8")
    overlay = replace_once(overlay, "CHART_PUBLIC_DAYS", json.dumps(manifest["region_days"]))
    overlay = replace_once(overlay, "CHART_NATIVE_DAYS", json.dumps(native))
    return overlay + "\n" + js


def water_anchors(base, manifest):
    """Pick the nearest observed SST pixel to the main circle from each shipped native day."""
    result = {}
    for path, checksum in manifest["files"].items():
        if not path.startswith(WEB+"data/sst/") or not path.endswith(".js"):
            continue
        day = Path(path).stem
        raw = checked(base.read(path), checksum).decode()
        prefix = f'window.OF_DATA_SST["{day}"] = '
        row = json.loads(raw.split(prefix, 1)[1].strip().removesuffix(";"))
        if row["date"] != day:
            raise ValueError("Unexpected SST date "+day)
        g = row["grid"]
        x, y, dx, dy = (g[k] for k in ("lon0", "lat0", "dlon", "dlat"))
        col, line = math.floor((124-x)/dx+.5), math.floor((30-y)/dy+.5)
        nearest = None
        for j, start, length, value in row["runs"]:
            if length < 1 or not math.isfinite(value * row["bin_c"]):
                continue
            i = min(max(col, start), start+length-1)
            lon, lat = x+i*dx, y+j*dy
            distance = ((lon-124)*math.cos(math.radians(30)))**2+(lat-30)**2
            if i == col and j == line:
                nearest = (0,124,30)
                break
            if nearest is None or distance < nearest[0]:
                nearest = (distance,lon,lat)
        if nearest is not None:
            result[day] = {"center":[round(n,5) for n in nearest[1:]], "scoped":day in manifest["region_days"],
                           "bounds":[round(n,5) for n in (x-dx/2,y-dy/2,x+(g["nx"]-.5)*dx,y+(g["ny"]-.5)*dy)]}
    return result


def build(parent, output):
    if digest(parent) != PARENT:
        raise ValueError("Expected the accepted annual front-strength release")
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(parent) as base, TemporaryDirectory(dir=output.parent) as tmp:
        previous = base.read("release.json")
        manifest = json.loads(previous)
        staged = Path(tmp) / "candidate.zip"
        with ZipFile(staged, "x") as target:
            for name, checksum in manifest["files"].items():
                data = checked(base.read(name), checksum)
                if name in (WEB+"region.js", WEB+"region.css"):
                    data = (SOURCE / Path(name).name).read_text(encoding="utf8").encode()
                    if name == WEB+"region.js":
                        data = replace_once(data.decode(),"CHART_WATER_ANCHORS",encoded(water_anchors(base,manifest)).decode()).encode()
                elif name == WEB+"index.html":
                    data = patch_html(data.decode()).encode()
                elif name == WEB+"prototype-shell.js":
                    data = patch_shell(data.decode()).encode()
                elif name == WEB+"prototype-fishing.js":
                    data = patch_map(data.decode(), manifest).encode()
                elif name == WEB+"prototype-embedded-view.js":
                    js = replace_once(data.decode(), '      context,', '      context,\n      region:regionChartOverlay,')
                    js = replace_once(js,'apply(scope) {','apply(scope,keepCamera=false) {')
                    js = replace_once(js,'setOrigin(scope.lon,scope.lat,"input")',
                                      'setOrigin(scope.lon,scope.lat,keepCamera?"chart-click":"input")')
                    data = replace_once(js, 'if (view === "map") applyZoom(false);',
                                        'if (view === "map") { applyZoom(false);regionChartOverlay.load(scope,false,keepCamera); }').encode()
                elif name == "backend/app/classroom_queries.py":
                    data = (ROOT / name).read_text(encoding="utf8").encode()
                target.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
                manifest["files"][name] = sha(data)
            manifest["parent_release_id"] = "sha256:"+sha(previous)
            release = encoded(manifest)
            target.writestr(ZipInfo("release.json"), release, compress_type=ZIP_DEFLATED)
        os.link(staged, output)
    return {"release_id":"sha256:"+sha(release), "package_sha256":digest(output)}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("parent", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    print(json.dumps(build(args.parent, args.output)))
