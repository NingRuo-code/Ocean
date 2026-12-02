"""Owner-only import and immutable issuance of a local three-lead B0 forecast."""

import hashlib
from statistics import fmean
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field

from .analysis_support import content_id, decode_controlled_json, read_regular_bytes
from .comparison_models import Identity
from .monthly_models import ClosedModel
from .prediction_asof import select_inputs
from .prediction_batch_check import check_document


BatchId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,63}$")]
RunId = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
METHOD = "last-supported-activity-at-utc-noon/v1"
FIXTURES = Path(__file__).with_name("prediction_fixtures")
FIXTURE_HASHES = {
    "target-model-revised": "57f254b96b9cef852cd42181ecd6568bb22421f21d5c8c7f0f2bc3bce20292ed",
    "target-model-earlier": "00fe9b6fdfc0d23071d024e0cf6ae22b13733ba98a4af6053d89c5dcd116b8de",
    "target-model-later": "6a1285cbf82e300640928e1ef645e22b27caea4ce0f03bb79939e91703b7f129",
    "model-history": "ffdd48def2b5c16565f6dc4185e46a5474cb9e4ee73f0e0ef88401130a2e3e3d",
    "model-development": "847f90674197ec7adab17dc0c440eb78b220b2c02b767b1238231e780dd53589",
    "evaluation-development": "cb90fe825233597df1440df804fb9e59eee3c77af8b6804e13f1a1f9865b9527",
    "evaluation-history": "12f20ec9fe9c5df57d91052394ddf468c59e20684060519ecad242f4c38cc066",
    "target-evaluation-later": "1153f229e2971f39d755f1a884881b0730f07f2ab630f3ff3d2fe0c9c61e1736",
    "target-evaluation-earlier": "860f98cd1d0b102839f6ba06925d3fe4f9900051a98818c27798d00559d14374",
    "target-evaluation-revised": "b6359becb90bba319000f47bf2575b47877c6a9f0efbc25da43c2054c60a4d4e",
    "target-day2": "73149a16350e5678ec70dfc9d8c322e92b74f5c52d33cb28d082fbdb261546a8",
    "target-day2-revised": "ca4c7ffbe50c2dbb7aa7d3b8cdacd7da00f1ec0378064645b461894656a54559",
    "target-day1-missing": "4aa47fe65c79224b4eede753f8b9324f7fdc18fe5b0b0cb3e2266f62b453d96b",
    "target-day1-zero": "09af12f1f40bec52f11fa49e01c1c04e9a13cd22715089deefe439e5446780c2",
    "target-day3-no-area": "965eb5cd6852f88340606b90262cd914feadc3cdff2ebb133d5d73343e720158",
    "development-daily": "7bb8730844c10f6540b86a0fa740bdfecab7d43aadcc43214f9a40d744327424",
    "development-intervals": "95b064e7361f6830fedd3c48a6b8566aaf3787f9c415df484782030f2f1b25ec",
}
FIXTURE_TITLES = {
    "target-model-revised": "target-model-revised",
    "target-model-earlier": "target-model-earlier",
    "target-model-later": "target-model-later",
    "model-history": "model-history",
    "model-development": "model-development",
    "evaluation-development": "基线演练 · 训练及时间验证",
    "evaluation-history": "基线演练 · 三次签发的历史输入",
    "target-evaluation-later": "评估目标 · 26–28 日",
    "target-evaluation-earlier": "评估目标 · 24–25 日",
    "target-evaluation-revised": "评估目标 · 25 日修订",
    "target-day2": "测试观测 · 08-09 初版",
    "target-day2-revised": "测试观测 · 08-09 修订",
    "target-day1-missing": "测试观测 · 08-08 缺测",
    "target-day1-zero": "测试观测 · 08-08 确认有效零",
    "target-day3-no-area": "测试观测 · 08-10 零有效面积",
    "development-daily": "测试资料 · 提供方逐日 H/E",
    "development-intervals": "测试资料 · 活动与接收区间",
}


class BatchRequest(ClosedModel):
    batch_id: BatchId


class IssuanceRequest(BatchRequest):
    issue_date: date = Field(ge=date(2024, 8, 1), le=date(2024, 8, 31))


class IssuanceSubmission(IssuanceRequest):
    input_sha256: Identity
    intent_id: RunId


class Registration(BatchRequest):
    title: Annotated[str, Field(min_length=1, max_length=128)]
    sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    authorization_ref: Annotated[str, Field(min_length=1, max_length=256)]
    scope: Literal["synthetic_development", "authorized_august_2024_development"]


class Registry(ClosedModel):
    schema_version: Literal["ocean-owner-prediction-batch-registry/v1"]
    batches: Annotated[list[Registration], Field(max_length=64)]
    development_register_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None = None


def reject(status, detail):
    return HTTPException(status, detail, headers={"Cache-Control": "no-store"})


def registrations(registry_path):
    if isinstance(registry_path, dict):
        return registry_path  # Internal sealed-run registry; never bound to an HTTP request.
    entries = {}
    for key, digest in FIXTURE_HASHES.items():
        spec = Registration(batch_id=key, sha256=digest, authorization_ref="Ocean CC0 development fixture",
                            title=FIXTURE_TITLES[key], scope="synthetic_development")
        entries[key] = (spec, FIXTURES / (key + ".json"))
    if registry_path is not None:
        try:
            raw = read_regular_bytes(registry_path, 65536)
            registry = Registry.model_validate(decode_controlled_json(raw, 65536))
            for spec in registry.batches:
                if spec.batch_id in entries or spec.scope != "authorized_august_2024_development":
                    raise ValueError("Duplicate or unauthorized batch")
                entries[spec.batch_id] = (spec, registry_path.parent / (spec.batch_id + ".json"))
        except (OSError, ValueError, TypeError):
            raise reject(503, "Invalid operator batch registry") from None
    return entries


def catalog(registry_path, targets=False):
    batches = []
    for entry, _ in registrations(registry_path).values():
        if entry.batch_id.startswith(("evaluation-", "target-evaluation-", "model-", "target-model-")):
            continue  # Registered experiment batches have a separate, ordered workbench.
        if entry.scope == "synthetic_development" and entry.batch_id.startswith("target-") != targets:
            continue
        batches.append(entry.model_dump(include={"batch_id", "title", "scope"}))
    return {"batches": batches}


def registered(registry_path, batch_id):
    entry = registrations(registry_path).get(batch_id)
    if entry is None:
        raise reject(404, "Batch is not registered for this owner")
    if not isinstance(registry_path, dict) and entry[0].scope != "synthetic_development":
        from .prediction_custody import deny_ordinary_sealed_grant

        deny_ordinary_sealed_grant(entry[0])
    return entry


def import_body(spec):
    # Different versions or grants have distinct immutable import records.
    grant = spec.model_dump(mode="json", exclude={"title"})
    return {"intent_id": content_id(grant)[7:39], "input_sha256": "sha256:" + spec.sha256,
            "request": {"batch_id": spec.batch_id}}


def imported_summary(record):
    batch = record["result"]["batch"]
    return {"import_id": record["id"], "import_record_id": record["record_id"],
            **{key: value for key, value in batch.items() if key != "environment"}}


def read_import(store, registry_path, import_id):
    record = store.read(import_id)
    batch = record["result"]["batch"]
    spec, _ = registered(registry_path, batch["batch_id"])
    if spec.authorization_ref != batch["authorization_ref"] or spec.scope != batch["authorized_scope"]:
        raise reject(403, "Original batch display grant is no longer active")
    return imported_summary(record)


def preview_document(spec, path):
    try:
        raw = read_regular_bytes(path, 1_048_576)
    except (OSError, ValueError):
        raise reject(503, "Registered batch unavailable") from None
    if hashlib.sha256(raw).hexdigest() != spec.sha256:
        raise reject(409, "Registered batch bytes differ from operator registration")
    try:
        document = decode_controlled_json(raw)
    except (ValueError, UnicodeError):
        document = None
    months = ("2024-07-", "2024-08-") if spec.batch_id == "model-development" else ("2024-08-",)
    return check_document(document, spec, months)


def check_batch(store, registry_path, request):
    if request.batch_id.startswith("target-"):
        raise reject(403, "Target-only batches require the authorized reveal route")
    spec, path = registered(registry_path, request.batch_id)
    _, receipt = preview_document(spec, path)
    body = import_body(spec)
    prior = store.find(body["intent_id"], content_id(body))
    return {**receipt, "already_imported": prior is not None, "import_id": prior["id"] if prior else None}


def import_batch(store, registry_path, request):
    spec, path = registered(registry_path, request.batch_id)
    body = import_body(spec)

    def ingest():
        batch, receipt = preview_document(spec, path)
        if batch is None:
            raise reject(422, receipt)
        evidence_kind = "synthetic_development" if spec.scope == "synthetic_development" else "authorized_development"
        batch = {**batch, "batch_id": request.batch_id, "admission_receipt": receipt,
                 "batch_sha256": body["input_sha256"], "evidence_kind": evidence_kind,
                 "authorization_ref": spec.authorization_ref, "authorized_scope": spec.scope}
        result = {"batch": batch, "parameters": body["request"], "research_ready": False}
        return {**result, "result_id": content_id(result)}, None

    return imported_summary(store.submit(body, ingest))


def options(imports, registry_path, request):
    if request.batch_id in FIXTURE_HASHES and request.batch_id.startswith("target-"):
        raise reject(422, "Target-only batch cannot provide issuance features")
    spec, _ = registered(registry_path, request.batch_id)
    body = import_body(spec)
    imported = imports.find(body["intent_id"], content_id(body))
    if imported is None:
        raise reject(409, "Import the registered batch revision first")
    batch = imported["result"]["batch"]
    issued_at = request.issue_date.isoformat() + "T12:00:00Z"
    try:
        as_of = select_inputs(batch["rows"], batch["environment"], issued_at)
    except (ValueError, TypeError, KeyError, ArithmeticError):
        raise reject(422, "Invalid observation or publication time in batch") from None
    view = {"batch_id": request.batch_id, "batch_sha256": batch["batch_sha256"],
            "issue_date": request.issue_date.isoformat(), "support_id": batch["support_id"],
            "as_of": as_of, "geometry": batch["geometry"], "source": batch["source"], "version": batch["version"],
            "input_mode": batch.get("input_mode") or ("synthetic_replay" if batch["evidence_kind"] == "synthetic_development"
                           else "retrospective_development_replay"),
            "batch_received_at": batch["received_at"],
            "evidence_kind": batch["evidence_kind"], "method_version": METHOD}
    return {**view, "input_sha256": content_id(view)}


def baseline_values(as_of):
    selected = [row["value"] for row in as_of["inputs"] if row["kind"] == "activity" and row["selected"]]
    return {"B0": as_of["latest_activity"], "B1": fmean(selected) if len(selected) >= 2 else None}


def submit(imports, store, registry_path, submission, *, frozen=None, forecast=None, draft=None):
    request = draft if draft is not None else IssuanceRequest(batch_id=submission.batch_id, issue_date=submission.issue_date)
    body = {"intent_id": submission.intent_id, "request": request.model_dump(mode="json"),
            "input_sha256": submission.input_sha256}

    def issue():
        prepared = options(imports, registry_path, request)
        if frozen is not None:
            if prepared["input_sha256"] != frozen["source_input_sha256"]:
                raise reject(409, "Frozen source version differs")
            view = {**prepared, "method_version": frozen.get("model_protocol","frozen-calendar-baselines/v1"), "freeze": frozen}
            prepared = {**view, "input_sha256": content_id(view)}
        if prepared["input_sha256"] != submission.input_sha256:
            raise reject(409, "Input revision changed since the signed-off preview")
        methods = frozen["methods"] if frozen is not None else ["B0"] * 3
        values = forecast(prepared) if forecast else [baseline_values(prepared["as_of"])[m] for m in methods]
        if any(value is None for value in values):
            raise reject(422, "Insufficient supported activity in the three complete UTC days before issuance")
        days = [{"lead_days": lead, "target_date": (request.issue_date + timedelta(days=lead)).isoformat(),
                 "intensity": value} for lead, value in enumerate(values, 1)]
        prediction = {**prepared, "schema_version": "ocean-issued-prediction/v1",
                      "issued_at": prepared["as_of"]["cutoff"], "units": "h/(km²·d)", "days": days}
        result = {"prediction": prediction, "prediction_sha256": content_id(prediction),
                  "parameters": body["request"], "evidence_kind": prepared["evidence_kind"],
                  "research_ready": False, "score_status": "pending",
                  "scores": [{"lead_days": day["lead_days"], "target_date": day["target_date"],
                              "mae": None, "status": "pending"} for day in days]}
        return {**result, "result_id": content_id(result)}, None

    # The existing unique intent and immediate SQLite transaction cover retries
    # from another worker. Replays read the committed snapshot without recomputing.
    return store.submit(body, issue)
