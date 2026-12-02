"""UTC daily operation outcomes for a previously registered recommendation rule."""

import math
from datetime import date, time
from typing import Literal

from pydantic import Field, model_validator

from .fishing_outcomes import Circle, Definition, OutcomeRow, Text, business_value
from .monthly_models import ClosedModel, NonNegative
from .prediction_asof import timestamp


class Trip(ClosedModel):
    # A stable provider operation identifier. For a cross-midnight operation,
    # the enclosing date selects its day-allocated portion.
    operation_id: Text
    utc_start: str
    utc_end: str
    catch_status: Literal["measured", "confirmed_zero", "unknown"]
    catch_kg: NonNegative | None
    logged_fishing_hours: NonNegative | None
    gross_revenue_cny: NonNegative | None
    costs_cny: dict[Text, NonNegative | None] = Field(max_length=40)

    @model_validator(mode="after")
    def catch_declaration(self):
        if self.catch_status == "confirmed_zero" and self.catch_kg != 0:
            raise ValueError("confirmed zero requires catch_kg=0")
        if self.catch_status == "unknown" and self.catch_kg is not None:
            raise ValueError("unknown catch requires catch_kg=null")
        if self.catch_status == "measured" and not self.catch_kg:
            raise ValueError("measured catch must be positive; use confirmed_zero for zero")
        return self


class TripDay(ClosedModel):
    schema_version: Literal["ocean-operation-day/v1"]
    source: Text
    version: Text
    scope: Literal["synthetic_development", "authorized_development"]
    license: Text
    permissions: list[Text] = Field(max_length=40)
    authorization_ref: Text
    alignment_ref: Text
    day_boundary: Literal["UTC"]
    date: date
    geometry: Circle
    support_id: Text
    operation_type: Text
    available_at: str
    coverage: Literal["complete", "partial", "unknown"]
    departure: Literal["worked", "no_departure", "unknown"]
    expected_operation_count: int | None = Field(ge=0, strict=True)
    operations: list[Trip] = Field(max_length=2048)

    @model_validator(mode="after")
    def check_admission(self):
        if self.scope == "authorized_development" and (self.date.year, self.date.month) != (
            2024,
            8,
        ):
            raise ValueError("Only August 2024 is authorized for development operation logs")
        if not {"local_compute", "owner_aggregate"} <= set(self.permissions):
            raise ValueError("Local use requires local_compute and owner_aggregate permissions")
        if timestamp(self.available_at).date() <= self.date:
            raise ValueError("Daily release predates the end of its UTC day")
        for log in self.operations:
            start, end = timestamp(log.utc_start), timestamp(log.utc_end)
            end_days = (end.date() - self.date).days
            within_day = end_days == 0 or (end_days == 1 and end.time() == time.min)
            if start.date() != self.date or not within_day or start >= end:
                raise ValueError("Allocate operation to the declared UTC day before import")
        return self


def _complete_sum(values):
    values = list(values)
    return math.fsum(values) if values and None not in values else None


def _day_operations(day: TripDay):
    unique: dict[str, Trip] = {}
    issues = []
    duplicates = 0
    for op in day.operations:
        prior = unique.get(op.operation_id)
        if prior is None:
            unique[op.operation_id] = op
        elif prior == op:
            duplicates += 1
        else:
            issues.append("conflicting_operation:" + op.operation_id)

    if day.coverage != "complete":
        issues.append("coverage_" + day.coverage)
    if day.expected_operation_count is None:
        issues.append("operation_count_unknown")
    elif day.expected_operation_count != len(unique):
        issues.append("operation_count_mismatch")
    if day.departure == "no_departure":
        issues.append(
            "no_departure"
            if not unique and day.expected_operation_count == 0
            else "contradictory_no_departure"
        )
    elif day.departure == "unknown":
        issues.append("departure_unknown")
    elif not unique:
        issues.append("worked_without_operation_logs")
    return unique, duplicates, issues


def inspect_day(day: TripDay):
    """Inspect a provider delivery before corresponding forecasts or business approvals exist."""
    unique, duplicates, issues = _day_operations(day)
    return {
        "date": day.date.isoformat(),
        "source": day.source,
        "version": day.version,
        "coverage": day.coverage,
        "departure": day.departure,
        "unique_operation_count": len(unique),
        "duplicate_count": duplicates,
        "expected_operation_count": day.expected_operation_count,
        "issues": sorted(set(issues)),
        "operations": [
            {
                "operation_id": op.operation_id,
                "catch_status": op.catch_status,
                "effort": "unknown"
                if op.logged_fishing_hours is None
                else ("zero" if op.logged_fishing_hours == 0 else "positive"),
                "revenue_reported": op.gross_revenue_cny is not None,
                "reported_cost_categories": sorted(
                    k for k, v in op.costs_cny.items() if v is not None
                ),
            }
            for op in unique.values()
        ],
    }


def aggregate_day(definition: Definition, day: TripDay):
    """Evaluate a complete day snapshot; an unobserved counterfactual stays null."""
    unique, duplicates, issues = _day_operations(day)
    if day.geometry != definition.geometry or day.support_id != definition.support_id:
        issues.append("effective_support_mismatch")
    if day.operation_type != definition.operation_type:
        issues.append("operation_type_mismatch")
    if definition.metric == "cpue":
        for op in unique.values():
            if op.logged_fishing_hours == 0 and op.catch_status == "measured":
                issues.append("positive_catch_with_zero_logged_hours:" + op.operation_id)
    totals = None
    value = None
    if not issues:
        operations = list(unique.values())
        try:
            catch = _complete_sum(op.catch_kg for op in operations)
            hours = _complete_sum(op.logged_fishing_hours for op in operations)
            revenue = _complete_sum(op.gross_revenue_cny for op in operations)
            costs = {
                key: _complete_sum(op.costs_cny.get(key) for op in operations)
                for key in definition.cost_categories
            }
            row = OutcomeRow(
                row_id=day.date.isoformat(),
                date=day.date,
                operation_type=day.operation_type,
                support_id=day.support_id,
                complete_on_same_support=True,
                available_at=day.available_at,
                catch_status="unknown"
                if catch is None
                else ("confirmed_zero" if catch == 0 else "measured"),
                catch_kg=catch,
                logged_fishing_hours=hours,
                gross_revenue_cny=revenue,
                costs_cny=costs,
            )
            totals = row.model_dump(
                include={
                    "catch_status",
                    "catch_kg",
                    "logged_fishing_hours",
                    "gross_revenue_cny",
                    "costs_cny",
                }
            )
            # Use the same metric units and qualification rules as daily outcome intake.
            value = business_value(definition, row, issues)
            if value is not None and not math.isfinite(value):
                value = None
                issues.append("business_value_out_of_range")
        except OverflowError:
            issues.append("business_value_out_of_range")
    return {
        "status": "eligible" if value is not None else "excluded",
        "issues": sorted(set(issues)),
        "observed_outcome": value,
        "meets_business_threshold": value >= definition.threshold
        if value is not None and definition.threshold is not None
        else None,
        "operation_ids": sorted(unique),
        "duplicate_count": duplicates,
        "operation_count": len(unique),
        "expected_operation_count": day.expected_operation_count,
        "coverage": day.coverage,
        "departure": day.departure,
        "totals": totals,
        "source": day.source,
        "version": day.version,
        "date": day.date.isoformat(),
        "available_at": day.available_at,
        "unit": definition.unit,
    }
