"""Bounded persistence baseline for one authored CC0 development sample."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from fastapi import HTTPException
from pydantic import Field, FiniteFloat

from .analysis_support import content_id
from . import prediction_development as development
from .comparison_models import Identity
from .monthly_models import ClosedModel
from .owner_task_evidence import artifact_role, task_evidence

PURPOSE = "known_activity_persistence"
METHOD = "activity-persistence/v1"
SCORING = "per-lead-absolute-error/v1"
SAMPLE = "cc0-east-china-sea-development/v1"
ISSUE_DATES = (date(2024, 8, 5), date(2024, 8, 6))
LEADS = (1, 2, 3)
GEOMETRY = {"longitude": 124.6, "latitude": 30.2, "radius_km": 20}
UNITS = {"hours": "h", "exposure": "km²·d", "intensity": "h/(km²·d)"}


@dataclass(frozen=True)
class Activity:
    day: date
    published_at: datetime
    hours: float
    exposure: float

    @property
    def intensity(self):
        return self.hours / self.exposure

    def evidence(self):
        return {"date": self.day.isoformat(), "available_at": utc_text(self.published_at),
                "hours": self.hours, "exposure": self.exposure, "intensity": self.intensity}


def utc_text(value):
    return value.isoformat().replace("+00:00", "Z")


ACTIVITY = (
    Activity(date(2024, 8, 4), datetime(2024, 8, 5, 6, tzinfo=UTC), 12, 6),
    Activity(date(2024, 8, 6), datetime(2024, 8, 7, 6, tzinfo=UTC), 18, 6),
    Activity(date(2024, 8, 7), datetime(2024, 8, 8, 6, tzinfo=UTC), 0, 6),
    Activity(date(2024, 8, 8), datetime(2024, 8, 9, 6, tzinfo=UTC), 15, 6),
)
SOURCE = {"sample_id": SAMPLE, "license": "CC0-1.0", "partition": "development_only"}


class PredictionDraft(ClosedModel):
    issue_date: date
    longitude: FiniteFloat = Field(ge=-180, le=180)
    latitude: FiniteFloat = Field(ge=-90, le=90)
    radius_km: FiniteFloat = Field(gt=0, le=1000)
    leads: tuple[Literal[1], Literal[2], Literal[3]] = LEADS
    sample_id: Literal["cc0-east-china-sea-development/v1", "cc0-local-model-comparison/v1"] = SAMPLE


class PredictionRequest(PredictionDraft):
    purpose: Literal["known_activity_persistence"]
    method_version: Literal["activity-persistence/v1", "local-model-comparison/v1"]
    input_version: Identity


def input_identity():
    return content_id({
        "source": SOURCE, "geometry": GEOMETRY, "leads": LEADS, "units": UNITS,
        "issue_dates": [day.isoformat() for day in ISSUE_DATES], "issue_hour_utc": 12,
        "daily_aggregates": [item.evidence() for item in ACTIVITY],
    })


def prepare(draft):
    if draft.issue_date not in ISSUE_DATES or any(getattr(draft, key) != value for key, value in GEOMETRY.items()):
        raise HTTPException(422, "No registered development sample for the requested issue date or fixed circle",
                            headers={"Cache-Control": "no-store", "X-Ocean-Submission-State": "rejected"})
    compare = draft.sample_id == development.SAMPLE
    try:
        if compare and development.environment()["sklearn"] != development.VERSION:
            raise ValueError("Unsupported model version")
        fingerprint = development.identity(development.sample_records()) if compare else input_identity()
    except ValueError as exc:
        raise HTTPException(503, "Install the pinned local prediction dependencies",
                            headers={"Cache-Control": "no-store"}) from exc
    request = PredictionRequest(**draft.model_dump(include=set(PredictionDraft.model_fields)),
                                purpose=PURPOSE, method_version=development.METHOD if compare else METHOD, input_version=fingerprint)
    return {"schema_version": "ocean-owner-prediction-options/v1", "input_sha256": fingerprint,
            "request": request.model_dump(mode="json"), "source": {**SOURCE, "sample_id": draft.sample_id},
            "issued_at": utc_text(issue_time(request.issue_date)), "units": UNITS, "research_ready": False}


def issue_time(day):
    return datetime(day.year, day.month, day.day, 12, tzinfo=UTC)


def forecast(issue, inputs):
    latest = max(inputs, key=lambda row: row.day)
    return {
        "issued_at": utc_text(issue),
        "last_observation": latest.evidence(),
        "observation_lag_days": (issue.date() - latest.day).days,
        "days": [
            {"lead_days": lead, "target_date": (issue.date() + timedelta(days=lead)).isoformat(),
             "hours": latest.hours, "exposure": latest.exposure, "intensity": latest.intensity}
            for lead in LEADS
        ],
    }


def evaluate(prediction, targets):
    scores = []
    for day in prediction["days"]:
        observed = targets.get(day["target_date"])
        scores.append({
            "lead_days": day["lead_days"], "target_date": day["target_date"],
            "status": "scored" if observed else "unobserved",
            "observed_hours": observed.hours if observed else None,
            "observed_exposure": observed.exposure if observed else None,
            "observed_intensity": observed.intensity if observed else None,
            "mae": abs(day["intensity"] - observed.intensity) if observed else None,
            "n": int(observed is not None),
        })
    return {"method_version": SCORING, "scope": "known_development_example",
            "status": "complete" if all(row["n"] for row in scores) else "partial", "days": scores}


def calculate(request):
    issue = issue_time(request.issue_date)
    observations = ACTIVITY
    comparison = None
    if request.sample_id == development.SAMPLE:
        records = development.sample_records()
        comparison = development.experiment(request.issue_date, records)
        observations = tuple(Activity(r.day,r.available,r.hours,r.exposure) for r in records.values()
                             if r.exposure > 0)
    # Only observations whose UTC day has ended and whose value was available at issue enter the model.
    prediction = forecast(issue, tuple(item for item in observations
                                       if item.day < issue.date() and item.published_at <= issue))
    evaluation = evaluate(prediction, {item.day.isoformat(): item for item in observations if item.day > issue.date()})
    result = {
        "kind": PURPOSE, "evidence_kind": "synthetic_example", "research_ready": False,
        "parameters": request.model_dump(mode="json"), "units": UNITS,
        "source": {**SOURCE, "sample_id": request.sample_id, "input_sha256": request.input_version},
        "prediction": prediction, "evaluation": evaluation,
    }
    if comparison is not None:
        result["comparison"] = comparison
    return {**result, "result_id": content_id(result)}


def submit(store, submission):
    body = submission.model_dump(mode="json")
    previous = store.find(submission.intent_id, content_id(body))
    if previous is not None:
        return previous

    def require_current():
        options = prepare(submission.request)
        if options["request"] != body["request"] or options["input_sha256"] != submission.input_sha256:
            raise HTTPException(409, "Registered prediction input changed; check the conditions again",
                                headers={"Cache-Control": "no-store", "X-Ocean-Submission-State": "rejected"})

    require_current()

    def work():
        require_current()
        try:
            result = calculate(submission.request)
        except (ArithmeticError, ValueError, TypeError):
            return None, {"code": "calculation_failed"}
        require_current()
        return result, None

    return store.submit(body, work)


def evidence(record):
    result = record["result"]
    result_id = result["result_id"] if result else None
    source_state = "unknown"
    try:
        current = (development.identity(development.sample_records())
                   if record["request"]["sample_id"] == development.SAMPLE else input_identity())
        if current == record["input_sha256"]:
            source_state = "present_unverified"
    except ValueError:
        pass
    roles = [artifact_role("aggregate_result", "stored" if result else "not_recorded",
                           identity=result_id, readable=result is not None),
             artifact_role("source_data",source_state,identity=record["input_sha256"],source=True)]
    comparison = (result or {}).get("comparison")
    if comparison:
        for lead in comparison["leads"]:
            for model in lead["models"].values():
                roles.append(artifact_role("fitted_model","stored",identity=model["model_id"],readable=True))
    projection = task_evidence(
        record["record_id"], record["id"], PURPOSE, record["state"],
        {"input": record["input_sha256"], "method": record["request"]["method_version"],
         "scoring": result["evaluation"]["method_version"] if result else None},
        {"prediction": result["prediction"], "evaluation": result["evaluation"],
         "units": result["units"], "research_ready": False} if result else None,
        roles,
    )
    return {**projection, "request": record["request"], "intent_id": record["intent_id"], "result_id": result_id}
