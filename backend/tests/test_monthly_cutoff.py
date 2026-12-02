from datetime import date
from hashlib import sha256
import json
from app.monthly_cutoff import check


def test_same_day_versions_and_replay_clock(tmp_path):
    (tmp_path / "input").write_bytes(b"a")
    digest = sha256(b"a").hexdigest()
    row = dict(
        kind="activity",
        version="v1",
        coverage_start="2024-07-27T00:00Z",
        coverage_end="2024-07-28T00:00Z",
        published_at="2024-07-31T00:00Z",
        acquired_at="2026-11-01T01:00Z",
        computed_at="2026-11-01T01:01Z",
        stored_at="2026-11-01T01:02Z",
        content="input",
        content_sha256=digest,
        distribution_receipt="input",
        distribution_receipt_sha256=digest,
        coverage_receipt="input",
        coverage_receipt_sha256=digest,
    )

    mask = bytes([1]) * 13824
    (tmp_path / "observed.mask").write_bytes(mask)
    for kind in ("coverage_receipt", "distribution_receipt"):
        receipt = {
            k: row[k]
            for k in ("version", "content_sha256", "coverage_start", "coverage_end", "published_at")
        }
        receipt.update(
            type=kind,
            reviewer="isolated test",
            source="distributor fixture",
            grid=[118, 18, 0.25, 128, 108],
            mask="observed.mask",
            mask_sha256=sha256(mask).hexdigest(),
        )
        raw = json.dumps(receipt).encode()
        (tmp_path / kind).write_bytes(raw)
        row[kind], row[kind + "_sha256"] = kind, sha256(raw).hexdigest()

    def reason(mode, **changes):
        return check(date(2024, 8, 1), mode, {**row, **changes}, tmp_path)["reason"]

    assert reason("historical-replay") == "qualified"
    assert reason("historical-replay", version="different") == "unbound_distribution_receipt"
    assert (
        reason("historical-replay", version="v2", published_at="2025-03-11T00:00Z")
        == "version_published_after_cutoff"
    )
    assert reason("prospective") == "not_stored_by_cutoff"
    assert reason("archive-simulation", published_at="2025-03-11T00:00Z") == "qualified"
    assert (
        reason(
            "historical-replay",
            coverage_start="2024-08-01T00:00Z",
            coverage_end="2024-08-02T00:00Z",
        )
        == "activity_not_complete_at_cutoff"
    )
    assert (
        reason("historical-replay", kind="environment_forecast", cycle="2024-07-31T18:00Z")
        == "cycle_after_cutoff"
    )
    assert reason("archive-simulation", kind="environment_observation") == "unsupported_input_kind"
