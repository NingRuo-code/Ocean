"""Pre-registered decision rules evaluated against later, observed operations.

Only references to immutable #189 owner issuances are accepted. A separate owner
ledger holds frozen rules, issuance projections, and append-only versions of
operation logs. It never opens the activity score ledger for writing.
"""

import json
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal

from fastapi import HTTPException, Query, Response
from pydantic import Field, model_validator

from .analysis_support import content_id
from .comparison_models import Identity
from .fishing_outcomes import Definition, Text
from .fishing_trips import TripDay, aggregate_day
from .monthly_models import ClosedModel, Finite
from .prediction_asof import timestamp
from .prediction_issuance import METHOD, BatchId, RunId, registered, reject
from .synthetic_run_store import RunStore, RunStoreError

PROTOCOL = "ocean-preregistered-operation-evaluation/v1"
COUNTS = ("recommend_met", "recommend_missed", "no_recommend_met", "no_recommend_missed")


class Rule(ClosedModel):
    definition: Definition
    trigger: Finite
    reference_trigger: Finite
    trigger_source: Text
    reference_source: Text

    @model_validator(mode="after")
    def approved_definition(self):
        d = self.definition
        if (
            d.approval != "approved"
            or not all((d.approved_by, d.approval_ref, d.threshold_source))
            or d.threshold is None
        ):
            raise ValueError(
                "An approved outcome definition, unit and threshold source are required"
            )
        if d.metric == "cpue":
            if d.unit != "kg/fishing-hour" or d.cost_categories:
                raise ValueError("CPUE requires kg per logged fishing hour and no cost categories")
        elif (
            d.unit != "CNY/operation-group-day"
            or not d.cost_categories
            or len(set(d.cost_categories)) != len(d.cost_categories)
        ):
            raise ValueError(
                "Net return requires CNY per operation group UTC day and named distinct costs"
            )
        return self


class Registration(ClosedModel):
    batch: BatchId
    scope: Literal["synthetic_development", "authorized_development"]
    input_batch_id: BatchId
    input_batch_sha256: Identity
    method_version: Text
    freeze_id: Identity | None = None
    issue_dates: list[date] = Field(min_length=1, max_length=31)
    lead_days: list[Literal[1, 2, 3]] = Field(min_length=1, max_length=3)
    rules: list[Rule] = Field(min_length=1, max_length=2)

    @model_validator(mode="after")
    def fixed_cohort(self):
        if len(set(self.issue_dates)) != len(self.issue_dates) or len(set(self.lead_days)) != len(
            self.lead_days
        ):
            raise ValueError("Duplicate issue dates or leads")
        if any(
            d.year != 2024 or d.month != 8 or (d + timedelta(days=max(self.lead_days))).month != 8
            for d in self.issue_dates
        ):
            raise ValueError("Only August 2024 development issues and targets are eligible here")
        ds = [r.definition for r in self.rules]
        if len({d.metric for d in ds}) != len(ds):
            raise ValueError("Use one registered version per business metric")
        if any(
            (d.geometry, d.operation_type, d.support_id)
            != (ds[0].geometry, ds[0].operation_type, ds[0].support_id)
            for d in ds
        ):
            raise ValueError("All rules must apply to the same support and operation type")
        if ds[0].geometry.model_dump() != {"longitude": 124, "latitude": 30, "radius_km": 20}:
            raise ValueError("Use the registered fixed circle")
        if self.method_version != METHOD and not self.freeze_id:
            raise ValueError("A frozen candidate forecast requires the frozen experiment ID")
        return self


class Bind(ClosedModel):
    issuance_ids: list[RunId] = Field(min_length=1, max_length=31)


class Revision(ClosedModel):
    day: TripDay
    previous_id: Identity | None = None


class Delivery(ClosedModel):
    days: list[Revision] = Field(min_length=1, max_length=31)


class BusinessLedger(RunStore):
    initialization_sql = (
        "CREATE TABLE studies(id TEXT PRIMARY KEY, batch TEXT UNIQUE NOT NULL, grant_key TEXT NOT NULL, registered TEXT NOT NULL, payload TEXT NOT NULL)",
        "CREATE TABLE cohorts(study TEXT PRIMARY KEY, digest TEXT NOT NULL, bound TEXT NOT NULL, payload TEXT NOT NULL)",
        "CREATE TABLE outcomes(id TEXT PRIMARY KEY, exposure TEXT NOT NULL, support TEXT NOT NULL, date TEXT NOT NULL, version TEXT NOT NULL, previous TEXT, received TEXT NOT NULL, payload TEXT NOT NULL, UNIQUE(support,date,version))",
    )

    def __init__(self, path):
        super().__init__(path)
        self.application_id = 0x4F425556


def now():
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def checked(identity, raw):
    value = json.loads(raw)
    if content_id(value) != identity:
        raise RunStoreError("unavailable")
    return value


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def target_dates(reg):
    return {str(day + timedelta(days=lead)) for day in reg.issue_dates for lead in reg.lead_days}


def exposure(reg):
    # Outcome exposure belongs to the observed population, not a freely named study,
    # rule or provider revision. Those names must not unlock post-reveal registration.
    d = reg.rules[0].definition
    return content_id([reg.scope, d.geometry.model_dump(), d.operation_type])


def support(reg):
    return content_id([exposure(reg), reg.rules[0].definition.support_id])


def grant_key(reg, spec):
    return content_id(
        [reg.input_batch_id, reg.input_batch_sha256, spec.scope, spec.authorization_ref]
    )


def require_sealed(db, reg):
    dates = target_dates(reg)
    prior = db.execute("SELECT DISTINCT date FROM outcomes WHERE exposure=?", (exposure(reg),))
    if any(day in dates for (day,) in prior):
        raise reject(
            409,
            "These operation outcomes were already disclosed; this cohort cannot be preregistered or rebound",
        )


def category(recommend, met):
    return ("recommend_" if recommend else "no_recommend_") + ("met" if met else "missed")


def group(study_id, reg, rule, lead, bound, latest):
    rule_id = content_id([PROTOCOL, study_id, rule.model_dump(mode="json")])
    counts = dict.fromkeys(COUNTS, 0)
    reference = counts.copy()
    exclusions = Counter()
    rows = []
    for issue in bound:
        forecast = next(d for d in issue["days"] if d["lead_days"] == lead)
        predicted = forecast["intensity"]
        target = forecast["target_date"]
        version = latest.get(target)
        outcome = aggregate_day(rule.definition, version["day"]) if version else None
        reasons = ["outcome_not_received"] if outcome is None else outcome["issues"]
        recommend = predicted >= rule.trigger
        ref_recommend = predicted >= rule.reference_trigger
        reached = outcome["meets_business_threshold"] if outcome else None
        actual = expected = None
        if reached is None:
            exclusions.update(set(reasons))
        else:
            actual, expected = category(recommend, reached), category(ref_recommend, reached)
            counts[actual] += 1
            reference[expected] += 1
        rows.append(
            {
                "rule_id": rule_id,
                "rule_version": rule.definition.version,
                "issuance_id": issue["id"],
                "record_id": issue["record_id"],
                "prediction_sha256": issue["prediction_sha256"],
                "issued_at": issue["issued_at"],
                "input_cutoff": issue["cutoff"],
                "lead_days": lead,
                "target_date": target,
                "method": forecast["method"],
                "prediction": predicted,
                "recommend": recommend,
                "reference_recommend": ref_recommend,
                "outcome_id": version["id"] if version else None,
                "outcome_version": version["version"] if version else None,
                "observed_outcome": outcome["observed_outcome"] if outcome else None,
                "outcome": outcome,
                "met": reached,
                "category": actual,
                "reference_category": expected,
                "issues": reasons,
            }
        )
    evaluable = sum(counts.values())

    def fractions(c):
        return {k: ratio(n, evaluable) for k, n in c.items()}

    return {
        "batch": reg.batch,
        "metric": rule.definition.metric,
        "unit": rule.definition.unit,
        "prediction_unit": "h/(km²·d)",
        "trigger_operator": ">=",
        "outcome_operator": ">=",
        "rule_version": rule.definition.version,
        "rule_id": rule_id,
        "lead_days": lead,
        "planned": len(reg.issue_dates),
        "issued": len(rows),
        "evaluable": evaluable,
        "excluded": len(rows) - evaluable,
        "coverage": ratio(evaluable, len(rows)),
        "coverage_denominator": "issued",
        "counts": counts,
        "reference_counts": reference,
        "fractions": fractions(counts),
        "reference_fractions": fractions(reference),
        "fraction_denominator": "evaluable",
        "exclusions": dict(exclusions),
        "rows": rows,
    }


class StudyService:
    def __init__(self, ledger, issuances, registry):
        self.store = ledger
        self.issuances = issuances
        self.registry = registry

    def register(self, reg):
        data = reg.model_dump(mode="json")
        identity = content_id(data)
        spec, _ = registered(self.registry, reg.input_batch_id)
        role = (
            "synthetic_development"
            if spec.scope == "synthetic_development"
            else "authorized_development"
        )
        if (
            role != reg.scope
            or "sha256:" + spec.sha256 != reg.input_batch_sha256
            or reg.input_batch_id.startswith("target-")
        ):
            raise reject(
                422,
                "Declared forecast source, scope or batch revision differs from approved development registration",
            )
        with self.store.connection(write=True) as db:
            row = db.execute("SELECT id FROM studies WHERE batch=?", (reg.batch,)).fetchone()
            if row is not None:
                if row[0] != identity:
                    raise reject(409, "This batch already has an immutable rule registration")
            else:
                require_sealed(db, reg)
                db.execute(
                    "INSERT INTO studies VALUES(?,?,?,?,?)",
                    (identity, reg.batch, grant_key(reg, spec), now(), json.dumps(data)),
                )
            return self.view(db, identity)

    def read_reg(self, db, identity, *, current_revision=False):
        row = (
            db.execute(
                "SELECT registered,payload,grant_key FROM studies WHERE id=?", (identity,)
            ).fetchone()
            if db
            else None
        )
        if not row:
            raise reject(404, "Unknown registered business study")
        reg = Registration.model_validate(checked(identity, row[1]))
        spec, _ = registered(self.registry, reg.input_batch_id)
        # Follow #179 historical display grants. For new work, also require the
        # registered file version to remain the one named before disclosure.
        if grant_key(reg, spec) != row[2]:
            raise reject(403, "Original forecast display grant is no longer active")
        if current_revision and reg.input_batch_sha256 != "sha256:" + spec.sha256:
            raise reject(409, "Currently authorized forecast version differs from preregistration")
        return row[0], reg

    def bind(self, identity, body):
        with self.store.connection(write=True) as db:
            _, reg = self.read_reg(db, identity, current_revision=True)
            if len(set(body.issuance_ids)) != len(reg.issue_dates) or len(body.issuance_ids) != len(
                reg.issue_dates
            ):
                raise reject(
                    422, "Exactly one saved issuance per registered issue date is required"
                )
            old = db.execute(
                "SELECT digest,payload FROM cohorts WHERE study=?", (identity,)
            ).fetchone()
            if old:
                if sorted(row["id"] for row in checked(*old)) != sorted(body.issuance_ids):
                    raise reject(409, "Cohort already frozen to other issuances")
                return self.view(db, identity)
            require_sealed(db, reg)
            definition = reg.rules[0].definition
            members = []
            for run_id in body.issuance_ids:
                record = self.issuances.read(run_id)
                signed = record["result"]
                p = signed["prediction"]
                frozen = p.get("freeze") or {}
                if (
                    p["evidence_kind"] != reg.scope
                    or p["batch_id"] != reg.input_batch_id
                    or p["batch_sha256"] != reg.input_batch_sha256
                    or p["method_version"] != reg.method_version
                    or frozen.get("freeze_id") != reg.freeze_id
                    or p["geometry"] != definition.geometry.model_dump()
                    or p["support_id"] != definition.support_id
                    or content_id(p) != signed["prediction_sha256"]
                ):
                    raise reject(
                        409,
                        "Issued source, method, geometry, support, integrity or freeze differs from the preregistration",
                    )
                methods = frozen.get("methods", ["B0"] * 3)
                members.append(
                    {
                        "id": run_id,
                        "record_id": record["record_id"],
                        "prediction_sha256": signed["prediction_sha256"],
                        "input_sha256": p["input_sha256"],
                        "issue_date": p["issue_date"],
                        "issued_at": p["issued_at"],
                        "cutoff": p["as_of"]["cutoff"],
                        "method_version": p["method_version"],
                        "input_mode": p["input_mode"],
                        "version": p["version"],
                        "source": p["source"],
                        "freeze_id": reg.freeze_id,
                        "days": [dict(d, method=methods[d["lead_days"] - 1]) for d in p["days"]],
                    }
                )
            if sorted(m["issue_date"] for m in members) != sorted(map(str, reg.issue_dates)):
                raise reject(
                    422, "Saved forecast issue dates do not match the preregistered cohort"
                )
            members.sort(key=lambda m: m["issue_date"])
            db.execute(
                "INSERT INTO cohorts VALUES(?,?,?,?)",
                (identity, content_id(members), now(), json.dumps(members)),
            )
            return self.view(db, identity)

    def ingest(self, identity, delivery):
        with self.store.connection(write=True) as db:
            _, reg = self.read_reg(db, identity, current_revision=True)
            if not db.execute("SELECT 1 FROM cohorts WHERE study=?", (identity,)).fetchone():
                raise reject(409, "Bind saved issuances before the first outcome is revealed")
            d = reg.rules[0].definition
            dates = target_dates(reg)
            key = support(reg)
            if len({r.day.date for r in delivery.days}) != len(delivery.days):
                raise reject(422, "Supply only one daily revision per target per delivery")
            for rev in delivery.days:
                day = rev.day
                iso = str(day.date)
                if (
                    iso not in dates
                    or day.scope != reg.scope
                    or day.operation_type != d.operation_type
                    or day.support_id != d.support_id
                    or day.geometry != d.geometry
                ):
                    raise reject(
                        422,
                        "Outcome scope, UTC target date, operation type or effective support differs",
                    )
                payload = {"day": day.model_dump(mode="json"), "previous_id": rev.previous_id}
                uid = content_id(payload)
                prior = db.execute(
                    "SELECT id FROM outcomes WHERE support=? AND date=? AND version=?",
                    (key, iso, day.version),
                ).fetchone()
                if prior:
                    if uid != prior[0]:
                        raise reject(
                            409, "Different content or predecessor for an existing daily version"
                        )
                    continue
                last = db.execute(
                    "SELECT id,payload FROM outcomes WHERE support=? AND date=? ORDER BY rowid DESC LIMIT 1",
                    (key, iso),
                ).fetchone()
                if rev.previous_id != (last[0] if last else None):
                    raise reject(409, "Daily revision must name the current outcome ID")
                if last:
                    prev = checked(*last)["day"]
                    if prev["source"] != day.source or timestamp(day.available_at) < timestamp(
                        prev["available_at"]
                    ):
                        raise reject(409, "Revision source changed or release time goes backwards")
                if timestamp(day.available_at) > datetime.now(UTC):
                    raise reject(422, "Outcome is not available yet")
                db.execute(
                    "INSERT INTO outcomes VALUES(?,?,?,?,?,?,?,?)",
                    (
                        uid,
                        exposure(reg),
                        key,
                        iso,
                        day.version,
                        rev.previous_id,
                        now(),
                        json.dumps(payload),
                    ),
                )
            return self.view(db, identity)

    def view(self, db, identity, through=None):
        registered_at, reg = self.read_reg(db, identity)
        cohort = db.execute(
            "SELECT digest,payload,bound FROM cohorts WHERE study=?", (identity,)
        ).fetchone()
        bound = checked(cohort[0], cohort[1]) if cohort else []
        versions, latest = [], {}
        if through and not cohort:
            raise reject(404, "No outcomes in this cohort")
        if cohort:
            dates = target_dates(reg)
            for uid, iso, version, prior, recv, raw in db.execute(
                "SELECT id,date,version,previous,received,payload FROM outcomes WHERE support=? ORDER BY rowid",
                (support(reg),),
            ):
                if iso not in dates:
                    continue
                payload = checked(uid, raw)
                day = TripDay.model_validate(payload["day"])
                if day.support_id != reg.rules[0].definition.support_id:
                    continue
                if (
                    str(day.date) != iso
                    or day.version != version
                    or payload["previous_id"] != prior
                ):
                    raise RunStoreError("unavailable")
                item = {
                    "id": uid,
                    "date": iso,
                    "version": version,
                    "previous_id": prior,
                    "received_at": recv,
                    "source": day.source,
                    "available_at": day.available_at,
                    "license": day.license,
                    "permissions": day.permissions,
                    "authorization_ref": day.authorization_ref,
                    "alignment_ref": day.alignment_ref,
                    "support_id": day.support_id,
                }
                versions.append(item)
                latest[iso] = {**item, "day": day}
                if through == uid:
                    break
            else:
                if through:
                    raise reject(404, "Requested outcome version does not belong to this cohort")
        groups = [
            group(identity, reg, rule, lead, bound, latest)
            for rule in reg.rules
            for lead in reg.lead_days
        ]
        return {
            "id": identity,
            "registered_at": registered_at,
            "registration": reg.model_dump(mode="json"),
            "bound_at": cohort[2] if cohort else None,
            "cohort_id": cohort[0] if cohort else None,
            "bindings": bound,
            "versions": versions,
            "groups": groups,
            "protocol": PROTOCOL,
            "evaluation_scope": "observed_operations_only",
            "independent_validation": False,
            "timing": "synthetic_replay"
            if reg.scope == "synthetic_development"
            else "retrospective_development_evaluation",
        }

    def catalog(self):
        with self.store.connection() as db:
            rows = (
                db.execute("SELECT id,batch,registered FROM studies ORDER BY rowid DESC")
                if db
                else []
            )
            studies = []
            for identity, batch, stamp in rows:
                try:
                    self.read_reg(db, identity)
                except HTTPException as error:
                    if error.status_code in (403, 404):
                        continue
                    raise
                studies.append({"id": identity, "batch": batch, "registered_at": stamp})
            return {"studies": studies}


def install(router, path, issuances, registry, guarded):
    service = StudyService(BusinessLedger(path), issuances, registry)

    def call(response, work):
        response.headers["Cache-Control"] = "no-store"
        return guarded(work)

    @router.get("/business-studies")
    def catalog(response: Response):
        return call(response, service.catalog)

    @router.post("/business-studies")
    def register(body: Registration, response: Response):
        return call(response, lambda: service.register(body))

    @router.post("/business-studies/{identity}/bind")
    def bind(identity: Identity, body: Bind, response: Response):
        return call(response, lambda: service.bind(identity, body))

    @router.post("/business-studies/{identity}/outcomes")
    def ingest(identity: Identity, body: Delivery, response: Response):
        return call(response, lambda: service.ingest(identity, body))

    @router.get("/business-studies/{identity}")
    def read(
        identity: Identity, response: Response, through: Annotated[Identity | None, Query()] = None
    ):
        def load():
            with service.store.connection() as db:
                return service.view(db, identity, through)

        return call(response, load)
