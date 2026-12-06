"""Build the recommendation overview and seven-day effort chart on the public AI release."""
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


def asset(name):
    return (ASSETS / name).read_text(encoding="utf8")


def section(text, start, following, content):
    return replace_block(text, start, following, content + following)


def overview_html(html):
    html = section(html, '        <div class="hero-grid">', '        <div class="card week">',
                   asset("overview.html") + "\n")
    html = section(html, '        <span class="chip"><svg class="i"><use href="#i-pin"',
                   '        <span class="chip"><svg class="i"><use href="#i-cal"', '''        <button type="button" class="btn scope-shortcut" id="scopeShortcut" aria-haspopup="dialog" aria-controls="scopeDialog">
          <svg class="i" aria-hidden="true"><use href="#i-pin"/></svg>所选海域 · <span id="ctxRadius"></span>
          <span class="scope-coordinates" id="ctxArea"></span>
        </button>
''')
    return replace_once(html, '    <button class="ri" id="themeBtn"',
                        '''    <a class="ri rail-guide" href="ocean-guide.html" target="_blank" rel="noopener" aria-label="使用说明" title="使用说明"><svg class="i" aria-hidden="true"><use href="#i-open"/></svg><span class="lbl">使用说明</span></a>
    <button class="ri" id="themeBtn"''')


def regional_lookup(js):
    js = replace_once(js, "  async function query() {", asset("recommendation.js") + "\n  async function query() {")
    js = section(js, "      if (!catalog) {", "      const p=r.recommendation", '''      const {row:r, unavailable} = await recommendation(scope, signal);
      if (signal.aborted) return;
      if (unavailable==="date") {result.textContent=day+" 尚未开放区域推荐";return;}
      const example=catalog.examples?.[day];
      if (unavailable==="area") {result.textContent="这里暂未提供区域预测。可以继续浏览全球海温，或切换到研究海域。";exampleButton.hidden=!example;return;}
      const path="/api/classroom/dates/"+day;
''')
    return replace_once(js, "activate,click,paint,dialog,remember}", "activate,click,paint,dialog,remember,recommendation}")


def overview_usability(js):
    js = section(js, "  const home=document.", "  const names=", '''  const guideLink=el('a','使用说明','btn guide-link');
  guideLink.href='ocean-guide.html';guideLink.target='_blank';guideLink.rel='noopener';
''')
    return section(js, "  const edit=jump('更改海域');", "  $('region-locate')", "")


def build(parent, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(parent) as source, TemporaryDirectory(dir=output.parent) as temp:
        manifest = json.loads(checked(source.read("release.json"), PARENT))
        files = manifest["files"]
        def read(name):
            return checked(source.read(WEB + name), files[WEB + name]).decode()

        html = replace_once(overview_html(read("index.html")), '<div class="card week">', '<div class="card week effort-week">')
        html = replace_once(html, '<h3 id="homeWeekTitle">本周回放</h3>',
                            '<header><h3 id="homeWeekTitle">七日努力量</h3><span class="effort-unit" id="homeWeekUnit">船·小时</span></header>')
        html = replace_once(html, '<div class="day-grid" id="homeDays">', '<div class="effort-days" id="homeDays">')
        shell = replace_block(read("prototype-shell.js"), "  function dayButtons() {", "  function showFront(",
                              (ASSETS / "weekly-effort.js").read_text(encoding="utf8") + "\n  function showFront(")
        shell = replace_once(shell, '$("homeWeekTitle").textContent=isolated?"这一周的活动记录 · 隔离演练":"这一周的活动记录";',
                             'if (view === "home") renderHomeEffort(week(), isolated);')
        shell = section(shell, '    $("areaName").textContent=', '    const isolated=', '')
        shell = replace_once(shell, '  async function refresh({switchDay=false}={}) {',
                             asset("overview.js") + '\n  async function refresh({switchDay=false}={}) {')
        shell = replace_once(shell, '    const selection={...scope};\n    if(switchDay)',
                             '    const selection={...scope};\n    if(view==="home") loadHomePick(selection,request);\n    if(switchDay)')
        shell = replace_once(shell, '$("replayScope").onclick=$("scopeToggle").onclick=',
                             '$("homeRetry").onclick=()=>loadHomePick(scope,activeRequest);\n'
                             '  $("scopeShortcut").onclick=$("homeChangeScope").onclick=$("replayScope").onclick=$("scopeToggle").onclick=')
        css = read("styles/ocean-shell.css") + "\n" + asset("weekly-effort.css") + "\n" + asset("overview.css")
        usability_css = replace_once(read("ocean-usability.css"), ".ctx .chip:first-of-type{display:none!important}", "")
        guide = replace_once(read("ocean-guide.html"), "点击“更改海域”输入中心坐标和公里半径",
                             "点击顶部“所选海域”查看或修改中心坐标与半径")
        guide = replace_once(guide, "首页的东海案例用于快速体验完整流程。", "首页显示当前选区的推荐格，点击七日努力量中的日期可打开当天回放。")
        updates = {WEB+"ocean-guide.html": guide.encode()}
        for name, content, old_length in [("prototype-shell.js", shell, 16), ("styles/ocean-shell.css", css, 12),
                                          ("region.js", regional_lookup(read("region.js")), 16),
                                          ("ocean-usability.js", overview_usability(read("ocean-usability.js")), 12),
                                          ("ocean-usability.css", usability_css, 12)]:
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
