"""Build the overview navigation cards and seven-day effort chart on the public AI release."""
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


def overview_usability(js):
    js = replace_once(js, "user:'我的研究'", "user:'账号'")
    js = section(js, "  const home=document.", "  const names=", '''  const guideLink=el('a','使用说明','btn guide-link');
  guideLink.href='ocean-guide.html';guideLink.target='_blank';guideLink.rel='noopener';
''')
    return section(js, "  const edit=jump('更改海域');", "  $('region-locate')", "")


def account_html(html):
    html = replace_once(html, 'data-view="user" aria-label="本人"', 'data-view="user" aria-label="账号"')
    html = replace_once(html, '<span class="lbl">本人</span>', '<span class="lbl">账号</span>')
    return replace_block(html, '      <!-- ========== 本人 ========== -->', '      </section>', '''      <section class="view workspace-view account-view" data-view="user" aria-labelledby="accountTitle" hidden>
        <header class="workspace-head"><h2 class="sec serif" id="accountTitle">账号</h2></header>
        <button class="btn account-login" type="button" disabled>
          <svg class="i" aria-hidden="true"><use href="#i-user"/></svg>登录<span class="small">开发中</span>
        </button>
      </section>''')


def account_shell(shell):
    # Keep #user bookmarks, but retire the research iframe and its file-preview bridge.
    shell = section(shell, '    if(view==="user" && localFile){', '    const isolated=', '')
    shell = section(shell, '  // Local file frames have opaque origins.',
                    '  window.addEventListener("ocean-shell-map-context"', '')
    shell = replace_once(shell, '      if(localFile && view==="user")syncPersonalPreview();\n      else moduleFrame.',
                         '      moduleFrame.')
    shell = replace_once(shell, '      if(localFile && view==="user")syncPersonalPreview();\n      else if(moduleFrame.contentDocument)',
                         '      if(moduleFrame.contentDocument)')
    shell = replace_once(shell, 'legacy+"?embedded="+view+(view==="user"?"&view=research":"")', 'legacy+"?embedded="+view')
    shell = replace_once(shell, '    if(view==="user")return;\n', '')
    return replace_once(shell, '    if(view==="ai"){', '    if(view==="ai" || view==="user"){')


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
        html = account_html(html)
        shell = replace_block(read("prototype-shell.js"), "  function dayButtons() {", "  function showFront(",
                              (ASSETS / "weekly-effort.js").read_text(encoding="utf8") + "\n  function showFront(")
        shell = replace_once(shell, '$("homeWeekTitle").textContent=isolated?"这一周的活动记录 · 隔离演练":"这一周的活动记录";',
                             'if (view === "home") renderHomeEffort(week(), isolated);')
        shell = section(shell, '    $("areaName").textContent=', '    const isolated=', '')
        shell = replace_once(shell, '$("replayScope").onclick=$("scopeToggle").onclick=',
                             '$("scopeShortcut").onclick=$("replayScope").onclick=$("scopeToggle").onclick=')
        shell = account_shell(shell)
        css = read("styles/ocean-shell.css") + "\n" + asset("weekly-effort.css") + "\n" + asset("overview.css")
        usability_css = replace_once(read("ocean-usability.css"), ".ctx .chip:first-of-type{display:none!important}", "")
        guide = replace_once(read("ocean-guide.html"), "点击“更改海域”输入中心坐标和公里半径",
                             "点击顶部“所选海域”查看或修改中心坐标与半径")
        guide = replace_once(guide, "首页的东海案例用于快速体验完整流程。", "首页可进入区域预测、海图或 AI 分析，点击七日努力量中的日期可打开当天回放。")
        updates = {WEB+"ocean-guide.html": guide.encode()}
        for name, content, old_length in [("prototype-shell.js", shell, 16), ("styles/ocean-shell.css", css, 12),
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
