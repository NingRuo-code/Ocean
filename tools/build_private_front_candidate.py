"""Build a private companion to the frozen annual query release using the approved Q77 footprint."""
import argparse
import json
import os
from pathlib import Path
import tempfile
import zipfile

from build_private_year import digest
from build_public_region import ROOT, WEB, checked, encoded, replace_once, sha

ANNUAL = "4f0ac58e31b2d986abc06260365c0adfe5c3fc3ad82e58c943bc88931bda17c7"
ORIGINAL = "cb4e04bb02e8ead4422c2f6511dc79a2ba538fbd0e712a86649341af6fc9d2e0"
SCHOOL = "21096fd736ec499ef03343ea23ca09c980b070492ae0def8b513eb8d67750332"


def build(annual, school, output):
    if digest(annual) != ANNUAL:
        raise ValueError("Unexpected private annual package")
    observations = json.loads(checked(school.read_bytes(), SCHOOL))
    dates = sorted(observations["days"])
    if observations["cell"] != 3459 or len(dates) != 116 or any(
            row["water"] != 20 or row["unknown_coordinates"] != [[118.875, 24.975]]
            for row in observations["days"].values()):
        raise ValueError("Unverified original footprint")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        candidate = Path(folder) / "candidate.zip"
        with zipfile.ZipFile(annual) as base, zipfile.ZipFile(candidate, "x") as dest:
            manifest = json.loads(checked(base.read("release.json"), ORIGINAL))
            catalog = manifest["desktop_demo"]["catalog"]
            if catalog["stage"] != "private-qa" or not set(dates) <= catalog["days"].keys():
                raise ValueError("Unexpected source audience or dates")
            manifest["private_front_scope"] = dict(rule="Q77-3459-v1", cell=3459, days=dates,
                native_center=[118.875, 24.975], original_release="sha256:" + ORIGINAL, source_receipt=SCHOOL)
            for name, checksum in sorted(manifest["files"].items()):
                raw = checked(base.read(name), checksum)
                if name == "server.py":
                    raw = (ROOT / "deploy/private-year/server.py").read_text(encoding="utf8").encode()
                elif name == WEB + "region.js":
                    view = replace_once(raw.decode(), 'if(e && e.water_pixels) {',
                        'if(e && e.water_pixels) {\n'
                        '      if(e.front_land_excluded_pixels) text("p","锋线适用 19 个水面像元，'
                        '另 1 个沿岸像元按陆地不适用。水温按原 20 个水面像元核查。",host);')
                    raw = replace_once(view, '"　·　原始锋线 "+front',
                        '(e.front_land_excluded_pixels?"　·　适用水面的原始锋线 ":"　·　原始锋线 ")+front').encode()
                manifest["files"][name] = sha(raw)
                dest.writestr(zipfile.ZipInfo(name), raw, compress_type=zipfile.ZIP_DEFLATED)
            manifest_raw = encoded(manifest)
            dest.writestr(zipfile.ZipInfo("release.json"), manifest_raw, compress_type=zipfile.ZIP_DEFLATED)
        if output.exists():
            if digest(output) != digest(candidate):
                raise FileExistsError("Preserve the earlier candidate at " + str(output))
        else:
            os.link(candidate, output)
    return dict(release_id="sha256:" + sha(manifest_raw), archive_sha256=digest(output),
                candidate_days=len(dates), private_dates=len(catalog["days"]), publicly_published=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("annual", "school", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.annual, args.school, args.output)))
