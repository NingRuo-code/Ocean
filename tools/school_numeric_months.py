"""Transfer school products as typed numeric monthly tables with independently checked monthly digests."""
import argparse
import base64
import hashlib
import json
import math
import os
from datetime import date
from functools import lru_cache
from pathlib import Path
import struct
import tempfile
import zipfile


def encode(obj):
    return (json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def prefix(day):
    return f'(window.OceanRegionalDays ||= {{}})["{day}"]='.encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def put(directory, name, data):
    dest = directory / name
    if dest.exists():
        if digest(dest.read_bytes()) != digest(data):
            raise ValueError("Existing numeric table has a different version")
        return
    with tempfile.TemporaryDirectory(dir=directory) as work:
        staging = Path(work) / name
        with staging.open("xb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(staging, dest)
        except FileExistsError:
            if digest(dest.read_bytes()) != digest(data):
                raise ValueError("Concurrent numeric table differs")


def export(bundle, expected, directory):
    with bundle.open("rb") as handle:
        if hashlib.file_digest(handle, "sha256").hexdigest() != expected:
            raise ValueError("School export identity differs")
    with zipfile.ZipFile(bundle) as archive:
        catalog = json.loads(archive.read("catalog.json"))
        def read(name):
            raw = archive.read(name)
            if digest(raw) != catalog["files"][name]:
                raise ValueError("Changed school member " + name)
            return raw
        months = {}
        for month in sorted({d[:7] for d in (*catalog["days"], *catalog["effort"])}):
            table = {"forecast": {}, "environment": {}, "effort": {}}
            for day, row in sorted(catalog["days"].items()):
                if not day.startswith(month):
                    continue
                raw = read(row["prediction"]["file"])
                if not raw.startswith(prefix(day)) or not raw.endswith(b";\n"):
                    raise ValueError("Unexpected forecast format on " + day)
                values = json.loads(raw[len(prefix(day)):-2])
                mask, hours, prob = [base64.b64decode(values[k], validate=True) for k in ("valid","hours","prob")]
                h, p = (struct.unpack("<13824f", buf) for buf in (hours, prob))
                table["forecast"][day] = {"cutoff": values["cutoff"], "inputs": values["inputs"],
                    "cells": [[c, h[c], p[c]] for c, valid in enumerate(mask) if valid]}
                table["environment"][day] = json.loads(read(row["environment"]["file"]))
            for day, ref in sorted(catalog["effort"].items()):
                if not day.startswith(month):
                    continue
                data = json.loads(read(ref["file"]))
                table["effort"][day] = [[int((p["lat"]-18.125)*4)*128 + int((p["lon"]-118.125)*4), p["hours"]]
                                         for p in data["cells"]]
            body = encode(table)
            name = "Ocean-regional-numbers-" + month + ".json"
            put(directory, name, body)
            months[month] = {"file": name, "bytes": len(body), "sha256": digest(body)}
        index = encode({"schema": "ocean/numeric-months/v1", "school_export_sha256":expected,
                        "months": months, "catalog": catalog})
        put(directory, "Ocean-regional-numbers-index.json", index)
        print(json.dumps({"months": len(months), "bytes": sum(r["bytes"] for r in months.values()),
                          "index_sha256": digest(index)}))


class MonthlyTables:
    def __init__(self, folder, expected):
        self.folder = folder
        body = (folder / "Ocean-regional-numbers-index.json").read_bytes()
        if digest(body) != expected:
            raise ValueError("Numeric table index differs from the school receipt")
        self.index = json.loads(body)
        if self.index["schema"] != "ocean/numeric-months/v1":
            raise ValueError("Unknown monthly table schema")
        self.catalog = self.index["catalog"]

    @lru_cache(maxsize=2)
    def month(self, month):
        row = self.index["months"][month]
        name = "Ocean-regional-numbers-" + month + ".json"
        if row["file"] != name:
            raise ValueError("Unregistered monthly table name")
        data = (self.folder / name).read_bytes()
        if digest(data) != row["sha256"] or len(data) != row["bytes"]:
            raise ValueError("Monthly data changed: " + month)
        return json.loads(data)

    def read(self, name):
        if name == "catalog.json":
            return encode(self.catalog)
        day = date.fromisoformat(Path(name).stem).isoformat()
        month = self.month(day[:7])
        if name == "annual-forecast/" + day + ".js":
            row = month["forecast"][day]
            valid, hours, probs = bytearray(13824), bytearray(4*13824), bytearray(4*13824)
            for cell, h, p in row["cells"]:
                if not 0 <= cell < 13824 or valid[cell] or not math.isfinite(h) or h < 0 or not 0 <= p <= 1:
                    raise ValueError("Invalid numeric forecast")
                valid[cell] = 1
                struct.pack_into("<f", hours, cell*4, h)
                struct.pack_into("<f", probs, cell*4, p)
            field = dict(shape=[108,128], day=day, cutoff=row["cutoff"], inputs=row["inputs"],
                         valid=base64.b64encode(valid).decode(), hours=base64.b64encode(hours).decode(),
                         prob=base64.b64encode(probs).decode())
            data = prefix(day) + encode(field).rstrip() + b";\n"
        elif name == "annual-environment/" + day + ".json":
            data = encode(month["environment"][day])
        elif name == "frontend/prototype/data/effort/" + day + ".json":
            cells = [{"lon":118.125+c%128/4,"lat":18.125+(c//128)/4,"hours":h} for c,h in month["effort"][day]]
            data = encode({"date":day,"source":{"unit":"fishing_hours"},
                           "source_sha256":self.catalog["effort"][day]["source_sha256"],"cells":cells})
        else:
            raise ValueError("Unsupported numeric product")
        if digest(data) != self.catalog["files"][name]:
            raise ValueError("Numeric query product differs from the school reference: " + day)
        return data


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("bundle", type=Path)
    cli.add_argument("sha256")
    cli.add_argument("directory", type=Path)
    args = cli.parse_args()
    export(args.bundle,args.sha256,args.directory)
