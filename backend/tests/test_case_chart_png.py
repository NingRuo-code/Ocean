"""Configured chart PNG support preserves the original SVG reader and validates output."""

import struct
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryFile
from time import sleep
from zlib import compress, crc32

import pytest
from test_synthetic_cases import AUTH, BASE, case_client, save_request

from app.case_chart_png import PNG_SIGNATURE, png_dimensions, run_chart_worker
from app.config import settings


def png_chunk(kind, payload):
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc32(kind + payload))


def test_png_validation_requires_complete_crc_checked_pixels():
    width, height = 1600, 1100
    header = png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    data = png_chunk(b"IDAT", compress((b"\x00" * (width * 3 + 1)) * height))
    end = png_chunk(b"IEND", b"")
    binary = PNG_SIGNATURE + header + data + end
    assert png_dimensions(binary) == (width, height)
    altered = bytearray(binary)
    altered[len(PNG_SIGNATURE) + len(header) + 16] ^= 1
    with pytest.raises(ValueError, match="Invalid PNG chunk"):
        png_dimensions(bytes(altered))
    with pytest.raises(ValueError, match="no complete pixel"):
        png_dimensions(PNG_SIGNATURE + header + end)
    with pytest.raises(ValueError, match="does not match its dimensions"):
        png_dimensions(PNG_SIGNATURE + header + png_chunk(b"IDAT", compress(b"short")) + end)
    with pytest.raises(ValueError, match="pixel data is invalid"):
        png_dimensions(PNG_SIGNATURE + header + png_chunk(b"IDAT", b"invalid stream") + end)

    for kind in (b"tEXt", b"zTXt", b"iTXt", b"eXIf", b"prIv"):
        metadata = png_chunk(kind, b"Source\x00/private/render-profile")
        with pytest.raises(ValueError):
            png_dimensions(PNG_SIGNATURE + header + metadata + data + end)
    with pytest.raises(ValueError):
        png_dimensions(PNG_SIGNATURE + header + header + data + end)
    resolution = png_chunk(b"pHYs", struct.pack(">IIB", 3780, 3780, 1))
    assert png_dimensions(PNG_SIGNATURE + header + resolution + data + end) == (width, height)
    with pytest.raises(ValueError):
        png_dimensions(PNG_SIGNATURE + header + png_chunk(b"bKGD", struct.pack(">HHH", 0, 0, 256)) + data + end)
    for kind, values in ((b"sBIT", bytes([8, 5, 6])), (b"tRNS", struct.pack(">HHH", 255, 1, 0))):
        assert png_dimensions(PNG_SIGNATURE + header + png_chunk(kind, values) + data + end) == (width, height)
    with pytest.raises(ValueError):
        png_dimensions(PNG_SIGNATURE + header + png_chunk(b"sBIT", bytes([8, 9, 6])) + data + end)


def test_without_configured_renderer_a_legacy_chart_still_reads(tmp_path):
    client, _ = case_client(tmp_path)
    saved = client.post(BASE + "/cases", headers=AUTH, json=save_request(client)).json()
    case = BASE + "/cases/" + saved["case_id"]
    params = {"version_id": saved["version_id"], "report_id": saved["report"]["report_id"]}
    route = case + "/versions/1/exports/"
    details = client.get(case, headers=AUTH, params={"include_source_status": True}).json()
    assert details.get("chart_png_available", False) is False
    assert client.post(route + "chart-png", headers=AUTH, params=params).status_code == 503
    assert client.get(route + "chart-png", headers=AUTH, params=params).status_code == 404
    assert client.get(route + "chart", headers=AUTH, params=params).text.startswith("<svg")


def test_chart_route_withholds_metadata_and_protects_clean_retry(tmp_path, monkeypatch):
    for key in ("case_chart_png_node", "case_chart_png_browser"):
        monkeypatch.setattr(settings, key, Path(sys.executable))
    client, _ = case_client(tmp_path)
    saved = client.post(BASE + "/cases", headers=AUTH, json=save_request(client)).json()
    route = BASE + "/cases/" + saved["case_id"] + "/versions/1/exports/chart-png"
    params = {"version_id": saved["version_id"], "report_id": saved["report"]["report_id"]}
    image = (Path(__file__).parents[2] / "docs/reports/screenshots/ocean-case-daily-evidence.png").read_bytes()
    header_end = 33
    background = png_chunk(b"bKGD", struct.pack(">HHH", 255, 248, 0))
    image = image[:header_end] + background + image[header_end:]
    contaminated = image[:header_end] + png_chunk(b"tEXt", b"Source\x00/private/profile") + image[header_end:]
    outputs = iter((contaminated, image))
    monkeypatch.setattr("app.synthetic_cases.render_chart_png", lambda *_: next(outputs))
    assert client.post(route, headers=AUTH, params=params).status_code == 503
    assert client.get(route, headers=AUTH, params=params).status_code == 404
    assert client.post(route, headers=AUTH, params=params).status_code == 200
    monkeypatch.setattr(settings, "case_chart_png_node", None)
    restarted, _ = case_client(tmp_path)
    assert restarted.get(route, headers=AUTH, params=params).content == image


def test_forced_render_timeout_reaps_the_worker_tree(tmp_path):
    started, orphan = tmp_path / "started", tmp_path / "orphan"
    child = "from pathlib import Path;import sys,time;Path(sys.argv[1]).touch();time.sleep(2);Path(sys.argv[2]).touch()"
    parent = "import subprocess,sys,time;subprocess.Popen([sys.executable,'-c',sys.argv[1],*sys.argv[2:]]);time.sleep(30)"
    command = [sys.executable, "-c", parent, child, str(started), str(orphan)]
    with TemporaryFile() as output, pytest.raises(subprocess.TimeoutExpired):
        run_chart_worker(command, b"", output, timeout=1.4)
    assert started.is_file()
    sleep(1.1)
    assert not orphan.exists()


def test_worker_delivers_original_input_and_exit_status():
    payload = b"\x00{\r\n\x1a\xff}" * 32768
    with TemporaryFile() as output:
        run_chart_worker([sys.executable, "-c", "import sys;sys.stdout.buffer.write(sys.stdin.buffer.read())"],
                         payload, output)
        output.seek(0)
        assert output.read() == payload
        with pytest.raises(subprocess.CalledProcessError) as failed:
            run_chart_worker([sys.executable, "-c", "raise SystemExit(7)"], b"", output)
        assert failed.value.returncode == 7


def test_worker_timeout_while_renderer_never_reads_large_input(tmp_path):
    late = tmp_path / "past-deadline"
    script = "import pathlib,sys,time;time.sleep(2);pathlib.Path(sys.argv[1]).touch()"
    with TemporaryFile() as output, pytest.raises(subprocess.TimeoutExpired):
        run_chart_worker([sys.executable, "-c", script, str(late)], b"x" * 131072, output, timeout=0.4)
    assert not late.exists()
