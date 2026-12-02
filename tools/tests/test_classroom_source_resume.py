"""A raw intake retry must not repeat successful files or turn a fetch failure into coverage."""

import hashlib
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace


def test_thermal_recovery_distinguishes_transport_from_access(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from resume_classroom_acspo_period import first_transport_fallback, recovery_condition, repeated_transport_failure

    reset = {"method": "ncei", "reason": "RemoteDisconnected"}
    assert not repeated_transport_failure(reset, "ncei")
    assert repeated_transport_failure({**reset, "failures": [reset]}, "ncei")
    assert first_transport_fallback({**reset, "failures": [reset]})
    assert first_transport_fallback({**reset, "failures": [{**reset, "reason": "503 Server Error"}]})
    assert not first_transport_fallback({**reset, "failures": [{**reset, "method": "star"}, reset]})
    assert not repeated_transport_failure({**reset, "failures": [{**reset, "method": "star"}]}, "ncei")
    denied = {"method": "ncei", "reason": "401 Client Error", "failures": [reset]}
    assert recovery_condition(denied) and not repeated_transport_failure(denied, "ncei")
    missing = {"method": "star", "reason": "404 Client Error"}
    assert recovery_condition({**missing, "failures": [{**missing, "method": "ncei"}]})


def test_partial_intake_restarts_and_preserves_verified_content(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import resume_classroom_intake as runner
    from classroom_source_inventory import locations

    day = date(2024, 9, 2)
    args = SimpleNamespace(
        raw_root=tmp_path,
        state=tmp_path / "run",
        first=day,
        last=day,
        sources=["gfw", "front"],
        max_downloads=1,
    )
    calls = []

    def fake_fetch(raw, source, when):
        target = raw / locations(str(when))[source]
        data = source.encode()
        if target.exists():
            raise AssertionError("verified file was sent through the downloader again")
        calls.append(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return {
            "source": source,
            "action": "downloaded",
            "sha256": hashlib.sha256(data).hexdigest(),
        }

    monkeypatch.setattr(runner, "fetch", fake_fetch)
    runner.process(args)
    runner.process(args)
    runner.process(args)
    assert calls == ["gfw", "front"]
    state = json.loads((args.state / "checkpoint.json").read_bytes())
    assert all(
        j["status"] == "verified" and j["attempt"] == 1 for j in state["jobs"].values()
    )


def test_backoff_allows_independent_source_to_finish(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import resume_classroom_intake as runner
    from classroom_source_inventory import locations

    day = date(2024, 9, 2)
    args = SimpleNamespace(
        raw_root=tmp_path,
        state=tmp_path / "run",
        first=day,
        last=day,
        sources=["front", "gfw"],
        max_downloads=4,
    )
    calls = []

    def fetch(raw, source, when):
        calls.append(source)
        if source == "front":
            raise OSError("demonstration of provider outage")
        path = raw / locations(str(when))[source]
        path.parent.mkdir(parents=True)
        path.write_bytes(b"ok")
        return {"action": "downloaded", "sha256": hashlib.sha256(b"ok").hexdigest()}

    monkeypatch.setattr(runner, "fetch", fetch)
    runner.process(args)
    runner.process(args)
    assert calls == ["front", "gfw"]
    jobs = json.loads((args.state / "checkpoint.json").read_bytes())["jobs"]
    assert jobs["2024-09-02:front"]["status"] == "failed"
    assert jobs["2024-09-02:front"]["retry_after"]
    assert jobs["2024-09-02:gfw"]["status"] == "verified"
