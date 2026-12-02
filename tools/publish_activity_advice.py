"""Export one specifically authorized activity aggregate from the local #179/#189 stores."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app import prediction_issuance as issuance
from app.analysis_support import content_id
from app.fishing_advice import RELEASE_SCHEMA
from app.synthetic_run_store import RunStore


def stores(owner):
    return (
        RunStore(owner.with_name(owner.name + ".batches"), batch_import=True),
        RunStore(owner.with_name(owner.name + ".issuances"), issuance=True),
    )


def create_release(owner, registry, batch_id, issuance_id, *, rehearsal=False):
    imports, forecasts = stores(owner)
    spec, _ = issuance.registered(registry, batch_id)
    if spec.scope != "authorized_august_2024_development":
        raise ValueError("Only explicitly registered provider aggregates may be released")
    body = issuance.import_body(spec)
    record = imports.find(body["intent_id"], content_id(body))
    if record is None:
        raise ValueError("First import this registered revision through #179")
    b = issuance.read_import(imports, registry, record["id"])
    if "public_aggregate" not in b["permissions"]:
        raise ValueError("Provider has not granted public_aggregate permission")
    if ("isolated_software_test" in b["permissions"]) != rehearsal:
        raise ValueError("Evidence scope and isolated test declaration differ")
    if b["batch_sha256"] != "sha256:" + spec.sha256 or b["evidence_kind"] != "authorized_development":
        raise ValueError("Stored batch and current registration differ")
    observations = {
        r["date"]: {k: r[k] for k in ("status", "hours", "area_time", "intensity", "available_at")}
        for r in b["rows"]
    }
    predictions = {}
    if issuance_id:
        issued = forecasts.read(issuance_id)["result"]
        p = issued["prediction"]
        if (
            p["batch_id"] != batch_id or p["batch_sha256"] != b["batch_sha256"]
            or issued["prediction_sha256"] != content_id(p)
            or p["evidence_kind"] != b["evidence_kind"] or p["geometry"] != b["geometry"]
            or p["support_id"] != b["support_id"]
        ):
            raise ValueError("Requested issuance does not match this admitted provider revision")
        for d in p["days"]:
            freeze = p.get("freeze") or {}
            idx = d["lead_days"] - 1
            predictions[d["target_date"]] = {
                "issued_at": p["issued_at"], "input_cutoff": p["as_of"]["cutoff"],
                "input_sha256": p["input_sha256"], "prediction_sha256": issued["prediction_sha256"],
                "method": freeze["methods"][idx] if freeze else "B0",
                "model_artifact": freeze["artifact_ids"][idx] if freeze.get("artifact_ids") else None,
                "method_version": p["method_version"], "lead_days": d["lead_days"],
                "intensity": d["intensity"], "timing_mode": p["input_mode"],
            }
    return {
        "schema_version": RELEASE_SCHEMA, "scope": "isolated_software_test" if rehearsal else "public_provider_aggregate",
        "source": b["source"], "version": b["version"], "source_sha256": b["batch_sha256"],
        "license": b["license"], "support_id": b["support_id"],
        "area": {"center": [b["geometry"]["longitude"], b["geometry"]["latitude"]], "radius_km": b["geometry"]["radius_km"]},
        "observations": observations, "forecasts": predictions,
    }


def write_new(path, data):
    raw = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
    with path.open("xb") as dest:
        dest.write(raw)
    return hashlib.sha256(raw).hexdigest()


def example(work):
    """Isolated operator registration, normal batch import, persisted B0 issuance, public projection."""
    work.mkdir(parents=True, exist_ok=False)
    batch_id = "software-example"
    batch = json.loads((issuance.FIXTURES / "development-daily.json").read_bytes())
    batch.update(evidence_kind="provider_observation", source="ISOLATED TEST public aggregate")
    batch["permissions"].extend(["public_aggregate", "isolated_software_test"])
    digest = write_new(work / (batch_id + ".json"), batch)
    registry = work / "registry.json"
    write_new(registry, {
        "schema_version": "ocean-owner-prediction-batch-registry/v1",
        "batches": [{"batch_id": batch_id, "title": "ISOLATED TEST", "sha256": digest,
                     "scope": "authorized_august_2024_development", "authorization_ref": "CC0 software example"}],
    })
    path = work / "owner.sqlite"
    imports, forecasts = stores(path)
    issuance.import_batch(imports, registry, issuance.BatchRequest(batch_id=batch_id))
    req = issuance.IssuanceRequest(batch_id=batch_id, issue_date="2024-08-07")
    opts = issuance.options(imports, registry, req)
    saved = issuance.submit(imports, forecasts, registry, issuance.IssuanceSubmission(
        **req.model_dump(), input_sha256=opts["input_sha256"], intent_id="1" * 32,
    ))
    return create_release(path, registry, batch_id, saved["id"], rehearsal=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    demo = modes.add_parser("example", help="exercise an isolated test release")
    demo.add_argument("--work", type=Path, required=True, help="new, unused directory")
    publish = modes.add_parser("release", help="export an approved public revision")
    publish.add_argument("--owner-store", required=True, type=Path)
    publish.add_argument("--registry", required=True, type=Path)
    publish.add_argument("--batch-id", required=True)
    publish.add_argument("--issuance-id", help="optional saved #189 ID from this batch")
    publish.add_argument("--output", required=True, type=Path, help="new release file")
    args = parser.parse_args()
    if args.mode == "example":
        data, output = example(args.work), args.work / "release.json"
    else:
        data = create_release(args.owner_store, args.registry, args.batch_id, args.issuance_id)
        output = args.output
    print(json.dumps({"path": str(output.resolve()), "sha256": write_new(output, data), "scope": data["scope"]}))


if __name__ == "__main__":
    main()
