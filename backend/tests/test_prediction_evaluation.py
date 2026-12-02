import hashlib
import json
from copy import deepcopy

import pytest
from fastapi import HTTPException
from test_prediction_issuance import API, AUTH, post, service

from app import prediction_evaluation as evaluation
from app import prediction_issuance as issuance
from app.synthetic_run_store import RunStore

ROUTE = "/baseline-evaluation"


def step(client, action, expected=None, target=None, status=200):
    return post(
        client, ROUTE, {"action": action, "expected_id": expected, "target_batch": target}, status
    )


def prepare(client):
    step(client, "import")
    return step(client, "baseline")["baseline"]


def test_hand_values_asof_partition_and_replay(tmp_path):
    client = service(tmp_path)
    dev = prepare(client)
    assert step(client, "baseline")["baseline"] == dev
    train, *val = dev["data"]["rows"]
    assert train["values"] == {"B0": 3, "B1": None}
    assert train["leads"][0]["truth"] == 0
    assert {x["reason"] for x in train["inputs"]["inputs"]} >= {"unqualified_activity", "selected"}
    assert [r["values"]["B0"] for r in val] == [4, 0, 2]
    assert [r["values"]["B1"] for r in val] == pytest.approx([3, 10 / 3, 8 / 3])
    assert all(r["inputs"]["cutoff"] == r["issue"] + "T12:00:00Z" for r in val)
    assert any(
        x["reason"] == "released_after_cutoff" and x["value"] is None
        for x in val[0]["inputs"]["inputs"]
    )
    for method, maes in [("B0", [5, 2.5, 5.5]), ("B1", [17 / 6, 8 / 3, 23 / 6])]:
        metrics = dev["data"]["metrics"]["validation"][method]
        assert [m["n"] for m in metrics] == [2] * 3
        assert [m["mae"] for m in metrics] == pytest.approx(maes)
    assert dev["data"]["b2"]["status"] == "ineligible"
    assert step(service(tmp_path), "baseline")["baseline"] == dev


def test_frozen_scores_and_owner_history(tmp_path):
    client = service(tmp_path)
    assert client.get(API + ROUTE).status_code == 401
    step(client, "baseline", status=409)
    assert "preceding" in step(client, "issue", status=409)["detail"]
    dev = prepare(client)
    step(client, "freeze", "sha256:" + "9" * 64, status=409)
    freeze = step(client, "freeze", dev["id"])["freeze"]
    assert [c["method"] for c in freeze["data"]["choices"]] == ["B1", "B0", "B1"]
    later, earlier, revised = evaluation.TARGETS
    post(client, "/prediction-batches/import", {"batch_id": later}, 409)
    step(client, "reveal", freeze["id"], later, 409)
    state = step(client, "issue", freeze["id"])
    group = state["issuances"]
    assert group == step(client, "issue", freeze["id"])["issuances"]
    assert not state["first_reveal"]
    assert all(x["status"] == "pending" for s in state["scores"] for x in s["days"])
    for v, expected in zip(
        freeze["data"]["plans"], [[1, 0, 1], [10 / 3, 4, 10 / 3], [5, 4, 5]], strict=True
    ):
        assert [d["intensity"] for d in v["days"]] == pytest.approx(expected)
    step(client, "reveal", group["id"], revised, 409)
    stage = step(client, "reveal", group["id"], later)
    assert [m["n"] for m in stage["metrics"]] == [0, 1, 2]
    assert stage == step(client, "reveal", group["id"], later)
    first = stage["first_reveal"]
    assert all(r["submitted_at"] <= first["at"] for r in group["data"]["runs"])
    initial = step(client, "reveal", group["id"], earlier)
    assert [m["mae"] for m in initial["metrics"]] == pytest.approx([16 / 3, 6.5, 25 / 6])
    final = step(client, "reveal", group["id"], revised)
    assert final == step(client, "reveal", group["id"], earlier)
    assert [m["mae"] for m in final["metrics"]] == pytest.approx([29 / 6, 6, 25 / 6])
    assert [m["n"] for m in final["metrics"]] == [2, 2, 2]
    assert final["first_reveal"] == first
    assert final["issuances"] == group and final["freeze"] == freeze
    assert service(tmp_path).get(API + ROUTE, headers=AUTH).json() == final
    real = client.get(API + ROUTE + "/real-conditions", headers=AUTH).json()
    assert (real["qualified_days"], real["archived_days"], real["historical_windows"]) == (
        0,
        31,
        {"B0": 0, "B1": 0},
    )


def test_reject_cross_partition_event_and_overlap():
    for case in ("contact", "events", "issues"):
        p = deepcopy(evaluation.PARTITION)
        if case == "contact":
            p[case] = None
        else:
            p["test"][case] = p["train"][case]
        with pytest.raises(HTTPException):
            evaluation.members(p)


def test_preexposure_and_input_drift(tmp_path, monkeypatch):
    client = service(tmp_path)
    dev = prepare(client)
    freeze = step(client, "freeze", dev["id"])["freeze"]
    with monkeypatch.context() as m:
        m.setitem(issuance.FIXTURE_HASHES, evaluation.HISTORY, "0" * 64)
        step(client, "issue", freeze["id"], status=409)
    assert client.get(API + "/prediction-issuances", headers=AUTH).json()["runs"] == []
    imports = RunStore(tmp_path / "owner.sqlite.batches", batch_import=True)
    issuance.import_batch(imports, None, issuance.BatchRequest(batch_id=evaluation.TARGETS[0]))
    assert "before" in step(client, "issue", freeze["id"], status=409)["detail"]


def test_late_counterfactual_and_no_final_target_in_development(tmp_path):
    imports = RunStore(tmp_path / "imports", batch_import=True)
    issuance.import_batch(imports, None, issuance.BatchRequest(batch_id=evaluation.DEV))
    batch = deepcopy(evaluation.imported(imports, None, evaluation.DEV))
    row = next(r for r in batch["rows"] if r["date"] == "2024-08-11")
    row["intensity"] = 900
    dev = evaluation.baseline(batch, evaluation.PARTITION)
    assert dev["rows"][1]["values"] == {"B0": 4, "B1": 3}
    assert dev["rows"][2]["values"]["B1"] > 200
    next(r for r in batch["rows"] if r["date"] == "2024-08-17")["available_at"] = (
        "2024-08-19T00:00:00Z"
    )
    late = evaluation.baseline(batch, evaluation.PARTITION)["rows"][-1]["leads"][-1]
    assert (
        late["truth"] is None and late["label_status"] == "target_unavailable_by_partition_cutoff"
    )
    row["date"] = "2024-08-24"
    with pytest.raises(HTTPException, match="outside"):
        evaluation.baseline(batch, evaluation.PARTITION)


def test_interrupted_scoring_retries_same_reveal_without_partial_scores(tmp_path, monkeypatch):
    client = service(tmp_path)
    dev = prepare(client)
    frozen = step(client, "freeze", dev["id"])["freeze"]
    group = step(client, "issue", frozen["id"])["issuances"]
    fn = evaluation.scoring.append

    def interrupted(*args, **kwargs):
        if args[4] == group["data"]["runs"][1]["id"]:
            raise issuance.reject(409, "simulated interruption")
        return fn(*args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(evaluation.scoring, "append", interrupted)
        step(client, "reveal", group["id"], evaluation.TARGETS[0], 409)
    saved = client.get(API + ROUTE, headers=AUTH).json()
    assert saved["first_reveal"] and all(not v["history"] for v in saved["scores"])
    retried = step(client, "reveal", group["id"], evaluation.TARGETS[0])
    assert retried["first_reveal"] == saved["first_reveal"]
    assert [m["n"] for m in retried["metrics"]] == [0, 1, 2]
    monkeypatch.setattr(evaluation, "technical_version", lambda: "sha256:" + "0" * 64)
    assert "protocol" in step(client, "reveal", group["id"], evaluation.TARGETS[1], 409)["detail"]


def test_development_authority_adapter_with_isolated_mock_provider(tmp_path, monkeypatch):
    document = json.loads((issuance.FIXTURES / "evaluation-development.json").read_bytes())
    document["evidence_kind"] = "provider_observation"
    key = "mock-provider-august"
    data = tmp_path / (key + ".json")
    data.write_text(json.dumps(document), encoding="utf8")
    raw_hash = hashlib.sha256(data.read_bytes()).hexdigest()
    spec = {
        "title": "test only",
        "scope": "authorized_august_2024_development",
        "authorization_ref": "test grant",
        "batch_id": key,
        "sha256": raw_hash,
    }
    catalog = tmp_path / "registry.json"
    catalog.write_text(
        json.dumps(
            {"schema_version": "ocean-owner-prediction-batch-registry/v1", "batches": [spec]}
        )
    )
    client = service(tmp_path, catalog)

    def preview():
        return client.get(API + ROUTE + "/real-conditions", headers=AUTH).json()

    def run(audit, status=200):
        return post(
            client, ROUTE + "/development-baseline", {"expected_id": audit["admission_id"]}, status
        )

    assert run(preview(), 409)
    post(client, "/prediction-batches/import", {"batch_id": key})
    inv = evaluation.inventory()
    register = inv["register"]
    monkeypatch.setattr(evaluation, "inventory", lambda: inv)
    evidence = "sha256:" + "1" * 64
    for dest, src in (("training", "train"), ("validation", "validation")):
        register[dest + "_manifest"] = {
            **deepcopy(evaluation.PARTITION[src]),
            "membership_evidence": evidence,
        }
    binding = {
        "batch_id": key,
        "batch_sha256": "sha256:" + raw_hash,
        "support_id": document["support_id"],
        "isolation_evidence": evidence,
        "contact_evidence": evidence,
        "initial_freeze": evidence,
        "reserved_events": ["held-out"],
        "timing_mode": "verified_as_of",
        "source_timing": [],
    }
    register["event_and_spatial_isolation"] = binding
    assert any("publication" in b for b in preview()["blockers"])
    binding["timing_mode"] = "retrospective_development_replay"
    audit = preview()
    assert audit["blockers"] == []
    result = run(audit)
    assert result["data"]["scope"] == "retrospective_development_replay"
    assert result["data"]["metrics"]["validation"]["B0"][1]["mae"] == 2.5
    assert run(audit) == result and preview()["real_baseline_run"] == result["id"]
    binding["reserved_events"].append("train-a")
    assert any("shared" in b for b in preview()["blockers"])
    assert run(audit, 409)
    binding["reserved_events"].pop()
    binding["timing_mode"] = "verified_as_of"
    binding["source_timing"] = [
        {"source": source, "version": "v1", "evidence": evidence}
        for source in {document["source"], *(r["source"] for r in document["environment"])}
    ]
    assert run(preview())["data"]["scope"] == "verified_as_of"
    assert run(audit, 409)
