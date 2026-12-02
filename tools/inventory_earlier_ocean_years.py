"""Record historical source availability before any older-year raw-data intake."""
import argparse
import hashlib
import json
import re
from datetime import date, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

from classroom_source_inventory import NOAA_BASE, NOAA_SUFFIX, annual_members, locations
from verify_august_archive_members import load_catalog


def build(output):
    fleet_url = "https://zenodo.org/api/records/14982712"
    with urlopen(fleet_url, timeout=30) as response:
        fleet = {v["key"]: v for v in json.load(response)["files"]}
    front_ref = load_catalog()["sources"]["front"]
    fronts = annual_members("front", front_ref)
    result = {"scope": "published archive inventory only", "gfw_record": fleet_url,
              "front_record": "https://zenodo.org/records/20356239",
              "front_directory_sha256": front_ref["directory_sha256"], "years": {}}
    for year in range(2012, 2023):
        day = date(year, 1, 1)
        count = (date(year + 1, 1, 1) - day).days
        dates = [str(day + timedelta(days=i)) for i in range(count)]
        gfw = fleet[f"fleet-daily-csvs-100-v3-{year}.zip"]
        front_members = [fronts.get("front_location/" + locations(d)["front"].name) for d in dates]
        url = NOAA_BASE.replace("/2024/", f"/{year}/")
        sst = {"url": url}
        try:
            with urlopen(url, timeout=30) as response:
                page = response.read(2_000_001)
            if len(page) > 2_000_000:
                raise ValueError("Unexpectedly large NOAA directory")
            names = set(re.findall(rb'href="([^"/]+\.nc)"', page))
            days = [d for d in dates if (d.replace("-", "") + NOAA_SUFFIX).encode() in names]
            sst.update(status="listed", daily_names_in_current_product=len(days),
                       first=days[0] if days else None, last=days[-1] if days else None,
                       names_sha256=hashlib.sha256(b"\n".join(sorted(names))).hexdigest())
        except HTTPError as exc:
            sst.update(status="directory_unavailable", http=exc.code)
        result["years"][year] = {"calendar_days": count,
            "gfw": {"filename": gfw["key"], "bytes": gfw["size"], "checksum": gfw["checksum"]},
            "front": {"listed_days": sum(v is not None for v in front_members)},
            "noaa_night": sst}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf8")
    print([(y, r["front"]["listed_days"], r["noaa_night"].get("daily_names_in_current_product"))
           for y, r in result["years"].items()])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)
