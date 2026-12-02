"""Select dated source versions for a historical issue on a fixed UTC calendar."""

import math
import re
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from .analysis_support import content_id


POLICY = "three-complete-utc-days/released-by-issue/v1"
STAMP = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)"
)


def timestamp(value: str) -> datetime:
    if not isinstance(value, str) or not STAMP.fullmatch(value) or value.endswith("-00:00"):
        raise ValueError("An observation clock requires an ISO timestamp with a known offset")
    return datetime.fromisoformat(value).astimezone(UTC)


def utc_text(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _identifier(row: dict, name: str) -> str:
    value = row.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing input {name}")
    return value


def _window_entries(rows, environment, start, stop, cutoff):
    for kind, series in (("activity", rows), ("environment", environment)):
        for row in series:
            begin = timestamp(row.get("observed_start"))
            if begin < start or begin >= stop:
                continue
            end = timestamp(row.get("observed_end"))
            if end <= begin:
                raise ValueError("Observation intervals must have positive duration")
            # Outside the history window even the existence or quality of a target
            # must not become a feature or enter the saved input identity.
            if end > stop:
                continue
            source_kind = kind if kind == "activity" else row.get("kind")
            if kind == "environment" and source_kind not in ("sst", "front"):
                raise ValueError("Unknown environmental input")
            if kind == "activity" and (
                row.get("date") != begin.date().isoformat()
                or begin != begin.replace(hour=0, minute=0, second=0, microsecond=0)
                or end - begin != timedelta(days=1)
            ):
                raise ValueError("Activity must describe its complete UTC observation day")
            raw_release = row.get("available_at")
            release = None if raw_release is None else timestamp(raw_release)
            if release is not None and release < end:
                raise ValueError("A completed observation cannot be public before its interval ends")
            reason = "available"
            value = None
            if release is None:
                reason = "availability_unknown"
            elif release > cutoff:
                reason = "released_after_cutoff"
            else:
                value = row.get("intensity" if kind == "activity" else "value")
                if value is not None and (
                    type(value) not in (float, int) or not math.isfinite(value)
                ):
                    raise ValueError("An observed input must be finite")
                if kind == "activity" and row.get("status") not in ("valid", "valid_zero"):
                    reason = "unqualified_activity"
                    value = None
                elif value is None:
                    reason = "missing_value"
            yield {
                "kind": source_kind,
                "source": _identifier(row, "source"),
                "version": _identifier(row, "version"),
                "observed_start": utc_text(begin),
                "observed_end": utc_text(end),
                "available_at": utc_text(release) if release is not None else None,
                "release_lag_seconds": (release - end).total_seconds() if release is not None else None,
                "value": value,
                "selected": False,
                "reason": reason,
            }


def select_inputs(rows: list[dict], environment: list[dict], issued_at: str) -> dict:
    """Return the as-of manifest. Only selected values are visible to a model.

    Source and version are identifiers from the registered batch. A timestamp
    here is that version's declared availability, not proof of external release.
    Eligibility for real research and the batch identity belong to its issuer.
    """
    cutoff = timestamp(issued_at)
    stop = cutoff.replace(hour=0, minute=0, second=0, microsecond=0)
    start = stop - timedelta(days=3)
    groups = defaultdict(dict)
    for item in _window_entries(rows, environment, start, stop, cutoff):
        key = (item["kind"], item["source"], item["observed_start"], item["observed_end"])
        versions = groups[key]
        version = item["version"]
        if version in versions and versions[version] != item:
            raise ValueError("Conflicting declarations for the same observation version")
        versions[version] = item

    inputs = []
    for key in sorted(groups):
        versions = groups[key]
        released = [
            item for item in versions.values()
            if item["reason"] not in ("availability_unknown", "released_after_cutoff")
        ]
        if released:
            last_release = max(timestamp(item["available_at"]) for item in released)
            latest = [item for item in released if timestamp(item["available_at"]) == last_release]
            for item in released:
                if timestamp(item["available_at"]) < last_release:
                    item.update(reason="superseded_at_issue", value=None)
                elif len(latest) > 1:
                    item.update(reason="ambiguous_revision", value=None)
                elif item["reason"] == "available":
                    item.update(selected=True, reason="selected")
        inputs.extend(versions[version] for version in sorted(versions))

    selected = [item for item in inputs if item["selected"]]
    activity = sorted(
        (item for item in selected if item["kind"] == "activity"),
        key=lambda item: item["observed_start"],
    )
    activity_dates = {item["observed_start"][:10] for item in activity}
    if len(activity_dates) != len(activity):
        raise ValueError("Multiple activity sources require a registered source choice for this day")
    days = [(start + timedelta(days=n)).date().isoformat() for n in range(3)]
    return {
        "policy": POLICY,
        "cutoff": utc_text(cutoff),
        "window_start": utc_text(start),
        "window_end_exclusive": utc_text(stop),
        "missing_activity_days": [day for day in days if day not in activity_dates],
        "latest_activity": activity[-1]["value"] if activity else None,
        "latest_activity_date": activity[-1]["observed_start"][:10] if activity else None,
        "selected_inputs_sha256": content_id({
            "policy": POLICY, "cutoff": utc_text(cutoff), "selected": selected,
        }),
        "inputs": inputs,
    }
