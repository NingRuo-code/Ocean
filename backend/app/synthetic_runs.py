"""Owner-only adapter over the same small synthetic month calculation."""

import hashlib
from datetime import date
from asyncio import Task, create_task, shield
from dataclasses import dataclass
from pathlib import Path
from subprocess import SubprocessError, TimeoutExpired
from typing import Annotated, Literal, get_args
from urllib.parse import quote

from anyio import CapacityLimiter, Semaphore, WouldBlock, to_thread
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import Field

from . import owner_front_tracking, owner_prediction, prediction_issuance
from . import prediction_scores
from . import prediction_evaluation
from . import prediction_model_evaluation
from .prediction_readiness import inventory as prediction_inventory
from .prediction_readiness import ReviewRequest, review_issue, save_review
from .analysis_support import content_id, decode_controlled_json, read_controlled_input
from .audited_support import snapshot_digest
from .comparison_models import Identity
from .monthly_capability import MonthlyDraft
from .monthly_distance_process import DistanceExecutionCancelled, DistanceRunControl
from .monthly_distance_reference import (
    MAX_INPUT_BYTES,
    QualificationInputMismatch,
    calculate_distance_reference,
    distance_execution_environment,
    distance_execution_sources,
    read_distance_input,
)
from .monthly_execution_qualification import (
    qualify_execution,
    qualify_support,
    read_execution_support,
)
from .monthly_models import (
    ClosedModel,
    DistanceMethod,
    DistanceParameters,
    MonthlyDistanceRequest,
    MonthlyExample,
    MonthlyRequest,
)
from .owner_access import owner_requirement
from .owner_preparation_store import PreparationStore
from .owner_task_evidence import analysis_evidence
from .owner_task_history import OwnerHistoryQuery, OwnerPurpose, owner_history_page
from .synthetic_run_export import render_run_file
from .synthetic_run_store import RunStore, RunStoreError


class OwnerSubmission(ClosedModel):
    intent_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    input_sha256: Identity
    request: MonthlyRequest | MonthlyDistanceRequest | owner_front_tracking.TrackingRequest | owner_prediction.PredictionRequest


class OwnerRetrySubmission(OwnerSubmission):
    request: MonthlyDistanceRequest
    parent_record_id: Identity
    execution_environment_id: Identity
    mode: Literal["same_conditions", "current_conditions"]


def registered_distance_material(settings):
    try:
        raw = read_distance_input(settings.monthly_distance_input_path)
        sources = distance_execution_sources()
        environment = distance_execution_environment(sources)
    except (OSError, ValueError, TypeError, AttributeError, ImportError):
        raise HTTPException(503, "Registered distance reference unavailable", headers={"Cache-Control": "no-store"}) from None
    return raw, sources, environment


def prepare_distance(settings, submission):
    request = submission.request
    if request.support_snapshot_id is None or request.input_version != submission.input_sha256:
        raise HTTPException(409, "Qualified distance identity required", headers={"Cache-Control": "no-store"})
    qualification = qualify_execution(settings, request)
    raw, sources, environment = registered_distance_material(settings)
    if "sha256:" + hashlib.sha256(raw).hexdigest() != submission.input_sha256:
        raise HTTPException(409, "Registered distance input changed", headers={"Cache-Control": "no-store"})
    return qualification, raw, sources, environment


def check_distance_candidate(raw, support, environment):
    try:
        data = decode_controlled_json(raw, MAX_INPUT_BYTES)
        conditions = data["conditions"]
        versions = support["versions"]
        packages = environment["packages"]
        proj, geos = environment["geometry_runtime"]
        matches = (
            data["schema"] == "ocean-month-distance-input/v1"
            and len(conditions["geometries"]) == 1
            and content_id(conditions) == versions["declared_conditions_id"]
            and snapshot_digest(data["regional_cells"]) == versions["input_sha256"]
            and versions["geometry_runtime"] == {
                "shapely": packages["shapely"], "pyproj": packages["pyproj"], "GEOS": geos, "PROJ": proj,
            }
            and all(
                versions[key] == "sha256:" + environment["engines"][name]
                for key, name in (
                    ("auditor_sha256", "audit_support_qualification.py"),
                    ("regional_engine_sha256", "audit_regional_support.py"),
                    ("source_reader_sha256", "audit_daily_sources.py"),
                )
            )
        )
    except (ValueError, TypeError, KeyError, AttributeError):
        matches = False
    if not matches:
        raise HTTPException(409, "Registered distance input does not match the current P0 snapshot",
                            headers={"Cache-Control": "no-store"})


@dataclass(frozen=True)
class ActiveDistanceRun:
    operation_fingerprint: str
    control: DistanceRunControl
    task: Task


def create_synthetic_run_router(settings, example_path, calculate, method_version, parameter_version):
    router = APIRouter(prefix="/owner-runs", dependencies=[Depends(owner_requirement(settings))])
    store = RunStore(settings.synthetic_run_store_path)
    # Keep distance work off the shared HTTP workers without queuing excess requests.
    distance_workers = CapacityLimiter(2)
    distance_slots = Semaphore(distance_workers.total_tokens)
    distance_store = RunStore(settings.qualified_distance_run_store_path, qualified_distance=True)
    if distance_store.path == store.path:
        distance_store = RunStore(None, qualified_distance=True)

    preparation_store = PreparationStore(settings.owner_preparation_store_path)
    if preparation_store.path in {store.path, distance_store.path}:
        preparation_store = PreparationStore(None)
    tracking_store = RunStore(settings.owner_tracking_run_store_path, tracking=True)
    if tracking_store.path in {store.path, distance_store.path, preparation_store.path, settings.case_store_path}:
        tracking_store = RunStore(None, tracking=True)
    prediction_store = RunStore(settings.owner_prediction_run_store_path, prediction=True)
    reserved = (settings.case_store_path, settings.synthetic_run_store_path,
                settings.qualified_distance_run_store_path, settings.owner_preparation_store_path,
                settings.owner_tracking_run_store_path, settings.owner_environment_catalog_store_path)
    if prediction_store.path in {Path(path).absolute() for path in reserved if path is not None}:
        prediction_store = RunStore(None, prediction=True)
    review_path = prediction_store.path
    if review_path is not None:
        review_path = review_path.with_name(review_path.name + ".admission")
    admission_store = RunStore(review_path if review_path not in {Path(p).absolute() for p in reserved if p is not None} else None, admission=True)
    blocked_paths = {Path(path).absolute() for path in reserved if path is not None}

    def prediction_sidecar(suffix, **kind):
        path = prediction_store.path
        sibling = path.with_name(path.name + suffix) if path is not None else None
        return RunStore(sibling if sibling not in blocked_paths else None, **kind)

    import_store = prediction_sidecar(".batches", batch_import=True)
    issuance_store = prediction_sidecar(".issuances", issuance=True)
    ledger_path = prediction_store.path
    if ledger_path is not None:
        ledger_path = ledger_path.with_name(ledger_path.name + ".scores")
    ledger = prediction_scores.ScoreLedger(ledger_path if ledger_path not in blocked_paths else None)
    evaluation_path = prediction_store.path
    if evaluation_path is not None:
        evaluation_path = evaluation_path.with_name(evaluation_path.name + ".evaluation")
    experiment = prediction_evaluation.Evaluation(
        prediction_evaluation.ExperimentStore(evaluation_path if evaluation_path not in blocked_paths else None),
        import_store, settings.owner_prediction_batch_registry_path, issuance_store, ledger)
    batch_registry = settings.owner_prediction_batch_registry_path
    model_path = prediction_store.path.with_suffix(prediction_store.path.suffix+".model-evaluation") if prediction_store.path else None
    model_study = prediction_model_evaluation.ModelEvaluation(
        prediction_evaluation.ExperimentStore(model_path if model_path not in blocked_paths else None),
        import_store,batch_registry,issuance_store,ledger)
    prediction_worker = CapacityLimiter(1)
    active_prediction = None
    run_stores = {"monthly_spatial_example": store, "monthly_distance_reference": distance_store,
                  owner_front_tracking.PURPOSE: tracking_store, owner_prediction.PURPOSE: prediction_store}
    active_distance_work = set()
    active_distance_runs = {}

    def distance_rejection(status, detail, headers=None):
        return HTTPException(status, detail, headers={
            **(headers or {}),
            "Cache-Control": "no-store",
            "X-Ocean-Submission-State": "rejected",
        })

    def release_distance_work(task, intent_id):
        if intent_id is not None:
            active_distance_runs.pop(intent_id)
        active_distance_work.discard(task)
        distance_slots.release()
        if not task.cancelled():
            task.exception()

    async def run_distance_work(work, *args, replay_if_busy=None, submission_key=None):
        intent_id, fingerprint = submission_key if submission_key else (None, None)
        running = active_distance_runs.get(intent_id)
        if running is not None:
            if running.operation_fingerprint != fingerprint:
                raise HTTPException(409, "Synthetic run intent_conflict", headers={"Cache-Control": "no-store"})
            return await shield(running.task)
        try:
            distance_slots.acquire_nowait()
        except WouldBlock:
            if replay_if_busy is not None:
                previous = await to_thread.run_sync(replay_if_busy, *args)
                if previous is not None:
                    return previous
                raise distance_rejection(503, "Qualified distance request capacity is busy",
                                         {"Retry-After": "1"}) from None
            raise HTTPException(
                503,
                "Qualified distance request capacity is busy",
                headers={"Cache-Control": "no-store", "Retry-After": "1"},
            ) from None
        # The slot and cancellation state belong to the worker even if its caller stops waiting.
        control = None
        if intent_id is not None:
            control = DistanceRunControl()
            args = (*args, control)
        task = create_task(to_thread.run_sync(work, *args, limiter=distance_workers))
        active_distance_work.add(task)
        if control is not None:
            active_distance_runs[intent_id] = ActiveDistanceRun(fingerprint, control, task)
        task.add_done_callback(lambda finished: release_distance_work(finished, intent_id))
        return await shield(task)

    def store_for(purpose):
        return run_stores[purpose]

    def guarded(work, *, distance_submission=False):
        try:
            return work()
        except RunStoreError as error:
            code = str(error)
            if distance_submission and code in {"capacity", "retry_parent"}:
                raise distance_rejection(409, "Synthetic run " + code) from None
            status = 404 if code == "not_found" else 409 if code in {"intent_conflict", "capacity", "retry_parent"} else 503
            raise HTTPException(status, "Synthetic run " + (code if status != 503 else "store unavailable"), headers={"Cache-Control": "no-store"}) from None

    def input_snapshot():
        try:
            data, fingerprint = read_controlled_input(example_path, MonthlyExample)
            if data.license.partition(";")[0].strip() != "CC0-1.0":
                raise ValueError("Unsupported synthetic license")
            return data, fingerprint
        except (OSError, ValueError, TypeError, ArithmeticError):
            raise HTTPException(503, "Registered synthetic input unavailable", headers={"Cache-Control": "no-store"}) from None

    @router.get("/options")
    def options(response: Response):
        response.headers["Cache-Control"] = "no-store"
        guarded(store.check_available)
        data, fingerprint = input_snapshot()
        return {"schema_version": "ocean-owner-synthetic-options/v1", "input_sha256": fingerprint,
                "input_version": data.version, "method_version": method_version, "parameter_version": parameter_version,
                "conditions": [c.model_dump(exclude={"days"}) for c in data.conditions],
                "evidence_kind": "synthetic_example", "research_ready": False,
                "license": data.license, "execution": "synchronous_atomic_terminal_record"}

    def distance_candidate(draft, previous_qualification=None):
        guarded(distance_store.check_available)
        draft = draft.model_copy(update={"layer_use": draft.layer_use or "front_effort"})
        support = read_execution_support(settings, draft, include_declared_conditions_id=True)
        raw, _, environment = registered_distance_material(settings)
        fingerprint = "sha256:" + hashlib.sha256(raw).hexdigest()
        request = MonthlyDistanceRequest(
            **draft.model_dump(include={"month", "longitude", "latitude", "radius_km", "layer_use"}),
            purpose="monthly_distance_reference",
            input_version=fingerprint,
            support_snapshot_id=support["snapshot_id"],
            method_version=get_args(DistanceMethod)[0],
            parameter_version=get_args(DistanceParameters)[0],
        )
        qualification = qualify_support(settings, request, support)
        if previous_qualification is not None and qualification != previous_qualification:
            raise HTTPException(409, "Original run qualification changed", headers={"Cache-Control": "no-store"})
        check_distance_candidate(raw, support, environment)
        return {"schema_version": "ocean-owner-distance-options/v1", "input_sha256": fingerprint,
                "request": request.model_dump(), "research_ready": False,
                "execution_environment_id": content_id(environment)}

    @router.get("/distance-options")
    async def distance_options(draft: Annotated[MonthlyDraft, Query()], response: Response):
        response.headers["Cache-Control"] = "no-store"
        if draft.purpose not in {None, "A_month"}:
            raise HTTPException(422, "A monthly distance draft is required", headers={"Cache-Control": "no-store"})
        return await run_distance_work(distance_candidate, draft)

    def find_distance_replay(submission, body, retry):
        expected_environment = submission.execution_environment_id if retry else None
        return guarded(lambda: distance_store.find(
            submission.intent_id, content_id(body), retry, expected_environment,
        ))

    def submit_distance(submission, body, retry, control):
        old = find_distance_replay(submission, body, retry)
        if old:
            return old
        try:
            prepared_distance = prepare_distance(settings, submission)
        except HTTPException as error:
            raise distance_rejection(error.status_code, error.detail, error.headers) from None
        qualification, raw, sources, environment = prepared_distance
        environment_id = content_id(environment)
        if retry is not None and submission.execution_environment_id != environment_id:
            raise distance_rejection(409, "Prepared execution environment changed")
        control.enable_cancellation()
        cancelled = (None, {"code": "execution_cancelled"})

        def reject_before_publication(error):
            if not control.begin_publication():
                return cancelled
            raise distance_rejection(error.status_code, error.detail, error.headers) from None

        def check_distance():
            if prepare_distance(settings, submission) != prepared_distance:
                raise HTTPException(409, "Registered distance evidence changed", headers={"Cache-Control": "no-store"})

        def execute_distance():
            result = None
            failure = "calculation_failed"
            if not control.cancelled.is_set():
                try:
                    check_distance()
                except HTTPException as error:
                    return reject_before_publication(error)
                try:
                    result = calculate_distance_reference(submission.request, raw, sources, qualification, control.cancelled)
                except QualificationInputMismatch:
                    return reject_before_publication(HTTPException(409, "Distance input does not match qualification"))
                except TimeoutExpired:
                    failure = "execution_timed_out"
                except (DistanceExecutionCancelled, OSError, ValueError, TypeError, ImportError, SubprocessError):
                    pass
            if not control.cancelled.is_set():
                try:
                    check_distance()
                except HTTPException as error:
                    if error.status_code not in {409, 503}:
                        raise
                    result = None
                    failure = "execution_evidence_changed"
            if not control.begin_publication():
                return cancelled
            if result is None:
                return None, {"code": failure}
            result["versions"]["direct_result_id"] = result.pop("result_id")
            result["result_id"] = content_id(result)
            return result, None

        return guarded(
            lambda: distance_store.submit(
                body, execute_distance, qualification=qualification, retry=retry, environment_id=environment_id,
            ),
            distance_submission=True,
        )

    def submit_legacy(submission):
        body = submission.model_dump()
        old = guarded(lambda: store.find(submission.intent_id, content_id(body)))
        if old:
            return old

        def prepared():
            data, fingerprint = input_snapshot()
            request = submission.request
            if fingerprint != submission.input_sha256:
                raise HTTPException(409, "Synthetic input identity changed", headers={"Cache-Control": "no-store"})
            if (request.input_version != data.version or request.method_version != method_version
                    or request.parameter_version != parameter_version):
                raise HTTPException(422, "Unsupported synthetic versions", headers={"Cache-Control": "no-store"})
            circle = next((c for c in data.conditions if all(getattr(c, key) == getattr(request, key) for key in ("longitude", "latitude", "radius_km", "month"))), None)
            if circle is None:
                raise HTTPException(422, "No registered synthetic condition", headers={"Cache-Control": "no-store"})
            return data, fingerprint, circle

        prepared()

        def execute():
            data, fingerprint, circle = prepared()
            try:
                result, error = calculate(submission.request, circle, data, fingerprint), None
            except (ArithmeticError, ValueError, TypeError):
                result, error = None, {"code": "calculation_failed"}
            if input_snapshot()[1] != fingerprint:
                raise HTTPException(409, "Synthetic input changed before acceptance", headers={"Cache-Control": "no-store"})
            return result, error

        return guarded(lambda: store.submit(body, execute))

    async def submit_qualified(submission, body, retry=None):
        expected_environment = submission.execution_environment_id if retry else None
        fingerprint = content_id({"submission": body, "retry": retry, "environment": expected_environment})
        return await run_distance_work(
            submit_distance, submission, body, retry, replay_if_busy=find_distance_replay,
            submission_key=(submission.intent_id, fingerprint),
        )

    async def submit_prediction(submission):
        nonlocal active_prediction
        fingerprint = content_id(submission.model_dump(mode="json"))
        if active_prediction is not None:
            intent, expected, task = active_prediction
            if submission.intent_id != intent:
                raise HTTPException(503, "Prediction worker is busy",
                                    headers={"Cache-Control": "no-store", "Retry-After": "1",
                                             "X-Ocean-Submission-State": "rejected"})
            if fingerprint != expected:
                raise HTTPException(409, "Synthetic run intent_conflict", headers={"Cache-Control": "no-store"})
            return await shield(task)

        def finished(task):
            nonlocal active_prediction
            active_prediction = None
            if not task.cancelled():
                task.exception()

        task = create_task(to_thread.run_sync(
            lambda: guarded(lambda: owner_prediction.submit(prediction_store, submission)),
            limiter=prediction_worker,
        ))
        active_prediction = submission.intent_id, fingerprint, task
        task.add_done_callback(finished)
        return await shield(task)

    @router.post("")
    async def submit(submission: OwnerSubmission, response: Response):
        response.headers["Cache-Control"] = "no-store"
        if isinstance(submission.request, MonthlyDistanceRequest):
            return await submit_qualified(submission, submission.model_dump())
        if isinstance(submission.request, owner_front_tracking.TrackingRequest):
            return await to_thread.run_sync(lambda: guarded(lambda: owner_front_tracking.submit(settings, tracking_store, submission)))
        if isinstance(submission.request, owner_prediction.PredictionRequest):
            return await submit_prediction(submission)
        return await to_thread.run_sync(submit_legacy, submission)

    @router.get("/prediction-batches")
    def prediction_batches(response: Response, targets: bool = False):
        response.headers["Cache-Control"] = "no-store"
        return prediction_issuance.catalog(batch_registry, targets)

    @router.post("/prediction-batches/import")
    def import_prediction_batch(request: prediction_issuance.BatchRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        if request.batch_id in (*prediction_evaluation.TARGETS,*prediction_model_evaluation.TARGETS):
            raise HTTPException(409,"Evaluation targets require a frozen experiment and all three issuances")
        return guarded(lambda: prediction_issuance.import_batch(import_store, batch_registry, request))

    @router.post("/prediction-batches/check")
    def check_prediction_batch(request: prediction_issuance.BatchRequest, response: Response):
        if request.batch_id in (*prediction_evaluation.TARGETS, *prediction_model_evaluation.TARGETS):
            raise HTTPException(409, "Target access requires the frozen experiment")
        return checked_evaluation(response, lambda: prediction_issuance.check_batch(import_store, batch_registry, request))

    @router.get("/baseline-evaluation")
    def read_baseline_evaluation(response: Response):
        response.headers["Cache-Control"] = "no-store"
        return guarded(experiment.read)

    def checked_evaluation(response, work):
        response.headers["Cache-Control"] = "no-store"
        try:
            return guarded(work)
        except HTTPException as err:
            if err.status_code in (409, 422) and isinstance(err.detail, str):
                reason = err.detail[:400]
                if reason.isascii() and reason.isprintable():
                    header = {"X-Ocean-Evaluation-Reason": reason}
                else:
                    header = {"X-Ocean-Evaluation-Reason-UTF8": quote(reason, safe="")}
                err.headers = {**(err.headers or {}), **header}
            raise

    from . import business_studies, prediction_formal, prediction_spatial_replay
    from .prediction_august_windows import august_audit

    business_studies.install(router, prediction_sidecar(".business-studies").path, issuance_store, batch_registry, guarded)

    @router.get("/august-window-audit")
    def august_window_report(response: Response):
        return checked_evaluation(response, lambda: august_audit(
            import_store, batch_registry, conditions=experiment.conditions(),
        ))

    prediction_formal.install(router, experiment, model_study, checked_evaluation)

    @router.get("/spatial-replay")
    def read_spatial_replay(response: Response):
        return checked_evaluation(response, lambda: prediction_spatial_replay.spatial_workbench(model_study.store))

    @router.post("/spatial-replay")
    def run_spatial_replay(response: Response):
        return checked_evaluation(response, lambda: prediction_spatial_replay.spatial_workbench(model_study.store, execute=True))

    @router.post("/baseline-evaluation")
    def run_baseline_evaluation(request: prediction_evaluation.Action, response: Response):
        return checked_evaluation(response,lambda:experiment.execute(request))

    @router.get("/baseline-evaluation/real-conditions")
    def real_baseline_conditions(response: Response):
        response.headers["Cache-Control"] = "no-store"
        return guarded(experiment.conditions)

    @router.get("/model-evaluation")
    def read_model_study(response: Response):
        response.headers["Cache-Control"]="no-store"
        return guarded(model_study.read)

    @router.post("/model-evaluation")
    def run_model_study(request: prediction_model_evaluation.Action,response: Response):
        return checked_evaluation(response,lambda:model_study.execute(request))

    @router.get("/model-evaluation/replay")
    def replay_model_study(response: Response):
        return checked_evaluation(response,model_study.replay)

    @router.get("/model-evaluation/artifacts")
    def frozen_model_artifacts(response: Response):
        return checked_evaluation(response,model_study.artifacts)

    @router.post("/model-evaluation/development-comparison")
    def admitted_models(request: prediction_evaluation.DevelopmentExecution,response: Response):
        return checked_evaluation(response,lambda:model_study.compare_authorized(request,experiment))

    @router.post("/baseline-evaluation/development-baseline")
    def run_admitted_baseline(request: prediction_evaluation.DevelopmentExecution, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return guarded(lambda: experiment.authorized_development(request))

    @router.get("/prediction-batches/imports/{import_id}")
    def read_prediction_import(import_id: prediction_issuance.RunId, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return guarded(lambda: prediction_issuance.read_import(import_store, batch_registry, import_id))

    @router.post("/prediction-issuances/options")
    def issuance_options(request: prediction_issuance.IssuanceRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return guarded(lambda: prediction_issuance.options(import_store, batch_registry, request))

    @router.post("/prediction-issuances")
    def submit_issuance(request: prediction_issuance.IssuanceSubmission, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return guarded(lambda: prediction_issuance.submit(import_store, issuance_store, batch_registry, request))

    @router.get("/prediction-issuances")
    def issuance_history(response: Response):
        response.headers["Cache-Control"] = "no-store"
        return {"runs": guarded(issuance_store.catalog)}

    @router.get("/prediction-issuances/{run_id}")
    def read_issuance(run_id: prediction_issuance.RunId, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return guarded(lambda: issuance_store.read(run_id))

    @router.get("/prediction-issuances/{run_id}/scores")
    def prediction_evaluations(run_id: prediction_issuance.RunId, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return guarded(lambda: prediction_scores.history(issuance_store, ledger, import_store, batch_registry, run_id))

    @router.post("/prediction-issuances/{run_id}/scores")
    def append_evaluation(run_id: prediction_issuance.RunId, request: prediction_scores.ScoreRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return guarded(lambda: prediction_scores.append(issuance_store, ledger, import_store, batch_registry, run_id, request))

    @router.get("/prediction-readiness")
    def prediction_readiness(response: Response):
        response.headers["Cache-Control"] = "no-store"
        return prediction_inventory()

    @router.get("/prediction-readiness/{issue}")
    def prediction_issue_review(issue: date, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return review_issue(issue)

    @router.post("/prediction-reviews")
    def save_prediction_review(request: ReviewRequest, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return guarded(lambda: save_review(admission_store, request))

    @router.get("/prediction-reviews")
    def prediction_review_history(response: Response):
        response.headers["Cache-Control"] = "no-store"
        return {"runs": guarded(admission_store.catalog)}

    @router.get("/prediction-reviews/{record_id}")
    def read_prediction_review(record_id: str, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return guarded(lambda: admission_store.read(record_id))

    @router.post("/prediction-options")
    def prediction_options(draft: owner_prediction.PredictionDraft, response: Response):
        response.headers["Cache-Control"] = "no-store"
        guarded(prediction_store.check_available)
        return owner_prediction.prepare(draft)

    @router.post("/tracking-options")
    def tracking_options(draft: owner_front_tracking.TrackingDraft, response: Response):
        response.headers["Cache-Control"] = "no-store"
        guarded(tracking_store.check_available)
        return owner_front_tracking.prepare(settings, draft)

    def failed_distance_parent(run_id):
        parent = guarded(lambda: distance_store.read(run_id))
        if parent["state"] != "failed":
            raise HTTPException(409, "A terminal interrupted or failed run is required",
                                headers={"Cache-Control": "no-store"})
        return parent

    def distance_retry_candidate(run_id):
        parent = failed_distance_parent(run_id)
        original = parent["request"]
        draft = MonthlyDraft(**{key: original[key] for key in
                                ("month", "longitude", "latitude", "radius_km", "layer_use")})
        if "execution_environment_id" not in parent:
            raise HTTPException(409, "Original execution environment is unverified", headers={"Cache-Control": "no-store"})
        options = distance_candidate(draft, parent["qualification"])
        if (
            options["request"] != original or options["input_sha256"] != parent["input_sha256"]
            or options["execution_environment_id"] != parent["execution_environment_id"]
        ):
            raise HTTPException(409, "Original run evidence changed", headers={"Cache-Control": "no-store"})
        return {**options, "schema_version": "ocean-owner-distance-retry-options/v1",
                "parent_run_id": run_id, "parent_record_id": parent["record_id"]}

    @router.get("/{run_id}/retry-options")
    async def retry_options(run_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")], response: Response):
        response.headers["Cache-Control"] = "no-store"
        return await run_distance_work(distance_retry_candidate, run_id)

    @router.post("/{run_id}/retry")
    async def submit_retry(run_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")],
                           submission: OwnerRetrySubmission, response: Response):
        response.headers["Cache-Control"] = "no-store"
        try:
            parent = await to_thread.run_sync(failed_distance_parent, run_id)
        except HTTPException as error:
            raise distance_rejection(error.status_code, error.detail, error.headers) from None
        if parent["record_id"] != submission.parent_record_id:
            raise distance_rejection(409, "Original run identity changed")
        same = (parent["request"] == submission.request.model_dump()
                and parent["input_sha256"] == submission.input_sha256)
        if submission.mode == "same_conditions" and not same:
            raise distance_rejection(409, "Retry mode does not match the submitted evidence")
        retry = {"parent_run_id": run_id, "parent_record_id": submission.parent_record_id, "mode": submission.mode}
        body = submission.model_dump(exclude={"parent_record_id", "mode", "execution_environment_id"})
        return await submit_qualified(submission, body, retry)

    @router.get("")
    def history(response: Response, purpose: OwnerPurpose = "monthly_spatial_example"):
        response.headers["Cache-Control"] = "no-store"
        return {"schema_version": "ocean-owner-synthetic-history/v1", "runs": guarded(store_for(purpose).catalog)}

    @router.post("/intents/{intent_id}/cancel")
    async def cancel_distance(intent_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")], response: Response):
        response.headers["Cache-Control"] = "no-store"
        running = active_distance_runs.get(intent_id)
        run_id = None
        if running is not None and not running.task.done():
            state = running.control.request_cancel()
        else:
            run = await to_thread.run_sync(lambda: guarded(lambda: distance_store.read_intent(intent_id)))
            run_id = run["id"]
            state = "cancelled" if run.get("cancelled") is True else run["state"]
        return {
            "schema_version": "ocean-owner-distance-cancel/v1",
            "intent_id": intent_id,
            "run_id": run_id,
            "state": state,
        }

    @router.get("/intents/{intent_id}")
    def read_intent(intent_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")], response: Response,
                    purpose: OwnerPurpose = "monthly_spatial_example"):
        response.headers["Cache-Control"] = "no-store"
        return guarded(lambda: store_for(purpose).read_intent(intent_id))

    @router.get("/history")
    def task_history(filters: Annotated[OwnerHistoryQuery, Query()], response: Response):
        response.headers["Cache-Control"] = "no-store"
        stores = {**run_stores, "archive_preparation": preparation_store}
        configured = [purpose for purpose, runs in stores.items() if runs.path is not None]
        purposes = [filters.purpose] if filters.purpose is not None else configured
        if not purposes or any(purpose not in configured for purpose in purposes):
            raise HTTPException(503, "Owner task history store unavailable", headers={"Cache-Control": "no-store"})
        catalogs = [(purpose, guarded(stores[purpose].catalog)) for purpose in purposes]
        page = owner_history_page(catalogs, filters)
        if filters.history_id and page["history_id"] != filters.history_id:
            raise HTTPException(409, "Owner history changed", headers={"Cache-Control": "no-store"})
        return {**page, "available_purposes": configured}

    @router.get("/history/{run_id}/evidence")
    def task_evidence(run_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")], response: Response,
                      purpose: OwnerPurpose = "monthly_spatial_example"):
        response.headers["Cache-Control"] = "no-store"
        record = guarded(lambda: store_for(purpose).read(run_id))
        if purpose == owner_front_tracking.PURPOSE:
            return owner_front_tracking.evidence(record)
        if purpose == owner_prediction.PURPOSE:
            return owner_prediction.evidence(record)
        source = settings.monthly_distance_input_path if purpose == "monthly_distance_reference" else example_path
        return analysis_evidence(record, source)

    @router.get("/{run_id}")
    def read(run_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")], response: Response,
             purpose: OwnerPurpose = "monthly_spatial_example"):
        response.headers["Cache-Control"] = "no-store"
        return guarded(lambda: store_for(purpose).read(run_id))

    @router.get("/{run_id}/exports/{representation}")
    def export(run_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")],
               representation: Literal["markdown", "csv"], record_id: Identity, result_id: Identity):
        run = guarded(lambda: store.read(run_id))
        if (run["request"]["purpose"] != "monthly_spatial_example" or run["record_id"] != record_id
                or run["state"] != "completed" or run["result"]["result_id"] != result_id):
            raise HTTPException(409, "Completed synthetic record identity mismatch", headers={"Cache-Control": "no-store"})
        try:
            data = render_run_file(run, representation)
        except (ValueError, KeyError, TypeError, ArithmeticError, AttributeError):
            raise HTTPException(503, "Synthetic file unavailable", headers={"Cache-Control": "no-store"}) from None
        extension, media = {"markdown": ("md", "text/markdown"), "csv": ("csv", "text/csv")}[representation]
        filename = f"Ocean-run-{run_id}-{record_id[7:19]}.{extension}"
        return Response(data, media_type=media, headers={
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Ocean-Record-Id": record_id, "X-Ocean-Result-Id": result_id,
            "X-Content-Sha256": "sha256:" + hashlib.sha256(data).hexdigest(),
        })

    return router
