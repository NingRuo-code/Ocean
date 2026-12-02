"""Join the school 2024 calendar to the sealed 92-day audit using original-file digests."""
import argparse
from collections import Counter
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path


def reconcile(school_path, audit_path):
    school = json.loads(school_path.read_bytes())
    audit = json.loads(audit_path.read_bytes())["by_date"]
    days = school["calendar_2024"]["dates"]
    expected = {(date(2024, 1, 1) + timedelta(days=n)).isoformat() for n in range(366)}
    quarter = {(date(2024, 7, 1) + timedelta(days=n)).isoformat() for n in range(92)}
    if set(days) != expected or set(audit) != quarter:
        raise ValueError("Annual or demonstration calendar differs")
    totals = Counter()
    calendar = {}
    for day, row in sorted(days.items()):
        fields = row["raw"]
        if set(fields) != {"gfw", "sst", "front"}:
            raise ValueError("Unverified source day " + day)
        if day in audit:
            for series, source in (("sst", "sst"), ("effort", "gfw"), ("front", "front")):
                if audit[day][series]["original_sha256"] != fields[source]:
                    raise ValueError("School and demonstration original differ: " + day + " " + series)
                totals["matched_quarter_source_hashes"] += 1
        environment = "school" if row["school_environment"] else ("R4" if day in audit else None)
        forecast = "school" if row["school_forecast"] else ("R4" if day in audit else None)
        calendar[day] = {"raw_sources": len(fields), "observed_effort": bool(row["school_effort"]),
                         "environment": environment, "private_forecast": forecast}
        totals.update({"three_sources": 1, "observed_effort": int(bool(row["school_effort"])),
                       "environment_days": int(bool(environment)), "private_forecast_days": int(bool(forecast))})
    return {"scope": "private historical products and source identity", "counts": dict(totals),
            "school_receipt_sha256": hashlib.sha256(school_path.read_bytes()).hexdigest(),
            "quarter_audit_sha256": hashlib.sha256(audit_path.read_bytes()).hexdigest(),
            "source_bytes": school["calendar_2024"]["raw_bytes"], "campus_utc": school["campus_utc"],
            "private_autumn": school["private_autumn_forecasts"],
            "private_first_half": school.get("private_first_half_forecasts", {"private_days": 0}), "dates": calendar}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("school", type=Path)
    parser.add_argument("quarter_audit", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = reconcile(args.school, args.quarter_audit)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(result["counts"])
