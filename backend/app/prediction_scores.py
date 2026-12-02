"""Append-only local evaluations of immutable, owner-issued activity predictions."""

import json
from contextlib import nullcontext
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from .analysis_support import content_id
from .comparison_models import Identity
from .monthly_models import ClosedModel
from .prediction_issuance import RunId, read_import, reject
from .synthetic_run_store import RunStore, RunStoreError

PROTOCOL = "owner-daily-absolute-error/v1"


class ScoreRequest(ClosedModel):
    record_id: Identity
    prediction_sha256: Identity
    import_id: RunId
    lead_days: Literal[1, 2, 3]


class ScoreLedger(RunStore):
    initialization_sql = (
        ("CREATE TABLE evaluations (id TEXT PRIMARY KEY, run_id TEXT NOT NULL, lead INTEGER NOT NULL, "
         "source TEXT NOT NULL, version TEXT NOT NULL, protocol TEXT NOT NULL, payload TEXT NOT NULL, "
         "UNIQUE(run_id, lead, source, version, protocol))"),
    )

    def __init__(self, path):
        super().__init__(path)
        self.application_id = 0x4F505343

    def entries(self, run_id, db):
        if db is None:
            return []
        result = []
        for identity, payload in db.execute(
            "SELECT id,payload FROM evaluations WHERE run_id=? ORDER BY rowid", (run_id,)
        ):
            entry = json.loads(payload)
            if content_id(entry) != identity or entry["run_id"] != run_id:
                raise RunStoreError("unavailable")
            result.append({**entry, "evaluation_id": identity})
        return result


def _frozen(issuances, run_id):
    record = issuances.read(run_id)  # RunStore independently checks the signed envelope and result.
    prediction = record["result"]["prediction"]
    if content_id(prediction) != record["result"]["prediction_sha256"]:
        raise RunStoreError("unavailable")
    return record, prediction


def _authorize_entries(imports, registry, entries):
    for import_id in {entry["import_id"] for entry in entries}:
        read_import(imports, registry, import_id)


def _first_local_observation(imports, catalog, target, day, imported_at):
    """A renamed batch or a later revision cannot make an already imported truth unseen."""
    first = datetime.fromisoformat(imported_at)
    for item in catalog:
        received = datetime.fromisoformat(item["finished_at"])
        if received >= first:
            continue
        evidence = imports.read(item["id"])["result"]["batch"]
        if all(
            evidence[k] == target[k]
            for k in ("geometry", "support_id", "support_definition", "evidence_kind")
        ) and any(
            r["date"] == day and r["status"] in ("valid", "valid_zero") for r in evidence["rows"]
        ):
            first = received
    return first


def _view(record, entries):
    forecasts = record["result"]["prediction"]["days"]
    current = {entry["lead_days"]: entry for entry in entries}
    return {
        "run_id": record["id"],
        "record_id": record["record_id"],
        "prediction_sha256": record["result"]["prediction_sha256"],
        "protocol": PROTOCOL,
        "evidence_kind": record["result"]["evidence_kind"],
        "independent_mae": None,
        "days": [
            current.get(
                day["lead_days"], {**day, "status": "pending", "n": 0, "absolute_error": None}
            )
            for day in forecasts
        ],
        "history": entries,
    }


def history(issuances, ledger, imports, registry, run_id):
    record, _ = _frozen(issuances, run_id)
    with ledger.connection() as db:
        entries = ledger.entries(run_id, db)
    _authorize_entries(imports, registry, entries)
    return _view(record, entries)


def group_history(issuances, ledger, imports, registry, run_ids):
    """Use one ledger snapshot for all forecasts contributing to a lead mean."""
    with ledger.connection() as db:
        if db is not None:
            db.execute("BEGIN")
        views = []
        for run_id in run_ids:
            record, _ = _frozen(issuances, run_id)
            entries = ledger.entries(run_id, db)
            _authorize_entries(imports, registry, entries)
            views.append(_view(record, entries))
        return views


def append(issuances, ledger, imports, registry, run_id, request, *, transaction=None):
    record, prediction = _frozen(issuances, run_id)
    if "freeze" in prediction and transaction is None:
        raise reject(409, "Use the registered frozen evaluation to score these forecasts")
    if request.record_id != record["record_id"] or request.prediction_sha256 != content_id(
        prediction
    ):
        raise reject(409, "Frozen prediction identity differs")
    target = read_import(imports, registry, request.import_id)
    imported_at = imports.read(request.import_id)["finished_at"]
    if datetime.fromisoformat(target["received_at"]) > datetime.fromisoformat(imported_at):
        raise reject(422, "Declared target receipt is in the future")
    if datetime.fromisoformat(imported_at) <= datetime.fromisoformat(record["finished_at"]):
        raise reject(409, "Target must be imported after the prediction has been saved")
    if (
        target["geometry"] != prediction["geometry"]
        or target["support_id"] != prediction["support_id"]
        or target["evidence_kind"] != prediction["evidence_kind"]
    ):
        raise reject(422, "Target geometry, support or permitted experiment scope differs")
    catalog = imports.catalog()
    basis = next(
        (
            item
            for item in catalog
            if item["input_sha256"] == prediction["batch_sha256"]
            and item["request"]["batch_id"] == prediction["batch_id"]
        ),
        None,
    )
    if (
        basis is None
        or read_import(imports, registry, basis["id"])["support_definition"]
        != target["support_definition"]
    ):
        raise reject(422, "Target support definition differs from issuance")
    lead = request.lead_days
    forecast = prediction["days"][lead - 1]
    expected_date = (
        date.fromisoformat(prediction["issue_date"]) + timedelta(days=lead)
    ).isoformat()
    obs = next((row for row in target["rows"] if row["date"] == expected_date), None)
    if forecast["lead_days"] != lead or forecast["target_date"] != expected_date or obs is None:
        raise reject(422, "UTC target date does not match this lead")
    if obs["reason"] == "different_activity_and_reception_support":
        raise reject(422, "Activity and reception support differ")
    first_observation = _first_local_observation(
        imports, catalog, target, expected_date, imported_at
    )
    if first_observation <= datetime.fromisoformat(record["finished_at"]):
        raise reject(409, "Target was already available in a prior local import")
    label_hash = content_id(obs)
    with (ledger.connection(write=True) if transaction is None else nullcontext(transaction)) as db:
        entries = ledger.entries(run_id, db)
        _authorize_entries(imports, registry, entries)
        prior = [entry for entry in entries if entry["lead_days"] == lead]
        for entry in prior:
            if entry["source"] == obs["source"] and entry["version"] == obs["version"]:
                if entry["label_sha256"] != label_hash:
                    raise reject(409, "Conflicting observation under an existing source version")
                return _view(record, entries)
        previous = prior[-1] if prior else None
        if previous and (
            previous["source"] != obs["source"]
            or datetime.fromisoformat(target["received_at"])
            <= datetime.fromisoformat(previous["provider_received_at"])
        ):
            raise reject(409, "Revision requires the same source and later provider receipt")
        if (
            previous
            and previous["source_available_at"]
            and (
                not obs["available_at"]
                or datetime.fromisoformat(obs["available_at"])
                <= datetime.fromisoformat(previous["source_available_at"])
            )
        ):
            raise reject(
                409, "An earlier or unverified release cannot replace the current observation"
            )
        scored = obs["status"] in ("valid", "valid_zero") and obs["intensity"] is not None
        status = "scored" if scored else obs["status"]
        entry = {
            "run_id": run_id,
            "record_id": record["record_id"],
            "prediction_sha256": request.prediction_sha256,
            "protocol": PROTOCOL,
            "lead_days": lead,
            "target_date": expected_date,
            "issued_at": prediction["issued_at"],
            "input_cutoff": prediction["as_of"]["cutoff"],
            "source": obs["source"],
            "version": obs["version"],
            "method_version": prediction["method_version"],
            "input_mode": prediction["input_mode"],
            "input_sha256": record["input_sha256"],
            "selected_inputs_sha256": prediction["as_of"]["selected_inputs_sha256"],
            "label_sha256": label_hash,
            "import_id": request.import_id,
            "batch_sha256": target["batch_sha256"],
            "support_id": target["support_id"],
            "hours": obs["hours"],
            "area_time": obs["area_time"],
            "observed_intensity": obs["intensity"],
            "predicted_intensity": forecast["intensity"],
            "observation_status": obs["status"],
            "status": status,
            "n": int(scored),
            "absolute_error": abs(forecast["intensity"] - obs["intensity"]) if scored else None,
            "previous_evaluation_id": previous["evaluation_id"] if previous else None,
            "source_available_at": obs["available_at"],
            "provider_received_at": target["received_at"],
            "owner_imported_at": imported_at,
            "first_local_observation_or_import_at": first_observation.isoformat(),
            "scored_at": datetime.now(UTC).isoformat(),
        }
        identity = content_id(entry)
        db.execute(
            "INSERT INTO evaluations VALUES (?,?,?,?,?,?,?)",
            (
                identity,
                run_id,
                lead,
                obs["source"],
                obs["version"],
                PROTOCOL,
                json.dumps(entry, allow_nan=False),
            ),
        )
        return _view(record, [*entries, {**entry, "evaluation_id": identity}])
