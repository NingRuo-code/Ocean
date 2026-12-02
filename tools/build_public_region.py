"""Package previously verified region inputs outside the anonymous static file tree."""
import argparse
import csv
import hashlib
import io
import json
import os
import tempfile
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "deploy/public-v2/region"
BASE_SHA = "ecdc2604aa3b6646153be79d8c8743153f99dde922bfd344859b948d2b86fe28"
R4_SHA = "a9efce77af138ac32b064981d39e139f6369b4dc074c1c387039f2e386a61bff"
ORDER = ("2024-09-02", "2024-09-03", "2024-08-31")
WEB = "frontend/prototype/"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def encoded(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def checked(raw, expected):
    if sha(raw) != expected:
        raise ValueError("Input differs from verified digest " + expected)
    return raw


def replace_once(text, anchor, new):
    if text.count(anchor) != 1:
        raise ValueError("Base release template differs at " + anchor)
    return text.replace(anchor, new)


def environment(raw, sst, day):
    prefix = f'window.OF_DATA_SST["{day}"] = '
    data = json.loads(sst.decode().split(prefix)[1].strip().removesuffix(";"))
    if data["date"] != day or data["grid"] != dict(nx=640, ny=540, lon0=118.025, lat0=18.025, dlon=.05, dlat=.05):
        raise ValueError("Unknown temperature grid")
    centers = {}
    for row, start, length, value in data["runs"]:
        if row % 5 == 2:
            for col in range(start + (2-start) % 5, start+length, 5):
                centers[(row//5)*128 + col//5] = value * data["bin_c"]
    result = {}
    for row in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))):
        cell = int(row["cell"])
        water = int(row["noaa_water_pixels"])
        result[cell] = dict(sst_center_c=centers.get(cell) if water else None,
                            sst_bin_c=data["bin_c"], water_pixels=water,
                            sst_valid_pixels=int(row["valid_sst_pixels"]),
                            front_missing_pixels=int(row["original_front_missing_water_pixels"]),
                            front_positive_pixels=int(row["original_front_line_water_pixels"]))
    return encoded(result)


def build(base_path, private_path, audit, count, output):
    if output.resolve() in (base_path.resolve(), private_path.resolve()):
        raise ValueError("Choose a separate candidate output")
    for path, expected in ((base_path, BASE_SHA), (private_path, R4_SHA)):
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError(f"Wrong source package {path.name}")
    with zipfile.ZipFile(base_path) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    parent_bytes = files.pop("release.json")
    parent = json.loads(parent_bytes)
    for name, digest in parent["files"].items():
        checked(files[name], digest)
    period = json.loads((audit / "period-raster-r4.json").read_bytes())
    if period["archive_sha256"] != R4_SHA:
        raise ValueError("Unmatched cell audit")
    members = {}
    with zipfile.ZipFile(private_path) as archive:
        release = json.loads(archive.read("release.json"))
        entries = {day: release["desktop_demo"]["catalog"]["days"][day] for day in ORDER[:count]}
        def read(name, digest):
            if release["files"][name] != digest:
                raise ValueError("Catalog member mismatch: " + name)
            return checked(archive.read(name), digest)
        for day, entry in entries.items():
            products = entry["products"]
            refs = {products["prediction"]["file"]: products["prediction"]["sha256"]}
            effort = dict(entry["history_sha256"])
            effort[day] = products["effort"]["sha256"]
            for when, ref in entry["forecast_inputs"].items():
                effort[when] = ref["product_sha256"]
            for when, digest in effort.items():
                refs[f"{WEB}data/effort/{when}.json"] = digest
            if entry["forecast"] == "september":
                name = f"{WEB}data/september/B/days/{day}.json"
                refs[name] = release["files"][name]
            for name, digest in refs.items():
                members[name] = read(name, digest)
            raw = (audit / "coverage-atlas-study-raster-r4" / day / "cells.csv").read_bytes()
            checked(raw, period["dates"][day]["cells_sha256"])
            sst = read(products["sst"]["file"], products["sst"]["sha256"])
            members[f"environment-{day}.json"] = environment(raw, sst, day)
    members["catalog.json"] = encoded({"desktop_demo": {"catalog": {"stage": "scoped-public", "days": entries}},
                                      "files": {n: sha(v) for n, v in members.items()}})
    files.update({"region-products/" + n: v for n, v in members.items()})
    files["legacy_server.py"] = files["server.py"]
    files["server.py"] = (ASSETS / "server_entry.py").read_bytes().replace(b"\r\n", b"\n")
    for module in ("classroom_queries", "monthly_plans"):
        name = f"backend/app/{module}.py"
        files[name] = (ROOT / name).read_bytes().replace(b"\r\n", b"\n")
    page = files[WEB + "index.html"].decode()
    nav = '<button class="ri" data-view="forecast"'
    page = replace_once(page, nav, '<button class="ri" data-view="region" aria-label="区域预测"><svg class="i"><use href="#i-target"/></svg><span class="lbl">区域预测</span></button>\n      ' + nav)
    anchor = '<section class="view" data-view="forecast"'
    page = replace_once(page, anchor, (ASSETS / "panel.html").read_text(encoding="utf-8") + "\n" + anchor)
    page = replace_once(page, "</head>", '<link rel="stylesheet" href="region.css">\n</head>')
    page = replace_once(page, "</body>", '<script src="region.js"></script>\n</body>')
    files[WEB+"index.html"] = page.encode()
    for name in ("region.js", "region.css", "coasts.json"):
        files[WEB+name] = (ASSETS / name).read_bytes().replace(b"\r\n", b"\n")
    manifest = encoded({"base_commit": parent["base_commit"], "parent_manifest": sha(parent_bytes),
                        "region_input": R4_SHA, "region_days": list(entries),
                        "files": {n: sha(v) for n, v in files.items()}})
    files["release.json"] = manifest
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as stream:
        candidate = Path(stream.name)
    try:
        with zipfile.ZipFile(candidate, "w") as out:
            for name, raw in sorted(files.items()):
                info = zipfile.ZipInfo(name)
                out.writestr(info, raw, compress_type=zipfile.ZIP_DEFLATED)
        os.replace(candidate, output)
    finally:
        candidate.unlink(missing_ok=True)
    print(json.dumps({"days": list(entries), "release_id": "sha256:"+sha(manifest),
                      "package_sha256": sha(output.read_bytes()), "bytes": output.stat().st_size}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--private", type=Path, required=True)
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--count", type=int, choices=(1, 2, 3), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    build(args.base, args.private, args.audit, args.count, args.output)
