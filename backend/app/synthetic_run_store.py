"""Atomic terminal records for bounded synthetic submissions, never a job queue."""

import json
import os
import re
import sqlite3
import stat
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from .analysis_support import content_id, decode_controlled_json
from .monthly_distance_reference import DISTANCE_EXECUTION_TIMEOUT_SECONDS
from .monthly_models import MonthlyDistanceRequest, MonthlyRequest
from .owner_environment_catalog import CatalogRequest
from .owner_front_tracking import TrackingRequest
from .owner_prediction import PredictionRequest
from .prediction_issuance import BatchRequest, IssuanceRequest
from .prediction_readiness import ReviewRequest
from .sqlite_store_initialization import initialize_sqlite_store

APPLICATION_ID = 0x4F52554E
DISTANCE_APPLICATION_ID = 0x4F445255
MAX_DB_BYTES = 64 * 1024 * 1024
# Allow the in-transaction evidence rereads, result validation and commit after the child.
DISTANCE_WRITE_TIMEOUT_SECONDS = DISTANCE_EXECUTION_TIMEOUT_SECONDS + 7
LEGACY_RUN = "ocean-owner-synthetic-run/v1"
DISTANCE_RUN = "ocean-owner-qualified-distance-run/v1"
TRACKING_RUN = "ocean-owner-front-tracking-run/v1"
CATALOG_RUN = "ocean-owner-environment-catalog-run/v1"
PREDICTION_RUN = "ocean-owner-activity-persistence-run/v1"
REVIEW_RUN = "ocean-owner-backtest-admission/v1"
BATCH_IMPORT = "ocean-owner-prediction-batch/v1"
ISSUANCE_RUN = "ocean-owner-prediction-issuance/v1"
DISTANCE_FAILURE_REASONS = ("execution_evidence_changed", "execution_timed_out")


class RunStoreError(Exception):
    pass


class RunStore:
    initialization_sql = ("CREATE TABLE runs(id TEXT PRIMARY KEY, intent TEXT UNIQUE NOT NULL, "
                          "fingerprint TEXT NOT NULL, payload TEXT NOT NULL)",)

    def __init__(self, path, *, qualified_distance=False, tracking=False, environment_catalog=False, prediction=False,
                 admission=False, batch_import=False, issuance=False, issuance_request_model=IssuanceRequest):
        self.path = Path(os.path.abspath(path)) if path is not None else None
        self.issuance_request_model = issuance_request_model
        self.qualified_distance = qualified_distance
        self.schema = DISTANCE_RUN if qualified_distance else LEGACY_RUN
        self.application_id = DISTANCE_APPLICATION_ID if qualified_distance else APPLICATION_ID
        if tracking:
            self.schema, self.application_id = TRACKING_RUN, 0x4F54524B
        if environment_catalog:
            self.schema, self.application_id = CATALOG_RUN, 0x4F454341
        if prediction:
            self.schema, self.application_id = PREDICTION_RUN, 0x4F505244
        if admission:
            self.schema, self.application_id = REVIEW_RUN, 0x4F41444D
        if batch_import:
            self.schema, self.application_id = BATCH_IMPORT, 0x4F504249
        if issuance:
            self.schema, self.application_id = ISSUANCE_RUN, 0x4F504953

    def _checked_store_exists(self):
        for path in (*reversed(self.path.parents), self.path):
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
                raise RunStoreError("unavailable")
            if path == self.path:
                if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_DB_BYTES:
                    raise RunStoreError("unavailable")
                return True
        return False

    @contextmanager
    def connection(self, write=False):
        if self.path is None:
            raise RunStoreError("unavailable")
        try:
            if not self._checked_store_exists():
                if not write:
                    yield None
                    return
                initialize_sqlite_store(
                    self.path,
                    application_id=self.application_id,
                    schema_version=1,
                    prefix=".ocean-run-",
                    statements=self.initialization_sql,
                )
                if not self._checked_store_exists():
                    raise RunStoreError("unavailable")
            target = self.path.as_uri() + ("?mode=rw" if write else "?mode=ro")
            # An identical distance intent can wait for the first bounded
            # child and then replay its committed result. Legacy writers use a different database.
            timeout = DISTANCE_WRITE_TIMEOUT_SECONDS if write and self.schema in {DISTANCE_RUN, TRACKING_RUN, CATALOG_RUN} else 1
            with closing(sqlite3.connect(target, uri=True, timeout=timeout, isolation_level=None)) as db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                app_id = db.execute("PRAGMA application_id").fetchone()[0]
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if app_id != self.application_id or version != 1:
                    raise RunStoreError("unavailable")
                if write:
                    page_size = db.execute("PRAGMA page_size").fetchone()[0]
                    db.execute(f"PRAGMA max_page_count={MAX_DB_BYTES // page_size}")
                try:
                    yield db
                    if write:
                        db.commit()
                except BaseException:
                    if write:
                        db.rollback()
                    raise
        except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError):
            raise RunStoreError("unavailable") from None

    def check_available(self):
        with self.connection() as db:
            if db is not None and db.execute("SELECT count(*) FROM runs").fetchone()[0] > 64:
                raise RunStoreError("unavailable")

    def checked(self, row):
        if row is None:
            raise RunStoreError("not_found")
        value = decode_controlled_json(row[3])
        identity = value.pop("record_id")
        if (identity != content_id(value) or value["id"] != row[0] or value["intent_id"] != row[1]
                or value["submission_id"] != row[2] or value["state"] not in {"completed", "failed"}):
            raise RunStoreError("unavailable")
        schema = value["schema_version"]
        if schema != self.schema:
            raise RunStoreError("unavailable")
        distance = schema == DISTANCE_RUN
        model = {
            DISTANCE_RUN: MonthlyDistanceRequest, LEGACY_RUN: MonthlyRequest,
            TRACKING_RUN: TrackingRequest, CATALOG_RUN: CatalogRequest, PREDICTION_RUN: PredictionRequest,
            REVIEW_RUN: ReviewRequest,
            BATCH_IMPORT: BatchRequest, ISSUANCE_RUN: self.issuance_request_model,
        }[schema]
        request = model.model_validate(value["request"]).model_dump(mode="json")
        if (content_id({"intent_id": value["intent_id"], "input_sha256": value["input_sha256"], "request": request}) != row[2]
                or value["state_history"] != ["accepted", value["state"]]
                or value["owner_scope"] != "single_configured_owner"):
            raise RunStoreError("unavailable")
        if distance and (
            request["support_snapshot_id"] is None
            or value["qualification"]["snapshot_id"] != request["support_snapshot_id"]
            or value["qualification"]["scope"] != "frozen_synthetic_validation"
            or request["input_version"] != value["input_sha256"]
        ):
            raise RunStoreError("unavailable")
        result = value["result"]
        if value["state"] == "completed":
            if (value["error"] is not None or result["parameters"] != request
                    or result["research_ready"] is not False
                    or result["result_id"] != content_id({k: v for k, v in result.items() if k != "result_id"})):
                raise RunStoreError("unavailable")
            if distance:
                if (result["kind"] != request["purpose"] or result["evidence_kind"] != "synthetic"
                        or result["qualification"] != value["qualification"]
                        or result["versions"]["input"] != value["input_sha256"]):
                    raise RunStoreError("unavailable")
            elif schema == CATALOG_RUN:
                catalog = result["catalog"]
                if (catalog["input_id"] != value["input_sha256"] or catalog["input_id"] != request["input_version"]
                        or any(catalog[key] != request[key] for key in ("policy_id", "method_version", "library_id"))):
                    raise RunStoreError("unavailable")
            elif schema == TRACKING_RUN:
                if (result["kind"] != request["purpose"] or result["evidence_kind"] != "registered_exploratory_front"
                        or result["input_sha256"] != request["input_version"] or result["input_sha256"] != value["input_sha256"]
                        or content_id(result["source"]) != request["input_version"] or result["source"]["license"] != "CC BY 4.0"
                        or result["source"]["evidence_kind"] != "public_archive_exploration"
                        or result["algorithm_version"] != request["method_version"] or not isinstance(result["tracking"]["steps"], list)):
                    raise RunStoreError("unavailable")
            elif schema == REVIEW_RUN:
                review = result["review"]
                if (review["issue"] != request["issue"] or review["review_id"] != request["input_version"]
                        or review["review_id"] != value["input_sha256"]
                        or content_id({k: v for k, v in review.items() if k != "review_id"}) != review["review_id"]):
                    raise RunStoreError("unavailable")
            elif schema == BATCH_IMPORT:
                if (result["batch"]["batch_sha256"] != value["input_sha256"]
                        or result["batch"]["batch_id"] != request["batch_id"]):
                    raise RunStoreError("unavailable")
            elif schema == ISSUANCE_RUN:
                prediction = result["prediction"]
                if (result["prediction_sha256"] != content_id(prediction)
                        or prediction["input_sha256"] != value["input_sha256"]
                        or prediction["issue_date"] != request["issue_date"]
                        or prediction["batch_id"] != request["batch_id"]
                        or [day["lead_days"] for day in prediction["days"]] != [1, 2, 3]):
                    raise RunStoreError("unavailable")
            elif schema == PREDICTION_RUN:
                if (result["kind"] != request["purpose"] or result["evidence_kind"] != "synthetic_example"
                        or result["source"]["input_sha256"] != request["input_version"]
                        or request["input_version"] != value["input_sha256"]
                        or result["source"]["license"] != "CC0-1.0"
                        or result["source"]["partition"] != "development_only"):
                    raise RunStoreError("unavailable")
            elif (result["source"]["input_sha256"] != value["input_sha256"]
                    or result["evidence_kind"] != "synthetic_example"
                    or not result["source"]["license"].startswith("CC0-1.0")):
                raise RunStoreError("unavailable")
        elif result is not None or value["error"] != {"code": "calculation_failed"}:
            raise RunStoreError("unavailable")
        allowed_failures = DISTANCE_FAILURE_REASONS if distance else ("execution_evidence_changed",) if schema == TRACKING_RUN else ()
        if "failure_reason" in value and (value["state"] != "failed" or value["failure_reason"] not in allowed_failures):
            raise RunStoreError("unavailable")
        if "cancelled" in value and (
            not distance or value["state"] != "failed" or value["cancelled"] is not True or "failure_reason" in value
        ):
            raise RunStoreError("unavailable")
        if "execution_environment_id" in value and (
            not distance or not isinstance(value["execution_environment_id"], str)
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", value["execution_environment_id"])
        ):
            raise RunStoreError("unavailable")
        if "retry" in value:
            retry = value["retry"]
            if (
                not distance or "execution_environment_id" not in value or not isinstance(retry, dict)
                or set(retry) != {"parent_run_id", "parent_record_id", "mode"}
                or not isinstance(retry["parent_run_id"], str)
                or not re.fullmatch(r"[0-9a-f]{32}", retry["parent_run_id"])
                or retry["parent_run_id"] == value["id"]
                or not isinstance(retry["parent_record_id"], str)
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", retry["parent_record_id"])
                or retry["mode"] not in ("same_conditions", "current_conditions")
            ):
                raise RunStoreError("unavailable")
        value["record_id"] = identity
        return value

    def replay(self, db, intent, fingerprint, retry=None, environment_id=None):
        row = db.execute("SELECT id,intent,fingerprint,payload FROM runs WHERE intent=?", (intent,)).fetchone() if db else None
        if row is None:
            return None
        value = self.checked(row)
        if (
            row[2] != fingerprint or value.get("retry") != retry
            or (retry is not None and value.get("execution_environment_id") != environment_id)
        ):
            raise RunStoreError("intent_conflict")
        return value

    def find(self, intent, fingerprint, retry=None, environment_id=None):
        with self.connection() as db:
            return self.replay(db, intent, fingerprint, retry, environment_id)

    def submit(self, submission, work, *, qualification=None, retry=None, environment_id=None):
        if (qualification is not None) != self.qualified_distance:
            raise RunStoreError("unavailable")
        intent, fingerprint = submission["intent_id"], content_id(submission)
        with self.connection(write=True) as db:
            previous = self.replay(db, intent, fingerprint, retry, environment_id)
            if previous:
                return previous
            if db.execute("SELECT count(*) FROM runs").fetchone()[0] >= 64:
                raise RunStoreError("capacity")
            if retry is not None:
                parent_row = db.execute(
                    "SELECT id,intent,fingerprint,payload FROM runs WHERE id=?",
                    (retry["parent_run_id"],),
                ).fetchone()
                if parent_row is None:
                    raise RunStoreError("retry_parent")
                parent = self.checked(parent_row)
                same = (
                    parent["request"] == submission["request"]
                    and parent["input_sha256"] == submission["input_sha256"]
                    and parent["qualification"] == qualification
                    and parent.get("execution_environment_id") == environment_id
                )
                if (
                    parent["state"] != "failed" or parent["record_id"] != retry["parent_record_id"]
                    or same != (retry["mode"] == "same_conditions")
                ):
                    raise RunStoreError("retry_parent")
            started = datetime.now(UTC).isoformat()
            result, error = work()
            value = {
                "schema_version": self.schema, "id": uuid4().hex,
                "intent_id": intent, "submission_id": fingerprint, "request": submission["request"],
                "input_sha256": submission["input_sha256"], "state": "failed" if error else "completed",
                "state_history": ["accepted", "failed" if error else "completed"],
                "submitted_at": started, "finished_at": datetime.now(UTC).isoformat(),
                "result": result, "error": error, "owner_scope": "single_configured_owner",
                "execution": "synchronous_atomic_terminal_record; no_queue_or_resume",
                "source_state": ("frozen_owner_issuance" if self.schema == ISSUANCE_RUN else
                                 "immutable_owner_import" if self.schema == BATCH_IMPORT else
                                 "saved_admission_review" if self.schema == REVIEW_RUN else
                                 "frozen_registered_exploratory_front; current_source_not_rechecked_on_read"
                                 if self.schema in {TRACKING_RUN, CATALOG_RUN} else "frozen_synthetic_input; current_source_not_rechecked_on_read"),
            }
            if qualification is not None:
                value["qualification"] = qualification
                if error and error["code"] == "execution_cancelled":
                    # The existing terminal failure envelope stays readable after a rollback.
                    value["cancelled"] = True
                    value["error"] = {"code": "calculation_failed"}
                elif error and error["code"] in DISTANCE_FAILURE_REASONS:
                    value["failure_reason"] = error["code"]
                    value["error"] = {"code": "calculation_failed"}
            if environment_id is not None:
                value["execution_environment_id"] = environment_id
            if self.schema == TRACKING_RUN and error == {"code":"execution_evidence_changed"}:
                value["failure_reason"] = "execution_evidence_changed"
                value["error"] = {"code":"calculation_failed"}
            if retry is not None:
                value["retry"] = retry
            value["record_id"] = content_id(value)
            raw = json.dumps(value, allow_nan=False)
            if len(raw.encode("utf-8")) > 1_048_576:
                raise RunStoreError("unavailable")
            row = (value["id"], intent, fingerprint, raw)
            self.checked(row)
            db.execute("INSERT INTO runs VALUES(?,?,?,?)", row)
            return value

    def read(self, identity):
        with self.connection() as db:
            row = db.execute("SELECT id,intent,fingerprint,payload FROM runs WHERE id=?", (identity,)).fetchone() if db else None
            return self.checked(row)

    def latest_completed(self):
        with self.connection() as db:
            if db is not None:
                for row in db.execute("SELECT id,intent,fingerprint,payload FROM runs ORDER BY rowid DESC LIMIT 64"):
                    record = self.checked(row)
                    if record["state"] == "completed":
                        return record
        return None

    def read_intent(self, intent):
        with self.connection() as db:
            row = db.execute("SELECT id,intent,fingerprint,payload FROM runs WHERE intent=?", (intent,)).fetchone() if db else None
            return self.checked(row)

    def catalog(self):
        with self.connection() as db:
            if db is None:
                return []
            rows = db.execute("SELECT id,intent,fingerprint,payload FROM runs ORDER BY rowid DESC LIMIT 65").fetchall()
            if len(rows) > 64:
                raise RunStoreError("unavailable")
            records = (self.checked(row) for row in rows)
            return [{key: value for key, value in record.items() if key in {
                "id", "intent_id", "record_id", "submission_id", "request", "input_sha256", "state", "submitted_at", "finished_at", "error", "failure_reason", "cancelled", "retry", "execution_environment_id"
            }} for record in records]
