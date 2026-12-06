"""Build the local Q95–Q99 viewer from the reviewed public navigation release."""
import argparse
import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from build_public_region import WEB, checked, encoded, replace_once, sha

PARENT = "7adbac54f2ae4326fefb6ddbd303a489036656762f80754553b2181c92cca7dc"
ASSETS = Path(__file__).resolve().parents[1] / "deploy/public-v2/replay"


def between(text, start, end, replacement):
    left = text.index(start)
    right = text.index(end, left + len(start))
    return text[:left] + replacement + text[right:]


def html_page(html, assets):
    html = html.replace("\r\n", "\n")
    for key in ("history", "data"):
        line = next(line for line in html.splitlines(keepends=True) if f'class="ri" data-view="{key}"' in line)
        html = replace_once(html, line, "")
    html = html.replace('      <div class="sep"></div>\n', "", 1)
    html = html.replace("努力量回放", "数据回放").replace("看本周努力量", "看本周数据")
    html = replace_once(html, "查看 2024 全年每日归档船·小时和记录覆盖。", "查看同一海域的努力量与锋面强度。")
    html = between(html, '<section class="view" data-view="forecast"', '      <!-- ========== 证据复核',
                   (ASSETS / "replay.html").read_text(encoding="utf-8") + "\n")
    html = between(html, '      <!-- ========== 数据说明', '      <!-- ========== 服务状态', '')
    html = replace_once(html, "</head>", f'<link rel="stylesheet" href="replay.css?v={sha(assets["replay.css"])[:16]}">\n</head>')
    return replace_once(html, 'src="prototype-shell.js?v=0dc133ea3f0fc2b3"',
                        f'src="prototype-shell.js?v={sha(assets["prototype-shell.js"])[:16]}"')


def replay_shell(js):
    js = js.replace("\r\n", "\n")
    # Keep the existing circle API, shared date selection, home week and map handlers.
    js = replace_once(js, 'rehearsal = p.get("advice") === "rehearsal"',
                      'rehearsal = ["localhost","127.0.0.1","[::1]"].includes(location.hostname) && p.get("advice") === "rehearsal"')
    js = between(js, '    $("modeReal").setAttribute', '    const isolated=', '')
    js = between(js, '    $("srcBadge").textContent', '    $("vReason").textContent', '''
    $("replayScopeText").textContent = day+" · "+coord()+" · "+scope.radius+" km"+(isolated?" · 隔离演练":"");
    $("vText").textContent = record?.status === "recorded_zero" ? "有记录，"+verdict :
      record?.status === "unknown" ? "无记录，覆盖未知" : verdict;
    $("vGlyph").className="glyph lg "+glyph(record);
''')
    js = replace_once(js, '(effortReplay ? records : record?.reason)', 'record?.reason')
    js = between(js, '    const bars=$("bars")', '  async function readSelectionFile',
                 '    renderReplayWeek(week(), rows, failures, day);\n  }\n')
    js = between(js, '  $("modeReal").onclick', '  $("ctxDate").onchange', '')
    js = replace_once(js, '  $("scopeToggle").onclick=()=>{',
                      '  $("replayScope").onclick=$("scopeToggle").onclick=()=>{')
    js = replace_once(js, 'const incoming=location.hash.slice(1),next=views.has(incoming)?incoming:"home";',
                      '''const incoming=location.hash.slice(1);
    const replayAnchor=incoming==="history" ? "replayWeek" : incoming==="data" ? "replaySources" : null;
    const next=replayAnchor?"forecast":views.has(incoming)?incoming:"home";''')
    js = replace_once(js, '    url.hash=view;', '''    if (!(view==="forecast" && ["#history","#data"].includes(url.hash))) url.hash=view;''')
    js = replace_once(js, '    refresh();\n    if(!matchMedia', '''    refresh();
    if(view==="forecast"){
      $("replaySources").open = incoming==="data";
      if(replayAnchor) $(replayAnchor).scrollIntoView({block:"start"});
    }
    if(!matchMedia''')
    js = replace_once(js, 'if(view==="history")go("map");else if(view==="home")', 'if(view==="home")')
    js = replace_once(js, 'if (views.has(target) && target!==view)', 'if ((views.has(target) || ["history","data"].includes(target)) && location.hash.slice(1)!==target)')
    js = replace_once(js, 'if(event.state?.oceanPage && views.has(target)){view=target;writeUrl();show();}',
                      'if(event.state?.oceanPage && views.has(target) && target===view) show();')
    # Immediately show cached values (or loading state) for the newly selected day.
    js = between(js, '    let pendingHint;', '      for(const day of data.keys()', '    if(switchDay){\n')
    js = replace_once(js, '      render();\n    }\n    if(view==="user")', '    }\n    render();\n    if(view==="user")')
    js = js.replace('clearTimeout(pendingHint);', '')
    return (ASSETS / "week-render.js").read_text(encoding="utf-8") + "\n" + js


def build(parent, output):
    with parent.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != PARENT:
            raise ValueError("Expected the December 5 public navigation package")
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(parent) as src, TemporaryDirectory(dir=output.parent) as tmp:
        previous = src.read("release.json")
        manifest = json.loads(previous)
        assets = {"prototype-shell.js": replay_shell(src.read(WEB+"prototype-shell.js").decode()).encode(),
                  "replay.css": (ASSETS / "replay.css").read_text(encoding="utf-8").encode()}
        assets["index.html"] = html_page(src.read(WEB+"index.html").decode(), assets).encode()
        updated = {WEB+k:v for k,v in assets.items()}
        package = Path(tmp) / "candidate.zip"
        with ZipFile(package, "x") as dest:
            for name, pin in list(manifest["files"].items()):
                data = checked(src.read(name), pin)
                payload = updated.pop(name, data)
                dest.writestr(ZipInfo(name), payload, compress_type=ZIP_DEFLATED)
                manifest["files"][name] = sha(payload)
            for name, payload in updated.items():
                dest.writestr(ZipInfo(name), payload, compress_type=ZIP_DEFLATED)
                manifest["files"][name] = sha(payload)
            manifest.update(parent_release_id="sha256:"+sha(previous), parent_package_sha256=PARENT)
            release = encoded(manifest)
            dest.writestr(ZipInfo("release.json"), release, compress_type=ZIP_DEFLATED)
        os.link(package, output)
    return "sha256:"+sha(release)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parent", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(build(args.parent, args.output))
