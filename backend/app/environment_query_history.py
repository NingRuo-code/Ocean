"""Owner snapshots of explicit seasonal reads, with #120 references in one transaction."""

import re
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Response
from pydantic import Field

from .analysis_support import content_id, decode_controlled_json
from .comparison_models import Identity
from .environment_catalog import StaleSeasonalCursor, seasonal_page
from .monthly_models import ClosedModel
from .owner_artifact_references import change_reference, protection_status, reference_rows
from .owner_environment_catalog import SeasonalQuery, unavailable
from .owner_preparation_store import PreparationStore
from .owner_task_evidence import artifact_role, path_state, task_evidence
from .synthetic_run_store import RunStoreError

SCHEMA = "ocean-owner-environment-query/v1"
MAX_QUERIES = 64
MAX_RECORD_BYTES = 65_536
SST_PROFILE = "sst-with-front-grid-count/v1"
IDENTITY_PATTERN = re.compile(r"sha256:[0-9a-f]{64}")


class CaptureQuery(SeasonalQuery):
    # This payload can recognize a combined #163 deployment without changing the public query model.
    feature_profile: Literal["front-grid-count/v1", "sst-with-front-grid-count/v1"] | None = None


class QueryCapture(ClosedModel):
    query_id: Identity
    library_version: Identity
    request: CaptureQuery
    shown_result_ids: Annotated[list[Identity], Field(max_length=3)]


class QueryReference(ClosedModel):
    active: bool


def _table_exists(db):
    return db is not None and db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='environment_query_history'"
    ).fetchone() is not None


def _checked(row):
    value = decode_controlled_json(row[2], MAX_RECORD_BYTES)
    if value["id"] != row[0] or value["schema_version"] != SCHEMA or content_id(value) != row[1]:
        raise RunStoreError("unavailable")
    return value, row[1]


def _find(db, identity):
    if not _table_exists(db):
        return None
    row = db.execute("SELECT id,digest,payload FROM environment_query_history WHERE id=?",
                     (identity,)).fetchone()
    return _checked(row) if row else None


def _feature_service():
    try:
        from . import environment_features
    except ImportError:
        return None
    return environment_features


def _comparison_context(profile, registry):
    if profile is None:
        return {}
    service = _feature_service()
    if service is None or profile not in service.PROFILES:
        raise unavailable(409, "This feature profile is not enabled for frozen seasonal queries")
    if profile == SST_PROFILE:
        sst, reason = service.published_sst(registry)
        if sst is None:
            status = 404 if reason == "sst_public_grant_unavailable" else 409
            raise unavailable(status, "Registered feature evidence unavailable")
        return {"sst_context": (sst, None)}
    return {}


def _verify_comparison(profile, comparison, matched, context):
    if profile is None:
        return
    if comparison is None or comparison.get("profile") != profile:
        raise unavailable(409, "Frozen feature comparison is not supported by this seasonal index")
    if not context:
        return
    sst = context["sst_context"][0]
    if comparison.get("sst_snapshot_id") != sst["id"]:
        raise unavailable(409, "Seasonal feature evidence changed; start a new search")
    for row in matched:
        pair = row["comparison"]["features"]["sst_grid_mean"]
        for key, day in (("reference", comparison["reference"]["date"]), ("candidate", row["date"])):
            item = pair[key]
            source = item["source"]
            registered = sst["rows"][day]
            if (source["id"] != "noaa_sst_blended_daily" or source["snapshot_id"] != sst["id"]
                    or source["member_sha256"] != "sha256:" + registered["member_sha256"]
                    or item["value"] != registered["mean_milli_c"] / 1000):
                raise unavailable(409, "Candidate feature does not match its registered source")


def _snapshot(catalog_record, capture, identity, registry):
    catalog = catalog_record["result"]["catalog"]
    request = capture.request.model_dump(mode="json", exclude={"cursor"})
    profile = capture.request.feature_profile
    if profile is None:
        request.pop("feature_profile", None)
    if capture.request.cursor is not None:
        raise unavailable(409, "Capture must identify the original query without a cursor")
    if capture.library_version != catalog["library_version"]:
        raise unavailable(409, "Seasonal query or catalog changed; start a new search")
    case_id, result_id = request["exclude_case_id"], request["exclude_result_id"]
    if (case_id is not None or result_id is not None) and not any(
        (case_id is None or row["case_id"] == case_id)
        and (result_id is None or row["source_result_id"] == result_id)
        for row in catalog["candidates"]
    ):
        raise unavailable(409, "Excluded reference must identify a registered result")
    context = _comparison_context(profile, registry)

    def reconstruct(cursor):
        try:
            return seasonal_page(catalog, request, cursor, **context)
        except StaleSeasonalCursor:
            raise unavailable(409, "Seasonal query or catalog changed; start a new search") from None

    page = reconstruct(None)
    if (capture.query_id != page["query_id"] or capture.library_version != page["library_version"]
            or page["status"] == "unsupported_condition"):
        raise unavailable(409, "Seasonal query or catalog changed; start a new search")
    matched = list(page["candidates"])
    cursor = page["next_cursor"]
    while cursor:
        next_page = reconstruct(cursor)
        matched.extend(next_page["candidates"])
        cursor = next_page["next_cursor"]
    shown = capture.shown_result_ids
    expected = [entry["source_result_id"] for entry in matched[:len(shown)]]
    if shown != expected or (matched and not shown):
        raise unavailable(409, "Displayed candidates do not match the registered seasonal query")
    comparison = page.get("comparison")
    _verify_comparison(profile, comparison, matched, context)
    sst = context.get("sst_context", (None,))[0]
    source_members = [{"date": row["date"], "sha256": row["source"]["member_sha256"]}
                      for row in catalog["candidates"]]
    return {
        "schema_version": SCHEMA, "id": identity, "captured_at": datetime.now(UTC).isoformat(),
        "query_id": capture.query_id, "request": request, "scope": page["scope"],
        "status": page["status"], "total": page["total"], "candidates": matched[:len(shown)],
        "catalog_run_id": catalog_record["id"], "catalog_result_id": catalog_record["result"]["result_id"],
        "members": source_members, "research_ready": False, "comparison": comparison,
        "feature_grants": {"sst": sst["policy_id"]} if sst else {},
        "versions": {
            "library": page["library_version"], "source_input": catalog["input_id"],
            "index": content_id({"scope": page["scope"], "all_candidate_ids": [
                row["source_result_id"] for row in catalog["candidates"]
            ]}),
            "source": catalog["candidates"][0]["source"]["source_version"],
            "aggregate": page["aggregate_method_version"], "search": page["method_version"],
            "comparison": comparison["schema_version"] if comparison else None,
            "sst_snapshot": sst["id"] if sst else None, "policy": catalog["policy_id"],
        },
    }


def attach_environment_query_history(router, settings, catalog_store, authorize, current_record, auth):
    store = PreparationStore(settings.owner_preparation_store_path)
    other_paths = (settings.case_store_path, settings.synthetic_run_store_path,
                   settings.qualified_distance_run_store_path, settings.owner_tracking_run_store_path,
                   settings.owner_environment_catalog_store_path)
    if catalog_store.path is None or store.path in {Path(path).absolute() for path in other_paths if path}:
        store = PreparationStore(None)
    prefix = "/owner/query-history"

    def controlled(work):
        try:
            return work()
        except RunStoreError as exc:
            status = {"not_found": 404, "capacity": 409}.get(str(exc), 503)
            raise unavailable(status, "Seasonal query history unavailable") from None

    def still_allowed(policy):
        if authorize() != policy:
            raise unavailable(404, "Environment catalog unavailable")

    def sst_policy():
        service = _feature_service()
        return service.public_sst_policy_id(settings.owner_preparation_registry_path) if service else None

    def needed_sst_policy(record):
        needed = record.get("feature_grants", {}).get("sst")
        if record["request"].get("feature_profile") == SST_PROFILE and (
            not isinstance(needed, str) or not IDENTITY_PATTERN.fullmatch(needed)
        ):
            raise RunStoreError("unavailable")
        return needed

    def verify_feature_access(record):
        needed = needed_sst_policy(record)
        if needed is not None and sst_policy() != needed:
            raise unavailable(404, "Registered feature evidence unavailable")

    def view(db, stored, policy):
        record, digest = stored
        verify_feature_access(record)
        artifact = record["catalog_result_id"]
        protection = protection_status(db, artifact)
        active = any(kind == "shared_task" and reference == record["id"]
                     for kind, reference, _ in reference_rows(db, artifact))
        try:
            catalog = catalog_store.read(record["catalog_run_id"])
            snapshot_state = "stored" if catalog["result"]["result_id"] == artifact else "unverified"
        except RunStoreError as exc:
            snapshot_state = "missing" if str(exc) == "not_found" else "unknown"
        sources = []
        for member in record["members"]:
            day = date.fromisoformat(member["date"])
            path = settings.raw_data_dir / f"front/{day:%Y}/front_location{day:%Y%m%d}.nc"
            sources.append({"date": member["date"], "identity": member["sha256"],
                            "state": path_state(path) if member["sha256"] else "not_registered"})
        source_state = ("missing" if any(row["state"] == "missing" for row in sources) else
                        "unknown" if any(row["state"] == "unknown" for row in sources) else
                        "present_unverified")
        evidence = task_evidence(
            digest, record["id"], "seasonal_environment_query", "completed", record["versions"],
            {"status": record["status"], "total": record["total"], "shown": len(record["candidates"])},
            [
                artifact_role("aggregate_result", "stored", identity=digest, readable=True),
                artifact_role("ordinary_artifact", snapshot_state, identity=artifact,
                              readable=snapshot_state == "stored", protection=protection),
                artifact_role("source_data", source_state, identity=record["versions"]["source_input"], source=True),
            ],
        )
        still_allowed(policy)
        verify_feature_access(record)
        return {"record": record, "evidence": evidence,
                "reference": {"active": active, "state": protection["state"],
                              "active_references": protection["active_references"]},
                "sources": sources, "freshness": "unknown",
                "policy_status": "same" if record["versions"]["policy"] == policy else "changed_verified"}

    @router.post(prefix, dependencies=auth)
    def save(capture: QueryCapture, response: Response):
        response.headers["Cache-Control"] = "no-store"
        policy = authorize()
        request = capture.model_dump(mode="json")
        if request["request"]["feature_profile"] is None:
            del request["request"]["feature_profile"]
        identity = content_id(request)

        def work():
            with store.connection(write=True) as db:
                existing = _find(db, identity)
                if existing:
                    return view(db, existing, policy)
                record = _snapshot(current_record(), capture, identity,
                                   settings.owner_preparation_registry_path)
                if record["versions"]["policy"] != policy:
                    raise unavailable(409, "Publication policy changed; start a new search")
                raw = store.encode(record)
                if len(raw.encode("utf-8")) > MAX_RECORD_BYTES:
                    raise RunStoreError("capacity")
                db.execute("CREATE TABLE IF NOT EXISTS environment_query_history("
                           "id TEXT PRIMARY KEY, digest TEXT NOT NULL, payload TEXT NOT NULL)")
                if db.execute("SELECT count(*) FROM environment_query_history").fetchone()[0] >= MAX_QUERIES:
                    raise RunStoreError("capacity")
                digest = content_id(record)
                change_reference(db, record["catalog_result_id"], "shared_task", identity, True)
                db.execute("INSERT INTO environment_query_history VALUES(?,?,?)", (identity, digest, raw))
                return view(db, (record, digest), policy)

        return controlled(work)

    @router.get(prefix, dependencies=auth)
    def history(response: Response):
        response.headers["Cache-Control"] = "no-store"
        policy = authorize()

        def work():
            with store.connection() as db:
                rows = db.execute(
                    "SELECT id,digest,payload FROM environment_query_history ORDER BY rowid DESC LIMIT ?",
                    (MAX_QUERIES + 1,),
                ).fetchall() if _table_exists(db) else []
                if len(rows) > MAX_QUERIES:
                    raise RunStoreError("unavailable")
                checked = [_checked(row)[0] for row in rows]
                current_sst = sst_policy() if any(needed_sst_policy(row) for row in checked) else None
                records = []
                shown_sst = False
                for record in checked:
                    needed = needed_sst_policy(record)
                    if needed is not None and current_sst != needed:
                        continue
                    shown_sst |= needed is not None
                    records.append({"id": record["id"], "reference_date": record["request"]["reference_date"],
                                    "status": record["status"], "shown": len(record["candidates"]),
                                    "library_version": record["versions"]["library"],
                                    "feature_profile": record["request"].get("feature_profile")})
                still_allowed(policy)
                if shown_sst and sst_policy() != current_sst:
                    raise unavailable(404, "Registered feature evidence unavailable")
                return {"schema_version": "ocean-owner-environment-query-list/v1", "queries": records}

        return controlled(work)

    def detail(identity, change=None):
        policy = authorize()

        def work():
            with store.connection(write=change is not None) as db:
                if db is not None and change is None:
                    db.execute("BEGIN")
                stored = _find(db, identity)
                if stored is None:
                    raise RunStoreError("not_found")
                verify_feature_access(stored[0])
                if change is not None:
                    record = stored[0]
                    if change.active:
                        catalog = catalog_store.read(record["catalog_run_id"])
                        if catalog["result"]["result_id"] != record["catalog_result_id"]:
                            raise RunStoreError("not_found")
                    change_reference(db, record["catalog_result_id"], "shared_task", identity, change.active)
                return view(db, stored, policy)

        return controlled(work)

    @router.get(prefix + "/{identity}", dependencies=auth)
    def read(identity: Identity, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return detail(identity)

    @router.put(prefix + "/{identity}/reference", dependencies=auth)
    def reference(identity: Identity, change: QueryReference, response: Response):
        response.headers["Cache-Control"] = "no-store"
        return detail(identity, change)
