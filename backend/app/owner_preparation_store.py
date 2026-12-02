"""Persistent states for small, private owner archive preparation."""

import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from .analysis_support import content_id, decode_controlled_json
from .owner_artifact_references import (
    change_reference,
    matches_unprotected_revision,
    protection_status,
    reference_rows,
    register_artifact,
)
from .synthetic_run_store import RunStore, RunStoreError

SCHEMA = "ocean-owner-preparation-task/v1"
STAGES = ("accepted", "processing", "validating", "registering", "ready")
LEASE_SECONDS = 60
RECORD_LIMIT = 1_048_576
ERRORS = {"processing_failed", "evidence_changed", "worker_interrupted"}
CLEANUP_POLICY = "released-display-payload/v1"


def has_cleanup_receipts(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='preparation_cleanup'").fetchone()


def cleanup_receipt(db, artifact_id, *, task_id=None, plan_id=None):
    if not has_cleanup_receipts(db):
        return None
    if plan_id is not None:
        row = db.execute("SELECT receipt,digest FROM preparation_cleanup WHERE artifact=? AND plan=?",
                         (artifact_id, plan_id)).fetchone()
    elif task_id is not None:
        row = db.execute("SELECT receipt,digest FROM preparation_cleanup "
                         "WHERE artifact=? AND json_extract(receipt,'$.task_id')=? ORDER BY rowid DESC LIMIT 1",
                         (artifact_id, task_id)).fetchone()
    else:
        row = db.execute("SELECT receipt,digest FROM preparation_cleanup WHERE artifact=? AND current=1",
                         (artifact_id,)).fetchone()
    if row is None:
        return None
    receipt = decode_controlled_json(row[0], RECORD_LIMIT)
    if content_id(receipt) != row[1] or receipt["artifact_id"] != artifact_id or receipt["policy"] != CLEANUP_POLICY:
        raise RunStoreError("unavailable")
    if plan_id is not None and receipt["plan_id"] != plan_id:
        raise RunStoreError("unavailable")
    if task_id is not None and receipt["task_id"] != task_id:
        return None
    return receipt


def checked_artifact_fields(value, expected):
    if (value["schema_version"] != "ocean-owner-front-display-artifact/v1"
            or value["scope"] != "private_map_display" or value["research_ready"] is not False
            or value["product"] != "zenodo-20356239" or value["license"] != "CC BY 4.0"
            or value["raw_sha256"] != expected["raw_sha256"] or value["date"] != expected["date"]
            or value["layer"] != "front" or value["bbox"] != expected["bbox"]
            or value["registration"] != expected["registration"]):
        raise ValueError("Prepared artifact failed its registration identity")


def checked_artifact(artifact, expected):
    value = dict(artifact)
    digest = value.pop("artifact_id")
    checked_artifact_fields(value, expected)
    if content_id(value) != digest:
        raise ValueError("Prepared artifact digest mismatch")
    return digest


class PreparationStore(RunStore):
    """Use the same owner intent and atomic SQLite receipt contract as the analysis runs."""

    def __init__(self, path, *, payload_budget=None):
        super().__init__(path)
        self.payload_budget = payload_budget
        self.application_id = 0x4F505250
        self.schema = SCHEMA

    def checked(self, row):
        if row is None:
            raise RunStoreError("not_found")
        value = decode_controlled_json(row[3], RECORD_LIMIT)
        identity = value.pop("record_id")
        if (identity != content_id(value) or value["schema_version"] != SCHEMA
                or (value["id"], value["submission"]["intent_id"], content_id(value["submission"])) != row[:3]
                or value["owner_scope"] != "single_configured_owner"):
            raise RunStoreError("unavailable")
        state, stages = value["state"], value["state_history"]
        if "failure_reason" in value and not (
            value["failure_reason"] == "artifact_capacity" and value["error"] == "processing_failed"
            and stages == [*STAGES[:-1], "failed"] and state == "failed"
        ):
            raise RunStoreError("unavailable")
        if state == "failed":
            if (len(stages) not in range(2, len(STAGES) + 1) or stages[:-1] != list(STAGES[:len(stages) - 1])
                    or stages[-1] != state or value["error"] not in ERRORS):
                raise RunStoreError("unavailable")
        elif (state not in STAGES or stages != list(STAGES[:STAGES.index(state) + 1])
              or value["error"] is not None):
            raise RunStoreError("unavailable")
        artifact = value["artifact"]
        if state == "ready":
            if value.get("artifact_storage") == "separate":
                checked_artifact_fields(artifact, value["expected"])
                if "display" in artifact or not artifact["artifact_id"].startswith("sha256:"):
                    raise RunStoreError("unavailable")
            else:
                checked_artifact(artifact, value["expected"])
        elif artifact is not None or "artifact_storage" in value:
            raise RunStoreError("unavailable")
        value["record_id"] = identity
        return value

    def accept(self, submission, expected):
        fingerprint = content_id(submission)
        with self.connection(write=True) as db:
            old = self.replay(db, submission["intent_id"], fingerprint)
            if old is not None:
                return old, False
            if db.execute("SELECT count(*) FROM runs").fetchone()[0] >= 64:
                raise RunStoreError("capacity")
            now = datetime.now(UTC)
            active_until = db.execute(
                "SELECT count(*) FROM runs WHERE json_extract(payload,'$.state') NOT IN ('ready', 'failed') "
                "AND json_extract(payload,'$.expires_at') > ?", (now.isoformat(),)
            ).fetchone()[0]
            if active_until:
                raise RunStoreError("busy")
            record = {
                "schema_version": SCHEMA, "id": uuid4().hex, "submission": submission, "expected": expected,
                "state": "accepted", "state_history": ["accepted"], "submitted_at": now.isoformat(),
                "expires_at": (now + timedelta(seconds=LEASE_SECONDS)).isoformat(),
                "owner_scope": "single_configured_owner", "artifact": None, "error": None,
            }
            if "raw_sha256" in expected:
                change_reference(db, "sha256:" + expected["raw_sha256"], "task_input", record["id"], True)
            raw = self.encode(record)
            db.execute("INSERT INTO runs VALUES(?,?,?,?)",
                       (record["id"], submission["intent_id"], fingerprint, raw))
            return record, True

    def transition(self, identity, next_state, *, artifact=None, error=None):
        with self.connection(write=True) as db:
            row = db.execute("SELECT id,intent,fingerprint,payload FROM runs WHERE id=?", (identity,)).fetchone()
            record = self.checked(row)
            state = record["state"]
            if state in {"ready", "failed"}:
                return False
            now = datetime.now(UTC).isoformat()
            if now >= record["expires_at"]:
                next_state, artifact, error = "failed", None, "worker_interrupted"
            if next_state != "failed" and next_state != STAGES[STAGES.index(state) + 1]:
                raise RunStoreError("unavailable")
            if next_state == "ready":
                if self.register_result(db, record, artifact):
                    artifact = {key: value for key, value in artifact.items() if key != "display"}
                    record["artifact_storage"] = "separate"
                else:
                    next_state, artifact, error = "failed", None, "processing_failed"
                    record["failure_reason"] = "artifact_capacity"
            if next_state in {"ready", "failed"}:
                record["finished_at"] = now
            if next_state in {"ready", "failed"} and "raw_sha256" in record["expected"]:
                change_reference(db, "sha256:" + record["expected"]["raw_sha256"], "task_input", identity, False)
            record.update(state=next_state, artifact=artifact, error=error)
            record["state_history"].append(next_state)
            raw = self.encode(record)
            self.checked((*row[:3], raw))
            db.execute("UPDATE runs SET payload=? WHERE id=?", (raw, identity))
            return next_state != "failed"

    def register_result(self, db, record, artifact):
        """Admit the measured payload under the same lock that protects publication."""
        artifact_id = checked_artifact(artifact, record["expected"])
        raw_artifact = json.dumps(artifact, allow_nan=False, separators=(",", ":"))
        size = len(raw_artifact.encode("utf-8"))
        if size > RECORD_LIMIT:
            raise RunStoreError("unavailable")
        db.execute("CREATE TABLE IF NOT EXISTS preparation_artifacts("
                   "identity TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        current = db.execute("SELECT payload FROM preparation_artifacts WHERE identity=?",
                             (artifact_id,)).fetchone()
        if current is None:
            if self.payload_budget is not None:
                used = db.execute("SELECT coalesce(sum(length(CAST(payload AS BLOB))),0) "
                                  "FROM preparation_artifacts").fetchone()[0]
                if used + size > self.payload_budget:
                    return False
            db.execute("INSERT INTO preparation_artifacts VALUES(?,?)", (artifact_id, raw_artifact))
            if has_cleanup_receipts(db):
                db.execute("UPDATE preparation_cleanup SET current=0 WHERE artifact=?", (artifact_id,))
            known = db.execute(
                "SELECT 1 FROM runs WHERE json_extract(payload,'$.artifact.artifact_id')=? LIMIT 1", (artifact_id,)
            ).fetchone()
            if known is None:
                register_artifact(db, artifact_id)
        elif checked_artifact(decode_controlled_json(current[0], RECORD_LIMIT), record["expected"]) != artifact_id:
            raise RunStoreError("unavailable")
        change_reference(db, artifact_id, "shared_task", record["id"], True)
        return True

    def stored_artifact(self, record):
        summary = record["artifact"]
        if summary is None:
            return "not_recorded", None
        if record.get("artifact_storage") != "separate":
            return "stored", summary
        with self.connection() as db:
            return self.separate_artifact(db, record)

    @staticmethod
    def separate_artifact(db, record):
        if db is None or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='preparation_artifacts'"
        ).fetchone():
            return "missing", None
        artifact_id = record["artifact"]["artifact_id"]
        row = db.execute("SELECT payload FROM preparation_artifacts WHERE identity=?", (artifact_id,)).fetchone()
        if row is None:
            return ("cleaned" if cleanup_receipt(db, artifact_id) else "missing"), None
        try:
            artifact = decode_controlled_json(row[0], RECORD_LIMIT)
            if checked_artifact(artifact, record["expected"]) != artifact_id:
                return "unverified", None
        except (KeyError, TypeError, ValueError):
            return "unverified", None
        return "stored", artifact

    def cleanup_candidate(self, db, record, minimum_bytes):
        artifact = record["artifact"]
        artifact_id = artifact["artifact_id"] if artifact else None
        preview = {"task_id": record["id"], "artifact_id": artifact_id, "policy": CLEANUP_POLICY,
                   "minimum_bytes": minimum_bytes, "reason": "not_separate", "logical_bytes": None,
                   "plan_id": None, "receipt": None, "last_task_receipt": None}
        if record.get("artifact_storage") != "separate":
            return preview
        preview["last_task_receipt"] = cleanup_receipt(db, artifact_id, task_id=record["id"])
        state, _ = self.separate_artifact(db, record)
        if state == "cleaned":
            return {**preview, "reason": state, "receipt": cleanup_receipt(db, artifact_id)}
        if state != "stored":
            return {**preview, "reason": state}
        if minimum_bytes is None:
            return {**preview, "reason": "policy_disabled"}
        guard = protection_status(db, artifact_id)
        if guard["state"] != "unprotected":
            return {**preview, "reason": guard["state"]}
        size = db.execute("SELECT length(CAST(payload AS BLOB)) FROM preparation_artifacts WHERE identity=?",
                          (artifact_id,)).fetchone()[0]
        if size < minimum_bytes:
            return {**preview, "reason": "below_minimum"}
        preview.update(reason="eligible", logical_bytes=size)
        preview["plan_id"] = content_id({"candidate": preview, "guard": guard["deletion_guard"]})
        return preview

    def cleanup(self, task_id, minimum_bytes, plan_id=None):
        """Preview or remove only the selected SQLite payload, preserving the original task."""
        if plan_id is not None:
            # A confirmation against a nonexistent store must not initialize a database.
            self.read(task_id)
        with self.connection(write=plan_id is not None) as db:
            if db is None:
                raise RunStoreError("not_found")
            if plan_id is None:
                db.execute("BEGIN")
            row = db.execute("SELECT id,intent,fingerprint,payload FROM runs WHERE id=?", (task_id,)).fetchone()
            record = self.checked(row)
            if plan_id is not None and record.get("artifact_storage") == "separate":
                receipt = cleanup_receipt(db, record["artifact"]["artifact_id"], task_id=task_id, plan_id=plan_id)
                if receipt:
                    return receipt
            preview = self.cleanup_candidate(db, record, minimum_bytes)
            if plan_id is None:
                return preview
            if plan_id != preview["plan_id"]:
                raise RunStoreError("protection_changed")
            artifact_id = preview["artifact_id"]
            # BEGIN IMMEDIATE serializes this decision and removal with every reference writer.
            db.execute("CREATE TABLE IF NOT EXISTS preparation_cleanup("
                       "plan TEXT PRIMARY KEY, artifact TEXT NOT NULL, current INTEGER NOT NULL,"
                       "receipt TEXT NOT NULL,digest TEXT NOT NULL)")
            receipt = {"task_id": task_id, "artifact_id": artifact_id, "plan_id": plan_id,
                       "policy": CLEANUP_POLICY, "minimum_bytes": minimum_bytes, "reason": "released_by_owner_policy",
                       "logical_bytes": preview["logical_bytes"], "cleaned_at": datetime.now(UTC).isoformat()}
            removed = db.execute("DELETE FROM preparation_artifacts WHERE identity=?", (artifact_id,))
            if removed.rowcount != 1:
                raise RunStoreError("unavailable")
            db.execute("INSERT INTO preparation_cleanup VALUES(?,?,1,?,?)",
                       (plan_id, artifact_id, json.dumps(receipt), content_id(receipt)))
            return receipt

    def protection(self, artifact_id, *, task_id=None, source=False):
        with self.connection() as db:
            if db is not None:
                db.execute("BEGIN")
            status = protection_status(db, artifact_id)
            if task_id is not None or source:
                status["task_reference"] = None
            if status["state"] != "protected":
                if task_id is not None and status["state"] == "unprotected":
                    status["task_reference"] = False
                return status
            references = reference_rows(db, artifact_id)
            if task_id is not None:
                status["task_reference"] = any(kind == "shared_task" and reference == task_id
                                              for kind, reference, _ in references)
            if source:
                now = datetime.now(UTC).isoformat()
                for kind, reference, _ in references:
                    if kind != "task_input":
                        continue
                    row = db.execute("SELECT id,intent,fingerprint,payload FROM runs WHERE id=?", (reference,)).fetchone()
                    if row is None or self.checked(row)["expires_at"] <= now:
                        status["active_references"] = None
                        break
            return status

    @contextmanager
    def guard_artifact_cleanup(self, artifact_id, expected_guard):
        """Hold the same writer lock for the reference check and any future cleanup."""
        with self.connection(write=True) as db:
            if not matches_unprotected_revision(db, artifact_id, expected_guard):
                raise RunStoreError("protection_changed")
            yield db

    def change_result_dependency(self, task_id, kind, reference_id, present):
        """Pin or reference one validated prepared artifact by its original task."""
        if kind not in {"owner_pin", "shared_task", "saved_case", "saved_report"}:
            raise RunStoreError("not_found")
        with self.connection(write=True) as db:
            row = db.execute("SELECT id,intent,fingerprint,payload FROM runs WHERE id=?", (task_id,)).fetchone()
            record = self.checked(row)
            if record["artifact"] is None:
                raise RunStoreError("not_found")
            if (present and record.get("artifact_storage") == "separate"
                    and self.separate_artifact(db, record)[0] != "stored"):
                raise RunStoreError("not_found")
            artifact_id = record["artifact"]["artifact_id"]
            change_reference(db, artifact_id, kind, reference_id, present)
            return artifact_id, protection_status(db, artifact_id)

    def catalog(self):
        with self.connection() as db:
            if db is None:
                return []
            rows = db.execute("SELECT id,intent,fingerprint,payload FROM runs ORDER BY rowid DESC LIMIT 65").fetchall()
            if len(rows) > 64:
                raise RunStoreError("unavailable")
            summaries = []
            for row in rows:
                record = self.checked(row)
                status = task_status(record)
                state = {"ready": "completed", "failed": "failed"}.get(status["state"], "preparing")
                if status["error"] == "worker_interrupted":
                    state = "interrupted"
                if state == "preparing":
                    continue
                summaries.append({
                    "id": record["id"], "intent_id": status["intent_id"], "record_id": record["record_id"],
                    "request": {**status["request"], "purpose": "archive_preparation", "use": status["request"]["purpose"]},
                    "state": state, "submitted_at": status["submitted_at"], "finished_at": record.get("finished_at"),
                })
            return summaries

    @staticmethod
    def encode(record):
        record.pop("record_id", None)
        record["record_id"] = content_id(record)
        raw = json.dumps(record, allow_nan=False, separators=(",", ":"))
        if len(raw.encode("utf-8")) > RECORD_LIMIT:
            raise RunStoreError("unavailable")
        return raw


def task_status(record):
    state, stages, error = record["state"], record["state_history"], record["error"]
    if state not in {"ready", "failed"} and datetime.now(UTC).isoformat() >= record["expires_at"]:
        state, stages, error = "failed", [*stages, "failed"], "worker_interrupted"
    artifact = record["artifact"]
    return {
        "schema_version": SCHEMA, "id": record["id"], "intent_id": record["submission"]["intent_id"],
        "plan_id": record["submission"]["plan_id"], "request": record["submission"]["request"],
        "state": state, "state_history": stages, "error": error, "submitted_at": record["submitted_at"],
        **({"failure_reason": record["failure_reason"]} if "failure_reason" in record else {}),
        "artifact": {key: artifact[key] for key in ("artifact_id", "date", "layer", "bbox", "support", "date_basis",
                                                    "cell_bounds_verified", "scope", "research_ready")}
        if artifact is not None else None,
    }
