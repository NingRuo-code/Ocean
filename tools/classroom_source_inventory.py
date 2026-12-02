"""Audit the three 2024 source series, or resume one pinned ZIP member download."""

import argparse
import hashlib
import io
import json
import os
import struct
import zipfile
from collections import Counter
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import Request, urlopen

from fetch_august_archive_members import member_bytes, publish
from verify_august_archive_members import ROOT, check_member, load_catalog

DIRECTORIES = {
    "gfw": "data/processed/gfw-public-route-20261105/zip-central-directory.bin",
    "front": "data/processed/intake-20261104/front-zip-central-directory.bin",
}
NOAA_BASE = "https://coastwatch.noaa.gov/data/pub0012/coastwatch/sst_blended/sst5km/night/ghrsst_ospo/2024/"
NOAA_SUFFIX = (
    "000000-OSPO-L4_GHRSST-SSTfnd-Geo_Polar_Blended_Night-GLOB-v02.0-fv01.0.nc"
)
NOAA_SEPTEMBER = "85bb6596b0a28aed415b3ce3f40012b9f891645d045b9d25ed2d6a6cfab491ab"
META = {
    "gfw": {
        "product": "GFW v3.0.0 daily fleet effort",
        "timezone": "UTC",
        "units": "vessel-hours",
        "license": "CC BY-NC 4.0",
        "grid": "global daily 0.01 degree; lower-left cell corners",
    },
    "front": {
        "product": "Xing et al. V1.0 daily front location",
        "timezone": "UTC; daily composite boundary unconfirmed",
        "units": "categorical front codes",
        "license": "CC BY 4.0",
        "grid": "native 0.05 degree",
    },
    "sst": {
        "product": "NOAA OSPO Geo-Polar Blended Night L4 v02.0-fv01.0",
        "timezone": "UTC per NetCDF time coverage",
        "units": "kelvin, displayed in Celsius",
        "license": "NOAA public data; retain product attribution",
        "grid": "global 0.05 degree, use product ocean mask",
        "base_url": NOAA_BASE,
    },
}


def read_json(path):
    return json.loads(path.read_bytes())


def sha_file(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def annual_members(source, archive):
    data = (ROOT / DIRECTORIES[source]).read_bytes()
    if hashlib.sha256(data).hexdigest() != archive["directory_sha256"]:
        raise ValueError(
            f"{source} ZIP central directory differs from registered digest"
        )
    # Supply a local end record. ZIP64 member extras still carry the true remote offsets.
    end = struct.pack("<4s4H2IH", b"PK\x05\x06", 0, 0, 0, 0, len(data), 0, 0)
    with zipfile.ZipFile(io.BytesIO(data + end)) as reader:
        rows = reader.infolist()
    entries = {row.filename: row for row in rows}
    if len(entries) != len(rows):
        raise ValueError(f"{source} contains duplicate ZIP members")
    return entries


def locations(day):
    compact = day.replace("-", "")
    year = str(date.fromisoformat(day).year)
    return {
        "gfw": Path("fishing-source/v3-zenodo-14982712")
        / f"fleet-daily-csvs-100-v3-{day}.csv",
        "front": Path("front") / year / f"front_location{compact}.nc",
        "sst": Path("sst/noaa-ospo-night-originals") / year / (compact + NOAA_SUFFIX),
    }


def zip_item(entries, source, filename):
    member = ("front_location/" if source == "front" else "") + filename
    info = entries.get(member)
    if info is None:
        return {"member": member, "status": "absent_from_pinned_directory"}
    return {
        "member": member,
        "raw_bytes": info.file_size,
        "compressed_bytes": info.compress_size,
        "crc32": f"{info.CRC:08x}",
        "header_offset": info.header_offset,
    }


def inventory(raw):
    archives = load_catalog()["sources"]
    entries = {s: annual_members(s, a) for s, a in archives.items()}
    effort = read_json(ROOT / "docs/reports/september-selection/sources.json")
    pins = {m["utc_day"]: m["sha256"] for m in effort["members"]}
    sst = read_json(ROOT / "docs/reports/ocean-central20-noaa-water-flags.json")
    sst_pins = {m["date"]: m["sha256"] for m in sst["days"]}
    sst_pins["2024-09-02"] = NOAA_SEPTEMBER
    metadata = {key: dict(value) for key, value in META.items()}
    for s, a in archives.items():
        metadata[s].update(
            {
                key: a[key]
                for key in ("directory_sha256", "archive", "record", "archive_bytes")
            }
        )
    rows = []
    totals = {key: Counter() for key in metadata}
    for offset in range(366):
        day = (date(2024, 1, 1) + timedelta(days=offset)).isoformat()
        row = {"date": day}
        for source, relative in locations(day).items():
            expected = None
            actual = None
            if source in archives:
                item = zip_item(entries[source], source, relative.name)
                if "status" not in item:
                    status, actual = check_member(
                        raw, relative, item["raw_bytes"], item["crc32"]
                    )
                    expected = pins.get(day) if source == "gfw" else None
                    if status == "matched":
                        status = (
                            "verified"
                            if expected in (None, actual)
                            else "sha256_mismatch"
                        )
                    item["status"] = status
            else:
                path = raw / relative
                expected = sst_pins.get(day)
                url = NOAA_BASE + relative.name
                item = {"url": url}
                try:
                    if not path.resolve().is_relative_to(raw):
                        raise ValueError("NOAA source outside raw root")
                    actual = sha_file(path)
                    item["raw_bytes"] = path.stat().st_size
                    receipt_path = path.with_suffix(".nc.receipt.json")
                    if not expected and receipt_path.is_file():
                        receipt = read_json(receipt_path)
                        if (
                            receipt["url"] != url
                            or receipt["date"] != day
                            or receipt["bytes"] != item["raw_bytes"]
                        ):
                            raise ValueError(
                                f"NOAA intake receipt disagrees with {day}"
                            )
                        expected = receipt["sha256"]
                        item["verification"] = (
                            "local download receipt bound to original HTTPS response and NetCDF checks"
                        )
                    if expected:
                        status = "verified" if actual == expected else "sha256_mismatch"
                    else:
                        status = "present_without_pin"
                except FileNotFoundError:
                    status = "missing"
                except OSError:
                    status = "unreadable"
                item["status"] = status
            item.update(
                path=relative.as_posix(), expected_sha256=expected, sha256=actual
            )
            totals[source][item["status"]] += 1
            row[source] = item
        rows.append(row)
    return {
        "schema": "ocean-raw-inventory/v1",
        "year": 2024,
        "sources": metadata,
        "counts": totals,
        "days": rows,
    }


@contextmanager
def member_lock(path):
    """OS ownership expires with the producer; leave the lock file for subsequent opens."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        lock.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def fetch(raw, source, day):
    if day.year != 2024 and not (day.year == 2023 and source in ("sst", "front")):
        raise ValueError("No source catalog for this year and product")
    relative = locations(day.isoformat())[source]
    target = (raw / relative).resolve()
    if not target.is_relative_to(raw):
        raise ValueError("destination outside raw root")
    with member_lock(raw / ".ocean-intake-locks" / f"{source}-{day}.lock"):
        if source == "sst":
            return fetch_noaa(target, day)
        archive = load_catalog()["sources"][source]
        item = zip_item(annual_members(source, archive), source, target.name)
        if "status" in item:
            raise ValueError(item["status"])
        status, digest = check_member(raw, relative, item["raw_bytes"], item["crc32"])
        if status == "matched":
            return {
                "date": str(day),
                "source": source,
                "action": "reused",
                "sha256": digest,
            }
        if status != "missing":
            raise ValueError(f"Existing input {relative} needs review: {status}")
        payload = member_bytes(source, archive, item, target.name, whole_range=True)
        publish(target, payload)
        status, digest = check_member(raw, relative, item["raw_bytes"], item["crc32"])
        if status != "matched":
            raise ValueError(f"Read-back failed: {relative} {status}")
    return {
        "date": str(day),
        "source": source,
        "action": "downloaded",
        "sha256": digest,
    }


def fetch_noaa(target, day):
    """Keep the original NOAA representation and a receipt after a complete verified read."""
    import xarray as xr

    day_string = day.isoformat()
    url = NOAA_BASE.rsplit("2024/", 1)[0] + f"{day.year}/" + target.name
    receipt_path = target.with_suffix(".nc.receipt.json")
    pins = {
        m["date"]: m["sha256"]
        for m in read_json(ROOT / "docs/reports/ocean-central20-noaa-water-flags.json")[
            "days"
        ]
    }
    pins["2024-09-02"] = NOAA_SEPTEMBER
    registered = pins.get(day_string)
    if receipt_path.is_file():
        saved = read_json(receipt_path)
        if saved["date"] != day_string or saved["url"] != url:
            raise ValueError("NOAA receipt identity mismatch")
        if registered is not None and saved["sha256"] != registered:
            raise ValueError("NOAA download receipt conflicts with the frozen source")
        registered = saved["sha256"]
    if target.is_file() and registered:
        if sha_file(target) != registered:
            raise ValueError(f"Existing NOAA source hash mismatch: {day}")
        return {
            "date": day_string,
            "source": "sst",
            "action": "reused",
            "sha256": registered,
        }
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        request = Request(url, headers={"Accept-Encoding": "identity"})
        with (
            urlopen(request, timeout=40) as response,
            NamedTemporaryFile(
                dir=target.parent, suffix=".nc.part", delete=False
            ) as out,
        ):
            temp = Path(out.name)
            if (
                response.status != 200
                or response.geturl() != url
                or response.headers.get("Content-Encoding", "identity") != "identity"
            ):
                raise ValueError("Unexpected NOAA original file response")
            size = int(response.headers["Content-Length"])
            etag = response.headers.get("ETag")
            last_modified = response.headers.get("Last-Modified")
            if size <= 0:
                raise ValueError("Empty NOAA original file")
            while block := response.read(1024 * 1024):
                out.write(block)
                if out.tell() > size:
                    raise ValueError("Oversized NOAA original file")
            if out.tell() != size:
                raise ValueError("Truncated NOAA original file")
            out.flush()
            os.fsync(out.fileno())
        with xr.open_dataset(temp) as ds:
            if (
                ds.attrs.get("id") != "Geo_Polar_Blended_Night-OSPO-L4-GLOB-v1.0"
                or ds.sizes["time"] != 1
                or str(ds.time.values[0])[:10] != day_string
                or ds.attrs["time_coverage_start"] != day.strftime("%Y%m%dT000000Z")
                or ds.attrs["time_coverage_end"]
                != (day + timedelta(days=1)).strftime("%Y%m%dT000000Z")
                or ds.analysed_sst.attrs["units"].lower() != "kelvin"
                or ds.sizes["lat"] != 3600
                or ds.sizes["lon"] != 7200
                or list(ds["mask"].attrs["flag_values"]) != [1, 2, 4]
            ):
                raise ValueError(
                    f"NOAA content and requested product/date disagree: {day}"
                )
            # Decode the study window to catch damaged compressed chunks used by production.
            study = (
                ds[["analysed_sst", "mask"]]
                .isel(time=0)
                .sel(lon=slice(118, 150), lat=slice(18, 45))
                .load()
            )
            if not bool(study.analysed_sst.where(study["mask"] == 1).notnull().any()):
                raise ValueError("NOAA study window has no valid water temperature")
            record = {
                "date": day_string,
                "url": url,
                "etag": etag,
                "last_modified": last_modified,
                "bytes": size,
                "product_id": ds.attrs["id"],
                "license": ds.attrs["license"],
                "sha256": sha_file(temp),
            }
        if registered and registered != record["sha256"]:
            raise ValueError("Downloaded NOAA identity differs from frozen input")
        if target.exists():
            if sha_file(target) != record["sha256"]:
                raise ValueError(
                    "NOAA download differs from existing unregistered local file"
                )
        else:
            os.link(temp, target)
        if not receipt_path.exists():
            publish(receipt_path, (json.dumps(record, indent=2) + "\n").encode())
        return {
            "date": day_string,
            "source": "sst",
            "action": "downloaded",
            "sha256": record["sha256"],
            "bytes": size,
        }
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-root", type=Path, default=ROOT / "data/raw")
    subs = parser.add_subparsers(dest="command", required=True)
    audit = subs.add_parser("inventory")
    audit.add_argument(
        "output", type=Path, help="immutable snapshot; same content can be reused"
    )
    collect = subs.add_parser("fetch")
    collect.add_argument("source", choices=tuple(META))
    collect.add_argument("day", type=date.fromisoformat)
    args = parser.parse_args()
    raw = args.raw_root.resolve(strict=True)
    if args.command == "fetch":
        print(json.dumps(fetch(raw, args.source, args.day)))
        return
    report = inventory(raw)
    data = (
        json.dumps(report, ensure_ascii=False, separators=(",", ":")) + "\n"
    ).encode()
    if args.output.exists():
        if args.output.read_bytes() != data:
            parser.error("choose a new snapshot path; inventory has changed")
    else:
        publish(args.output, data)
    print(
        json.dumps(
            {
                "dates": len(report["days"]),
                "counts": report["counts"],
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        )
    )


if __name__ == "__main__":
    main()
