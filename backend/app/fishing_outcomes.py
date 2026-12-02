"""Pair admitted daily activity with directly observed catch or accounting outcomes."""

import math
from collections import Counter
from datetime import date
from typing import Annotated, Literal

from pydantic import Field, StrictBool, StringConstraints

from .analysis_support import content_id
from .comparison_models import Identity
from .monthly_models import ClosedModel, Finite, NonNegative
from .prediction_asof import timestamp

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]


class Circle(ClosedModel):
    longitude: Annotated[Finite, Field(ge=-180, le=180)]
    latitude: Annotated[Finite, Field(ge=-90, le=90)]
    radius_km: Annotated[Finite, Field(gt=0)]


class Definition(ClosedModel):
    schema_version: Literal["ocean-outcome-definition/v1"]
    version: Text
    metric: Literal["cpue", "net_return"]
    unit: Literal["kg/fishing-hour", "CNY/operation-group-day"]
    geometry: Circle
    support_id: Text
    operation_type: Text
    cost_categories: list[Text] = Field(max_length=40)
    threshold: Finite | None
    threshold_source: Text | None
    approval: Literal["draft", "approved"]
    approved_by: Text | None
    approval_ref: Text | None


class OutcomeRow(ClosedModel):
    row_id: Text
    date: date
    operation_type: Text
    support_id: Text
    complete_on_same_support: StrictBool
    available_at: str | None
    catch_status: Literal["measured", "confirmed_zero", "unknown"]
    catch_kg: NonNegative | None
    logged_fishing_hours: NonNegative | None
    gross_revenue_cny: NonNegative | None
    costs_cny: dict[Text, NonNegative | None]


class OutcomeBatch(ClosedModel):
    schema_version: Literal["ocean-daily-outcomes/v1"]
    scope: Literal["synthetic_development", "authorized_development"]
    source: Text
    version: Text
    license: Text
    permissions: list[Text]
    authorization_ref: Text | None
    # Binds the provider's claim of matching effective coverage to the exact #179 input.
    activity_batch_sha256: Identity
    alignment_ref: Text | None
    geometry: Circle
    day_boundary: Literal["UTC"]
    rows: list[OutcomeRow] = Field(min_length=1, max_length=366)


def conditions(definition, outcomes, activity):
    issues = []
    if definition.approval != "approved" or not (
        definition.approved_by and definition.approval_ref
    ):
        issues.append("research_approval_missing")
    if definition.threshold is None or not definition.threshold_source:
        issues.append("business_threshold_or_source_missing")
    if definition.metric == "cpue":
        if definition.unit != "kg/fishing-hour" or definition.cost_categories:
            issues.append("cpue_requires_kg_per_fishing_hour_and_no_cost_categories")
    elif (
        definition.unit != "CNY/operation-group-day"
        or not definition.cost_categories
        or len(set(definition.cost_categories)) != len(definition.cost_categories)
    ):
        issues.append("net_return_requires_named_distinct_costs_and_CNY_per_operation_group_day")
    if not outcomes.authorization_ref or not {"local_compute", "owner_aggregate"} <= set(
        outcomes.permissions
    ):
        issues.append("outcome_use_permission_missing")
    if outcomes.scope != activity["evidence_kind"]:
        issues.append("synthetic_and_provider_scopes_differ")
    if outcomes.activity_batch_sha256 != activity["batch_sha256"]:
        issues.append("activity_batch_digest_mismatch")
    if (
        outcomes.geometry != definition.geometry
        or outcomes.geometry.model_dump() != activity["geometry"]
    ):
        issues.append("geometry_mismatch")
    if definition.support_id != activity["support_id"] or not outcomes.alignment_ref:
        issues.append("effective_support_or_alignment_reference_missing")
    return issues


def business_value(definition, row, issues):
    if row.catch_status == "unknown" and row.catch_kg is not None:
        issues.append("unknown_catch_requires_null")
    if row.catch_status == "confirmed_zero" and row.catch_kg != 0:
        issues.append("confirmed_zero_requires_zero_kg")
    if row.catch_status == "measured" and not row.catch_kg:
        issues.append("measured_catch_requires_positive_kg_or_confirmed_zero")
    if definition.metric == "cpue":
        if row.catch_status == "unknown":
            issues.append("catch_unknown")
        if not row.logged_fishing_hours:
            issues.append("positive_logged_fishing_hours_required")
        if not issues:
            return row.catch_kg / row.logged_fishing_hours
    else:
        if row.gross_revenue_cny is None:
            issues.append("gross_revenue_unknown")
        for key in definition.cost_categories:
            if row.costs_cny.get(key) is None:
                issues.append("missing_cost:" + key)
        if not issues:
            try:
                return row.gross_revenue_cny - math.fsum(
                    row.costs_cny[key] for key in definition.cost_categories
                )
            except OverflowError:
                issues.append("business_value_out_of_range")
    return None


def pair_outcomes(definition: Definition, outcomes: OutcomeBatch, activity: dict):
    """Same UTC date and effective support as #191. Business labels stay in their own units."""
    common = conditions(definition, outcomes, activity)
    by_day = {r["date"]: r for r in activity["rows"]}
    ids = Counter(r.row_id for r in outcomes.rows)
    keys = Counter((r.date, r.support_id, r.operation_type) for r in outcomes.rows)
    rows = []
    for row in outcomes.rows:
        day = row.date.isoformat()
        he = by_day.get(day)
        issues = list(common)
        if ids[row.row_id] > 1 or keys[(row.date, row.support_id, row.operation_type)] > 1:
            issues.append("duplicate_row_id_or_daily_operation_group")
        if row.support_id != definition.support_id or not row.complete_on_same_support:
            issues.append("effective_support_mismatch_or_incomplete")
        if row.operation_type != definition.operation_type:
            issues.append("operation_type_mismatch")
        if he is None:
            issues.append("no_activity_on_UTC_target_day")
        elif he["status"] not in ("valid", "valid_zero"):
            issues.append("activity:" + he["reason"])
        try:
            available = timestamp(row.available_at)
            if available.date() <= row.date:
                issues.append("daily_outcome_available_before_day_end")
        except ValueError:
            issues.append("outcome_first_available_time_unknown")
        value = business_value(definition, row, issues)
        if value is not None and not math.isfinite(value):
            issues.append("business_value_out_of_range")
            value = None
        same_support = he is not None and not set(issues).intersection(
            {
                "geometry_mismatch",
                "activity_batch_digest_mismatch",
                "operation_type_mismatch",
                "effective_support_or_alignment_reference_missing",
                "effective_support_mismatch_or_incomplete",
                "synthetic_and_provider_scopes_differ",
            }
        )
        can_read_outcome = "outcome_use_permission_missing" not in issues
        rows.append(
            {
                "row_id": row.row_id,
                "date": day,
                "operation_type": row.operation_type,
                "support_id": row.support_id,
                "available_at": row.available_at,
                "activity_hours": he["hours"] if same_support else None,
                "activity_area_time_km2_day": he["area_time"] if same_support else None,
                "activity_intensity": he["intensity"] if same_support else None,
                "catch_status": row.catch_status if can_read_outcome else None,
                "log_quantities": row.model_dump(
                    include={"catch_kg", "logged_fishing_hours", "gross_revenue_cny", "costs_cny"}
                )
                if can_read_outcome
                else None,
                "observed_outcome": value,
                "meets_business_threshold": value >= definition.threshold
                if value is not None
                else None,
                "status": "paired" if value is not None else "excluded",
                "issues": issues,
            }
        )
    receipt = {
        "schema_version": "ocean-outcome-pair-receipt/v1",
        "scope": outcomes.scope,
        "purpose": "observed_development_pairs_only",
        "definition": definition.model_dump(mode="json"),
        "definition_id": content_id(definition.model_dump(mode="json")),
        "outcomes": outcomes.model_dump(mode="json", exclude={"rows"}),
        "outcomes_id": content_id(outcomes.model_dump(mode="json")),
        "activity": {
            k: activity[k]
            for k in (
                "batch_id",
                "batch_sha256",
                "source",
                "version",
                "license",
                "authorization_ref",
                "support_definition",
            )
        },
        "activity_admission_id": activity["admission_receipt"]["receipt_id"],
        "activity_unit": "h/(km2.day)",
        "business_unit": definition.unit,
        "paired_count": sum(r["status"] == "paired" for r in rows),
        "independent_evaluation": None,
        "rows": rows,
    }
    return {**receipt, "receipt_id": content_id(receipt)}
