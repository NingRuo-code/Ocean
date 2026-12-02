"""Run one leased simulation on school storage, then acknowledge the exact frozen result."""

import argparse
import base64
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

import requests

from monthly_selection import RAW, REPORT
from regional_archive import atomic_write, checked_member


def once(base, credential, work, weights, pins, raw):
    address = urlparse(base)
    if address.scheme != "https" and not (
        address.scheme == "http"
        and address.hostname in ("localhost", "127.0.0.1", "::1")
    ):
        raise ValueError(
            "Worker transport requires HTTPS or an approved loopback tunnel"
        )
    api = base.rstrip("/") + "/api/selection/worker/"
    outbox = work / "outbox"
    outbox.mkdir(parents=True, exist_ok=True)

    def call(path, body):
        response = requests.post(
            api + path,
            json=body,
            headers={"Authorization": "Bearer " + credential},
            timeout=35,
            allow_redirects=False,
        )
        if not response.ok:
            raise ValueError(f"{path} returned HTTP {response.status_code}")
        return response.json()

    def deliver(path):
        body = json.loads(path.read_bytes())
        try:
            receipt = call("result", body)
        except ValueError as error:
            if "HTTP 422" not in str(error) or "data" not in body:
                raise
            body = {
                "lease": body["lease"],
                "error": "日场与任务登记的输入、权重或网格不符",
            }
            atomic_write(path, json.dumps(body).encode())
            receipt = call("result", body)
        path.replace(path.with_suffix(".acknowledged"))
        return receipt

    # Serialize execution in the scheduler. Only this worker owns its work directory.
    for path in sorted(outbox.glob("*.json")):
        try:
            return deliver(path)
        except ValueError as err:
            if "HTTP 409" not in str(err):
                raise
            path.replace(path.with_suffix(".expired"))
    job = call("lease", {})
    if job["state"] == "idle":
        return job
    job_day = job["day"]
    ticket = job["lease"]
    from datetime import date
    import re

    if date.fromisoformat(job_day).isoformat() != job_day or not re.fullmatch(
        "[0-9a-f]{32}", ticket
    ):
        raise ValueError("invalid lease response")
    args = [
        sys.executable,
        str(Path(__file__).with_name("monthly_products.py")),
        job_day,
        str(work / "cache"),
        "--weights",
        str(weights),
        "--pins",
        str(pins),
        "--raw",
        str(raw),
    ]
    try:
        p = subprocess.run(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=1200,
        )
    except subprocess.TimeoutExpired:
        p = None
    if p is None:
        body = {"lease": ticket, "error": "单日计算超过 1200 秒，已停止；可只重试该日"}
    elif p.returncode:
        body = {
            "lease": ticket,
            "error": p.stderr.strip().splitlines()[-1][:380]
            if p.stderr.strip()
            else "计算失败",
        }
    else:
        result = json.loads(p.stdout.splitlines()[-1])
        member = checked_member(
            work / "cache/archive", job_day, result["versions"][job_day]
        )
        body = {"lease": ticket, "data": base64.b64encode(member.read_bytes()).decode()}
    path = outbox / (ticket + ".json")
    atomic_write(path, json.dumps(body).encode())
    return deliver(path)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("url")
    p.add_argument("work", type=Path)
    p.add_argument("--weights", required=True, type=Path)
    p.add_argument("--raw", type=Path, default=RAW)
    p.add_argument("--pins", type=Path, default=REPORT / "activity-pins.json")
    a = p.parse_args()
    print(
        json.dumps(
            once(
                a.url,
                os.environ["OCEAN_SELECTION_WORKER_TOKEN"],
                a.work,
                a.weights,
                a.pins,
                a.raw,
            )
        )
    )
