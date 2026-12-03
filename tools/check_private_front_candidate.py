"""Compare the private Q77 HTTP service to the frozen annual service for each approved cell-day."""
import argparse
from datetime import datetime, timezone
from http.client import HTTPConnection
import json
from pathlib import Path
from urllib.parse import urlsplit

from check_scoped_year import require, verify


def private_connection(base):
    parsed = urlsplit(base)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1":
        raise ValueError("Use the enrolled private loopback service")
    return HTTPConnection(parsed.hostname, parsed.port, timeout=25)


def cell_detail(conn, day, cell, release):
    conn.request("GET", f"/api/classroom/dates/{day}/cells/{cell}")
    response = conn.getresponse()
    raw = response.read()
    require(response.status == 200, "Private point lookup failed")
    value = json.loads(raw)
    require(value.pop("release_id") == release and value["stage"] == "private-qa", "Private version differs")
    return value


def compare(baseline, candidate, spec, release):
    frozen = spec["source_release"]
    checks = verify(candidate, spec, release, private=True)
    require(not checks["failed"], str(checks["failed"]))
    original, revised = private_connection(baseline), private_connection(candidate)
    before_count = after_count = checked_histories = 0
    try:
        for day in spec["target_days"]:
            reference = spec["days"][day]
            require(reference["comparison"] == 3459 and reference["main"] != 3459, "Unexpected location")
            for cell in (3459, reference["main"], 3460):
                before = cell_detail(original, day, cell, frozen)
                after = cell_detail(revised, day, cell, release)
                if cell == 3459:
                    env = after["environment"]
                    require(env.pop("front_scope_rule") == "Q77-3459-v1" and
                            env.pop("front_applicable_pixels") == 19 and env.pop("front_land_excluded_pixels") == 1
                            and env.pop("front_original_missing_pixels") == 1 and env["front_missing_pixels"] == 0
                            and env["water_pixels"] == 20 and env["sst_valid_pixels"] == 20, "Wrong revised scope")
                    before_count += before["environment"]["front_missing_pixels"]
                    after_count += env["front_missing_pixels"]
                    env["front_missing_pixels"] += 1
                require(before == after, f"Frozen result, forecast, history or neighboring cell changed: {day} {cell}")
                if cell in (3459, reference["main"]):
                    checked_histories += len(after["history"])
        for day in set(spec["days"]) - set(spec["target_days"]):
            require(cell_detail(original, day, 3459, frozen) == cell_detail(revised, day, 3459, release),
                    "Rule leaked to an unapproved date")
    finally:
        original.close()
        revised.close()
    require((before_count, after_count, checked_histories) == (116, 0, 1624), "Incomplete paired checks")
    return {"utc": datetime.now(timezone.utc).isoformat(), "candidate_release": release, "baseline": frozen,
            "changed_cell_days": before_count, "added_source_observations": 0, "missing_after": after_count,
            "preset_seven_day_rows_compared": checked_histories, "target_days": len(spec["target_days"]),
            "existing_dates_verified": len(spec["days"])-len(spec["target_days"]),
            "query_sha256": {d:r["query_sha256"] for d,r in checks["days"].items()},
            "stage": "private-qa", "publicly_published": False}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("baseline", "candidate", "spec", "release", "output"):
        cli.add_argument(name)
    args = cli.parse_args()
    receipt = compare(args.baseline, args.candidate, json.loads(Path(args.spec).read_bytes()), args.release)
    Path(args.output).write_text(json.dumps(receipt, indent=2)+"\n", encoding="utf8")
    print(receipt["target_days"], receipt["existing_dates_verified"], receipt["preset_seven_day_rows_compared"])
