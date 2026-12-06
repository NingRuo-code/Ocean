"""Build the historical AI site for local review or explicitly approved publication."""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from build_public_region import ROOT, WEB, checked, encoded, replace_once, sha
from build_private_year import digest


PARENT = "7a63f0762816fc5a199926f13804235ef22eefbf446c7f0f14b1993847f1cd1f"
ASSETS = ROOT / "deploy/public-v2/ai"


def public_sources():
    folder = Path("docs/reports/desktop-demo-2026-12-08")
    entries = {
        "selection": ("annual-regional-recommendations.md", "每个日期均从学校冻结预测"),
        "effort": ("annual-effort-public.md", "固定圈全年均用"),
        "front": ("annual-front-strength.md", "数据来自 Xing"),
        "release": ("annual-regional-recommendations.md", "2026-12-04，青岛网页"),
        "sst": ("historical-sst-preview.md", "海温读数来自"),
    }
    excerpts = {}
    for key, (name, opening) in entries.items():
        path = folder / name
        raw = (ROOT/path).read_text(encoding="utf8")
        line, = [line for line in raw.splitlines() if line.startswith(opening)]
        # Publish just this reviewed paragraph. Strip document-local links and operational references.
        passage = line.split("[",1)[0].strip()
        excerpts[key] = dict(path=path.as_posix(),passage=passage,sha256=sha(passage.encode()),
                             heading=raw.splitlines()[0].lstrip("# "),data_release="sha256:"+PARENT)
    return encoded(excerpts)


def replace_block(text, begin, end, replacement):
    if text.count(begin) != 1:
        raise ValueError("Unexpected AI view in parent")
    start = text.index(begin)
    return text[:start] + replacement + text[text.index(end,start)+len(end):]


def build(parent, target, public=False):
    target.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(parent) as original, TemporaryDirectory(dir=target.parent) as tmp:
        old = json.loads(checked(original.read("release.json"),PARENT))
        def parent_text(name):
            return checked(original.read(name), old["files"][name]).decode()
        html = replace_block(parent_text(WEB+"index.html"), '<section class="view workspace-view" data-view="ai"',
                             "</section>", (ASSETS/"panel.html").read_text(encoding="utf8").strip())
        for asset, end, tag in (("analysis.css", "</head>", '<link rel="stylesheet" href="{}">'),
                                ("analysis.js", "</body>", '<script src="{}"></script>')):
            version = sha((ASSETS/asset).read_text(encoding="utf8").encode())[:16]
            html = replace_once(html, end, tag.format(f"{asset}?v={version}") + "\n" + end)
        html = replace_once(html, '    </nav>', '      <!-- ocean-local-ai-entry -->\n    </nav>')
        shell = replace_block(parent_text(WEB+"prototype-shell.js"), '    if(view==="ai"){', '\n    }', '')
        shell = replace_once(shell, "activeRequest=request;", '''activeRequest=request;
    if(view==="ai"){
      OceanEffortReplay.dateBounds($("ctxDate"),true);
      $("ctxDate").value=scope.day;
      $("ctxArea").textContent=coord();
      $("ctxRadius").textContent=scope.radius+" km";
      return;
    }''')
        old_shell = old["files"][WEB+"prototype-shell.js"]
        html = replace_once(html, f'prototype-shell.js?v={old_shell[:16]}',
                            f'prototype-shell.js?v={sha(shell.encode())[:16]}')
        usability = parent_text(WEB+"ocean-usability.js").replace("ai:'结果解读'", "ai:'AI 分析'")
        usability = replace_once(usability, "querySelector('.analysis-reading').prepend",
                                 "querySelector('.analysis-reading')?.prepend")
        usability = replace_once(usability, "for(const key of ['region','history','data'])",
                                 "for(const key of ['region','history','data','ai'])")
        old_usability = old["files"][WEB+"ocean-usability.js"]
        html = replace_once(html, f'ocean-usability.js?v={old_usability[:12]}',
                            f'ocean-usability.js?v={sha(usability.encode())[:12]}')
        server = parent_text("server.py")
        install = """public_readers = {}
def register(router):
    app.include_router(router)
    for route in router.routes:
        if route.name in {"recommendation", "cell_detail", "replay"}:
            public_readers[route.name] = route.endpoint
"""
        server = server.replace("app.include_router(", "register(")
        server = replace_once(server,'@app.get("/api/classroom/dates")',install+'\n@app.get("/api/classroom/dates")')
        mount = 'app.mount("/", legacy_server.app)'
        entry = ('from ai_chat import install\n'
                 f'install(app,catalog,identity["release_id"],public_readers,legacy_server.WEB,public={public!r})\n')
        if not public:
            from textwrap import indent
            entry = 'import os\nif os.environ.get("OCEAN_AI_LOCAL_PREVIEW") == "1":\n' + indent(entry, "    ")
        server = replace_once(server, mount, entry + mount)
        updates = {WEB+"index.html":html.encode(), WEB+"prototype-shell.js":shell.encode(), "server.py":server.encode()}
        updates[WEB+"ocean-usability.js"] = usability.encode()
        updates["ai_public_sources.json"] = public_sources()
        for name in ("analysis.js","analysis.css","ai_evidence.py","ai_chat.py"):
            path = WEB+name if name.endswith((".js",".css")) else name
            updates[path] = (ASSETS/name).read_text(encoding="utf8").encode()
        stage = Path(tmp)/"site.zip"
        with ZipFile(stage,"x") as dest:
            files = {}
            for name in sorted(old["files"].keys() | updates.keys()):
                data = updates[name] if name in updates else checked(original.read(name),old["files"][name])
                dest.writestr(ZipInfo(name),data,compress_type=ZIP_DEFLATED)
                files[name] = sha(data)
            manifest = encoded(dict(old,files=files,parent_release_id="sha256:"+PARENT,
                                     parent_package_sha256=digest(parent)))
            dest.writestr(ZipInfo("release.json"),manifest,compress_type=ZIP_DEFLATED)
        os.link(stage,target)
    return dict(release_id="sha256:"+sha(manifest),package_sha256=digest(target),days=len(old["region_days"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parent",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--public", action="store_true", help="Enable the reviewed AI entry for anonymous visitors")
    args = parser.parse_args()
    print(json.dumps(build(args.parent,args.output,args.public)))
