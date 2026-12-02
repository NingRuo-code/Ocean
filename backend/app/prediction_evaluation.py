"""Registered synthetic calendar experiment, using the same owner imports, issuances and scores."""

import hashlib
import json
import platform
import sqlite3
from datetime import UTC, date, datetime, timedelta
from importlib.metadata import version
from pathlib import Path
from statistics import fmean
from typing import Literal

from fastapi import HTTPException

from . import prediction_issuance as issuance
from . import prediction_scores as scoring
from .analysis_support import content_id
from .comparison_models import Identity
from .monthly_models import ClosedModel
from .prediction_asof import select_inputs, timestamp
from .prediction_baseline_admission import authorize, development_register, verify_publication_evidence
from .prediction_readiness import inventory
from .prediction_run_windows import declared_versions, window_counts
from .synthetic_run_store import RunStore, RunStoreError

DEV = "evaluation-development"
HISTORY = "evaluation-history"
TARGETS = ("target-evaluation-later", "target-evaluation-earlier", "target-evaluation-revised")
SUPPORT = "evaluation-circle20-test/v1"
DAY = timedelta(days=1)
PARTITION = {
    "evidence": "authored-CC0-calendar/roles-v1",
    "scope": "synthetic_temporal_holdout",
    "geometry": {"longitude": 124, "latitude": 30, "radius_km": 20},
    "support_id": SUPPORT,
    "contact": "authored_fixture_only",
    "custodian": "local-sealed-target-import/v1",
    "train": {"issues": ["2024-08-04"], "events": ["train-a"], "cutoff": "2024-08-08T12:00:00Z"},
    "validation": {
        "issues": ["2024-08-12", "2024-08-13", "2024-08-14"],
        "events": ["validation-b"],
        "cutoff": "2024-08-18T12:00:00Z",
    },
    "test": {"issues": ["2024-08-23", "2024-08-24", "2024-08-25"], "events": ["test-c"]},
}


class Action(ClosedModel):
    action: Literal["import", "baseline", "freeze", "issue", "reveal"]
    expected_id: Identity | None = None
    target_batch: (
        Literal["target-evaluation-later", "target-evaluation-earlier", "target-evaluation-revised"]
        | None
    ) = None


class DevelopmentExecution(ClosedModel):
    expected_id: Identity


def utc_now():
    return datetime.now(UTC).isoformat()


class ExperimentStore(RunStore):
    initialization_sql = (
        "CREATE TABLE stages(stage TEXT PRIMARY KEY, digest TEXT NOT NULL, payload TEXT NOT NULL, saved_at TEXT NOT NULL)",
    )

    def __init__(self, path):
        super().__init__(path)
        self.application_id = 0x4F504558

    @staticmethod
    def get(db, stage):
        row = (
            db.execute(
                "SELECT digest,payload,saved_at FROM stages WHERE stage=?", (stage,)
            ).fetchone()
            if db is not None
            else None
        )
        if not row:
            return None
        value = json.loads(row[1])
        if content_id(value) != row[0]:
            raise RunStoreError("unavailable")
        return {"id": row[0], "saved_at": row[2], "data": value}

    @staticmethod
    def save(db, stage, value):
        existing = ExperimentStore.get(db, stage)
        identity = content_id(value)
        if existing and existing["id"] != identity:
            raise issuance.reject(
                409, "Evidence or configuration changed; start a new isolated experiment"
            )
        if not existing:
            db.execute(
                "INSERT INTO stages VALUES (?,?,?,?)",
                (stage, identity, json.dumps(value, allow_nan=False), utc_now()),
            )
        return ExperimentStore.get(db, stage)


def members(partition, support=SUPPORT):
    if (
        not partition.get("evidence")
        or partition.get("contact") != "authored_fixture_only"
        or not partition.get("custodian")
        or partition.get("support_id") != support
    ):
        raise issuance.reject(422, "Missing partition, contact, support or custody evidence")
    previous_end = None
    previous_cutoff = None
    used_events = set()
    result = {}
    for role in ("train", "validation", "test"):
        group = partition.get(role, {})
        issues = [date.fromisoformat(s) for s in group.get("issues", [])]
        events = set(group.get("events") or [])
        if not issues or len(issues) != len(set(issues)) or not events or events & used_events:
            raise issuance.reject(
                422, "Empty/duplicate membership or shared event across partitions"
            )
        first = min(issues) - 3 * DAY
        last = max(issues) + 3 * DAY
        if previous_end is not None and first <= previous_end:
            raise issuance.reject(422, "Input-to-target support overlaps another partition")
        if previous_cutoff and previous_cutoff >= timestamp(str(first) + "T00:00:00Z"):
            raise issuance.reject(422, "Development label cutoff overlaps the next partition")
        if role != "test":
            if not group.get("cutoff") or timestamp(group["cutoff"]) < timestamp(
                str(last + DAY) + "T00:00:00Z"
            ):
                raise issuance.reject(422, "Missing or premature development target cutoff")
            previous_cutoff = timestamp(group["cutoff"])
        used_events |= events
        previous_end = last
        result[role] = {
            "issues": group["issues"],
            "first_input": str(first),
            "last_target": str(last),
            "events": sorted(events),
        }
    return result


def imported(store, registry, key):
    spec, _ = issuance.registered(registry, key)
    body = issuance.import_body(spec)
    item = store.find(body["intent_id"], content_id(body))
    if item is None:
        raise issuance.reject(409, "Import the registered H/E revision first: " + key)
    return item["result"]["batch"]


def technical_version():
    root = Path(__file__).parent
    return content_id(
        {
            f: hashlib.sha256((root / f).read_bytes()).hexdigest()
            for f in (
                "prediction_intake.py",
                "prediction_asof.py",
                "prediction_issuance.py",
                "prediction_evaluation.py",
                "prediction_baseline_admission.py",
                "prediction_batch_check.py",
                "prediction_run_windows.py",
                "prediction_scores.py",
                "analysis_support.py",
                "prediction_labels.py",
                "synthetic_run_store.py",
            )
        }
    )


def environment():
    return {
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        **{k: version(k) for k in ("pydantic", "pyproj", "shapely")},
    }


def summarize(errors):
    paired = [e for e in errors if e is not None]
    return {
        "n": len(paired),
        "opportunities": len(errors),
        "mae": fmean(paired) if paired else None,
    }


def baseline(batch, partition):
    roles = members(partition)
    if (
        batch["geometry"] != partition["geometry"]
        or batch["support_id"] != SUPPORT
        or batch["evidence_kind"] != "synthetic_development"
    ):
        raise issuance.reject(
            422, "Development batch or support is not authorized for this protocol"
        )
    return development_baselines(batch, partition, roles, "synthetic_development")


def development_baselines(batch, partition, roles, scope):
    allowed = {
        str(date.fromisoformat(issue) + i * DAY)
        for role in ("train", "validation")
        for issue in roles[role]["issues"]
        for i in range(-3, 4)
    }
    if any(row["date"] not in allowed for row in batch["rows"]) or any(
        row["observed_start"][:10] not in allowed for row in batch["environment"]
    ):
        raise issuance.reject(
            422, "Development import includes dates outside its registered partitions"
        )
    rows = {row["date"]: row for row in batch["rows"]}
    details = []
    for role in ("train", "validation"):
        cutoff = timestamp(partition[role]["cutoff"])
        for issue in roles[role]["issues"]:
            inputs = select_inputs(batch["rows"], batch["environment"], issue + "T12:00:00Z")
            values = issuance.baseline_values(inputs)
            leads = []
            for lead in (1, 2, 3):
                day = str(date.fromisoformat(issue) + lead * DAY)
                obs = rows.get(day)
                released = bool(
                    obs and obs["available_at"] and timestamp(obs["available_at"]) <= cutoff
                )
                actual = obs["intensity"] if released else None
                leads.append(
                    {
                        "lead": lead,
                        "date": day,
                        "hours": obs["hours"] if released else None,
                        "area_time": obs["area_time"] if released else None,
                        "truth": actual,
                        "label_status": obs["status"]
                        if released
                        else "target_unavailable_by_partition_cutoff",
                        "available_at": obs["available_at"] if obs else None,
                        "errors": {
                            m: abs(v - actual) if v is not None and actual is not None else None
                            for m, v in values.items()
                        },
                    }
                )
            details.append(
                {
                    "role": role,
                    "issue": issue,
                    "inputs": inputs,
                    "values": values,
                    "activity_days_used": [
                        x["observed_start"][:10]
                        for x in inputs["inputs"]
                        if x["kind"] == "activity" and x["selected"]
                    ],
                    "last_activity_age_days": (
                        date.fromisoformat(issue)
                        - date.fromisoformat(inputs["latest_activity_date"])
                    ).days
                    if inputs["latest_activity_date"]
                    else None,
                    "unavailable": {
                        m: "insufficient_history" for m, v in values.items() if v is None
                    },
                    "leads": leads,
                }
            )
    metrics = {
        role: {
            m: [
                summarize([row["leads"][i]["errors"][m] for row in details if row["role"] == role])
                for i in range(3)
            ]
            for m in ("B0", "B1")
        }
        for role in ("train", "validation")
    }
    return {
        "scope": scope,
        "partition": partition,
        "windows": roles,
        "batch_sha256": batch["batch_sha256"],
        "version": batch["version"],
        "source": batch["source"],
        "authorization_ref": batch["authorization_ref"],
        "license": batch["license"],
        "code_sha256": technical_version(),
        "environment": environment(),
        "rows": details,
        "metrics": metrics,
        "b2": {"status": "ineligible", "reason": "fewer_than_two_qualified_training_years"},
    }


def selection(dev):
    validation = [r for r in dev["rows"] if r["role"] == "validation"]
    chosen = []
    for i in range(3):
        pairs = [
            r["leads"][i]
            for r in validation
            if all(v is not None for v in r["leads"][i]["errors"].values())
        ]
        if not pairs:
            raise issuance.reject(422, "No paired time-validation targets for lead " + str(i + 1))
        metrics = {m: fmean(p["errors"][m] for p in pairs) for m in ("B0", "B1")}
        chosen.append(
            {
                "lead": i + 1,
                "members": [p["date"] for p in pairs],
                "mae": metrics,
                "method": min(("B0", "B1"), key=lambda m: metrics[m]),
            }
        )
    return chosen


def require(stage, expected=None):
    if not stage:
        raise issuance.reject(409, "Missing required preceding stage")
    if expected != stage["id"]:
        raise issuance.reject(409, "Stage identity missing or changed; reload the saved experiment")
    return stage


class Evaluation:
    development_key = DEV
    history_key = HISTORY
    targets = TARGETS
    partition = PARTITION
    method_version = "frozen-calendar-baselines/v1"

    def develop(self, db):
        return baseline(self.source(self.development_key), self.partition)

    def select(self, dev):
        return selection(dev)

    def forecast_values(self, db, choices, opts):
        values = issuance.baseline_values(opts["as_of"])
        return [values[c["method"]] for c in choices]

    def model_reference(self, choices):
        return {}

    def verify_protocol(self, dev):
        if dev["code_sha256"] != technical_version() or dev["environment"] != environment():
            raise issuance.reject(409, "Baseline implementation or environment changed")

    def __init__(self, store, imports, registry, issuances, ledger):
        self.store, self.imports, self.registry, self.issuances, self.ledger = (
            store,
            imports,
            registry,
            issuances,
            ledger,
        )

    def source(self, key):
        return imported(self.imports, self.registry, key)

    def conditions(self):
        audit = real_conditions(self.imports, self.registry)
        if not audit["blockers"]:
            with self.store.connection() as db:
                record = self.store.get(db, "development:" + audit["admission_id"])
                audit["real_baseline_run"] = record["id"] if record else None
        return audit

    def authorized_development(self, request):
        # Recheck the pinned register and the current import grant even for replay.
        audit = real_conditions(self.imports, self.registry)
        if audit["blockers"]:
            raise issuance.reject(409, "; ".join(audit["blockers"]))
        if request.expected_id != audit["admission_id"]:
            raise issuance.reject(409, "Development admission changed; reload the conditions")
        register = development_register(inventory()["register"], self.registry)
        batch = self.source(register["event_and_spatial_isolation"]["batch_id"])
        protocol, roles, scope = authorize(register, batch)
        verify_publication_evidence(self.registry, register, batch)
        if content_id(register) != audit["register_sha256"] or batch["batch_sha256"] != audit["admitted_batch_sha256"]:
            raise issuance.reject(409, "Development grant changed; reload the conditions")
        key = "development:" + audit["admission_id"]
        with self.store.connection(write=True) as db:
            existing = self.store.get(db, key)
            if existing:
                return existing
            result = development_baselines(batch, protocol, roles, scope)
            result["run_scope"] = audit["run_scope"]
            if not all(
                any(x["n"] for x in result["metrics"][role]["B0"])
                for role in ("train", "validation")
            ):
                raise issuance.reject(
                    409,
                    "Missing qualified development history and targets paired by role and cutoff",
                )
            return self.store.save(db, key, result)

    def import_one(self, key):
        return issuance.import_batch(
            self.imports, self.registry, issuance.BatchRequest(batch_id=key)
        )

    def ensure_sealed(self, dates):
        for item in self.imports.catalog():
            b = self.imports.read(item["id"])["result"]["batch"]
            if b["support_id"] == self.partition["support_id"] and any(
                r["date"] in dates for r in b["rows"]
            ):
                raise issuance.reject(409, "Target imported before all frozen forecasts were saved")

    def freeze_plan(self, db, baseline_record):
        dev = baseline_record["data"]
        if (
            dev["batch_sha256"] != self.source(self.development_key)["batch_sha256"]
            or dev["partition"] != self.partition
        ):
            raise issuance.reject(409, "Baseline inputs, partition or implementation changed")
        self.verify_protocol(dev)
        choices = self.select(dev)
        plans = []
        roles = members(self.partition, self.partition["support_id"])
        target_dates = {
            str(date.fromisoformat(i) + d * DAY) for i in roles["test"]["issues"] for d in (1, 2, 3)
        }
        self.ensure_sealed(target_dates)
        history = self.source(self.history_key)
        if (
            history["support_id"] != self.partition["support_id"]
            or history["geometry"] != self.partition["geometry"]
        ):
            raise issuance.reject(422, "Holdout history support differs")
        for s in roles["test"]["issues"]:
            opts = issuance.options(
                self.imports,
                self.registry,
                issuance.IssuanceRequest(batch_id=self.history_key, issue_date=s),
            )
            values = self.forecast_values(db, choices, opts)
            days = [
                {
                    "lead_days": c["lead"],
                    "target_date": str(date.fromisoformat(s) + c["lead"] * DAY),
                    "intensity": value,
                }
                for c, value in zip(choices, values, strict=True)
            ]
            if any(d["intensity"] is None for d in days):
                raise issuance.reject(422, "Insufficient as-of history for selected method")
            plans.append(
                {
                    "issue": s,
                    "input_sha256": opts["input_sha256"],
                    "as_of": opts["as_of"],
                    "days": days,
                    "days_sha256": content_id(days),
                }
            )
        return {
            "scope": "synthetic_freeze_only",
            "baseline_id": baseline_record["id"],
            "partition": self.partition,
            "roles": roles,
            "input_batch_sha256": history["batch_sha256"],
            "development_sha256": dev["batch_sha256"],
            "implementation": dev["code_sha256"],
            "environment": dev["environment"],
            "choices": choices,
            "plans": plans,
            "targets": sorted(target_dates),
            "permitted_target_revisions": {k: issuance.FIXTURE_HASHES[k] for k in self.targets},
            "protocol": scoring.PROTOCOL,
            "weight": "equal per valid issue and lead; use the latest revision, omit missing labels",
            "selection": "minimum paired validation MAE per lead; tie B0",
            "history_rule": "three completed UTC days; B0 min 1, B1 min 2",
            "transform": "identity",
            "seed": None,
            "fit": "deterministic baselines; no stochastic fit",
            "interval": "single temporal group; no between-group interval",
            "postprocessing": "none",
            "units": "h/(km2.day)",
            "numerical_tolerance_absolute": 1e-10,
            "target": "same-support fixed-circle UTC daily apparent fishing hours / valid area-time",
            "inference": "descriptive fixture MAE only; no significance or spatial generalization",
        }

    def execute(self, request):
        with self.store.connection(write=True) as db:
            dev = self.store.get(db, "baseline")
            freeze = self.store.get(db, "freeze")
            group = self.store.get(db, "issuances")
            if request.action == "import":
                batches = []
                for key in (self.development_key, self.history_key):
                    batch = self.import_one(key)
                    batches.append(
                        {
                            k: batch[k]
                            for k in (
                                "batch_id",
                                "batch_sha256",
                                "source",
                                "version",
                                "license",
                                "support_id",
                                "rows",
                            )
                        }
                    )
                self.store.save(db, "imports", {"batches": batches})
            elif request.action == "baseline":
                self.store.save(db, "baseline", self.develop(db))
            elif request.action == "freeze":
                require(dev, request.expected_id)
                if not freeze:
                    self.store.save(db, "freeze", self.freeze_plan(db, dev))
            elif request.action == "issue":
                require(freeze, request.expected_id)
                if not group:
                    data = freeze["data"]
                    if self.freeze_plan(db, dev) != data:
                        raise issuance.reject(409, "Frozen evidence or configuration changed")
                    methods = [c["method"] for c in data["choices"]]
                    saved = []
                    for plan in data["plans"]:
                        ref = {
                            "freeze_id": freeze["id"],
                            "source_input_sha256": plan["input_sha256"],
                            "methods": methods,
                            **self.model_reference(data["choices"]),
                        }
                        draft = issuance.IssuanceRequest(
                            batch_id=self.history_key, issue_date=plan["issue"]
                        )
                        opts = issuance.options(self.imports, self.registry, draft)
                        fingerprint = content_id(
                            {
                                **opts,
                                "method_version": self.method_version,
                                "freeze": ref,
                            }
                        )
                        body = issuance.IssuanceSubmission(
                            **draft.model_dump(),
                            input_sha256=fingerprint,
                            intent_id=content_id([freeze["id"], plan["issue"]])[7:39],
                        )
                        record = issuance.submit(
                            self.imports,
                            self.issuances,
                            self.registry,
                            body,
                            frozen=ref,
                            forecast=lambda inputs: self.forecast_values(
                                db, data["choices"], inputs
                            ),
                        )
                        pred = record["result"]["prediction"]
                        if content_id(pred["days"]) != plan["days_sha256"]:
                            raise issuance.reject(409, "Issued predictions differ from frozen plan")
                        saved.append(
                            {
                                "id": record["id"],
                                "record_id": record["record_id"],
                                "issue": plan["issue"],
                                "prediction_sha256": record["result"]["prediction_sha256"],
                                "submitted_at": record["submitted_at"],
                            }
                        )
                    self.store.save(db, "issuances", {"freeze_id": freeze["id"], "runs": saved})
            else:
                require(group, request.expected_id)
                if (
                    freeze["data"]["implementation"] != technical_version()
                    or freeze["data"]["environment"] != environment()
                    or freeze["data"]["protocol"] != scoring.PROTOCOL
                ):
                    raise issuance.reject(409, "Frozen implementation or score protocol changed")
                key = request.target_batch
                if (
                    key not in self.targets
                    or freeze["data"]["permitted_target_revisions"][key]
                    != issuance.FIXTURE_HASHES[key]
                ):
                    raise issuance.reject(
                        409, "Target revision is not registered under this freeze"
                    )
                if key == self.targets[2] and not self.store.get(db, self.targets[1]):
                    raise issuance.reject(
                        409, "Import and score the original observation before its revision"
                    )
                batch = self.import_one(key)
                with self.ledger.connection(write=True) as transaction:
                    for rec in group["data"]["runs"]:
                        for row in batch["rows"]:
                            lead = (
                                date.fromisoformat(row["date"]) - date.fromisoformat(rec["issue"])
                            ).days
                            if lead in (1, 2, 3):
                                body = scoring.ScoreRequest(
                                    record_id=rec["record_id"],
                                    prediction_sha256=rec["prediction_sha256"],
                                    import_id=batch["import_id"],
                                    lead_days=lead,
                                )
                                scoring.append(
                                    self.issuances,
                                    self.ledger,
                                    self.imports,
                                    self.registry,
                                    rec["id"],
                                    body,
                                    transaction=transaction,
                                )
                self.store.save(db, key, {"import_id": batch["import_id"], "batch": key})
        return self.read()

    def read(self):
        with self.store.connection() as db:
            result = {
                k: self.store.get(db, k) for k in ("imports", "baseline", "freeze", "issuances")
            }
            runs = result["issuances"]["data"]["runs"] if result["issuances"] else []
            views = (
                scoring.group_history(
                    self.issuances,
                    self.ledger,
                    self.imports,
                    self.registry,
                    [r["id"] for r in runs],
                )
                if runs
                else []
            )
            released = [
                r for r in self.imports.catalog() if r["request"]["batch_id"] in self.targets
            ]
            first = min(released, key=lambda r: r["finished_at"]) if released else None
            result["first_reveal"] = (
                {
                    "batch": first["request"]["batch_id"],
                    "at": first["finished_at"],
                    "import_id": first["id"],
                }
                if first
                else None
            )
            result["scores"] = views
            result["metrics"] = [
                summarize([v["days"][i]["absolute_error"] for v in views]) for i in range(3)
            ]
            return result


def real_conditions(imports, registry):
    inv = inventory()
    register = development_register(inv["register"], registry)
    days = {
        r["date"] for r in inv["activity_circle"]["days"] if r["label"]["intensity"] is not None
    }
    approved = [
        s
        for s, _ in issuance.registrations(registry).values()
        if s.scope == "authorized_august_2024_development"
    ]
    timestamped = set()
    usable = {"B0": set(), "B1": set()}
    current = {}
    binding = register.get("event_and_spatial_isolation")
    bound_id = binding.get("batch_id") if isinstance(binding, dict) else None
    for spec in approved:
        # A sealed grant must also be denied if it was imported before the current custody plan.
        issuance.registered(registry, spec.batch_id)
        body = issuance.import_body(spec)
        record = imports.find(body["intent_id"], content_id(body))
        if not record:
            continue
        batch = record["result"]["batch"]
        current[spec.batch_id] = batch
        for r in batch["rows"]:
            if r["intensity"] is not None:
                days.add(r["date"])
                if r["available_at"]:
                    timestamped.add((r["date"], r["source"], r["version"], r["available_at"]))
        for i in range(1, 32):
            day = date(2024, 8, i)
            asof = select_inputs(batch["rows"], batch["environment"], str(day) + "T12:00:00Z")
            for m, v in issuance.baseline_values(asof).items():
                if v is not None:
                    usable[m].add(day)
    blockers = []
    lead_windows, clocks = window_counts()
    timing_scope = binding.get("timing_mode") if isinstance(binding, dict) else None
    if not current:
        blockers.append("No imported authorized August batch")
    if not days:
        blockers.append("No qualified same-support daily H/E")
    if not usable["B0"]:
        blockers.append("No qualified as-of activity in any three-day window")
    if not register.get("training_manifest") or not register.get("validation_manifest"):
        blockers.append("Missing approved training or time-validation membership")
    if not binding:
        blockers.append("Missing contact, isolation and initial-freeze evidence")
    if binding and bound_id not in current:
        blockers.append("Initial freeze does not identify a current authorized import")
    if bound_id in current:
        try:
            protocol, roles, _ = authorize(register, current[bound_id])
            batch = current[bound_id]
            verify_publication_evidence(registry, register, batch)
            allowed = {
                str(date.fromisoformat(issue) + n * DAY)
                for role in ("train", "validation")
                for issue in roles[role]["issues"] for n in range(-3, 4)
            }
            if any(r["date"] not in allowed for r in batch["rows"]) or any(
                r["observed_start"][:10] not in allowed for r in batch["environment"]
            ):
                raise issuance.reject(422, "Development import includes dates outside its registered partitions")
            lead_windows, clocks = window_counts(batch, protocol)
            for role in ("train", "validation"):
                if not any(lead["b0_windows"] for lead in lead_windows[role]):
                    blockers.append("No admissible history/target pair in " + role)
        except HTTPException as err:
            blockers.append(err.detail)
    receipt = content_id(
        [
            register,
            sorted((k, v["batch_sha256"], v["authorization_ref"]) for k, v in current.items()),
            technical_version(),
            environment(),
        ]
    )
    return {
        "admission_id": receipt,
        "register_sha256": content_id(register),
        "admitted_batch_sha256": current[bound_id]["batch_sha256"] if bound_id in current else None,
        "run_scope": register.get("run_scope", "authorized_development"),
        "lead_windows": lead_windows, "input_windows": clocks,
        "timing_scope": timing_scope,
        "source_versions": declared_versions([current[bound_id]] if bound_id in current else current.values(), binding if isinstance(binding, dict) else None),
        "blockers": blockers,
        "archived_days": len(inv["activity_circle"]["days"]),
        "qualified_days": len(days),
        "permitted_operator_batches": len(approved),
        "qualified_versions_with_declared_availability": len(timestamped),
        "availability_scope": "Version declarations; verified-as-of mode also requires pinned publisher evidence for every source version",
        "verified_first_release_evidence": (
            binding.get("source_timing")
            if isinstance(binding, dict)
            and binding.get("timing_mode") == "verified_as_of"
            and not blockers
            else None
        ),
        "paired_selection_record": register.get("paired_selection_record"),
        "registered_real_freeze": register.get("frozen_experiment"),
        "historical_windows": {key: len(v) for key, v in usable.items()},
        "training_manifest": register.get("training_manifest"),
        "validation_manifest": register.get("validation_manifest"),
        "event_and_spatial_isolation": register.get("event_and_spatial_isolation"),
        "contact": [
            {"first_issue": c["first_issue"], "contact": c["contact"]} for c in register["windows"]
        ],
        "real_mae": [None, None, None],
        "real_baseline_run": None,
        "scope": "readiness audit only",
    }
