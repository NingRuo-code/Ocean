"""Versioned, offline-readable regional fields. Only the index is mutable."""

import base64
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from contextlib import closing
from datetime import date
from pathlib import Path

INDEX = "window.OceanRegionalArchive="
DAY = "(window.OceanRegionalDays ||= {})"
RULE = "eight-front-days-recent-vessel-hours/circle-h-desc-v1"


def wrapped(prefix, value):
    return (
        prefix
        + json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
        + ";\n"
    ).encode()


def read_wrapped(path, prefix):
    raw = path.read_bytes()
    if not raw.startswith(prefix.encode()) or not raw.endswith(b";\n"):
        raise ValueError(f"Invalid archive format: {path.name}")
    return json.loads(raw[len(prefix) : -2])


def atomic_write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        staging = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            staging.unlink(missing_ok=True)
            raise
    try:
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


def checked_member(directory, day, filename):
    if not re.fullmatch(
        re.escape(date.fromisoformat(day).isoformat()) + r"-[0-9a-f]{64}\.js", filename
    ):
        raise ValueError(f"Invalid regional filename for {day}")
    path = directory / filename
    if hashlib.sha256(path.read_bytes()).hexdigest() != filename[-67:-3]:
        raise ValueError(f"Invalid regional digest: {filename}")
    return path


def publish(directory, header, rows, *, preserve_current=False):
    directory.mkdir(parents=True, exist_ok=True)
    index = directory / "index.js"
    # SQLite's OS-level writer lock is released even after a killed exporter.
    with closing(sqlite3.connect(directory / ".publish.sqlite", timeout=60)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        catalog = (
            read_wrapped(index, INDEX) if index.exists() else dict(header, days={})
        )
        if any(catalog.get(k) != v for k, v in header.items()):
            raise ValueError(
                "Incompatible grid or model family; use another archive directory"
            )
        size = header["shape"][0] * header["shape"][1]
        for day, row in rows.items():
            if date.fromisoformat(day).isoformat() != day or row["day"] != day:
                raise ValueError("Invalid source date")
            for key, stride in (("prob", 4), ("hours", 4), ("valid", 1)):
                if len(base64.b64decode(row[key], validate=True)) != size * stride:
                    raise ValueError(f"Invalid {key} shape for {day}")
            data = wrapped(f'{DAY}["{day}"]=', row)
            filename = f"{day}-{hashlib.sha256(data).hexdigest()}.js"
            path = directory / filename
            if not path.exists():
                atomic_write(path, data)
            checked_member(directory, day, filename)
            previous = catalog["days"].get(day, {})
            if preserve_current and filename in previous.get("revisions", []):
                continue
            history = list(dict.fromkeys([*previous.get("revisions", []), filename]))
            catalog["days"][day] = {
                "file": filename,
                "revisions": history,
                "count": row["count"],
            }
        atomic_write(index, wrapped(INDEX, catalog))
