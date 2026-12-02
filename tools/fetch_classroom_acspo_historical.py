"""Read the native regional observations from a version-pinned NOAA NCEI daily archive."""

import hashlib
import io
import json
import re
from datetime import datetime, timezone

import h5py
import numpy as np
import requests
import xarray as xr
from classroom_source_inventory import member_lock
from fetch_classroom_acspo import FIELDS, identity
from freeze_classroom_july import immutable, json_bytes
from regional_archive import atomic_write


class ArchiveReader:
    """A seekable HDF input backed by persistent, content-checked HTTP ranges."""

    block_size = 1 << 20

    def __init__(self, day, root, session, provider, *, component=None):
        name = f"{day:%Y%m%d}120000-STAR-L3S_GHRSST-SSTsubskin-LEO_Daily-ACSPO_V2.81-v02.0-fv01.0.nc"
        urls = {
            "ncei": "https://www.ncei.noaa.gov/data/oceans/ghrsst/L3S/LEO_DY/STAR",
            "star": "https://coastwatch.noaa.gov/data/pub0012/coastwatch/sst/ran/l3s/leo/daily",
        }
        self.url = f"{urls[provider]}/{day:%Y/%j}/{name}"
        if component is not None:
            versions = {"PM_D": "2.81", "PM_N": "2.81", "AM_D": "2.80", "AM_N": "2.80"}
            if provider != "star" or component not in versions:
                raise ValueError("Unexpected historical NOAA component")
            name = name.replace("LEO_Daily", f"LEO_{component}").replace("2.81", versions[component])
            family = component[:2].lower()
            self.url = f"{urls[provider].rsplit('/', 1)[0]}/{family}/{day:%Y/%j}/{name}"
            provider = f"star-{component}"
        self.session = session
        with session.get(
            self.url + "?identity=1",
            headers={"Range": "bytes=0-7"},
            timeout=(12, 35),
            stream=True,
        ) as response:
            response.raise_for_status()
            bounds = re.fullmatch(
                r"bytes 0-7/(\d+)", response.headers.get("Content-Range", "")
            )
            self.etag = response.headers.get("ETag", "")
            if (
                response.status_code != 206
                or not bounds
                or not self.etag.startswith('"')
                or response.raw.read(9) != b"\x89HDF\r\n\x1a\n"
            ):
                raise ValueError("NCEI historical archive identity not verified")
            self.length = int(bounds[1])
        self.folder = (
            root
            / (provider + "-ranges")
            / str(day)
            / hashlib.sha256(self.etag.encode()).hexdigest()
        )
        self.folder.mkdir(parents=True, exist_ok=True)
        self.position = 0
        self.memory = {}

    def tell(self):
        return self.position

    def seek(self, offset, whence=0):
        self.position = (0, self.position, self.length)[whence] + offset
        return self.position

    def block(self, i):
        if i in self.memory:
            return self.memory[i]
        start = i * self.block_size
        end = min(start + self.block_size, self.length) - 1
        path = self.folder / f"{start}.bin"
        digest = path.with_suffix(".sha256")
        if digest.exists():
            data = path.read_bytes()
            if (
                len(data) != end - start + 1
                or hashlib.sha256(data).hexdigest() != digest.read_text().strip()
            ):
                raise ValueError("Archived NCEI range differs from registered content")
        else:
            with self.session.get(
                self.url + f"?region_byte={start}",
                headers={"Range": f"bytes={start}-{end}", "If-Match": self.etag},
                timeout=(12, 50),
                stream=True,
            ) as response:
                response.raise_for_status()
                if (
                    response.status_code != 206
                    or response.headers.get("ETag") != self.etag
                    or response.headers.get("Content-Range")
                    != f"bytes {start}-{end}/{self.length}"
                ):
                    raise ValueError("NCEI range or source version differs")
                data = response.raw.read(end - start + 2)
                if len(data) != end - start + 1:
                    raise ValueError("Incomplete NCEI range")
            atomic_write(path, data)
            immutable(digest, hashlib.sha256(data).hexdigest().encode())
        self.memory[i] = data
        return data

    def read(self, n):
        start = self.position
        end = min(self.length, start + n)
        self.position = end
        return b"".join(
            self.block(i)[
                max(0, start - i * self.block_size) : min(
                    self.block_size, end - i * self.block_size
                )
            ]
            for i in range(
                start // self.block_size, (end + self.block_size - 1) // self.block_size
            )
        )

    def readinto(self, buf):
        data = self.read(len(buf))
        buf[: len(data)] = data
        return len(data)


def source_attr(value):
    if isinstance(value, bytes):
        return value.decode()
    if isinstance(value, np.ndarray) and value.size == 1:
        return source_attr(value.item())
    return value


def extract(day, root, provider, range_cache):
    with requests.Session() as session:
        reader = ArchiveReader(day, range_cache, session, provider)
        with h5py.File(reader, "r") as src:
            if (
                source_attr(src["time"].attrs["units"])
                != "seconds since 1981-01-01 00:00:00"
            ):
                raise ValueError("Unexpected native GHRSST time base")
            utc = int(src["time"][0]) + int(
                datetime(1981, 1, 1, tzinfo=timezone.utc).timestamp()
            )
            lat, lon = src["lat"][:], src["lon"][:]
            x = np.where((lon > 118) & (lon < 150))[0]
            for i in range(6):
                bounds = [118, 18 + i * 4.5, 150, 18 + (i + 1) * 4.5]
                target = (
                    root
                    / str(day)
                    / ("acspo-" + "-".join(f"{v:g}" for v in bounds) + ".nc")
                )
                with member_lock(target.with_suffix(".lock")):
                    meta = target.with_suffix(".json")
                    if meta.exists():
                        continue
                    pending = target.with_suffix(".pending")
                    if pending.exists() and target.exists():
                        staged = json.loads(pending.read_bytes())
                        if (
                            hashlib.sha256(target.read_bytes()).hexdigest()
                            != staged["sha256"]
                        ):
                            raise ValueError(
                                "Interrupted slice differs from recorded digest"
                            )
                        identity(target.read_bytes(), day, bounds)
                        immutable(meta, json_bytes(staged))
                        pending.unlink()
                        continue
                    y = np.where((lat > bounds[1]) & (lat < bounds[3]))[0]
                    if (
                        len(y) != 225
                        or len(x) != 1600
                        or np.any(np.diff(y) != 1)
                        or np.any(np.diff(x) != 1)
                    ):
                        raise ValueError("Unexpected source coordinate axes")
                    coords = {
                        "time": (
                            "time",
                            [utc],
                            {"units": "seconds since 1970-01-01 00:00:00"},
                        ),
                        "latitude": lat[y],
                        "longitude": lon[x],
                    }
                    ds = xr.Dataset(
                        coords=coords,
                        attrs={k: source_attr(src.attrs[k]) for k in ("id", "license")},
                    )
                    packing = {}
                    for k in FIELDS:
                        field = src[k]
                        attrs = {
                            a: source_attr(field.attrs[a])
                            for a in (
                                "units",
                                "flag_meanings",
                                "_FillValue",
                                "valid_max",
                            )
                            if a in field.attrs
                        }
                        values = field[:, y[0] : y[-1] + 1, x[0] : x[-1] + 1]
                        scale = float(source_attr(field.attrs.get("scale_factor", 1)))
                        offset = float(source_attr(field.attrs.get("add_offset", 0)))
                        if k in ("sst_dtime", "measurement_dtime"):
                            if (
                                attrs.get("units") != "seconds"
                                or not np.isfinite(scale)
                                or scale <= 0
                                or not np.isfinite(offset)
                            ):
                                raise ValueError("Invalid packing for observation time")
                            packing[k] = {"scale_factor": scale, "add_offset": offset}
                            values = values.astype("f8") * scale + offset
                            for label in ("_FillValue", "valid_max"):
                                if label in attrs:
                                    attrs[label] = attrs[label] * scale + offset
                        elif (scale, offset) != (1, 0):
                            raise ValueError(f"Unexpected native packing for {k}")
                        ds[k] = (
                            ("time", "latitude", "longitude"),
                            values,
                            attrs,
                        )
                    if ds.latitude.values[0] < ds.latitude.values[-1]:
                        ds = ds.isel(latitude=slice(None, None, -1))
                    # HDF preserves original unsigned integer flags and their exact bit values.
                    stream = io.BytesIO()
                    ds.to_netcdf(stream, engine="h5netcdf")
                    data = stream.getvalue()
                    proof = identity(data, day, bounds)
                    proof.update(
                        url=reader.url,
                        source_etag=reader.etag,
                        source_bytes=reader.length,
                        time_packing_decoded=packing,
                        bounds=bounds,
                        bytes=len(data),
                        sha256=hashlib.sha256(data).hexdigest(),
                    )
                    target.parent.mkdir(parents=True, exist_ok=True)
                    atomic_write(pending, json_bytes(proof))
                    immutable(target, data)
                    immutable(meta, json_bytes(proof))
                    pending.unlink(missing_ok=True)
