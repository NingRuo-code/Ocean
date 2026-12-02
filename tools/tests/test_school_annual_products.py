import json
from datetime import date, timedelta
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reconcile_school_year import reconcile
from school_progress_receipt import raw_calendar


def calendars(tmp_path):
    rows, audit = {}, {}
    for n in range(366):
        day = (date(2024, 1, 1) + timedelta(days=n)).isoformat()
        in_quarter = "2024-07-01" <= day <= "2024-09-30"
        fields = {"gfw": "aa" * 32, "sst": "bb" * 32, "front": "cc" * 32}
        rows[day] = {"raw": fields, "school_effort": fields["gfw"],
                     "school_environment": None if in_quarter else "env",
                     "school_forecast": "field" if day >= "2024-10-01" else None}
        if in_quarter:
            audit[day] = {kind: {"original_sha256": fields[src]} for kind, src in
                          (("effort", "gfw"), ("sst", "sst"), ("front", "front"))}
    school_file = tmp_path / "school.json"
    school_file.write_text(json.dumps({"calendar_2024": {"dates": rows, "raw_bytes": {}},
                                       "campus_utc": "fixture", "private_autumn_forecasts": {}}))
    audit_file = tmp_path / "audit.json"
    audit_file.write_text(json.dumps({"by_date": audit}))
    return school_file, audit_file


def test_reuse_quarter_and_count_only_existing_forecasts(tmp_path):
    result = reconcile(*calendars(tmp_path))
    assert result["counts"] == {"three_sources": 366, "observed_effort": 366, "environment_days": 366,
                                "private_forecast_days": 184, "matched_quarter_source_hashes": 276}
    assert result["dates"]["2024-02-29"]["private_forecast"] is None
    assert result["dates"]["2024-09-30"]["environment"] == "R4"
    assert result["dates"]["2024-10-01"]["private_forecast"] == "school"


def test_mismatched_quarter_source_rejected(tmp_path):
    school, audit = calendars(tmp_path)
    rows = json.loads(audit.read_bytes())
    rows["by_date"]["2024-09-02"]["front"]["original_sha256"] = "ff" * 32
    audit.write_text(json.dumps(rows))
    with pytest.raises(ValueError, match="2024-09-02 front"):
        reconcile(school, audit)


def test_partial_source_day_does_not_increment_complete_calendar():
    data = {"2023-12-30": {"gfw": "00" * 32}, "2023-12-31": {s: "11" * 32 for s in ("gfw", "front", "sst")}}
    result = raw_calendar(data)
    assert result["complete_dates"] == 1
    assert result["verified_by_source"] == {"gfw": 2, "front": 1, "sst": 1}
    assert result["first_complete"] == "2023-12-31"
