"""Prepare and execute an explicitly owned short window over the registered front archive."""

from datetime import date
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field

from .analysis_support import content_id
from .comparison_models import Identity
from .monthly_models import ClosedModel, Finite
from .owner_task_evidence import artifact_role, task_evidence

PURPOSE = "short_window_front_tracking"


class TrackingDraft(ClosedModel):
    observation_date: date
    days: Annotated[int, Field(strict=True, ge=1, le=7)] = 3
    longitude: Annotated[Finite, Field(ge=120, le=128)]
    latitude: Annotated[Finite, Field(ge=27, le=34)]
    radius_km: Literal[10, 20, 30]


class TrackingRequest(TrackingDraft):
    purpose: Literal["short_window_front_tracking"]
    input_version: Identity
    method_version: Annotated[str, Field(min_length=1, max_length=100)]


def method_version():
    from .registered_front_tracking import METHOD_VERSION

    return METHOD_VERSION


def tracking_material(settings, draft):
    from .registered_front_tracking import freeze_tracking_window

    return freeze_tracking_window(
        raw_data_dir=settings.raw_data_dir,
        observation_date=draft.observation_date,
        days=draft.days,
        registry_path=settings.owner_preparation_registry_path,
    )


def compute_tracking(material, draft):
    from .registered_front_tracking import compute_registered_front_tracking

    return compute_registered_front_tracking(
        material=material,
        longitude=draft.longitude,
        latitude=draft.latitude,
        radius_km=draft.radius_km,
    )


def checked_material(settings, draft):
    from .registered_front_tracking import validate_tracking_geometry

    try:
        geometry = validate_tracking_geometry(
            longitude=draft.longitude, latitude=draft.latitude, radius_km=draft.radius_km
        )
        material = tracking_material(settings, draft)
    except (OSError, ValueError, KeyError) as exc:
        raise HTTPException(
            409,
            "Registered tracking conditions or source unavailable",
            headers={"Cache-Control": "no-store"},
        ) from exc
    return geometry, material


def prepare(settings, draft):
    geometry, material = checked_material(settings, draft)
    request = TrackingRequest(
        **draft.model_dump(),
        purpose=PURPOSE,
        input_version=material.input_id,
        method_version=method_version(),
    )
    return {
        "schema_version": "ocean-owner-tracking-options/v1",
        "input_sha256": material.input_id,
        "request": request.model_dump(mode="json"),
        "source": material.source,
        "geometry": geometry,
    }


def submit(settings, store, submission):
    request = submission.request
    body = submission.model_dump(mode="json")
    if request.input_version != submission.input_sha256:
        raise HTTPException(
            409, "Tracking input identity mismatch", headers={"Cache-Control": "no-store"}
        )
    previous = store.find(submission.intent_id, content_id(body))
    if previous is not None:
        return previous

    def execute():
        _, material = checked_material(settings, request)
        if material.input_id != request.input_version or request.method_version != method_version():
            raise HTTPException(
                409, "Prepared tracking window changed", headers={"Cache-Control": "no-store"}
            )
        try:
            scientific = compute_tracking(material, request)
            if (
                scientific["source"] != material.source
                or scientific["algorithm_version"] != request.method_version
            ):
                raise ValueError("Tracking result identity mismatch")
            try:
                current = tracking_material(settings, request)
            except (OSError, ValueError, KeyError):
                return None, {"code": "execution_evidence_changed"}
            if current.input_id != material.input_id:
                return None, {"code": "execution_evidence_changed"}
            result = {
                **scientific,
                "kind": PURPOSE,
                "evidence_kind": "registered_exploratory_front",
                "parameters": body["request"],
                "input_sha256": material.input_id,
                "research_ready": False,
            }
            result["result_id"] = content_id(result)
            return result, None
        except (OSError, ArithmeticError, ValueError, TypeError, IndexError, KeyError):
            return None, {"code": "calculation_failed"}

    return store.submit(body, execute)


def evidence(record):
    result = record["result"]
    tracking = result["tracking"] if result is not None else None
    aggregate = (
        None
        if tracking is None
        else {
            "tracked_step_count": sum(step["front_id"] is not None for step in tracking["steps"]),
            "cumulative_displacement_km": tracking["cumulative_displacement_km"],
            "research_ready": False,
        }
    )
    projected = task_evidence(
        record["record_id"],
        record["id"],
        PURPOSE,
        record["state"],
        {"input": record["input_sha256"], "method": record["request"]["method_version"]},
        aggregate,
        [
            artifact_role(
                "aggregate_result",
                "stored" if result else "not_recorded",
                identity=result["result_id"] if result else None,
                readable=result is not None,
            ),
            artifact_role("ordinary_artifact", "not_registered"),
            artifact_role("staging", "not_registered"),
            artifact_role("source_data", "unknown", identity=record["input_sha256"], source=True),
        ],
    )
    return {
        **projected,
        "request": record["request"],
        "intent_id": record["intent_id"],
        "failure_reason": record.get("failure_reason"),
        "result_id": result["result_id"] if result else None,
    }
