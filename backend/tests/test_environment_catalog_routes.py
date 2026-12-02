import json
import shutil
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import settings
from app.owner_environment_catalog import create_environment_catalog_router

BASE = "/api/query/known-cases/environment"
OWNER = {"Authorization": "Bearer catalog-owner"}
PUBLIC = BASE + "/catalog?reference_date=2024-08-08"
SEASONAL = BASE + "/catalog/seasonal"
SEARCH = {
    "reference_date": "2024-08-08",
    "region_version": "east-china-sea-120-128E-27-34N/v1",
    "range_version": "wgs84-circle-grid-centres/v1",
    "longitude": 124,
    "latitude": 30,
    "radius_km": 20,
}


def service(tmp_path, **extra):
    current = settings.model_copy(
        update={
            "monthly_execution_token": SecretStr("catalog-owner"),
            "owner_environment_catalog_store_path": tmp_path / "catalog.sqlite",
            **extra,
        }
    )
    app = FastAPI()
    app.include_router(create_environment_catalog_router(current))
    return TestClient(app)


def test_absent_catalog_public_read_never_initializes_or_discloses(tmp_path):
    client = service(tmp_path)
    result = client.get(PUBLIC)
    assert result.status_code == 404 and set(result.json()) == {"detail"}
    assert client.get(SEASONAL, params=SEARCH).status_code == 404
    assert not (tmp_path / "catalog.sqlite").exists()
    assert client.post(BASE + "/owner/options").status_code == 401
    assert client.post(BASE + "/owner/runs", json={}).status_code == 401


def test_seasonal_lookup_pages_real_registered_aggregates(tmp_path, monkeypatch):
    from app import environment_catalog as science
    from app import environment_features as features

    source = Path(__file__).resolve().parents[2] / "data/raw/front/2024"
    names = [f"front_location202408{day}.nc" for day in ("05", "06", "07")]
    if not all((source / name).is_file() for name in names):
        pytest.skip("Registered Zenodo 5–7 August archive members are absent")
    raw = tmp_path / "raw"
    members = raw / "front/2024"
    members.mkdir(parents=True)
    for name in names:
        shutil.copyfile(source / name, members / name)
    registry = tmp_path / "registry.json"
    shutil.copyfile(science.EXAMPLE, registry)
    client = service(tmp_path, raw_data_dir=raw, owner_preparation_registry_path=registry)
    options = client.post(BASE + "/owner/options", headers=OWNER)
    assert options.status_code == 200, options.text
    built = client.post(
        BASE + "/owner/runs", headers=OWNER, json={"intent_id": "d" * 32, **options.json()}
    )
    assert built.json()["state"] == "completed", built.text

    def forbidden(**_):
        pytest.fail("Seasonal lookup reached raw inputs")

    query = {**SEARCH, "limit": 1}
    with monkeypatch.context() as patch:
        patch.setattr(science, "freeze_environment_catalog", forbidden)
        first = client.get(SEASONAL, params=query)
        assert first.status_code == 200, first.text
        assert first.headers["cache-control"] == "no-store"
        pages = [first.json()]
        for _ in range(2):
            page = client.get(SEASONAL, params={**query, "cursor": pages[-1]["next_cursor"]})
            assert page.status_code == 200, page.text
            pages.append(page.json())
    assert [page["candidates"][0]["date"] for page in pages] == [
        "2024-08-07",
        "2024-08-06",
        "2024-08-05",
    ]
    assert all(page["status"] == "available" and page["total"] == 3 for page in pages)
    assert len({page["query_id"] for page in pages}) == 1
    assert len({page["page_id"] for page in pages}) == 3 and pages[-1]["next_cursor"] is None
    assert all(page["candidates"][0]["support"]["valid_grid_centres"] == 48 for page in pages)
    assert all(page["candidates"][0]["front_grid_centres"] == 0 for page in pages)
    cursor = pages[0]["next_cursor"]
    for changed in ({"reference_date": "2024-08-09"}, {"limit": 2}, {"radius_km": 30}):
        assert (
            client.get(SEASONAL, params={**query, **changed, "cursor": cursor}).status_code == 409
        )
    for changed in (
        {"region_version": "unknown/v1"},
        {"range_version": "view-bbox/v1"},
        {"radius_km": 30},
    ):
        body = client.get(SEASONAL, params={**SEARCH, **changed}).json()
        assert body["status"] == "unsupported_condition" and body["total"] == 0
    assert client.get(SEASONAL, params={**query, "limit": 4}).status_code == 422
    assert client.get(SEASONAL, params={**query, "bbox": "120,27,128,34"}).status_code == 422

    empty = client.get(SEASONAL, params={**SEARCH, "reference_date": "2025-01-01"}).json()
    assert empty["status"] == "empty" and empty["total"] == 0
    assert {row["reason"] for row in empty["excluded"]} == {"outside_season"}
    first_case = pages[0]["candidates"][0]
    feature_query = {
        **SEARCH,
        "reference_date": "2024-08-07",
        "exclude_case_id": first_case["case_id"],
        "exclude_result_id": first_case["source_result_id"],
        "feature_profile": "sst-with-front-grid-count/v1",
    }
    comparison = client.get(SEASONAL, params=feature_query)
    assert comparison.status_code == 200, comparison.text
    evidence = comparison.json()
    assert evidence["comparison"]["status"] == "available"
    assert evidence["comparison"]["reference"]["date"] == "2024-08-07"
    sst_source = evidence["candidates"][0]["comparison"]["features"]["sst_grid_mean"]["candidate"][
        "source"
    ]
    assert sst_source["analysis_time_utc"] == "2024-08-06T12:00:00Z"
    assert sst_source["file_time_coverage_utc"] == ["2024-08-06T12:00:00Z"] * 2
    assert sst_source["time_basis"] == "nominal_l4_analysis_time"
    assert sst_source["composite_input_window_utc"] is None
    assert (
        sst_source["grid_centre_observation_time_utc"] is None
        and "observation_time" not in sst_source
    )
    assert [c["date"] for c in evidence["candidates"]] == ["2024-08-06", "2024-08-05"]
    assert [
        c["comparison"]["features"]["sst_grid_mean"]["difference"] for c in evidence["candidates"]
    ] == [0.119, 0.128]
    assert all(
        c["comparison"]["features"]["front_grid_centres"]["difference"] == 0
        for c in evidence["candidates"]
    )
    feature_first = client.get(SEASONAL, params={**feature_query, "limit": 1}).json()
    assert feature_first["next_cursor"] and feature_first["candidates"][0]["date"] == "2024-08-06"
    assert (
        client.get(
            SEASONAL, params={**feature_query, "limit": 1, "cursor": feature_first["next_cursor"]}
        ).json()["candidates"][0]["date"]
        == "2024-08-05"
    )
    assert (
        client.get(
            SEASONAL, params={**feature_query, "exclude_result_id": "sha256:" + "a" * 64}
        ).status_code
        == 409
    )
    assert (
        client.get(
            SEASONAL, params={**SEARCH, "feature_profile": "front-grid-count/v1"}
        ).status_code
        == 422
    )

    original = registry.read_bytes()
    grant = json.loads(original)
    next(row for row in grant["sources"] if row["source_id"] == "noaa_sst_blended_daily")[
        "access_level"
    ] = "private"
    registry.write_text(json.dumps(grant), encoding="utf-8")
    assert (
        client.get(
            SEASONAL, params={**feature_query, "limit": 1, "cursor": feature_first["next_cursor"]}
        ).status_code
        == 409
    )
    missing = client.get(SEASONAL, params=feature_query).json()
    assert missing["comparison"]["status"] == "reference_unavailable" and missing["total"] == 0
    assert (
        missing["comparison"]["features"]["sst_grid_mean"]["reference_issue"]
        == "sst_public_grant_unavailable"
    )
    assert "Geo_Polar_Blended" not in json.dumps(missing)
    assert client.get(SEASONAL, params=query).json() == first.json()
    registry.write_bytes(original)

    with monkeypatch.context() as patch:
        current = features.public_sst_policy_id(registry)
        observed_policies = iter((current, None))
        patch.setattr(features, "public_sst_policy_id", lambda _: next(observed_policies))
        withdrawn_during_comparison = client.get(SEASONAL, params=feature_query).json()
        assert withdrawn_during_comparison["comparison"]["status"] == "reference_unavailable"
        assert "Geo_Polar_Blended" not in json.dumps(withdrawn_during_comparison)
    excluded = client.get(
        SEASONAL, params={**SEARCH, "exclude_result_id": first_case["source_result_id"]}
    ).json()
    assert excluded["total"] == 2 and excluded["excluded"][0]["reason"] == "query_source"

    (members / names[-1]).unlink()
    options = client.post(BASE + "/owner/options", headers=OWNER)
    rebuilt = client.post(
        BASE + "/owner/runs", headers=OWNER, json={"intent_id": "e" * 32, **options.json()}
    )
    assert rebuilt.json()["state"] == "completed", rebuilt.text
    assert client.get(SEASONAL, params={**query, "cursor": cursor}).status_code == 409
    partial = client.get(SEASONAL, params=SEARCH).json()
    assert partial["status"] == "partial" and partial["total"] == 2
    assert partial["scope"]["indexed_days"]["2024-08-07"] == "not_prepared"
    assert partial["excluded"][0]["reason"] == "not_prepared"
    assert partial["library_version"] != pages[0]["library_version"]
    monkeypatch.setattr(science, "public_policy_id", lambda **_: "sha256:" + "1" * 64)
    assert client.get(SEASONAL, params=SEARCH).status_code == 404


def test_real_owner_build_replay_failure_and_public_read_without_raw(tmp_path, monkeypatch):
    from app import environment_catalog as science

    root = Path(__file__).resolve().parents[2] / "data/raw"
    if not all(
        (root / f"front/2024/front_location202408{day}.nc").is_file() for day in ("05", "06", "07")
    ):
        pytest.skip("Registered Zenodo 5–7 August archive members are absent")
    client = service(tmp_path, raw_data_dir=root)
    options = client.post(BASE + "/owner/options", headers=OWNER)
    assert options.status_code == 200, options.text
    assert not (tmp_path / "catalog.sqlite").exists()
    body = {"intent_id": "a" * 32, **options.json()}
    build = science.build_environment_catalog
    calls = []

    def counted(material):
        calls.append(material.input_id)
        return build(material)

    monkeypatch.setattr(science, "build_environment_catalog", counted)
    result = client.post(BASE + "/owner/runs", headers=OWNER, json=body)
    assert result.status_code == 200 and result.json()["state"] == "completed", result.text
    assert len(calls) == 1
    assert client.post(BASE + "/owner/runs", headers=OWNER, json=body).json() == result.json()
    assert len(calls) == 1
    expected = client.get(PUBLIC)
    assert expected.status_code == 200, expected.text
    rows = expected.json()["candidates"]
    assert [c["date"] for c in rows] == ["2024-08-05", "2024-08-06", "2024-08-07"]
    assert all(
        c["response_status"] == "unavailable" and c["sst_status"] == "unavailable" for c in rows
    )
    assert "intent_id" not in expected.text and result.json()["id"] not in expected.text
    assert len(client.get(PUBLIC.replace("08-08", "08-06")).json()["candidates"]) == 1

    def read_failed(*_):
        raise OSError("archive reader unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(science.tracking, "extract_registered_front_day", read_failed)
        unreadable = client.post(
            BASE + "/owner/runs", headers=OWNER, json={**body, "intent_id": "c" * 32}
        )
        assert unreadable.status_code == 200 and unreadable.json()["state"] == "failed"
        assert client.get(PUBLIC).json() == expected.json()

    def failed(_):
        raise ValueError("private exception")

    monkeypatch.setattr(science, "build_environment_catalog", failed)
    failure = client.post(BASE + "/owner/runs", headers=OWNER, json={**body, "intent_id": "b" * 32})
    assert failure.status_code == 200 and failure.json()["state"] == "failed"
    assert "private exception" not in failure.text

    def forbidden(**_):
        pytest.fail("A read or replay reached raw inputs")

    monkeypatch.setattr(science, "freeze_environment_catalog", forbidden)
    assert client.get(PUBLIC).json() == expected.json()
    assert client.post(BASE + "/owner/runs", headers=OWNER, json=body).json() == result.json()
    assert client.get(BASE + "/owner/intents/" + body["intent_id"]).status_code == 401
    assert (
        client.get(BASE + "/owner/intents/" + body["intent_id"], headers=OWNER).json()
        == result.json()
    )
    monkeypatch.setattr(science, "public_policy_id", lambda **_: "sha256:" + "1" * 64)
    hidden = client.get(PUBLIC)
    assert hidden.status_code == 404 and set(hidden.json()) == {"detail"}
    assert all(c["case_id"] not in hidden.text for c in rows)
