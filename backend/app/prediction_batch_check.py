"""Audit the registered provider document before committing any observations."""

import math
import re
from datetime import UTC, datetime, time, timedelta

from pydantic import ValidationError

from .analysis_support import content_id
from .prediction_asof import select_inputs, timestamp
from .prediction_intake import normalize_batch


def validate_environment(rows, months, received):
    cutoffs = set()
    for index, env in enumerate(rows):
        try:
            start, end = timestamp(env.get("observed_start")), timestamp(env.get("observed_end"))
            if not start.date().isoformat().startswith(months) or not (
                end - timedelta(microseconds=1)
            ).date().isoformat().startswith(months):
                raise ValueError("observation outside authorized dates")
            if end <= start:
                raise ValueError("observation end must follow start")
            if env.get("kind") not in ("sst", "front") or any(
                not isinstance(env.get(k), str) or not env[k].strip() for k in ("source", "version")
            ):
                raise ValueError("source, version and kind (sst/front) required")
            available = env.get("available_at")
            if available is not None and not end <= timestamp(available) <= received:
                raise ValueError("availability outside observation end / batch receipt")
            value = env.get("value")
            if value is not None and (type(value) not in (int, float) or not math.isfinite(value)):
                raise ValueError("finite value or explicit null required")
            day = end.date() if end.time() == time.min else end.date() + timedelta(days=1)
            cutoffs.add(datetime.combine(day, time(12), UTC).isoformat())
        except ValueError as exc:
            raise ValueError(f"environment.{index}: {exc}") from None
    for cutoff in sorted(cutoffs):
        select_inputs([], rows, cutoff)


def schema_issues(exc, document):
    issues = []
    for error in exc.errors(include_input=False, include_url=False):
        loc = error["loc"]
        day = None
        if len(loc) >= 2 and loc[0] == "days" and isinstance(loc[1], int):
            row = document["days"][loc[1]]
            day = row.get("date") if isinstance(row, dict) else None
        issues.append({"date": day, "field": ".".join(map(str, loc)), "reason": error["msg"]})
    return issues


def check_document(document, spec, months):
    receipt = {
        "schema_version": "ocean-provider-admission/v1",
        "batch_id": spec.batch_id,
        "batch_sha256": "sha256:" + spec.sha256,
        "authorization_ref": spec.authorization_ref,
        "scope": spec.scope,
        "source": None,
        "version": None,
        "status": "blocked",
        "issues": [],
        "qualified_days": 0,
        "rows": [],
    }
    batch = None
    try:
        if not isinstance(document, dict):
            raise TypeError("document: expected one JSON object")
        receipt.update(
            {k: document.get(k) for k in ("source", "version") if isinstance(document.get(k), str)}
        )
        normalized = normalize_batch(document)
        required = (
            "development_fixture"
            if spec.scope == "synthetic_development"
            else "provider_observation"
        )
        if normalized["evidence_kind"] != required:
            raise ValueError("evidence_kind: does not match the operator grant")
        if any(not r["date"].startswith(months) for r in normalized["rows"]):
            raise ValueError("days: observation outside authorized development dates")
        validate_environment(
            normalized["environment"], months, timestamp(normalized["received_at"])
        )
        flags = {r["date"]: r for r in document["days"]}
        rows = []
        for row in normalized["rows"]:
            qualified = row["intensity"] is not None
            day = flags[row["date"]]
            issues = [] if qualified else [row["reason"]]
            if not day["activity_complete"]:
                issues.append("activity_completeness_unconfirmed")
            if document["mode"] == "provider_daily":
                issues += [key + "_missing" for key in ("hours", "area_time") if day[key] is None]
            rows.append(
                {
                    "date": row["date"],
                    "status": row["status"],
                    "qualified": qualified,
                    "reason": row["reason"],
                    "issues": issues,
                    "coverage_complete": day["coverage_complete"],
                    "activity_complete": day["activity_complete"],
                    "available_at": row["available_at"],
                }
            )
        count = sum(r["qualified"] for r in rows)
        receipt.update(
            status="ready" if count == len(rows) else "partial",
            rows=rows,
            qualified_days=count,
            geometry=normalized["geometry"],
            mode=normalized["mode"],
            license=normalized["license"],
            permissions=normalized["permissions"],
            support_id=normalized["support_id"],
            support_definition=normalized["support_definition"],
            day_boundary=document["day_boundary"],
            hours_unit=document["hours_unit"],
            area_time_unit=document["area_time_unit"],
            received_at=normalized["received_at"],
            quality_note=document.get("quality_note"),
        )
        batch = normalized
    except ValidationError as exc:
        receipt["issues"] = schema_issues(exc, document)
    except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
        field, _, reason = str(exc).partition(": ")
        match = re.match(r"^(\d{4}-\d\d-\d\d)\.(.+)$", field)
        receipt["issues"] = [
            {
                "date": match[1] if match else None,
                "field": match[2] if match else (field if reason else "document"),
                "reason": reason or str(exc),
            }
        ]
    if batch is None:
        for day in sorted({x["date"] for x in receipt["issues"] if isinstance(x.get("date"), str)}):
            problems = [x for x in receipt["issues"] if x["date"] == day]
            receipt["rows"].append(
                {
                    "date": day,
                    "status": "blocked",
                    "reason": problems[0]["reason"],
                    "issues": problems,
                }
            )
    return batch, {**receipt, "receipt_id": content_id(receipt)}
