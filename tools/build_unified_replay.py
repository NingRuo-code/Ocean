"""Build the local Q95–Q99 viewer from the reviewed public navigation release."""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from build_public_region import WEB, checked, encoded, replace_once, sha

# Each manifest pins every input member. Use the parent ZIP identity from its release receipt
# even when the installed files are reconstructed into a ZIP with different compression.
PARENTS = {
    "960e31df5cd18fdcab6fc6a9f7140833c3f396a52710742da6614f46f17209f5":
        "7adbac54f2ae4326fefb6ddbd303a489036656762f80754553b2181c92cca7dc",
    "aa40a782389372bee180610f318f3f6ea0dbc47b2325e145b8363168ced7fd6a":
        "fe04842f1d50bb28a57ecb1fe401c27da048dfb29b9d30c253326153c44913fc",
}
ASSETS = Path(__file__).resolve().parents[1] / "deploy/public-v2/replay"


def between(text, start, end, replacement):
    left = text.index(start)
    right = text.index(end, left + len(start))
    return text[:left] + replacement + text[right:]


def html_page(html, assets, original_shell):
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
    # The two reviewed base viewers use different cache-key lengths.
    for length in (12, 16):
        old_src = f'src="prototype-shell.js?v={sha(original_shell)[:length]}"'
        if old_src in html:
            return replace_once(html, old_src, f'src="prototype-shell.js?v={sha(assets["prototype-shell.js"])[:16]}"')
    raise ValueError("Unexpected shell cache key")


def replay_usability(js):
    js = js.replace("活动记录", "数据回放").replace("回看同一海域的每日记录", "查看同一海域的努力量与锋面强度")
    js = replace_once(js, "features.forEach", """if (features.length === 2) {
    const third = features[1].cloneNode(true);
    features[1].after(third);
    features[1].querySelector('use').setAttribute('href','#i-target');
  }
  home.querySelectorAll('.feature').forEach""")
    js = between(js, '  const history=document.', '  const evidence=', '')
    js = replace_once(js, "links.append(jump('数据回放','forecast'),jump('锋面变化','history'))",
                      "links.append(jump('数据回放','forecast'))")
    js = between(js, '  const forecast=document.', '  const mapDetail=', '')
    js = replace_once(js, """document.querySelector('.view[data-view="data"]').append(linksHelp)""",
                      """$('replaySources').append(linksHelp)""")
    return js.replace("history:'锋面变化'", "history:'数据回放'").replace("data:'数据来源'", "data:'数据回放'")


def replay_guide(html):
    html = replace_once(html, "活动记录展示同一查询范围一周的观测活动；锋面变化展示同一区域的温度梯度。点击日期可回到地图。",
                       "数据回放展示同一海域七天的捕捞努力量和锋面强度。点选日期切日，点击“在海图查看”可核对当天的海域。")
    return between(html, "<tr><td>活动记录</td>", "</table>",
                   "<tr><td>数据回放</td><td>逐日对照归档努力量与事后锋面强度，展开数据说明可查看来源。</td></tr>")



def replay_shell(js):
    js = js.replace("\r\n", "\n")
    # Keep the existing circle API, shared date selection, home week and map handlers.
    js = replace_once(js, 'rehearsal = p.get("advice") === "rehearsal"',
                      'rehearsal = ["localhost","127.0.0.1","[::1]"].includes(location.hostname) && p.get("advice") === "rehearsal"')
    js = between(js, '    $("modeReal").setAttribute', '    const isolated=', '')
    js = between(js, '    $("srcBadge").textContent', '    $("vReason").textContent', '''
    $("replayScopeText").textContent = day+" · "+coord()+" · "+scope.radius+" km"+(isolated?" · 隔离演练":"");
    $("vText").textContent = record?.status === "recorded_zero" ? "有记录，"+verdict :
      record?.status === "unknown" ? "当天该范围暂无记录" : verdict;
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
    js = js.replace('$("vReason").textContent=record?.reason || (failed?"当前资料暂时无法读取。":"");',
                    '$("vReason").textContent=replayEffortNote(record,failed);')
    import re
    js = re.sub(r'\$\("frontNote"\)\.textContent=[^\n]+;', '$("frontNote").textContent=replayFrontNote(front);', js, count=1)
    return (ASSETS / "clear-metrics.js").read_text(encoding="utf-8") + "\n" + (ASSETS / "week-render.js").read_text(encoding="utf-8") + "\n" + js


def build(parent, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(parent) as src, TemporaryDirectory(dir=output.parent) as tmp:
        previous = src.read("release.json")
        parent_pin = PARENTS.get(sha(previous))
        if not parent_pin:
            raise ValueError("Expected a reviewed public navigation release")
        manifest = json.loads(previous)
        original_shell = checked(src.read(WEB+"prototype-shell.js"), manifest["files"][WEB+"prototype-shell.js"])
        assets = {"prototype-shell.js": replay_shell(original_shell.decode()).encode(),
                  "replay.css": (ASSETS / "replay.css").read_text(encoding="utf-8").encode()}
        html = html_page(src.read(WEB+"index.html").decode(), assets, original_shell)
        if WEB+"ocean-usability.js" in manifest["files"]:
            old_js = src.read(WEB+"ocean-usability.js")
            assets["ocean-usability.js"] = replay_usability(old_js.decode()).encode()
            html = replace_once(html, "ocean-usability.js?v="+sha(old_js)[:12],
                                "ocean-usability.js?v="+sha(assets["ocean-usability.js"])[:12])
            assets["ocean-guide.html"] = replay_guide(src.read(WEB+"ocean-guide.html").decode()).encode()
        assets["index.html"] = html.encode()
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
            manifest.update(parent_release_id="sha256:"+sha(previous), parent_package_sha256=parent_pin)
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
