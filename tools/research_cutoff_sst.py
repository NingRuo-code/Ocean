"""Read the issue-time evidence and valid regional cell-centre SST of each NOAA original."""
import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.request import urlopen

from classroom_source_inventory import NOAA_BASE, locations
from school_effort_history import publish


def source_receipt(path, day, expected, receipts):
    original = path.with_suffix(".nc.receipt.json")
    cached = receipts / (str(day) + ".json")
    for candidate in (original, cached):
        if candidate.is_file():
            return json.loads(candidate.read_bytes())
    url = NOAA_BASE + path.name
    with urlopen(url, timeout=45) as response:
        checksum = hashlib.sha256()
        count = 0
        size = path.stat().st_size
        while chunk := response.read(min(1_048_576, size + 1 - count)):
            checksum.update(chunk)
            count += len(chunk)
            if count > size:
                raise ValueError("Publisher file exceeded verified original size")
        if count != size or checksum.hexdigest() != expected:
            raise ValueError("Publisher no longer serves the pinned historical bytes")
        receipt = dict(date=str(day), url=url, bytes=count, sha256=expected,
                       last_modified=response.headers.get("Last-Modified"), etag=response.headers.get("ETag"))
    publish(cached, json.dumps(receipt, sort_keys=True).encode())
    return receipt


def read_catalog(raw, audit, cells, receipts):
    import numpy as np
    import xarray as xr
    pins = json.loads(audit.read_bytes())["by_date"]
    series, provenance = {}, {}
    start, end = date(2024, 7, 29), date(2024, 9, 28)
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        path = raw / locations(str(day))["sst"]
        with path.open("rb") as stream:
            sha = hashlib.file_digest(stream, "sha256").hexdigest()
        receipt = source_receipt(path, day, sha, receipts)
        if (pins[str(day)]["sst"]["original_sha256"] != sha or receipt["sha256"] != sha or
                receipt["date"] != str(day) or receipt["bytes"] != path.stat().st_size):
            raise ValueError("SST identity differs for " + str(day))
        with xr.open_dataset(path, decode_times=False) as ds:
            def instant(key):
                return datetime.strptime(ds.attrs[key], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            finished, created = instant("time_coverage_end"), instant("date_created")
            if ds.analysed_sst.attrs["units"] != "kelvin" or finished.date() != day + timedelta(days=1):
                raise ValueError("Unexpected daily convention")
            selection = ds.sel(lat=slice(18, 45), lon=slice(118, 150)).isel(time=0, lat=slice(2, None, 5), lon=slice(2, None, 5))
            if not (np.allclose(selection.lat, 18.125 + np.arange(108) / 4, rtol=0, atol=.0001)
                    and np.allclose(selection.lon, 118.125 + np.arange(128) / 4, rtol=0, atol=.0001)):
                raise ValueError("Unexpected sea-cell centre alignment")
            temperature = (selection.analysed_sst.values - 273.15).ravel()
            water = (selection["mask"].values == 1).ravel()
            values = {c: round(float(temperature[c]), 3) for c in cells if water[c] and np.isfinite(temperature[c])}
        modified = parsedate_to_datetime(receipt["last_modified"]) if receipt.get("last_modified") else None
        available = max(finished, created, modified) if modified else None
        series[day] = (available, values)
        provenance[str(day)] = {"sha256": sha, "bytes": receipt["bytes"], "url": receipt["url"],
                                "end": finished.isoformat(), "created": created.isoformat(),
                                "last_modified": modified.isoformat() if modified else None,
                                "available_proxy": available.isoformat() if available else None,
                                "sampled_water_cells": len(values)}
    return series, provenance


def thermal_score(day, cutoff, cell, effort, sst, fallback):
    def value(when):
        available, values = sst[when]
        return values.get(cell) if available is not None and available <= cutoff else None
    reference = next((t for lag in (2, 3, 4) if (t := value(day - timedelta(days=lag))) is not None), None)
    supported = []
    if reference is not None:
        for lag in range(5, 35):
            when = day - timedelta(days=lag)
            historical = value(when)
            if historical is not None and cell in effort[when]:
                supported.append((abs(reference - historical), lag, effort[when][cell]))
    if len(supported) < 6:
        return fallback, len(supported)
    return sum(x[2] for x in sorted(supported)[:6]) / 6, len(supported)
