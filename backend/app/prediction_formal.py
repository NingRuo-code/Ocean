"""Restartable owner-only blind study around #184/#189/#190/#191."""

import hashlib
from datetime import UTC, date, datetime
from functools import partial
from pathlib import Path
from typing import Literal

from fastapi import HTTPException, Response

from . import prediction_candidates as candidates
from . import prediction_evaluation as evaluation
from . import prediction_issuance as issuance
from . import prediction_scores as scores
from .analysis_support import content_id, decode_controlled_json, read_regular_bytes
from .comparison_models import Identity
from .monthly_models import ClosedModel
from .prediction_asof import timestamp
from .prediction_baseline_admission import verify_publication_evidence
from .prediction_batch_check import validate_environment
from .prediction_custody import Authority
from .prediction_intake import normalize_batch
from .synthetic_run_store import RunStore


class Action(ClosedModel):
    action: Literal["review", "freeze", "issue", "authorize", "reveal"]
    expected_id: Identity
    batch_id: issuance.BatchId | None = None


class Draft(issuance.BatchRequest):
    issue_date: date


class Submission(Draft):
    input_sha256: Identity
    intent_id: issuance.RunId


def software_version():
    root = Path(__file__).parent
    return content_id(
        {
            name: hashlib.sha256((root / name).read_bytes()).hexdigest()
            for name in ("prediction_formal.py", "prediction_custody.py", "prediction_scores.py")
        }
    )


def read_granted_bytes(path, grant):
    try:
        raw = read_regular_bytes(path, 1_048_576)
    except (OSError, ValueError):
        raise issuance.reject(409, "Registered custody material unavailable") from None
    if hashlib.sha256(raw).hexdigest() != grant.sha256:
        raise issuance.reject(409, "Custody material digest differs from signed grant")
    return raw


def check_history_clock(plan, source_path, batch):
    if plan.history_timing_mode == "verified_as_of":
        binding = {
            "timing_mode": "verified_as_of",
            "source_timing": [s.model_dump(mode="json") for s in plan.history_publication_evidence],
        }
        verify_publication_evidence(
            source_path.parent.parent / "study.json",
            {
                "operator_register_sha256": content_id(binding),
                "event_and_spatial_isolation": binding,
            },
            batch,
        )


def source_import(store, registry, grant, plan, timing_mode):
    body = issuance.import_body(grant)

    def ingest():
        try:
            raw = read_granted_bytes(registry[grant.batch_id][1], grant)
            batch = normalize_batch(decode_controlled_json(raw))
            months = tuple(sorted({d.strftime("%Y-%m-") for d in grant.dates}))
            validate_environment(batch["environment"], months, timestamp(batch["received_at"]))
            if (
                batch["evidence_kind"] != "provider_observation"
                or batch["support_id"] != plan.support_id
                or content_id(batch["support_definition"]) != plan.support_definition_id
            ):
                raise issuance.reject(409, "Custody observation or effective support differs")
            allowed = set(grant.dates)
            if {date.fromisoformat(row["date"]) for row in batch["rows"]} != allowed or any(
                date.fromisoformat(row["observed_start"][:10]) not in allowed
                for row in batch["environment"]
            ):
                raise issuance.reject(409, "Custody material dates differ from signed grant")
            if grant.batch_id != plan.history.batch_id and batch["environment"]:
                raise issuance.reject(409, "Target-only grant contains extra features")
            if grant.batch_id == plan.history.batch_id:
                check_history_clock(plan, registry[grant.batch_id][1], batch)
            batch.update(
                batch_id=grant.batch_id,
                batch_sha256=body["input_sha256"],
                evidence_kind=plan.scope,
                input_mode=timing_mode,
                authorization_ref=grant.authorization_ref,
                authorized_scope=grant.scope,
            )
            result = {"batch": batch, "parameters": body["request"], "research_ready": False}
            return {**result, "result_id": content_id(result)}, None
        except (ValueError, KeyError, OSError, TypeError):
            raise issuance.reject(
                422, "Unreadable custody material or invalid H/E evidence"
            ) from None

    return issuance.imported_summary(store.submit(body, ingest))


class Formal:
    def __init__(self, baseline, models):
        self.baseline, self.models = baseline, models
        base = models.store.path

        def sibling(suffix):
            return base.with_name(base.name + ".formal." + suffix) if base else None

        self.state = evaluation.ExperimentStore(sibling("study"))
        self.imports = RunStore(sibling("imports"), batch_import=True)
        self.issuances = RunStore(sibling("issuances"), issuance=True, issuance_request_model=Draft)
        self.ledger = scores.ScoreLedger(sibling("scores"))

    def admission(self):
        authority = Authority()
        audit = self.baseline.conditions()
        with self.baseline.store.connection() as db:
            dev = (
                self.baseline.store.get(db, "development:" + audit["admission_id"])
                if not audit["blockers"]
                else None
            )
        plan, approval = authority.admitted(dev, self.baseline.registry, self.baseline.imports)
        if (
            dev["data"].get("run_scope", "authorized_development") == "isolated_provider_rehearsal"
        ) != (plan.scope == "isolated_provider_rehearsal"):
            raise issuance.reject(409, "Custody and development scope differ")
        approval["admission_id"] = content_id(approval)
        registry = {
            grant.batch_id: (grant, authority.folder / "sealed" / (grant.batch_id + ".json"))
            for grant in [plan.history, *plan.targets]
        }
        return authority, plan, approval, registry, dev

    def comparison(self, db, dev):
        identity = content_id(
            [
                dev["id"],
                candidates.implementation(),
                candidates.models.environment(),
                candidates.RULES,
            ]
        )
        item = self.models.store.get(db, "authorized-models:" + identity)
        if not item or item["data"]["baseline_id"] != dev["id"]:
            raise issuance.reject(
                409, "Run the admitted model comparison for this development revision"
            )
        return item

    def execute(self, action):
        auth, plan, approval, grants, dev = self.admission()
        self.baseline.verify_protocol(dev["data"])
        grants_by_id = {g.batch_id: g for g in plan.targets}
        if (action.batch_id is not None) != (action.action == "reveal"):
            raise issuance.reject(422, "Supply a target revision only for a reveal")
        # One study per isolated owner state prevents a changed plan from reusing prior exposure.
        with self.state.connection(write=True) as db, self.models.store.connection() as models_db:
            get = lambda name: self.state.get(db, name)
            save = lambda name, value: self.state.save(db, name, value)
            existing = get("admission")
            if existing and existing["data"] != approval:
                raise issuance.reject(
                    409, "Custody plan changed after admission; preserve the original study"
                )
            review, freeze, group, release = [
                get(k) for k in ("review", "freeze", "issuances", "authorization")
            ]
            if freeze and (
                freeze["data"]["software_version"] != software_version()
                or freeze["data"]["implementation"] != candidates.implementation()
                or freeze["data"]["environment"] != candidates.models.environment()
                or freeze["data"]["score_protocol"] != scores.PROTOCOL
            ):
                raise issuance.reject(
                    409, "Frozen software, estimator environment or score protocol changed"
                )
            if action.action == "review":
                if action.expected_id != approval["admission_id"]:
                    raise issuance.reject(409, "Admission digest differs")
                comp = self.comparison(models_db, dev)
                signed = auth.selection_review(plan, approval["study_id"], comp["id"])
                choices = self.models.select(comp["data"])
                save("admission", approval)
                save(
                    "review",
                    {
                        "admission_id": approval["admission_id"],
                        "baseline_id": dev["id"],
                        "comparison_id": comp["id"],
                        "choices": choices,
                        "review": signed,
                    },
                )
            elif action.action == "freeze":
                evaluation.require(review, action.expected_id)
                comp = self.comparison(models_db, dev)
                if comp["id"] != review["data"]["comparison_id"]:
                    raise issuance.reject(409, "Reviewed comparison digest differs")
                if (
                    auth.selection_review(plan, approval["study_id"], comp["id"])
                    != review["data"]["review"]
                ):
                    raise issuance.reject(409, "Reviewed selection attestation changed")
                choices = self.models.select(comp["data"])
                for row in comp["data"]["comparison"]["leads"]:
                    for method, identity in row["artifacts"].items():
                        self.models.load_card(models_db, method, row["lead"], identity)
                # These explicit batch evaluations reconstruct historical issuances. An audited
                # development clock never certifies a different, later independent history batch.
                timing_mode = (
                    "retrospective_independent_replay_verified_inputs"
                    if plan.history_timing_mode == "verified_as_of"
                    else "retrospective_independent_replay"
                )
                history = source_import(self.imports, grants, plan.history, plan, timing_mode)
                if history["geometry"] != dev["data"]["partition"]["geometry"]:
                    raise issuance.reject(
                        409, "Independent history geometry differs from development"
                    )
                fingerprints = []
                for issue in sorted(plan.issues):
                    draft = Draft(batch_id=plan.history.batch_id, issue_date=issue)
                    opts = issuance.options(self.imports, grants, draft)
                    values = self.models.forecast_values(models_db, choices, opts)
                    if any(v is None for v in values):
                        raise issuance.reject(
                            409, "A selected lead has insufficient admitted history"
                        )
                    fingerprints.append(
                        {
                            "issue": str(issue),
                            "input_sha256": opts["input_sha256"],
                            "values_sha256": content_id(values),
                        }
                    )
                comp_data = comp["data"]["comparison"]
                save(
                    "freeze",
                    {
                        "study_id": approval["study_id"],
                        "review_id": review["id"],
                        "software_version": software_version(),
                        "development_id": dev["id"],
                        "development_batch": dev["data"]["batch_sha256"],
                        "partition": dev["data"]["partition"],
                        "independent_partition": plan.model_dump(mode="json"),
                        "comparison_id": comp["id"],
                        "choices": choices,
                        "issuance_plans": fingerprints,
                        "scope": plan.scope,
                        "timing_mode": timing_mode,
                        "selection_review": review["data"]["review"],
                        "score_protocol": scores.PROTOCOL,
                        "environment": comp_data["environment"],
                        "rules": comp_data["rules"],
                        "implementation": comp_data["implementation"],
                        **self.models.model_reference(choices),
                    },
                )
            elif action.action == "issue":
                evaluation.require(freeze, action.expected_id)
                data = freeze["data"]
                if not group:
                    history_path = grants[plan.history.batch_id][1]
                    read_granted_bytes(history_path, plan.history)
                    batch = evaluation.imported(self.imports, grants, plan.history.batch_id)
                    check_history_clock(plan, history_path, batch)
                    if any(
                        timestamp(slot["issue"] + "T12:00:00Z") > datetime.now(UTC)
                        for slot in data["issuance_plans"]
                    ):
                        raise issuance.reject(409, "Planned issue cutoff has not arrived")
                    runs = []
                    for slot in data["issuance_plans"]:
                        draft = Draft(batch_id=plan.history.batch_id, issue_date=slot["issue"])
                        opts = issuance.options(self.imports, grants, draft)
                        choices = data["choices"]
                        values = self.models.forecast_values(models_db, choices, opts)
                        if (
                            content_id(values) != slot["values_sha256"]
                            or opts["input_sha256"] != slot["input_sha256"]
                        ):
                            raise issuance.reject(409, "Frozen forecast or input digest differs")
                        ref = {
                            "freeze_id": freeze["id"],
                            "source_input_sha256": slot["input_sha256"],
                            "methods": [c["method"] for c in choices],
                            "study_scope": plan.scope,
                            "comparison_id": data["comparison_id"],
                            **self.models.model_reference(choices),
                        }
                        fingerprint = content_id(
                            {**opts, "method_version": self.models.method_version, "freeze": ref}
                        )
                        submission = Submission(
                            **draft.model_dump(),
                            input_sha256=fingerprint,
                            intent_id=content_id([freeze["id"], slot["issue"]])[7:39],
                        )
                        saved = issuance.submit(
                            self.imports,
                            self.issuances,
                            grants,
                            submission,
                            draft=draft,
                            frozen=ref,
                            forecast=partial(self.models.forecast_values, models_db, choices),
                        )
                        pred = saved["result"]
                        if [day["intensity"] for day in pred["prediction"]["days"]] != values:
                            raise issuance.reject(
                                409, "Persisted forecast differs from frozen values"
                            )
                        runs.append(
                            {
                                "issue": slot["issue"],
                                "id": saved["id"],
                                "record_id": saved["record_id"],
                                "prediction_sha256": pred["prediction_sha256"],
                                "submitted_at": saved["submitted_at"],
                            }
                        )
                    save("issuances", {"freeze_id": freeze["id"], "runs": runs})
            elif action.action == "authorize":
                evaluation.require(group, action.expected_id)
                material = {
                    "study_id": approval["study_id"],
                    "freeze_id": freeze["id"],
                    "issuances_id": group["id"],
                    "targets": {entry.batch_id: entry.sha256 for entry in plan.targets},
                }
                signed = auth.attestation("release", "custodian", material)
                if timestamp(signed["signed_at"]) < timestamp(group["saved_at"]):
                    raise issuance.reject(409, "Release authorization predates saved issuances")
                save("authorization", {**material, "signature": signed})
            else:
                evaluation.require(release, action.expected_id)
                material = {k: v for k, v in release["data"].items() if k != "signature"}
                if (
                    auth.attestation("release", "custodian", material)
                    != release["data"]["signature"]
                ):
                    raise issuance.reject(409, "Custodian release authorization changed")
                grant = grants_by_id.get(action.batch_id)
                if not grant or release["data"]["targets"].get(grant.batch_id) != grant.sha256:
                    raise issuance.reject(409, "Target revision outside this release authorization")
                if grant.revises and not get("scored:" + grant.revises):
                    raise issuance.reject(
                        409, "Import the original observation before its revision"
                    )
                # Persist first opening before reading any target, including on failed intake.
                save(
                    "opened:" + grant.batch_id,
                    {
                        "batch_id": grant.batch_id,
                        "authorization_id": release["id"],
                        "sha256": grant.sha256,
                    },
                )
        if action.action == "reveal":
            self.score(action.batch_id, plan, grants, dev["data"]["scope"])
        return self.read()

    def score(self, batch_id, plan, grants, mode):
        with self.state.connection(write=True) as db:
            release = self.state.get(db, "authorization")
            group = self.state.get(db, "issuances")
            grant = grants[batch_id][0]
            if self.state.get(db, "scored:" + batch_id):
                return
            batch = source_import(self.imports, grants, grant, plan, mode)
            with self.ledger.connection(write=True) as tx:
                for run in group["data"]["runs"]:
                    for row in batch["rows"]:
                        lead = (
                            date.fromisoformat(row["date"]) - date.fromisoformat(run["issue"])
                        ).days
                        if lead in (1, 2, 3):
                            req = scores.ScoreRequest(
                                record_id=run["record_id"],
                                prediction_sha256=run["prediction_sha256"],
                                import_id=batch["import_id"],
                                lead_days=lead,
                            )
                            scores.append(
                                self.issuances,
                                self.ledger,
                                self.imports,
                                grants,
                                run["id"],
                                req,
                                transaction=tx,
                            )
            self.state.save(
                db,
                "scored:" + batch_id,
                {
                    "batch_id": batch_id,
                    "import_id": batch["import_id"],
                    "authorization_id": release["id"],
                    "version": batch["version"],
                },
            )

    def read(self):
        result = {
            k: None
            for k in (
                "scope",
                "review",
                "freeze",
                "issuances",
                "authorization",
                "first_open_attempt",
                "first_reveal",
            )
        }
        result.update(
            target_batches=[],
            scores=[],
            reveals=[],
            metrics=[evaluation.summarize([]) for _ in range(3)],
        )
        try:
            _, plan, approval, grants, _ = self.admission()
        except HTTPException as exc:
            if exc.status_code not in (409, 422):
                raise
            result["admission"] = {"blockers": [exc.detail], "admission_id": None}
            return result
        result.update(scope=plan.scope, admission=approval)
        with self.state.connection() as db:
            saved = self.state.get(db, "admission")
            if saved and saved["data"] != approval:
                raise issuance.reject(409, "Current grant and saved study differ")
            for k in ("review", "freeze", "issuances", "authorization"):
                result[k] = self.state.get(db, k)
            if result["authorization"]:
                result["target_batches"] = [g.batch_id for g in plan.targets]
                openings = [self.state.get(db, "opened:" + k) for k in result["target_batches"]]
                opened = [x for x in openings if x]
                result["first_open_attempt"] = (
                    min(opened, key=lambda x: x["saved_at"]) if opened else None
                )
                # Import completion is the durable first successful normalization. A failed
                # attempt stays visible separately, and a later retry cannot backdate it.
                imported = [
                    r
                    for r in self.imports.catalog()
                    if r["request"]["batch_id"] in result["target_batches"]
                ]
                if imported:
                    first = min(imported, key=lambda r: r["finished_at"])
                    result["first_reveal"] = {
                        "id": first["record_id"],
                        "saved_at": first["finished_at"],
                        "data": {
                            "batch_id": first["request"]["batch_id"],
                            "import_id": first["id"],
                        },
                    }
                result["reveals"] = [
                    v for k in result["target_batches"] if (v := self.state.get(db, "scored:" + k))
                ]
            if result["issuances"]:
                runs = result["issuances"]["data"]["runs"]
                views = scores.group_history(
                    self.issuances, self.ledger, self.imports, grants, [r["id"] for r in runs]
                )
                result["scores"] = views
                result["metrics"] = [
                    evaluation.summarize([v["days"][i]["absolute_error"] for v in views])
                    for i in range(3)
                ]
        return result

    def history(self, run_id):
        status = self.read()
        group = status["issuances"]
        if not group or not any(r["id"] == run_id for r in group["data"]["runs"]):
            raise issuance.reject(404, "No such issued record in this authorized study")
        return self.issuances.read(run_id)


def install(router, experiment, model_study, checked_evaluation):
    work = Formal(experiment, model_study)

    @router.get("/formal-evaluation")
    def read(response: Response):
        return checked_evaluation(response, work.read)

    @router.post("/formal-evaluation")
    def act(request: Action, response: Response):
        return checked_evaluation(response, lambda: work.execute(request))

    @router.get("/formal-evaluation/runs/{run_id}")
    def history(run_id: issuance.RunId, response: Response):
        return checked_evaluation(response, lambda: work.history(run_id))
