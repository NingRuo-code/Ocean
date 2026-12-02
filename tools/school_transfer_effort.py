"""Transport previously verified GFW 2023 daily members to the school archive."""
import argparse
from datetime import date, timedelta
import hashlib
import json
import os
from pathlib import Path
import tempfile
import zipfile
import zlib

from intake_training_effort import DIRECTORY_DIGEST, catalog
from classroom_source_inventory import member_lock
from fetch_august_archive_members import publish
from verify_august_archive_members import check_member


def member(day):
    if date.fromisoformat(day).year != 2023:
        raise ValueError("Only the 2023 training archive is supported")
    return f"fleet-daily-csvs-100-v3-{day}.csv"


def pack(raw, state, days, output):
    inventory = catalog(state)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        candidate = Path(tmp) / output.name
        manifest = {}
        with zipfile.ZipFile(candidate, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as bundle:
            for day in days:
                row = json.loads((state / "verified" / (day + ".json")).read_bytes())
                name = member(day)
                item = inventory[day]
                data = (raw / "fishing-source/v3-zenodo-14982712" / name).read_bytes()
                if (row["day"] != day or row["sha256"] != hashlib.sha256(data).hexdigest() or
                        len(data) != item["raw_bytes"] or f"{zlib.crc32(data):08x}" != item["crc32"]):
                    raise ValueError("Local original differs on " + day)
                manifest[day] = row["sha256"]
                bundle.writestr(zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=3)
            index = {"publisher_directory": DIRECTORY_DIGEST, "days": manifest}
            bundle.writestr(zipfile.ZipInfo("manifest.json"), json.dumps(index, sort_keys=True).encode())
        digest = file_hash(candidate)
        if output.exists():
            if file_hash(output) != digest:
                raise ValueError("Transfer destination already contains a different bundle")
        else:
            candidate.rename(output)
    print(json.dumps({"days": len(days), "bytes": output.stat().st_size, "sha256": digest}), flush=True)


def file_hash(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def receive(lab, bundle, expected):
    if file_hash(bundle) != expected:
        raise ValueError("Transfer digest differs")
    raw = lab / "data/raw"
    state = lab / "outputs/training-intake-2023"
    official = catalog(state)
    added, reused = [], []
    with zipfile.ZipFile(bundle) as src:
        index = json.loads(src.read("manifest.json"))
        days = sorted(index["days"])
        names = ["manifest.json", *(member(d) for d in days)]
        if index["publisher_directory"] != DIRECTORY_DIGEST or not days or sorted(src.namelist()) != sorted(names):
            raise ValueError("Unexpected transferred member list or source directory")
        need = 256 * 1024**2
        for day in days:
            info = src.getinfo(member(day))
            if info.file_size != official[day]["raw_bytes"] or f"{info.CRC:08x}" != official[day]["crc32"]:
                raise ValueError("Original publisher member differs on " + day)
            if not (raw / "fishing-source/v3-zenodo-14982712" / member(day)).exists():
                need += info.file_size
        with tempfile.TemporaryFile(dir=state) as probe:
            os.posix_fallocate(probe.fileno(), 0, need)
            os.fsync(probe.fileno())
            if os.fstat(probe.fileno()).st_blocks * 512 < need:
                raise OSError("Training member capacity probe failed")
        for day in days:
            relative = Path("fishing-source/v3-zenodo-14982712") / member(day)
            item = official[day]
            with member_lock(raw / ".ocean-intake-locks" / ("gfw-" + day + ".lock")):
                status, digest = check_member(raw, relative, item["raw_bytes"], item["crc32"])
                if status == "missing":
                    blob = src.read(member(day))
                    if hashlib.sha256(blob).hexdigest() != index["days"][day]:
                        raise ValueError("Transferred original differs on " + day)
                    publish(raw / relative, blob)
                    status, digest = check_member(raw, relative, item["raw_bytes"], item["crc32"])
                    added.append(day)
                else:
                    reused.append(day)
                if status != "matched" or digest != index["days"][day]:
                    raise ValueError("School original differs on " + day)
                row = {"day": day, "sha256": digest, "crc32": item["crc32"], "bytes": item["raw_bytes"],
                       "file": relative.as_posix()}
                data = json.dumps(row, sort_keys=True).encode()
                destinations = [state]
                if day >= "2023-11-15":
                    destinations.append(lab / "outputs/prejanuary-training-2023")
                for directory in destinations:
                    receipt = directory / "verified" / (day + ".json")
                    if receipt.exists():
                        if receipt.read_bytes() != data:
                            raise ValueError("A deposited receipt differs on " + day)
                    else:
                        publish(receipt, data)
    print(json.dumps({"sha256": expected, "added": added, "reused": reused, "capacity_bytes": need}), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cmds = cli.add_subparsers(dest="command", required=True)
    p = cmds.add_parser("pack")
    p.add_argument("--raw", type=Path, required=True)
    p.add_argument("--state", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--days", nargs="+", required=True)
    p.add_argument("--through", type=date.fromisoformat, help="Extend one start date through this inclusive date")
    r = cmds.add_parser("receive")
    r.add_argument("bundle", type=Path)
    r.add_argument("sha256")
    r.add_argument("--lab", type=Path, default=Path.home() / "ocean-lab")
    args = cli.parse_args()
    os.umask(0o077)
    if args.command == "receive":
        receive(args.lab, args.bundle, args.sha256)
    else:
        wanted = args.days
        if args.through:
            first = date.fromisoformat(wanted[0])
            if len(wanted) != 1 or args.through < first:
                cli.error("Pass a single start date no later than --through")
            wanted = [(first + timedelta(days=i)).isoformat() for i in range((args.through - first).days + 1)]
        if len(set(wanted)) != len(wanted):
            cli.error("Duplicate member dates")
        pack(args.raw, args.state, sorted(wanted), args.output)
