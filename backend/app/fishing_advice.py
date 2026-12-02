"""Public daily evidence for the fixed circle. Owner stores are never opened by this query."""

import hashlib
from pathlib import Path
from datetime import date, timedelta
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field, FiniteFloat, model_validator

from .analysis_support import content_id, decode_controlled_json, read_regular_bytes
from .comparison_models import Identity
from .config import settings
from .monthly_models import ClosedModel
from .prediction_asof import timestamp
from .prediction_readiness import SOURCES, read_verified

FOOTPRINT = "ocean-central20-august-record-footprint.json"
RELEASE_SCHEMA = "ocean-public-activity-aggregates/v1"
REASONS = {
    "outside_scope": "所选海域超出已核实资料的范围。",
    "no_day": "这一天暂无可用于判断的渔场资料。",
    "archive_activity": "附近有捕捞作业记录，实际渔获未知。",
    "archive_zero": "归档作业小时为零，当天的有效观测范围仍未知。",
    "observed_activity": "已有合格活动观测，实际渔获仍未知。",
    "valid_zero": "有效观测范围内作业为零，尚无渔获依据。",
    "missing_observation": "这一天缺少完整的作业观测。",
    "unknown_support": "这一天的有效观测范围尚未核实。",
    "no_effective_area": "这一天没有有效观测面积。",
    "activity_forecast": "已有活动强度预测，渔获或收益效果仍待验证。",
}


class PublicObservation(ClosedModel):
    status: Literal[
        "valid", "valid_zero", "unknown_support", "missing_observation", "no_effective_area"
    ]
    hours: FiniteFloat | None
    area_time: FiniteFloat | None
    intensity: FiniteFloat | None
    available_at: str | None


class PublicForecast(ClosedModel):
    issued_at: str
    input_cutoff: str
    input_sha256: Identity
    prediction_sha256: Identity
    method: str
    model_artifact: Identity | None
    method_version: str
    lead_days: Literal[1, 2, 3]
    intensity: FiniteFloat
    timing_mode: str


class ActivityRelease(ClosedModel):
    schema_version: Literal["ocean-public-activity-aggregates/v1"]
    scope: Literal["public_provider_aggregate", "isolated_software_test"]
    source: str
    version: str
    source_sha256: Identity
    license: str
    support_id: str
    area: dict
    observations: dict[date, PublicObservation]
    forecasts: dict[date, PublicForecast]


REVIEWED_SCHEMA = "ocean-reviewed-daily-advice/v1"
HISTORICAL_SCHEMA = "ocean-reviewed-historical-advice/v1"
HISTORICAL_MISSING = "模拟签发截止前没有合格、可用的活动前值。"


class ReviewedForecast(PublicForecast):
    issuance_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    record_id: Identity


class HistoricalForecast(ReviewedForecast):
    reconstructed_at: str
    activity_date: date | None


class HistoricalGap(ClosedModel):
    cutoff: str
    input_sha256: Identity
    reason: Literal["insufficient_supported_activity"]


class RuleEvidence(ClosedModel):
    study_id: Identity
    rule_id: Identity
    assessment_id: Identity
    approval_id: Identity
    validation_release_id: Identity
    approved_at: str
    evaluated_at: str
    batch: str
    rule_version: str
    operation_type: str
    metric: Literal["cpue", "net_return"]
    unit: Literal["kg/fishing-hour", "CNY/operation-group-day"]
    trigger: FiniteFloat
    reference_trigger: FiniteFloat
    outcome_threshold: FiniteFloat
    scope: Literal["isolated_provider_rehearsal", "authorized_independent"]
    lead_days: Literal[1, 2, 3]
    issued: Annotated[int, Field(gt=0)]
    evaluable: Annotated[int, Field(gt=0)]
    correct: Annotated[int, Field(ge=0)]
    reference_correct: Annotated[int, Field(ge=0)]
    criteria_id: Identity

    @model_validator(mode="after")
    def consistency(self):
        if (
            not (self.correct <= self.evaluable <= self.issued)
            or self.reference_correct > self.evaluable
        ):
            raise ValueError("Inconsistent comparison denominators")
        if (self.metric == "cpue") != (self.unit == "kg/fishing-hour"):
            raise ValueError("Metric unit differs")
        if timestamp(self.approved_at) < timestamp(self.evaluated_at):
            raise ValueError("Publication approval predates the independent assessment")
        return self


class ReviewedRelease(ClosedModel):
    schema_version: Literal["ocean-reviewed-daily-advice/v1"]
    scope: Literal["public_provider_aggregate", "isolated_software_test"]
    source: str
    version: str
    source_sha256: Identity
    license: str
    support_id: str
    area: dict
    study: RuleEvidence
    forecasts: Annotated[dict[date, ReviewedForecast], Field(min_length=1, max_length=366)]

    @model_validator(mode="after")
    def coherent(self):
        isolated = self.scope == "isolated_software_test"
        if isolated != (self.study.scope == "isolated_provider_rehearsal"):
            raise ValueError("Publication and assessment scopes differ")
        for day, f in self.forecasts.items():
            issue = timestamp(f.issued_at)
            if (
                day != issue.date() + timedelta(days=f.lead_days)
                or timestamp(f.input_cutoff) > issue
                or f.lead_days != self.study.lead_days
            ):
                raise ValueError("Forecast clocks or registered lead differ")
            if not isolated and (
                f.timing_mode != "verified_as_of"
                or issue < timestamp(self.study.evaluated_at)
                or timestamp(self.study.approved_at).date() >= day
            ):
                raise ValueError(
                    "Operational advice requires validation before issue and approval before target day"
                )
        return self


class HistoricalRelease(ClosedModel):
    schema_version: Literal["ocean-reviewed-historical-advice/v1"]
    scope: Literal["public_provider_aggregate", "isolated_software_test"]
    source: str
    version: str
    source_sha256: Identity
    license: str
    support_id: str
    area: dict
    study: RuleEvidence
    assessment_passed: bool
    forecasts: dict[date, HistoricalForecast]
    unissued: dict[date, HistoricalGap]

    @model_validator(mode="after")
    def coherent(self):
        isolated = self.scope == "isolated_software_test"
        if isolated != (self.study.scope == "isolated_provider_rehearsal"):
            raise ValueError("Historical publication and assessment scopes differ")
        days = sorted(self.forecasts.keys() | self.unissued.keys())
        if (
            len(days) != 7
            or days[-1] - days[0] != timedelta(days=6)
            or self.forecasts.keys() & self.unissued.keys()
            or not self.forecasts
            or len(self.forecasts) != self.study.issued
            or self.study.metric != "cpue"
            or self.study.lead_days != 1
        ):
            raise ValueError("Historical release requires an exact consecutive seven-day CPUE cohort")
        mode = "synthetic_replay" if isolated else "verified_as_of"
        for day, forecast in self.forecasts.items():
            cutoff = timestamp(forecast.input_cutoff)
            if (
                cutoff != timestamp(forecast.issued_at)
                or cutoff.hour != 12
                or cutoff.minute or cutoff.second or cutoff.microsecond
                or cutoff.date() + timedelta(days=1) != day
                or (forecast.activity_date is not None and not 1 <= (cutoff.date() - forecast.activity_date).days <= 3)
                or forecast.lead_days != 1
                or forecast.timing_mode != mode
                or not cutoff <= timestamp(forecast.reconstructed_at) <= timestamp(self.study.evaluated_at)
            ):
                raise ValueError("Historical replay clocks, lead or source evidence differ")
        for day, missing in self.unissued.items():
            cutoff = timestamp(missing.cutoff)
            if (
                cutoff.hour != 12
                or cutoff.minute or cutoff.second or cutoff.microsecond
                or cutoff.date() + timedelta(days=1) != day
            ):
                raise ValueError("Unissued day differs from simulated cutoff")
        return self


def reviewed_daily(day, area, release, *, release_digest=None):
    iso = day.isoformat()
    business = release["study"]
    f = release["forecasts"].get(iso)
    historical = release["schema_version"] == HISTORICAL_SCHEMA
    trace = {
        key: release[key]
        for key in ("scope", "source", "version", "source_sha256", "license", "support_id")
    }
    trace.update(source_url=None, source_area=area, utc_target=iso, units="h/(km²·日)",
                 observation=None, forecast=f, business=business, missing=[],
                 release_sha256=release_digest or settings.advice_release_sha256)
    if historical:
        trace["historical_replay"] = {"assessment_passed": release["assessment_passed"]}
    if f is None:
        trace["historical_replay"]["unissued"] = release["unissued"][iso]
        trace["missing"] = [HISTORICAL_MISSING]
        view = {"date": iso, "area": area, "status": "historical_replay_unissued", "evidence": trace}
        return {**view, "evidence_id": content_id(view), "verdict": "暂时无法判断",
                "reason": HISTORICAL_MISSING}
    met = f["intensity"] >= business["trigger"]
    value = str(f["intensity"]).removesuffix(".0")
    cutoff = str(business["trigger"]).removesuffix(".0")
    phrase = "已达到" if met else "低于"
    if release["scope"] == "isolated_software_test":
        reason = f"预测作业强度为 {value}，{phrase}本次测试的建议门槛 {cutoff}。"
    else:
        reason = f"对「{business['operation_type']}」作业，预测强度为 {value}，{phrase}已审核的建议门槛 {cutoff}。"
    trace["business"] = {**business, "issuance_id": f["issuance_id"]}
    status = "historical_replay_recommendation" if historical else "reviewed_recommendation"
    view = {"date": iso, "area": area, "status": status, "evidence": trace}
    return {
        **view,
        "evidence_id": content_id(view),
        "verdict": "值得捕捞" if met else "不建议捕捞",
        "reason": reason,
    }


def published_aggregates():
    path, digest = settings.advice_release_path, settings.advice_release_sha256
    if path is None and digest is None:
        return None
    try:
        if not path or not digest:
            raise ValueError("Incomplete release configuration")
        raw = read_regular_bytes(path, 262144)
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("Different approved bytes")
        doc = decode_controlled_json(raw)
        schema = doc.get("schema_version") if isinstance(doc, dict) else None
        model = {REVIEWED_SCHEMA: ReviewedRelease, HISTORICAL_SCHEMA: HistoricalRelease}.get(
            schema, ActivityRelease
        )
        release = model.model_validate(doc).model_dump(mode="json")
        if release["area"] != {"center": [124, 30], "radius_km": 20}:
            raise ValueError("Wrong aggregate contract")
        return release
    except (ValueError, KeyError, TypeError, OSError):
        raise HTTPException(
            503, "Approved activity release unavailable", headers={"Cache-Control": "no-store"}
        ) from None


FRONT_REPORT = "ocean-public-retrospective-front-2024-08.json"
FRONT_REGION = {"center": [124, 30], "radius_km": 20}


def rehearsal_day(day, lon, lat, radius):
    """Serve only the pinned public CC0 projection of the isolated September replay."""
    area = {"center": [lon, lat], "radius_km": radius}
    digest = "9771f76647e025fe9eae0371c8fbf2c20a3b693013f437bd223876476cb7dda1"
    path = Path(__file__).parent / "prediction_fixtures" / "isolated-seven-day-release.json"
    try:
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("Unexpected rehearsal projection")
        release = HistoricalRelease.model_validate_json(raw).model_dump(mode="json")
        if release["scope"] != "isolated_software_test" or release["area"] != FRONT_REGION:
            raise ValueError("Unexpected rehearsal scope")
    except (OSError, ValueError) as exc:
        raise HTTPException(503, "Isolated replay unavailable", headers={"Cache-Control": "no-store"}) from exc
    if area == release["area"] and day.isoformat() in (release["forecasts"] | release["unissued"]):
        return reviewed_daily(day, area, release, release_digest=digest)
    evidence = {"scope": release["scope"], "version": release["version"], "release_sha256": digest}
    view = {"date": day.isoformat(), "area": area, "status": "outside_rehearsal", "evidence": evidence}
    return {**view, "evidence_id": content_id(view), "verdict": "暂无演练结果",
            "reason": "这组隔离演练仅覆盖登记的九月七日和固定作业圆。"}


def retrospective_front(day, area):
    """Return only the pinned CC BY projection. No prediction or scoring inputs use it."""
    if not settings.advice_front_display_enabled:
        return {"status": "restricted"}
    if area != FRONT_REGION:
        return {"status": "outside_scope"}
    try:
        record = read_verified(FRONT_REPORT)
    except HTTPException:
        return {"status": "unavailable"}
    row = record["days"].get(day.isoformat())
    provenance = {
        key: record[key]
        for key in (
            "source", "source_version", "source_publication_date", "license", "attribution",
            "unit", "mode", "time_verified", "strict_issuance_eligible", "daily_csv_sha256",
            "register_sha256",
        )
    }
    if row is None:
        return {"status": "missing_day", **provenance}
    return {"status": "available" if row["valid_pixel_count"] else "no_valid_pixels",
            **provenance, "statistics": row}


def daily_advice(day: date, lon: float = 124, lat: float = 30, radius_km: float = 20):
    response = decision(day, lon, lat, radius_km)
    # Preserve issued and saved business evidence IDs; this is current display-only evidence.
    return {**response, "retrospective_front": retrospective_front(day, response["area"])}


def decision(day: date, lon: float, lat: float, radius_km: float):
    area = {"center": [float(lon), float(lat)], "radius_km": float(radius_km)}
    iso = day.isoformat()
    archive = read_verified(FOOTPRINT)
    trace = {
        "scope": "public_archive",
        "source": "Global Fishing Watch",
        "source_url": archive["source"],
        "version": "AIS apparent fishing effort v3.0.0",
        "units": "h",
        "license": archive["license"],
        "utc_target": iso,
        "source_area": archive["geometry"],
        "source_sha256": SOURCES[FOOTPRINT],
        "observation": None,
        "forecast": None,
        "business": {"cpue": "unvalidated", "net_return": "unvalidated", "approved_rule": None},
        "missing": ["经核实的同范围实际渔获或净收益资料", "经研究组批准并验证的业务规则"],
    }
    status = "outside_scope"
    if area == archive["geometry"]:
        release = published_aggregates()
        if release and release["schema_version"] in (REVIEWED_SCHEMA, HISTORICAL_SCHEMA):
            if iso in release["forecasts"] or iso in release.get("unissued", {}):
                return reviewed_daily(day, area, release)
            trace["publication_lookup"] = {
                "scope": release["scope"],
                "batch": release["study"]["batch"],
                "date": iso,
                "release_sha256": settings.advice_release_sha256,
                "status": "no_approved_issuance_for_target",
            }
            trace["missing"].append("该目标日经审核发布的规则与签发记录")
            release = None
        obs = release["observations"].get(iso) if release else None
        forecast = release["forecasts"].get(iso) if release else None
        if obs is not None or forecast is not None:
            trace.update(
                {
                    key: release[key]
                    for key in ("scope", "source", "version", "license", "source_sha256")
                }
            )
            trace.update(
                source_url=None,
                release_sha256=settings.advice_release_sha256,
                support_id=release["support_id"],
                observation=obs,
                forecast=forecast,
                units="h/(km²·日)",
            )
            status = "activity_forecast" if forecast else obs["status"]
            if status == "valid":
                status = "observed_activity"
            if obs and obs["intensity"] is None:
                trace["missing"].append("目标日同范围、同 UTC 时段的合格 H/E")
        else:
            row = next((r for r in archive["days"] if r["date"] == iso), None)
            status = "no_day"
            if row:
                status = "archive_activity" if row["reported_hours"] > 0 else "archive_zero"
                trace.update(source_sha256=row["source_sha256"], archive_sha256=SOURCES[FOOTPRINT])
                trace["observation"] = {
                    "status": status,
                    "reported_hours": row["reported_hours"],
                    "hours": None,
                    "area_time": None,
                    "intensity": None,
                    "allocation": archive["allocation"],
                }
            trace["missing"].append("目标日同范围、同 UTC 时段的合格 H/E")
    else:
        trace["missing"].append("所选范围内的资料")
    if trace["forecast"] is None:
        trace["missing"].append("已签发且获准公开的逐日活动预测")
    view = {"date": iso, "area": area, "status": status, "evidence": trace}
    reason = REASONS[status]
    if trace["scope"] == "isolated_software_test":
        reason = "隔离测试：" + reason
    elif status == "activity_forecast" and trace["forecast"]["timing_mode"].startswith(
        "retrospective"
    ):
        reason = "事后回测有活动强度预测，渔获或收益效果仍待验证。"
    return {**view, "evidence_id": content_id(view), "verdict": "暂时无法判断", "reason": reason}
