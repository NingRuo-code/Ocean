import json

import pytest
from fastapi.testclient import TestClient

from app import prediction_issuance as issuance
from app.analysis_support import content_id
from app.main import app
from app.config import settings
from tools.publish_activity_advice import create_release, example, stores, write_new


def test_public_daily_query_keeps_vessel_activity_separate_from_catch():
    client = TestClient(app)
    prefix = settings.api_prefix + "/fishing-advice/"
    archived = client.get(prefix + "2024-08-05")
    uncovered = client.get(prefix + "2024-09-05")
    assert archived.status_code == uncovered.status_code == 200
    assert archived.json()["area"] == {"center": [124, 30], "radius_km": 20}
    assert archived.json()["verdict"] == uncovered.json()["verdict"] == "暂时无法判断"
    assert "实际渔获未知" in archived.json()["reason"]
    assert "暂无" in uncovered.json()["reason"]
    assert client.get(prefix + "2024-02-31").status_code == 422


def test_query_binds_area_date_units_source_and_missing_evidence():
    client = TestClient(app)
    endpoint = settings.api_prefix + "/fishing-advice/2024-08-28"
    near = client.get(endpoint, params={"lon":124, "lat":30, "radius_km":20}).json()
    assert near["evidence_id"] == content_id({k: near[k] for k in ("date", "area", "status", "evidence")})
    assert near["status"] == "archive_activity"
    e = near["evidence"]
    assert e["source_url"].startswith("https://zenodo.org/") and "v3.0.0" in e["version"]
    assert e["units"] == "h" and e["observation"]["reported_hours"] > 0
    assert e["observation"]["intensity"] is None and e["observation"]["area_time"] is None
    assert e["forecast"] is None and e["business"]["approved_rule"] is None and e["missing"]
    for query in ({"lon":125}, {"lat":31}, {"radius_km":30}):
        other = client.get(endpoint, params=query).json()
        assert other["status"] == "outside_scope" and other["evidence"]["observation"] is None
        assert other["evidence_id"] != near["evidence_id"]
    for query in ({"lon":181}, {"lat":-91}, {"radius_km":0}, {"radius_km":"inf"}):
        assert client.get(endpoint, params=query).status_code == 422


def test_authorized_projection_from_admitted_batch_and_persisted_forecast(tmp_path, monkeypatch):
    work = tmp_path / "isolated"
    document = example(work)
    path = work / "release.json"
    digest = write_new(path, document)
    monkeypatch.setattr(settings, "advice_release_path", path)
    monkeypatch.setattr(settings, "advice_release_sha256", digest)
    client = TestClient(app)
    prefix = settings.api_prefix + "/fishing-advice/2024-08-"
    for day, status in (("01", "unknown_support"), ("02", "no_effective_area"), ("03", "valid_zero"),
                        ("04", "missing_observation"), ("05", "observed_activity"), ("08", "activity_forecast")):
        response = client.get(prefix + day)
        assert response.status_code == 200, response.text
        row = response.json()
        assert row["status"] == status and row["verdict"] == "暂时无法判断"
        assert row["reason"].startswith("隔离测试") and row["evidence"]["release_sha256"] == digest
    zero = client.get(prefix+"03").json()["evidence"]["observation"]
    assert zero["hours"] == zero["intensity"] == 0 and zero["area_time"] > 0
    assert client.get(prefix+"04").json()["evidence"]["observation"]["intensity"] is None
    forecast = client.get(prefix+"08").json()["evidence"]["forecast"]
    assert forecast["lead_days"] == 1 and forecast["method"] == "B0"
    latest = document["observations"]["2024-08-06"]
    assert forecast["intensity"] == pytest.approx(latest["hours"] / latest["area_time"])
    assert forecast["input_cutoff"] == "2024-08-07T12:00:00Z" and forecast["prediction_sha256"].startswith("sha256:")
    assert forecast["timing_mode"].startswith("retrospective")
    assert client.get(prefix+"08", params={"lon":124.2}).json()["status"] == "outside_scope"
    assert client.get(prefix+"28").json()["evidence"]["scope"] == "public_archive"
    public = json.dumps(document)
    for private in ('"owner_scope"', '"authorization_ref"', '"intent_id"', '"as_of"', '"environment"'):
        assert private not in public
    with pytest.raises(ValueError, match="scope"):
        create_release(work / "owner.sqlite", work / "registry.json", "software-example", None)
    monkeypatch.setattr(settings, "advice_release_sha256", "0" * 64)
    assert client.get(prefix+"08").status_code == 503
    document["observations"]["2024-08-03"]["private_trip_list"] = []
    invalid = work / "invalid.json"
    digest = write_new(invalid, document)
    monkeypatch.setattr(settings, "advice_release_path", invalid)
    monkeypatch.setattr(settings, "advice_release_sha256", digest)
    assert client.get(prefix+"03").status_code == 503


def test_owner_aggregate_grant_does_not_publish_private_observations(tmp_path):
    doc = json.loads((issuance.FIXTURES / "development-daily.json").read_bytes())
    doc["evidence_kind"] = "provider_observation"
    assert "public_aggregate" not in doc["permissions"]
    digest = write_new(tmp_path/"local-only.json", doc)
    registry = tmp_path/"registry.json"
    write_new(registry, {
        "schema_version": "ocean-owner-prediction-batch-registry/v1",
        "batches": [{"batch_id":"local-only", "title":"isolated permissions test", "sha256": digest,
                     "scope":"authorized_august_2024_development", "authorization_ref":"owner-only test"}],
    })
    base = tmp_path/"owner.sqlite"
    imports, _ = stores(base)
    issuance.import_batch(imports, registry, issuance.BatchRequest(batch_id="local-only"))
    with pytest.raises(ValueError, match="public_aggregate"):
        create_release(base, registry, "local-only", None)
