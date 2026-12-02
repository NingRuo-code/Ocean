"""Input preflight for the untrained past-only grid candidate (research use)."""

import hashlib
import json
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import numpy as np

from .prediction_asof import timestamp, utc_text


def verified(root, name, expected):
    path = (root / name).resolve(strict=True)
    if not path.is_relative_to(root) or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError("Input outside registry or digest mismatch")
    return path


def grid_values(kind, path):
    """Normalize approved extracts; explicit half-open edges and mask for both sources."""
    with np.load(path, allow_pickle=False) as data:
        shape = (108, 128)
        if kind == "front":
            raw = data["front_int8"]
            if raw.shape != (540, 640) or raw.dtype != np.int8:
                raise ValueError("Expected cropped fine-grid signed bytes")
            values = np.where(raw == -128, np.nan, 10 ** ((raw.astype(float) + 100) / 100) - 1)
            # A partially valid block has different support from a full coarse cell.
            return values.reshape(108, 5, 128, 5).mean(axis=(1, 3))
        mask = data["coverage"]
        if mask.dtype != bool or mask.shape != shape:
            raise ValueError("Expected explicit coarse-grid coverage")
        lon, lat, hours = (data[k] for k in ("lon", "lat", "fishing_hours"))
        if not (lon.ndim == 1 and lon.shape == lat.shape == hours.shape
                and all(np.isfinite(a).all() for a in (lon, lat, hours)) and (hours >= 0).all()):
            raise ValueError("Invalid activity records")
        inside = (118 <= lon) & (lon < 150) & (18 <= lat) & (lat < 45)
        x = np.floor((lon[inside] - 118) * 4).astype(int)
        y = np.floor((lat[inside] - 18) * 4).astype(int)
        result = np.zeros(shape)
        np.add.at(result, (y, x), hours[inside])
        return np.where(mask, result, np.nan)


def preflight(day: date, root: Path, rows: list):
    cutoff = datetime.combine(day - timedelta(days=1), time(12), UTC)
    selected, checks = {}, []
    for row in rows:
        kind = row["kind"]
        if kind not in ("front", "activity"):
            raise ValueError("Unsupported candidate feature")
        check = {"kind": kind, "version": row.get("version")}
        checks.append(check)
        try:
            begin, end, release = (timestamp(row[k]) for k in ("observed_start","observed_end","available_at"))
            if (begin.time() != time(0) or end-begin != timedelta(days=1)
                    or not end <= release <= cutoff or end <= cutoff.replace(hour=0)-timedelta(days=3)):
                raise ValueError("Outside complete-day window or unavailable at cutoff")
            if not row["version"] or not row["source"] or row["bbox"] != [118,18,150,45]:
                raise ValueError("Missing version, source or expected geographic support")
            # The reviewer binds the cropped extract and provider release evidence
            # to the exact version. File modification times are never consulted.
            payload = verified(root, row["extract"], row["sha256"])
            receipt = json.loads(verified(root,row["receipt"],row["receipt_sha256"]).read_bytes())
            fields = ("kind","source","version","observed_start","observed_end","available_at","bbox","sha256")
            if any(receipt[k] != row[k] for k in fields) or not receipt["reviewer"]:
                raise ValueError("Receipt does not attest this extract")
            verified(root, receipt["release_evidence"], receipt["release_evidence_sha256"])
            values = grid_values(kind, payload)
            check.update(status="eligible", observed_end=utc_text(end), sha256=row["sha256"])
            selected.setdefault(kind, []).append(((end,release),row["sha256"],values))
        except (OSError, ValueError, TypeError, KeyError) as exc:
            check.update(status="excluded", reason=str(exc))
    missing = []
    chosen = {}
    arrays = []
    for kind in ("front","activity"):
        candidates = selected.get(kind, [])
        if not candidates:
            missing.append(kind)
            continue
        latest = max(item[0] for item in candidates)
        matches = [item for item in candidates if item[0] == latest]
        if len(matches) != 1:
            missing.append(kind + ": ambiguous version")
            continue
        _, chosen[kind], values = matches[0]
        arrays.append(values)
    valid = int((np.isfinite(arrays[0]) & np.isfinite(arrays[1])).sum()) if not missing else 0
    return {"candidate":"complete-day-grid-v2", "target":day.isoformat(), "cutoff":utc_text(cutoff),
            "checks":checks, "selected":chosen, "missing_inputs":missing, "common_cells":valid,
            "input_ready":bool(valid), "forward_evaluation":None}
