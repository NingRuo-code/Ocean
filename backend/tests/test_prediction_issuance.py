"""Exercise the actual owner routes, with the persisted import and issuance stores."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
import pytest

from app.analysis_support import content_id
from app.config import settings
from app.monthly_analysis import create_monthly_router
from app.prediction_issuance import FIXTURES


API = "/api/query/monthly-analysis/owner-runs"
AUTH = {"Authorization": "Bearer issuance-test"}
DRAFT = {"issue_date": "2024-08-07", "batch_id": "development-daily"}


def service(root, registry=None):
    app = FastAPI()
    app.include_router(create_monthly_router(settings.model_copy(update={
        "owner_prediction_run_store_path": root / "owner.sqlite",
        "owner_prediction_batch_registry_path": registry,
        "monthly_execution_token": SecretStr("issuance-test"),
    })))
    return TestClient(app)


def post(client, path, payload, status=200):
    response = client.post(API + path, headers=AUTH, json=payload)
    assert response.status_code == status, response.text
    return response.json()


def test_persisted_unknown_targets_owner_replay_and_legacy(tmp_path):
    client = service(tmp_path)
    old_options = post(client, "/prediction-options", {
        "issue_date": "2024-08-05", "longitude": 124.6, "latitude": 30.2, "radius_km": 20,
    })
    old = post(client, "", {"intent_id": "1" * 32, "request": old_options["request"],
                            "input_sha256": old_options["input_sha256"]})
    post(client, "/prediction-issuances/options", DRAFT, 409)
    post(client, "/prediction-batches/import", {"batch_id": "../other"}, 422)
    imported = post(client, "/prediction-batches/import", {"batch_id": DRAFT["batch_id"]})
    assert imported == post(client, "/prediction-batches/import", {"batch_id": DRAFT["batch_id"]})
    assert all(row["date"] < "2024-08-08" for row in imported["rows"])
    version = post(client, "/prediction-issuances/options", DRAFT)
    payload = {**DRAFT, "input_sha256": version["input_sha256"], "intent_id": "a" * 32}
    assert client.post(API + "/prediction-issuances", json=payload).status_code == 401
    post(client, "/prediction-issuances", {**payload, "input_sha256": "sha256:" + "0" * 64}, 409)
    with ThreadPoolExecutor(max_workers=2) as workers:
        first, duplicate = workers.map(lambda _: post(client, "/prediction-issuances", payload), (1, 2))
    assert duplicate == first
    prediction = first["result"]["prediction"]
    assert prediction["input_mode"] == "synthetic_replay"
    assert prediction["issued_at"] == "2024-08-07T12:00:00Z"
    assert first["result"]["prediction_sha256"] == content_id(prediction)
    assert [(d["target_date"], d["intensity"]) for d in prediction["days"]] == [
        ("2024-08-08", 12), ("2024-08-09", 12), ("2024-08-10", 12),
    ]
    assert [d["lead_days"] for d in prediction["days"]] == [1, 2, 3]
    assert all(d["status"] == "pending" and d["mae"] is None for d in first["result"]["scores"])
    assert {r["kind"] for r in prediction["as_of"]["inputs"]} == {"activity", "sst", "front"}
    assert all(r["value"] is None for r in prediction["as_of"]["inputs"] if not r["selected"])
    fresh = service(tmp_path)
    assert post(fresh, "/prediction-issuances", payload) == first
    post(fresh, "/prediction-issuances", {**payload, "issue_date": "2024-08-08"}, 409)
    detail = API + "/prediction-issuances/" + first["id"]
    assert fresh.get(detail).status_code == 401
    assert fresh.get(detail, headers=AUTH).json() == first
    assert [r["id"] for r in fresh.get(API + "/prediction-issuances", headers=AUTH).json()["runs"]] == [first["id"]]
    assert fresh.get(API + "/" + old["id"], params={"purpose": "known_activity_persistence"}, headers=AUTH).json() == old


def test_interval_batch_matches_daily_with_separate_provenance(tmp_path):
    client = service(tmp_path)
    prepared = []
    for batch_id in ("development-daily", "development-intervals"):
        imported = post(client, "/prediction-batches/import", {"batch_id": batch_id})
        prepared.append(post(client, "/prediction-issuances/options", {**DRAFT, "batch_id": batch_id}))
        for row in imported["rows"]:
            if row["date"] in ("2024-08-05", "2024-08-06"):
                assert row["hours"] == 0.25
                assert row["area_time"] == pytest.approx(1 / 48, abs=1e-9)
    assert prepared[0]["batch_sha256"] != prepared[1]["batch_sha256"]
    assert all(p["as_of"]["latest_activity"] == pytest.approx(12) for p in prepared)
    early = {**DRAFT, "issue_date": "2024-08-01"}
    options = post(client, "/prediction-issuances/options", early)
    post(client, "/prediction-issuances", {**early, "input_sha256": options["input_sha256"],
                                            "intent_id": "9" * 32}, 422)


def test_registered_revision_and_replay_after_source_departure(tmp_path):
    registry = tmp_path / "registry.json"
    source = tmp_path / "authorized-august.json"
    doc = json.loads((FIXTURES / "development-daily.json").read_bytes())
    # Stand-in for an operator install. Never contact a provider or read a holdout.
    doc["evidence_kind"] = "provider_observation"
    grant = {"batch_id": source.stem, "title": "Provider import test", "scope": "authorized_august_2024_development",
             "authorization_ref": "test-only grant"}

    def register(version):
        doc["version"] = version
        source.write_text(json.dumps(doc), encoding="utf-8")
        grant["sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
        registry.write_text(json.dumps({"schema_version": "ocean-owner-prediction-batch-registry/v1",
                                        "batches": [grant]}), encoding="utf-8")

    register("v1")
    client = service(tmp_path, registry)
    draft = {**DRAFT, "batch_id": source.stem}
    initial = post(client, "/prediction-batches/import", {"batch_id": source.stem})
    opts = post(client, "/prediction-issuances/options", draft)
    payload = {**draft, "input_sha256": opts["input_sha256"], "intent_id": "2" * 32}
    old = post(client, "/prediction-issuances", payload)
    assert old["result"]["prediction"]["input_mode"] == "retrospective_development_replay"
    register("v2")
    post(client, "/prediction-issuances/options", draft, 409)
    expected = source.read_bytes()
    source.write_bytes(expected + b" ")
    post(client, "/prediction-batches/import", {"batch_id": source.stem}, 409)
    source.write_bytes(expected)
    post(client, "/prediction-batches/import", {"batch_id": source.stem})
    post(client, "/prediction-issuances", {**payload, "intent_id": "3" * 32}, 409)
    fresh = post(client, "/prediction-issuances/options", draft)
    assert fresh["input_sha256"] != opts["input_sha256"]
    previous_import = API + "/prediction-batches/imports/" + initial["import_id"]
    assert client.get(previous_import).status_code == 401
    assert client.get(previous_import, headers=AUTH).json() == initial
    grant["authorization_ref"] = "updated grant"
    register("v3")
    assert client.get(previous_import, headers=AUTH).status_code == 403
    registry.write_text(json.dumps({"schema_version": "ocean-owner-prediction-batch-registry/v1",
                                    "batches": []}), encoding="utf-8")
    assert client.get(previous_import, headers=AUTH).status_code == 404
    source.unlink()
    assert old == post(client, "/prediction-issuances", payload)
    assert old["result"]["prediction"]["version"] == "v1"
