from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from app.monthly_issuance import IssueJournal

DAY = "2026-12-01"
POLICY = {"frozen": "v1"}
DATA = {"available_methods": ["baseline"], "areas": {"main": {"eligible": [1, 2], "chosen": 1}}}


def at(value):
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


def test_single_durable_decision_and_late_revisions(tmp_path):
    now = [at("2026-11-30T11:00")]
    journal = IssueJournal(tmp_path / "audit", lambda: now[0])
    deferred = lambda: pytest.fail("should not read a label or run inference")
    with pytest.raises(ValueError, match="not sealed"):
        journal.reveal("unknown", "v1", deferred)
    assert journal.issue(DAY, "prospective", POLICY, deferred)["status"] == "paused"
    journal.configure(POLICY, True)
    journal.configure(POLICY, False)
    assert journal.issue(DAY, "prospective", POLICY, deferred)["status"] == "paused"
    journal.configure(POLICY, True)

    def submit(_):
        return journal.issue(DAY, "prospective", POLICY, lambda: DATA)

    with ThreadPoolExecutor(max_workers=4) as threads:
        records = list(threads.map(submit, range(8)))
    assert len(set(r["decision_sha256"] for r in records)) == 1
    item = records[0]
    assert item["status"] == "on_time"
    assert item["cutoff_beijing"] == "2026-11-30T20:00:00+08:00"
    with pytest.raises(ValueError, match="incomplete"):
        journal.reveal(item["id"], "v1", deferred)
    now[0] = at("2026-12-03T00:00")
    for version, val in [("v1", 98), ("v2", 100)]:
        assert journal.reveal(item["id"], version, lambda d: {"actual": val}) == {"actual": val}
    with pytest.raises(ValueError, match="conflicting"):
        journal.reveal(item["id"], "v1", lambda d: {"actual": 80})
    assert journal.read(item["id"]) == item
    with journal.connect() as db:
        db.execute("UPDATE drafts SET body='{}'")
    with pytest.raises(ValueError, match="damaged"):
        journal.read(item["id"])


def test_late_compute_and_missing_receipts_are_distinct(tmp_path):
    now = [at("2026-11-30T11:50")]
    journal = IssueJournal(tmp_path / "audit", lambda: now[0])
    journal.configure(POLICY, True)
    assert (
        journal.issue(DAY, "prospective", POLICY, lambda: {"available_methods": []})["status"]
        == "missing_input"
    )

    def slow():
        now[0] = at("2026-11-30T12:01")
        return DATA

    assert journal.issue(DAY, "prospective", POLICY, slow)["status"] == "late"
    fresh = IssueJournal(tmp_path / "other", lambda: now[0])
    fresh.configure(POLICY, True)
    assert fresh.issue(DAY, "prospective", POLICY, lambda: DATA)["status"] == "outside_window"
    assert fresh.status()["decisions"] == []
