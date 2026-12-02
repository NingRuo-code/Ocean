"""Render and identify the existing frozen chart as a real PNG."""

import base64
import json
import os
import signal
import struct
import subprocess
import zlib
from hashlib import sha256
from tempfile import TemporaryDirectory, TemporaryFile

from .analysis_support import content_id
from .case_chart import CHART_VERSION, render_case_chart
from .config import PROJECT_ROOT

FORMAT = "owner-case-chart-png/v1"
DRAWING_VERSION = "case-daily-chart/v1"
LIMIT = 8 * 1024 * 1024
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# Browser canvas may include fixed-size color and pixel-density information.
DISPLAY_CHUNKS = {b"sRGB": 1, b"gAMA": 4, b"cHRM": 32, b"pHYs": 9, b"cICP": 4,
                  b"bKGD": 6, b"tRNS": 6, b"cLLi": 8, b"mDCv": 24}


def valid_display_chunk(kind, value, color, palette_entries):
    if kind == b"sBIT":
        return len(value) == (3 if color == 2 else 4) and all(1 <= bits <= 8 for bits in value)
    if kind == b"PLTE":
        return 3 <= len(value) <= 768 and len(value) % 3 == 0
    if kind == b"hIST":
        return palette_entries > 0 and len(value) == palette_entries * 2
    if len(value) != DISPLAY_CHUNKS.get(kind):
        return False
    if kind in {b"bKGD", b"tRNS"}:
        # Both supported color types store 8-bit RGB samples in 16-bit fields.
        return (kind == b"bKGD" or color == 2) and value[::2] == b"\x00\x00\x00"
    if kind == b"sRGB":
        return value[0] <= 3
    if kind == b"gAMA":
        return int.from_bytes(value, "big") > 0
    if kind == b"cHRM":
        coordinates = struct.unpack(">8I", value)
        return all(x + y <= 100000 for x, y in zip(coordinates[::2], coordinates[1::2], strict=True))
    if kind == b"cICP":
        return value[2] == 0 and value[3] <= 1
    if kind == b"pHYs":
        return value[-1] <= 1
    return True  # cLLi and mDCv contain fixed-size unsigned HDR display fields.


def png_dimensions(png):
    if not isinstance(png, bytes) or not png.startswith(PNG_SIGNATURE) or not 45 <= len(png) <= LIMIT:
        raise ValueError("Frozen PNG is unavailable")
    if png[12:16] != b"IHDR" or png[8:12] != b"\x00\x00\x00\x0d":
        raise ValueError("Invalid PNG header")
    width, height = struct.unpack_from(">II", png, 16)
    if width != 1600 or not 1100 <= height <= 10000 or not png.endswith(b"IEND\xaeB\x60\x82"):
        raise ValueError("PNG lies outside the case figure budget")
    depth, color, compression, row_filter, interlace = struct.unpack_from(">BBBBB", png, 24)
    if depth != 8 or color not in {2, 6} or (compression, row_filter, interlace) != (0, 0, 0):
        raise ValueError("Unsupported frozen PNG encoding")
    stride = width * (3 if color == 2 else 4) + 1
    offset = 8
    compressed_pixels = bytearray()
    seen = set()
    palette_entries = 0
    while offset < len(png):
        if offset + 12 > len(png):
            raise ValueError("PNG is truncated")
        length, = struct.unpack_from(">I", png, offset)
        boundary = offset + 8 + length
        if boundary + 4 > len(png) or zlib.crc32(png[offset + 4:boundary]) != struct.unpack_from(">I", png, boundary)[0]:
            raise ValueError("Invalid PNG chunk")
        kind = png[offset + 4:offset + 8]
        if (offset != 8 and kind not in {b"IDAT", b"IEND"}
                and (kind in seen or b"IDAT" in seen
                     or not valid_display_chunk(kind, png[offset + 8:boundary], color, palette_entries))):
            raise ValueError("Unsupported frozen PNG chunk or metadata")
        seen.add(kind)
        if kind == b"PLTE":
            palette_entries = length // 3
        if kind == b"IDAT":
            compressed_pixels.extend(png[offset + 8:boundary])
        offset = boundary + 4
        if kind == b"IEND":
            if not compressed_pixels or length or offset != len(png):
                raise ValueError("PNG has no complete pixel data")
            decoder = zlib.decompressobj()
            try:
                raw = decoder.decompress(compressed_pixels, stride * height + 1)
            except zlib.error:
                raise ValueError("PNG pixel data is invalid") from None
            if (len(raw) != stride * height or not decoder.eof or decoder.unused_data
                    or any(filter_value > 4 for filter_value in raw[::stride])):
                raise ValueError("PNG pixel data does not match its dimensions")
            return width, height
    raise ValueError("PNG terminator is missing")


def chart_png_manifest(case, png):
    width, height = png_dimensions(png)
    parameters = case["report"]["result"]["parameters"]
    value = {
        "schema_version": "ocean-case-chart-png-receipt/v1",
        "case_id": case["case_id"], "version": case["version"], "version_id": case["version_id"],
        "report_id": case["report"]["report_id"], "format_version": FORMAT,
        "chart_basis": case["protected_dependencies"]["chart_basis"], "drawing_version": DRAWING_VERSION,
        "renderer_version": "ocean-case-browser-raster/v1", "month": parameters["month"],
        "width": width, "height": height, "sha256": "sha256:" + sha256(png).hexdigest(),
        "byte_length": len(png), "protection": "saved_case",
    }
    return {**value, "artifact_id": content_id(value)}


def run_chart_worker(command, payload, output, timeout=35):
    with TemporaryDirectory(prefix="ocean-frozen-chart-") as profile_root:
        env = {**os.environ, "TEMP": profile_root, "TMP": profile_root, "TMPDIR": profile_root}
        if os.name == "nt":
            from .windows_chart_worker import run_windows_chart_worker
            return run_windows_chart_worker(command, payload, output, timeout, env, PROJECT_ROOT)
        with subprocess.Popen(command, cwd=PROJECT_ROOT, stdin=subprocess.PIPE, stdout=output, stderr=subprocess.DEVNULL,
                              env=env, start_new_session=True) as child:
            try:
                child.communicate(payload, timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except OSError:
                    if child.poll() is None:
                        child.kill()
                child.communicate()
                raise
            if child.returncode:
                raise subprocess.CalledProcessError(child.returncode, command)


def render_chart_png(settings, case):
    if CHART_VERSION != DRAWING_VERSION:
        raise ValueError("Frozen chart format needs a matching renderer")
    source = render_case_chart(case)
    if len(source) > 1_048_576:
        raise ValueError("Frozen figure exceeds budget")
    expected = {key: case[key] for key in ("case_id", "version", "version_id")}
    expected["report"] = {"report_id": case["report"]["report_id"]}
    payload = json.dumps({"svg": base64.b64encode(source).decode("ascii"), "expected": expected}).encode("utf-8")
    command = [
        str(settings.case_chart_png_node.resolve(strict=True)),
        str(PROJECT_ROOT / "tools/rasterize-case-chart.mjs"),
        str(settings.case_chart_png_browser.resolve(strict=True)),
    ]
    with TemporaryFile() as output:
        run_chart_worker(command, payload, output)
        output.seek(0)
        png = output.read(LIMIT + 1)
    png_dimensions(png)
    return png
