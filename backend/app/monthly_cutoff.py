"""Qualify versioned monthly source receipts against the issue-time clock."""

from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
import hashlib
import json
import argparse

from app.prediction_asof import timestamp, utc_text

DAY = timedelta(days=1)


def check(target, mode, row, root, *, scoring_at=None, run_at=None):
    if mode not in {"archive-simulation", "historical-replay", "prospective", "target-observation"}:
        raise ValueError("Unsupported mode")
    start = datetime.combine(target, time(), UTC)
    cutoff = start - DAY + timedelta(hours=12)
    if mode == "target-observation":
        if scoring_at is None or scoring_at.tzinfo is None:
            raise ValueError("missing_scoring_clock")
        cutoff = scoring_at

    def stamp(key):
        if row.get(key) is None:
            raise ValueError("missing_" + key)
        return timestamp(row[key])

    def artifact(key):
        p = (root / row[key]).resolve(strict=True)
        if (
            not p.is_relative_to(root.resolve())
            or hashlib.sha256(p.read_bytes()).hexdigest() != row[key + "_sha256"]
        ):
            raise ValueError("unverified_" + key)
        return p

    def proof(key):
        try:
            record = json.loads(artifact(key).read_bytes())
        except (ValueError, UnicodeError) as exc:
            raise ValueError("invalid_" + key) from exc
        bind = ("content_sha256", "version", "coverage_start", "coverage_end")
        if (
            not isinstance(record, dict)
            or record.get("type") != key
            or any(record.get(k) != row.get(k) for k in bind)
        ):
            raise ValueError("unbound_" + key)
        if not record.get("reviewer") or not record.get("source"):
            raise ValueError("unreviewed_" + key)
        if key == "distribution_receipt" and record.get("published_at") != row.get("published_at"):
            raise ValueError("unbound_published_at")
        if key == "coverage_receipt":
            if record.get("grid") != [118, 18, 0.25, 128, 108]:
                raise ValueError("unverified_spatial_extent")
            mask = (root / record["mask"]).resolve(strict=True)
            if not mask.is_relative_to(root.resolve()):
                raise ValueError("unverified_coverage_mask")
            raw = mask.read_bytes()
            if (
                len(raw) != 13824
                or not set(raw) <= {0, 1}
                or hashlib.sha256(raw).hexdigest() != record.get("mask_sha256")
            ):
                raise ValueError("unverified_coverage_mask")

    try:
        begin, end = stamp("coverage_start"), stamp("coverage_end")
        if mode == "target-observation" and (
            row.get("kind") != "activity" or begin != start or end != start + DAY
        ):
            raise ValueError("target_label_period_mismatch")
        if not begin < end:
            raise ValueError("empty_coverage_period")
        if row["kind"] == "activity":
            if begin.time() != time() or end - begin != DAY:
                raise ValueError("incomplete_activity_day")
            if end > cutoff:
                raise ValueError("activity_not_complete_at_cutoff")
            if mode == "archive-simulation" and end + timedelta(hours=72) > cutoff:
                raise ValueError("nominal_delay_not_elapsed")
        elif row["kind"] == "environment_forecast":
            cycle = stamp("cycle")
            if cycle > cutoff:
                raise ValueError("cycle_after_cutoff")
            if (
                not begin <= stamp("required_valid_at") < end
                or stamp("required_valid_at").date() != target
            ):
                raise ValueError("forecast_valid_time_mismatch")
        else:
            raise ValueError("unsupported_input_kind")
        artifact("content")
        acquired, computed, stored = map(stamp, ("acquired_at", "computed_at", "stored_at"))
        if not acquired <= computed <= stored:
            raise ValueError("local_clock_order")
        release = stamp("published_at")
        if release > acquired:
            raise ValueError("acquisition_before_release")
        if row["kind"] == "activity" and release < end:
            raise ValueError("release_before_complete_day")
        if row["kind"] == "environment_forecast" and release < cycle:
            raise ValueError("release_before_cycle")
        if mode != "archive-simulation":
            if release > cutoff:
                raise ValueError("version_published_after_cutoff")
            proof("distribution_receipt")
            proof("coverage_receipt")
            if mode in ("prospective", "target-observation") and stored > cutoff:
                raise ValueError("not_stored_by_cutoff")
            if mode == "prospective" and run_at is not None and stored > run_at:
                raise ValueError("not_yet_stored_at_run")
        if not row.get("version"):
            raise ValueError("missing_version")
        reason = "qualified"
    except (KeyError, ValueError, OSError) as exc:
        reason = str(exc)
    return dict(
        day=str(target),
        cutoff=utc_text(cutoff),
        mode=mode,
        kind=row.get("kind"),
        version=row.get("version"),
        qualified=reason == "qualified",
        reason=reason,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("target", type=date.fromisoformat)
    p.add_argument("mode", choices=["archive-simulation", "historical-replay", "prospective"])
    p.add_argument("reviewed_registry", type=Path)
    a = p.parse_args()
    rows = json.loads(a.reviewed_registry.read_bytes())
    print(
        json.dumps([check(a.target, a.mode, r, a.reviewed_registry.parent) for r in rows], indent=2)
    )


if __name__ == "__main__":
    main()
