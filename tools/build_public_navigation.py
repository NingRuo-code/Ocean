"""Apply the current public menu to the reviewed global-temperature release."""
import argparse
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from build_private_year import digest
from build_public_region import WEB, checked, encoded, replace_once, sha


PARENT_ZIP = "f449a4af7ffbe09c5a6f3fc163acd78237c37db16196b084ec40237bd8b36ccb"
PAUSED = ("ai", "evidence", "cases", "status")


def public_home(html, shell_hash, css_hash):
    for view in PAUSED:
        matches = re.findall(r'^ *<button class="ri" data-view="' + view + r'"[^\n]+</button>\r?\n',
                             html, flags=re.MULTILINE)
        if len(matches) != 1:
            raise ValueError(f"Expected one sidebar button for {view}")
        html = replace_once(html, matches[0], "")
    card = next(line for line in html.splitlines(keepends=True) if 'data-go="evidence"' in line)
    html = replace_once(html, card, "")
    html = replace_once(html, 'class="grid3" style="margin-top:22px"', 'class="home-features"')
    html = replace_once(html, 'src="prototype-shell.js"', f'src="prototype-shell.js?v={shell_hash[:16]}"')
    return replace_once(html, 'href="styles/ocean-shell.css"', f'href="styles/ocean-shell.css?v={css_hash[:16]}"')


def public_shell(js):
    # The sidebar defines routable views. Its removal also protects hashchange and browser history.
    # Mobile exposes those sidebar destinations that are not already fixed bottom tabs.
    return replace_once(js, 'for(const key of ["history","ai","evidence","cases","data","status"]){',
                        'for (const entry of buttons) {\n'
                        '      if (!entry.closest("#navTop") || getComputedStyle(entry).display !== "none") continue;\n'
                        '      const key = entry.dataset.view;\n      ')


def public_workbench(html):
    # Bookmarked legacy embeds can bypass the shell. Preserve the date and circle as they return.
    anchor = "  // Explicit legacy research and prediction links retain their original entry points."
    guard = """  const legacyUrl = new URL(location.href);
  const paused = PAUSED_KEYS;
  if (paused.includes(legacyUrl.searchParams.get("embedded")) ||
      paused.includes(legacyUrl.hash.slice(1)) || legacyUrl.hash === "#ownerRuns") {
    const home = new URL("index.html", legacyUrl);
    for (const key of ["day", "lon", "lat", "radius_km"]) {
      if (legacyUrl.searchParams.has(key)) home.searchParams.set(key, legacyUrl.searchParams.get(key));
    }
    home.hash = "home";
    location.replace(home);
  }"""
    html = replace_once(html, anchor, guard.replace("PAUSED_KEYS", json.dumps(PAUSED)))
    html = replace_once(html, '  if (!location.search &&', '  else if (!location.search &&')
    style = """
  #wbAI, #pane-ai, [data-pane="ai"], #operationalStatus,
  #knownCaseOpen, #knownCasesPane, #caseArchiveOpen, #caseArchive,
  #monthlyDraftOpen, #monthDraftPanel, #ownerRuns { display: none !important; }
"""
    return replace_once(html, "<style>", "<style>" + style)


def build(parent, output):
    if digest(parent) != PARENT_ZIP:
        raise ValueError("Expected the verified global-temperature ZIP")
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(parent) as src, TemporaryDirectory(dir=output.parent) as tmp:
        previous = src.read("release.json")
        manifest = json.loads(previous)
        shell = public_shell(src.read(WEB + "prototype-shell.js").decode()).encode()
        changes = {
            WEB + "prototype-shell.js": shell,
            WEB + "prototype-fishing.html": public_workbench(src.read(WEB + "prototype-fishing.html").decode()).encode(),
        }
        css_name = WEB + "styles/ocean-shell.css"
        css = src.read(css_name).decode()
        css = replace_once(css, ".grid3{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}",
                           ".home-features{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin-top:22px}")
        changes[css_name] = replace_once(css, ".grid3{grid-template-columns:1fr}",
                                         ".home-features{grid-template-columns:1fr}").encode()
        changes[WEB + "index.html"] = public_home(
            src.read(WEB + "index.html").decode(), sha(shell), sha(changes[css_name])).encode()
        staged = Path(tmp) / "site.zip"
        with ZipFile(staged, "x") as dest:
            for name, pin in manifest["files"].items():
                data = checked(src.read(name), pin)
                data = changes.get(name, data)
                dest.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
                manifest["files"][name] = sha(data)
            manifest.update(parent_release_id="sha256:" + sha(previous), parent_package_sha256=PARENT_ZIP)
            release = encoded(manifest)
            dest.writestr(ZipInfo("release.json"), release, compress_type=ZIP_DEFLATED)
        os.link(staged, output)
    return {"release_id": "sha256:" + sha(release), "package_sha256": digest(output), "changed": sorted(changes)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("parent", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.parent, args.output), indent=2))
