"""Operator-controlled evaluation of a preregistered fishing rule on a sealed operation cohort."""

import hashlib
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, model_validator

from . import prediction_issuance as issuance
from .analysis_support import content_id, decode_controlled_json, read_regular_bytes
from .business_studies import BusinessLedger, Rule, StudyService, exposure, group
from .comparison_models import Identity
from .fishing_trips import TripDay
from .monthly_models import ClosedModel, Finite
from .prediction_asof import timestamp
from .prediction_baseline_admission import SourceTiming
from .prediction_custody import Authority, BatchGrant, Contact, Dates, Scope, Texts, document
from .prediction_evaluation import ExperimentStore
from .prediction_formal import Draft, Submission, source_import
from .prediction_readiness import inventory
from .synthetic_run_store import RunStore

DAY = timedelta(days=1)
METRIC = "paired_correct_fraction_difference/v1"
GEOMETRY = {"longitude": 124, "latitude": 30, "radius_km": 20}


class IndependentDay(TripDay):
    scope: Scope


class Criteria(ClosedModel):
    minimum_n: Annotated[int, Field(ge=1, le=64, strict=True)]
    minimum_coverage: Annotated[Finite, Field(gt=0, le=1)]
    minimum_accuracy: Annotated[Finite, Field(ge=0, le=1)]
    minimum_advantage_over_reference: Annotated[Finite, Field(ge=0, le=1)]


class PublicationContract(ClosedModel):
    batch_id: issuance.BatchId
    source: str = Field(min_length=1, max_length=256)
    required_permissions: Texts


class PublicationVersion(ClosedModel):
    grant: BatchGrant
    source_timing: list[SourceTiming] = Field(max_length=128)


class Protocol(ClosedModel):
    schema_version: Literal["ocean-independent-business/v1"]
    batch: issuance.BatchId
    scope: Scope
    development_registration: Identity
    history: BatchGrant
    publication_contract: PublicationContract
    outcome_grant: BatchGrant
    history_timing_mode: Literal["archive", "verified_as_of"]
    history_publication_evidence: list[SourceTiming]
    support_id: str = Field(min_length=1)
    support_definition_id: Identity
    rule: Rule
    criteria: Criteria
    method_version: Literal["last-supported-activity-at-utc-noon/v1"]
    metric: Literal["paired_correct_fraction_difference/v1"]
    lead_days: Literal[1, 2, 3]
    issue_dates: Dates
    publication_issues: Dates
    development_events: Texts
    independent_events: Texts
    contacts: list[Contact] = Field(min_length=1, max_length=128)
    contact_record: Identity
    isolation_record: Identity
    custody_record: Identity
    protocol_record: Identity
    permissions: Texts

    @model_validator(mode="after")
    def placements(self):
        grants = (self.history, self.outcome_grant)
        if any(
            x.scope != self.scope or x.revises or len(set(x.dates)) != len(x.dates) for x in grants
        ):
            raise ValueError("Grant scope or membership differs")
        if (
            len(
                {
                    self.history.batch_id,
                    self.outcome_grant.batch_id,
                    self.publication_contract.batch_id,
                }
            )
            != 3
            or len({g.sha256 for g in grants}) != 2
        ):
            raise ValueError(
                "Independent input, operation labels and subsequent input require distinct grants"
            )
        if (
            self.rule.definition.geometry.model_dump() != GEOMETRY
            or self.rule.definition.support_id != self.support_id
        ):
            raise ValueError("Registered rule differs from fixed-circle support")
        days = {d - i * DAY for d in self.issue_dates for i in (1, 2, 3)}
        if set(self.history.dates) != days or len(set(self.issue_dates)) != len(self.issue_dates):
            raise ValueError(
                "History must cover exactly the three complete UTC days for every issuance"
            )
        if set(self.outcome_grant.dates) != {d + self.lead_days * DAY for d in self.issue_dates}:
            raise ValueError("Sealed operation dates must exactly cover the planned evaluation")
        if (
            len(set(self.publication_issues)) != len(self.publication_issues)
            or min(self.publication_issues) - 3 * DAY <= max(self.issue_dates) + 3 * DAY
        ):
            raise ValueError(
                "Subsequent issuance support must follow the entire independent window"
            )
        if set(self.development_events) & set(self.independent_events):
            raise ValueError("A shared event crosses development and independent evaluation")
        if not {"local_compute", "owner_aggregate"} <= set(self.permissions):
            raise ValueError("Required operation evaluation permissions missing")
        if any(
            getattr(row, kind) != "none"
            for row in self.contacts
            for kind in ("viewed", "selected", "tuned", "compared")
        ):
            raise ValueError("Unresolved or positive prior contact")
        if len({r.participant for r in self.contacts}) != len(self.contacts):
            raise ValueError("Repeated participant contact attestation")
        retained = inventory()["register"]["windows"]
        for days in (self.issue_dates, self.publication_issues):
            if any(
                min(days) - 3 * DAY <= date.fromisoformat(w["last_target"])
                and max(days) + 3 * DAY >= date.fromisoformat(w["first_input"])
                for w in retained
            ):
                raise ValueError(
                    "Retained candidate window remains sealed; use a different granted cohort"
                )
        return self


def _require(ok, detail):
    if not ok:
        raise issuance.reject(409, detail)


def _scoped_signature(authority, purpose, role, body, scope):
    signed = authority.attestation(purpose, role, body)
    _require(
        signed["signer"].startswith("ISOLATED TEST ") == (scope == "isolated_provider_rehearsal"),
        "Signing principal and evaluation scope differ",
    )
    return signed


class IndependentOperations:
    def __init__(self, state, authority, registry=None):
        self.authority = authority
        if registry is None:
            from .config import settings

            registry = settings.owner_prediction_batch_registry_path
        self.registry = registry
        state = Path(state)
        self.ledger = ExperimentStore(state / "runs.sqlite3.independent-business")
        self.issuances = RunStore(
            state / "runs.sqlite3.independent-business-issuances",
            issuance=True,
            issuance_request_model=Draft,
        )
        self.imports = RunStore(state / "runs.sqlite3.batches", batch_import=True)
        self.development = StudyService(
            BusinessLedger(state / "runs.sqlite3.business-studies"), self.issuances, registry
        )

    def manifest(self):
        p = Protocol.model_validate(document(self.authority.folder, "business-protocol.json"))
        sid = content_id(p.model_dump(mode="json"))
        signatures = {}
        for role in ("group", "custodian"):
            signatures[role] = _scoped_signature(
                self.authority, "business-" + role, role, {"study_id": sid}, p.scope
            )
        if p.scope == "authorized_independent":
            with self.development.store.connection() as db:
                self.development.read_reg(db, p.development_registration)

        for key in ("contact_record", "isolation_record", "custody_record", "protocol_record"):
            data = read_regular_bytes(self.authority.folder / ("business-" + key + ".txt"), 262144)
            _require(
                bool(data.strip())
                and "sha256:" + hashlib.sha256(data).hexdigest() == getattr(p, key),
                "Missing or changed business evidence: " + key,
            )
        return p, sid, signatures

    def register(self):
        p, sid, signatures = self.manifest()
        with self.development.store.connection() as db:
            _, dev = self.development.read_reg(db, p.development_registration)
            previously_opened = {
                x[0]
                for x in db.execute(
                    "SELECT DISTINCT date FROM outcomes WHERE exposure=?", (exposure(dev),)
                )
            }
            _require(
                not previously_opened.intersection(d.isoformat() for d in p.outcome_grant.dates),
                "This operation population already has a disclosed development outcome on an independent date",
            )
        _require(
            (dev.scope == "synthetic_development") == (p.scope == "isolated_provider_rehearsal"),
            "Development and independent scopes differ",
        )
        _require(
            p.rule in dev.rules
            and p.method_version == dev.method_version
            and p.lead_days in dev.lead_days,
            "Business rule, lead or prediction method differs from the registered development protocol",
        )
        _require(
            max(dev.issue_dates) + 3 * DAY < min(p.issue_dates) - 3 * DAY,
            "Independent support intersects the development history or target window",
        )
        with self.ledger.connection(write=True) as db:
            return self.ledger.save(
                db,
                "protocol",
                {
                    "study_id": sid,
                    "development_registration": p.development_registration,
                    "signatures": signatures,
                },
            )

    def _registered(self, db, pid):
        registered = self.ledger.get(db, "protocol")
        _require(
            registered and registered["data"]["study_id"] == pid,
            "Register this protocol before proceeding",
        )
        return registered

    def _future_version(self, p, study):
        version = PublicationVersion.model_validate(
            document(self.authority.folder, "business-input-version.json")
        )
        g = version.grant
        expected = {d - n * DAY for d in p.publication_issues for n in (1, 2, 3)}
        _require(
            g.scope == p.scope
            and not g.revises
            and g.batch_id == p.publication_contract.batch_id
            and set(g.dates) == expected
            and len(g.dates) == len(expected)
            and g.sha256 not in (p.history.sha256, p.outcome_grant.sha256),
            "Subsequent source grant differs from protocol",
        )
        body = {
            "study_id": study["data"]["study_id"],
            "assessment_id": study["id"],
            "input_grant_id": content_id(version.model_dump(mode="json")),
        }
        for role in ("group", "custodian"):
            signature = _scoped_signature(
                self.authority, "business-input-" + role, role, body, p.scope
            )
            _require(
                timestamp(signature["signed_at"]) >= timestamp(study["saved_at"]),
                "Input version approved before assessment",
            )
        return version

    def forecast(self, *, subsequent=False):
        p, sid, _ = self.manifest()
        stage = "subsequent" if subsequent else "cohort"
        grant = p.history
        timing_evidence = p.history_publication_evidence
        issues = p.publication_issues if subsequent else p.issue_dates
        mode = (
            "synthetic_replay"
            if p.scope == "isolated_provider_rehearsal"
            else (
                "verified_as_of"
                if p.history_timing_mode == "verified_as_of"
                else "retrospective_development_replay"
            )
        )
        with self.ledger.connection(write=True) as db:
            self._registered(db, sid)
            if subsequent:
                study = self.ledger.get(db, "assessment")
                _require(
                    study and study["data"]["passed"],
                    "Successful independent evaluation required before subsequent issue",
                )
                future = self._future_version(p, study)
                grant = future.grant
                timing_evidence = future.source_timing
                old = self.ledger.get(db, stage)
                if old:
                    _require(
                        old["data"]["grant"] == grant.model_dump(mode="json"),
                        "Subsequent grant differs from issued cohort",
                    )
                    return old
                if p.scope == "authorized_independent" and mode == "verified_as_of":
                    current = datetime.now(UTC)
                    _require(
                        all(d == current.date() and current.hour >= 12 for d in issues),
                        "Prospective publication requires today's actual post-cutoff issue; use one same-day cohort",
                    )
            else:
                old = self.ledger.get(db, stage)
                if old:
                    _require(
                        old["data"]["study_id"] == sid
                        and old["data"]["grant"] == grant.model_dump(mode="json"),
                        "Independent grant differs from issued cohort",
                    )
                    return old
            files = {
                grant.batch_id: (
                    grant,
                    self.authority.folder / "sealed" / (grant.batch_id + ".json"),
                )
            }
            # The existing #179 and #180 pipeline validates shared support, windows and source clocks.
            effective = p.model_copy(
                update={"history": grant, "history_publication_evidence": timing_evidence}
            )
            history = source_import(self.imports, files, grant, effective, mode)
            _require(history["geometry"] == GEOMETRY, "History geometry differs")
            if subsequent:
                _require(
                    history["source"] == p.publication_contract.source
                    and set(p.publication_contract.required_permissions)
                    <= set(history["permissions"]),
                    "Subsequent provider source/permissions differ from the preregistered contract",
                )
                if p.scope == "authorized_independent" and mode == "verified_as_of":
                    _require(
                        all(
                            timestamp(history["received_at"]) <= timestamp(str(d) + "T12:00:00Z")
                            for d in issues
                        ),
                        "Subsequent input batch received after issue cutoff",
                    )
            members = []
            unissued = []
            for issue_day in sorted(issues):
                draft = Draft(batch_id=grant.batch_id, issue_date=issue_day)
                opts = issuance.options(self.imports, files, draft)
                as_of = opts["as_of"]
                # A valid input preview with no usable activity is a calendar
                # outcome. Import, validation and submission errors still abort.
                if not subsequent and issuance.baseline_values(as_of)["B0"] is None:
                    unissued.append(
                        {
                            "issue_date": issue_day.isoformat(),
                            "cutoff": as_of["cutoff"],
                            "target_date": (issue_day + p.lead_days * DAY).isoformat(),
                            "lead_days": p.lead_days,
                            "input_sha256": opts["input_sha256"],
                            "selected_inputs_sha256": as_of["selected_inputs_sha256"],
                            "reason": "insufficient_supported_activity",
                            "missing_activity_days": as_of["missing_activity_days"],
                        }
                    )
                    continue
                sub = Submission(
                    **draft.model_dump(),
                    input_sha256=opts["input_sha256"],
                    intent_id=content_id([sid, stage, issue_day.isoformat()])[7:39],
                )
                record = issuance.submit(self.imports, self.issuances, files, sub, draft=draft)
                signed = record["result"]
                pred = signed["prediction"]
                _require(
                    content_id(pred) == signed["prediction_sha256"],
                    "Original issued prediction digest differs",
                )
                members.append(
                    {
                        "id": record["id"],
                        "record_id": record["record_id"],
                        "prediction_sha256": signed["prediction_sha256"],
                        "issued_at": pred["issued_at"],
                        "actual_issued_at": record["finished_at"],
                        "cutoff": pred["as_of"]["cutoff"],
                        "input_sha256": pred["input_sha256"],
                        "selected_inputs_sha256": pred["as_of"]["selected_inputs_sha256"],
                        "latest_activity_date": pred["as_of"]["latest_activity_date"],
                        "days": [dict(d, method="B0") for d in pred["days"]],
                    }
                )
            return self.ledger.save(
                db,
                stage,
                {
                    "study_id": sid,
                    "members": members,
                    "unissued": unissued,
                    "source": history["source"],
                    "grant": grant.model_dump(mode="json"),
                    "version": history["version"],
                    "license": history["license"],
                    "permissions": history["permissions"],
                },
            )

    def _release(self, p, sid, cohort):
        body = {
            "study_id": sid,
            "cohort_id": cohort["id"],
            "outcome_sha256": "sha256:" + p.outcome_grant.sha256,
        }
        _require(
            bool(cohort["data"]["members"]),
            "No saved independent issuance permits disclosure",
        )
        signed = _scoped_signature(self.authority, "business-reveal", "custodian", body, p.scope)
        _require(
            timestamp(signed["signed_at"]) >= timestamp(cohort["saved_at"]),
            "Custodian authorization predates the saved issuance cohort",
        )
        return signed

    def evaluate(self):
        p, sid, _ = self.manifest()
        with self.ledger.connection(write=True) as db:
            self._registered(db, sid)
            cohort = self.ledger.get(db, "cohort")
            _require(cohort, "Save the complete independent cohort before authorization")
            release = self._release(p, sid, cohort)
            prior = self.ledger.get(db, "assessment")
            if prior:
                _require(
                    prior["data"]["validation_release_id"] == release["id"],
                    "Disclosure authorization changed",
                )
                return prior
            grant = p.outcome_grant
            # First opening of sealed operation bytes occurs strictly after verification above.
            raw = read_regular_bytes(
                self.authority.folder / "sealed" / (grant.batch_id + ".json"), 1_048_576
            )
            _require(
                hashlib.sha256(raw).hexdigest() == grant.sha256,
                "Sealed operation batch digest differs",
            )
            docs = decode_controlled_json(raw)
            latest = {}
            for entry in docs:
                d = IndependentDay.model_validate(entry)
                key = d.date.isoformat()
                _require(
                    d.scope == p.scope
                    and d.operation_type == p.rule.definition.operation_type
                    and d.geometry.model_dump() == GEOMETRY
                    and d.support_id == p.support_id
                    and key not in latest
                    and set(p.permissions) <= set(d.permissions)
                    and timestamp(d.available_at) <= datetime.now(UTC),
                    "Unmatched or unauthorized operation record",
                )
                latest[key] = {
                    "id": content_id(d.model_dump(mode="json")),
                    "version": d.version,
                    "day": d,
                }
            _require(
                set(latest) == {str(d) for d in grant.dates},
                "Outcome membership differs from sealed grant",
            )
            g = group(sid, p, p.rule, p.lead_days, cohort["data"]["members"], latest)
            unissued = cohort["data"].get("unissued", [])
            g["unissued_count"] = len(unissued)
            g["planned_coverage"] = g["evaluable"] / len(p.issue_dates)

            def accuracy(counts):
                return (
                    (counts["recommend_met"] + counts["no_recommend_missed"]) / g["evaluable"]
                    if g["evaluable"]
                    else None
                )

            score, ref = accuracy(g["counts"]), accuracy(g["reference_counts"])
            advantage = score - ref if score is not None else None
            metrics = {
                "minimum_n": g["evaluable"],
                "minimum_coverage": g["coverage"],
                "minimum_accuracy": score,
                "minimum_advantage_over_reference": advantage,
            }
            criteria = p.criteria.model_dump()
            checks = {k: v is not None and v >= criteria[k] for k, v in metrics.items()}
            return self.ledger.save(
                db,
                "assessment",
                {
                    "study_id": sid,
                    "batch": p.batch,
                    "scope": p.scope,
                    "criteria": criteria,
                    "checks": checks,
                    "metrics": metrics,
                    "passed": all(checks.values()),
                    "lead_days": p.lead_days,
                    "rule": p.rule.model_dump(mode="json"),
                    "rule_id": g["rule_id"],
                    "support_id": p.support_id,
                    "geometry": GEOMETRY,
                    "operation_type": p.rule.definition.operation_type,
                    "method_version": p.method_version,
                    "input_version": cohort["data"]["version"],
                    "assessment_end": str(max(grant.dates)),
                    "group": g,
                    "unissued": unissued,
                    "cohort_id": cohort["id"],
                    "validation_release_id": release["id"],
                    "permissions": sorted(
                        set(p.permissions).intersection(cohort["data"]["permissions"])
                    ),
                    "timing_mode": "synthetic_replay"
                    if p.scope == "isolated_provider_rehearsal"
                    else (
                        "verified_as_of"
                        if p.history_timing_mode == "verified_as_of"
                        else "retrospective_development_replay"
                    ),
                    "public_input_contract": p.publication_contract.model_dump(mode="json"),
                },
            )


def read_assessment(state: Path, authority: Authority, assessment_id: str):
    service = IndependentOperations(state, authority)
    p, sid, _ = service.manifest()
    with service.ledger.connection() as db:
        stage = service.ledger.get(db, "assessment")
        cohort = service.ledger.get(db, "cohort")
        follow = service.ledger.get(db, "subsequent")
        _require(
            stage and stage["id"] == assessment_id and stage["data"]["study_id"] == sid and cohort,
            "Independent assessment identity differs",
        )
        _require(
            service._release(p, sid, cohort)["id"] == stage["data"]["validation_release_id"],
            "Independent release attestation changed",
        )
        source = []
        members = []
        if follow:
            _require(follow["data"]["study_id"] == sid, "Subsequent study differs")
            members = follow["data"]["members"]
            version = service._future_version(p, stage)
            _require(
                follow["data"]["grant"] == version.grant.model_dump(mode="json"),
                "Approved subsequent grant changed",
            )
            source = [
                {
                    "batch_id": version.grant.batch_id,
                    "batch_sha256": "sha256:" + version.grant.sha256,
                    **{k: follow["data"][k] for k in ("source", "version", "permissions")},
                    "method_version": p.method_version,
                    "geometry": GEOMETRY,
                    "support_id": p.support_id,
                    "operation_type": p.rule.definition.operation_type,
                    "evidence_kind": p.scope,
                    "input_mode": stage["data"]["timing_mode"],
                    "license": follow["data"]["license"],
                }
            ]
        return {
            **stage["data"],
            "id": stage["id"],
            "evaluated_at": stage["saved_at"],
            "publication_inputs": source,
            "publication_members": members,
        }
