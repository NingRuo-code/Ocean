"""Check synthetic spatial/temporal splits and score pre-issued native predictions."""

from collections import Counter, defaultdict
from datetime import date, timedelta
from math import isclose
from statistics import fmean

from .analysis_support import content_id
from .prediction_asof import timestamp
from .prediction_labels import activity_label


def partition_check(development, holdout, kind):
    if kind not in {"spatial", "temporal"}:
        raise ValueError("Unknown partition kind")
    reasons = []
    for name in ("events", "voyages", "cells"):
        if not development.get(name) or not holdout.get(name):
            reasons.append(f"missing_{name}_declaration")
    for name in ("events", "voyages"):
        if set(development.get(name) or []).intersection(holdout.get(name) or []):
            reasons.append(f"shared_{name}")
    if kind == "spatial" and any(
        max(abs(dx - hx), abs(dy - hy)) <= 1
        for dx, dy in development.get("cells") or []
        for hx, hy in holdout.get("cells") or []
    ):
        reasons.append("same_or_adjacent_native_cell")
    if kind == "temporal":
        if not development.get("end") or not holdout.get("start"):
            reasons.append("missing_temporal_boundaries")
        elif date.fromisoformat(development["end"]) >= date.fromisoformat(holdout["start"]):
            reasons.append("development_or_target_window_overlaps_holdout_history")
    if holdout.get("contact") != "authored_sealed_fixture":
        reasons.append("holdout_contact_unconfirmed")
    return {"kind": kind, "accepted": not reasons, "reasons": reasons}


def _season(day):
    month = day.month
    if month in (12, 1, 2):
        return f"{day.year + int(month == 12)}-DJF"
    return f"{day.year}-" + ("MAM" if month <= 5 else "JJA" if month <= 8 else "SON")


def score_partition(name, forecasts, observations, released_at):
    by_key = {}
    for obs in observations:
        key = (obs["target_date"], obs["cell_id"])
        if key in by_key:
            raise ValueError("Ambiguous observation version for native support/date")
        by_key[key] = obs
    groups = defaultdict(list)
    seen = set()
    for issue in forecasts:
        if issue["forecast_id"] != content_id(
            {k: v for k, v in issue.items() if k != "forecast_id"}
        ):
            raise ValueError("Native forecast digest differs")
        for cell in issue["cells"]:
            for row in cell["leads"]:
                key = (row["target_date"], cell["cell_id"])
                opportunity = (issue["issued_at"], row["lead"], *key)
                if opportunity in seen:
                    raise ValueError("Duplicate native scoring opportunity")
                seen.add(opportunity)
                obs = by_key.get(key)
                reason = row["reason"]
                truth = None
                if not reason:
                    if obs is None:
                        reason = "target_missing"
                    elif obs["support_id"] != row["support_id"]:
                        reason = "target_support_mismatch"
                    elif timestamp(obs["available_at"]) > timestamp(released_at):
                        reason = "target_unavailable_at_score"
                    elif timestamp(obs["available_at"]).date() < date.fromisoformat(
                        key[0]
                    ) + timedelta(days=1):
                        raise ValueError(
                            "Native UTC daily target was available before its observation day ended"
                        )
                    else:
                        label = activity_label(
                            obs["hours"], obs["area_time"], support_verified=True
                        )
                        if label["intensity"] is None:
                            reason = label["status"]
                        elif not isclose(row["area_time"], obs["area_time"], rel_tol=1e-10):
                            reason = "target_area_time_mismatch"
                        else:
                            truth = label["intensity"]
                target_day = date.fromisoformat(row["target_date"])
                groups[row["lead"]].append(
                    {
                        "issued_at": issue["issued_at"],
                        "forecast_id": issue["forecast_id"],
                        "cell_id": key[1],
                        "target_date": key[0],
                        "year": target_day.year,
                        "season": _season(target_day),
                        "support_id": row["support_id"],
                        "prediction": row["intensity"],
                        "truth": truth,
                        "comparison_predictions": row.get("comparison_predictions", {}),
                        "observation_version": obs["version"] if obs else None,
                        "absolute_error": abs(row["intensity"] - truth)
                        if truth is not None
                        else None,
                        "reason": reason,
                    }
                )

    def summary(rows):
        errors = [r["absolute_error"] for r in rows if r["absolute_error"] is not None]
        methods = sorted({m for r in rows for m in r["comparison_predictions"]})
        eligible = [r for r in rows if r["truth"] is not None]
        common = [
            r
            for r in eligible
            if methods and all(r["comparison_predictions"].get(m) is not None for m in methods)
        ]
        common_mae = {
            m: fmean(abs(r["truth"] - r["comparison_predictions"][m]) for r in common)
            if common
            else None
            for m in methods
        }
        return {
            "opportunities": len(rows),
            "n": len(errors),
            "coverage": len(errors) / len(rows),
            "mae": fmean(errors) if errors else None,
            "reasons": dict(Counter(r["reason"] for r in rows if r["reason"])),
            "comparison": {
                "common_n": len(common),
                "mae": common_mae,
                "individual_n": {
                    m: sum(r["comparison_predictions"].get(m) is not None for r in eligible)
                    for m in methods
                },
            },
        }

    results = []
    for lead, rows in sorted(groups.items()):
        strata = defaultdict(list)
        for row in rows:
            strata[(row["year"], row["season"])].append(row)
        results.append(
            {
                "partition": name,
                "lead": lead,
                **summary(rows),
                "pairs": rows,
                "strata": [
                    {"target_year": year, "season": season, **summary(group)}
                    for (year, season), group in sorted(strata.items())
                ],
                "uncertainty": "too_few_independent_event_groups_for_interval",
            }
        )
    return results
