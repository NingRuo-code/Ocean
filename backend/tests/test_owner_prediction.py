"""Verify the registered persistence example through the existing owner service."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import settings
from app.monthly_analysis import create_monthly_router

API = "/api/query/monthly-analysis/owner-runs"
AUTH = {"Authorization": "Bearer forecast-test"}
PURPOSE = "known_activity_persistence"
DRAFT = {"issue_date": "2024-08-05", "longitude": 124.6, "latitude": 30.2, "radius_km": 20}


def test_comparison_is_frozen_across_restart_and_repeated_intent(tmp_path, monkeypatch):
    from app import prediction_development as dev

    client = service(tmp_path)
    payload = DRAFT | {"sample_id": dev.SAMPLE}
    options = client.post(API + "/prediction-options", headers=AUTH, json=payload).json()
    submission = {"intent_id":"1"*32,"input_sha256":options["input_sha256"],"request":options["request"]}
    first = client.post(API, headers=AUTH,json=submission).json()
    assert first["result"]["comparison"]["leads"][0]["models"]["ridge_base"]["model_id"].startswith("sha256:")
    def forbidden(*args):
        raise AssertionError("read or duplicate must not fit a model")
    monkeypatch.setattr(dev,"fit",forbidden)
    fresh=service(tmp_path)
    assert fresh.post(API,headers=AUTH,json=submission).json()==first
    url=API+"/"+first["id"]
    assert fresh.get(url,params={"purpose":PURPOSE}).status_code==401
    assert fresh.get(url,params={"purpose":PURPOSE},headers=AUTH).json()==first
    assert fresh.get(API+"/history",params={"purpose":PURPOSE},headers=AUTH).json()["total"]==1


def service(tmp_path):
    app = FastAPI()
    app.include_router(create_monthly_router(settings.model_copy(update={
        "owner_prediction_run_store_path": tmp_path / "prediction.sqlite",
        "monthly_execution_token": SecretStr("forecast-test"),
    })))
    return TestClient(app)


def test_real_review_persists_blind_blockers_without_model_or_score(tmp_path, monkeypatch):
    client = service(tmp_path)
    route = API + "/prediction-reviews"
    review = client.get(API + "/prediction-readiness/2024-10-31", headers=AUTH).json()
    body = {"issue": review["issue"], "input_version": review["review_id"]}
    assert review["contact"] == "uncertain_by_group"
    assert [s["ticket"] for s in review["gates"] if s["missing"]] == [184, 190, 191, 193]
    assert all(r["mae"] is None and r["label_status"] == "sealed" for r in review["targets"])
    assert client.post(route, json=body).status_code == client.get(route).status_code == 401
    assert client.post(route, headers=AUTH, json={**body, "eligible":True}).status_code == 422
    assert client.post(route, headers=AUTH, json={**body, "input_version":"sha256:"+"0"*64}).status_code == 409
    saved = client.post(route, headers=AUTH, json=body).json()
    assert saved["result"]["review"] == review
    fresh = service(tmp_path)
    assert fresh.post(route, headers=AUTH, json=body).json() == saved
    assert len(fresh.get(route,headers=AUTH).json()["runs"]) == 1
    from app import prediction_readiness
    monkeypatch.setattr(prediction_readiness,"REPORTS",tmp_path)
    assert fresh.get(route+"/"+saved["id"]).status_code == 401
    assert fresh.get(route+"/"+saved["id"],headers=AUTH).json() == saved


def test_known_persistence_explicit_owner_submission_and_reopen(tmp_path):
    client = service(tmp_path)
    options = client.post(API + "/prediction-options", headers=AUTH, json=DRAFT)
    assert options.status_code == 200, options.text
    assert not (tmp_path / "prediction.sqlite").exists()
    offered = options.json()
    body = {"intent_id": "a" * 32, "request": offered["request"], "input_sha256": offered["input_sha256"]}
    assert client.post(API, json=body).status_code == 401
    first = client.post(API, headers=AUTH, json=body)
    assert first.status_code == 200, first.text
    record = first.json()
    assert record["state"] == "completed"
    forecast = record["result"]["prediction"]
    assert forecast["issued_at"] == "2024-08-05T12:00:00Z"
    assert forecast["last_observation"]["date"] == "2024-08-04"
    assert [(row["lead_days"], row["target_date"], row["intensity"]) for row in forecast["days"]] == [
        (1, "2024-08-06", 2), (2, "2024-08-07", 2), (3, "2024-08-08", 2),
    ]
    scores = record["result"]["evaluation"]["days"]
    assert [(row["observed_intensity"], row["mae"], row["n"]) for row in scores] == [
        (3, 1, 1), (0, 2, 1), (2.5, 0.5, 1),
    ]
    assert client.post(API, headers=AUTH, json=body).json() == record
    fresh = service(tmp_path)
    args = {"purpose": PURPOSE}
    assert fresh.get(API + "/" + record["id"], params=args).status_code == 401
    assert fresh.get(API + "/" + record["id"], headers=AUTH, params=args).json() == record
    assert fresh.get(API + "/history", headers=AUTH, params=args).json()["total"] == 1

def test_prediction_rejects_unregistered_conditions_and_separates_missing_score(tmp_path):
    client = service(tmp_path)
    for changes in ({"radius_km": 30}, {"longitude": 124.7}, {"issue_date": "2024-08-07"},
                    {"leads": [1, 3]}, {"sample_id": "closed-final-test"}):
        assert client.post(API + "/prediction-options", headers=AUTH, json=DRAFT | changes).status_code == 422
    assert not (tmp_path / "prediction.sqlite").exists()

    options = client.post(API + "/prediction-options", headers=AUTH,
                          json=DRAFT | {"issue_date": "2024-08-06"}).json()
    body = {"intent_id": "b" * 32, "input_sha256": options["input_sha256"], "request": options["request"]}
    changed = body | {"input_sha256": "sha256:" + "0" * 64}
    assert client.post(API, headers=AUTH, json=changed).status_code == 409
    assert not (tmp_path / "prediction.sqlite").exists()
    result = client.post(API, headers=AUTH, json=body).json()["result"]
    assert result["prediction"]["last_observation"]["date"] == "2024-08-04"
    assert [row["intensity"] for row in result["prediction"]["days"]] == [2, 2, 2]
    assert result["evaluation"]["status"] == "partial"
    assert [(row["status"], row["mae"], row["n"]) for row in result["evaluation"]["days"]] == [
        ("scored", 2, 1), ("scored", 0.5, 1), ("unobserved", None, 0),
    ]


def test_prediction_preserves_prior_success_when_next_calculation_fails(tmp_path, monkeypatch):
    from app import owner_prediction

    client = service(tmp_path)
    options = client.post(API + "/prediction-options", headers=AUTH, json=DRAFT).json()
    body = {"intent_id": "c" * 32, "input_sha256": options["input_sha256"], "request": options["request"]}
    success = client.post(API, headers=AUTH, json=body).json()
    assert success["state"] == "completed"
    calls = []

    def fail(request):
        calls.append(request)
        raise ArithmeticError("test injected execution failure")

    monkeypatch.setattr(owner_prediction, "calculate", fail)
    args = {"purpose": PURPOSE}
    assert client.get(API + "/" + success["id"], headers=AUTH, params=args).json() == success
    assert client.get(API + "/history/" + success["id"] + "/evidence",
                      headers=AUTH, params=args).json()["aggregate"]["evaluation"]["days"][1]["mae"] == 2
    assert not calls
    failure_body = body | {"intent_id": "d" * 32}
    failure = client.post(API, headers=AUTH, json=failure_body).json()
    assert failure["state"] == "failed" and failure["result"] is None
    assert client.post(API, headers=AUTH, json=failure_body).json() == failure
    assert client.get(API + "/" + success["id"], headers=AUTH, params=args).json() == success
    assert len(calls) == 1

def test_prediction_admission_does_not_queue_another_calculation_or_block_other_reads(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from app import owner_prediction

    started, release = Event(), Event()
    actual_calculate = owner_prediction.calculate

    def controlled_calculation(request):
        started.set()
        assert release.wait(5)
        return actual_calculate(request)

    monkeypatch.setattr(owner_prediction, "calculate", controlled_calculation)
    with service(tmp_path) as client, ThreadPoolExecutor(max_workers=2) as pool:
        preview = client.post(API + "/prediction-options", headers=AUTH, json=DRAFT).json()
        body = {"intent_id": "e" * 32, "input_sha256": preview["input_sha256"], "request": preview["request"]}
        pending = pool.submit(client.post, API, headers=AUTH, json=body)
        assert started.wait(4)
        try:
            competing = client.post(API, headers=AUTH, json=body | {"intent_id": "f" * 32})
            assert competing.status_code == 503 and competing.headers["Retry-After"] == "1"
            assert client.get(API, headers=AUTH, params={"purpose": PURPOSE}).json()["runs"] == []
            duplicate = pool.submit(client.post, API, headers=AUTH, json=body)
        finally:
            release.set()
        first, second = pending.result(timeout=6), duplicate.result(timeout=6)
        assert first.status_code == second.status_code == 200
        assert first.json() == second.json()
        assert len(client.get(API, headers=AUTH, params={"purpose": PURPOSE}).json()["runs"]) == 1
