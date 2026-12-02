"""Owner-initiated construction and public reading of the registered environment catalog."""

from datetime import date
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import Field, FiniteFloat

from .analysis_support import content_id
from .comparison_models import Identity
from .monthly_models import ClosedModel
from .owner_access import owner_requirement


class CatalogRequest(ClosedModel):
    purpose: Literal["build_environment_catalog"]
    library_id: Literal["zenodo-front-exploration/v1"]
    method_version: str = Field(min_length=1, max_length=100)
    input_version: Identity
    policy_id: Identity


class CatalogSubmission(ClosedModel):
    intent_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    input_sha256: Identity
    request: CatalogRequest


class SeasonalQuery(ClosedModel):
    reference_date: date
    region_version: str = Field(min_length=1, max_length=100)
    range_version: str = Field(min_length=1, max_length=100)
    longitude: FiniteFloat = Field(ge=-180, le=180)
    latitude: FiniteFloat = Field(ge=-90, le=90)
    radius_km: FiniteFloat = Field(gt=0, le=1000)
    exclude_case_id: str | None = Field(default=None, min_length=1, max_length=160)
    exclude_result_id: Identity | None = None
    feature_profile: Literal["front-grid-count/v1", "sst-with-front-grid-count/v1"] | None = None
    limit: int = Field(default=2, ge=1, le=3)
    cursor: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}\.[1-9]$", max_length=66)


def unavailable(status, detail):
    return HTTPException(status, detail, headers={"Cache-Control": "no-store"})


def create_environment_catalog_router(settings):
    from .synthetic_run_store import RunStore, RunStoreError

    router = APIRouter(prefix=settings.api_prefix + "/query/known-cases/environment")
    auth = [Depends(owner_requirement(settings))]
    other_paths = (
        settings.case_store_path,
        settings.synthetic_run_store_path,
        settings.qualified_distance_run_store_path,
        settings.owner_tracking_run_store_path,
        settings.owner_preparation_store_path,
    )
    store = RunStore(settings.owner_environment_catalog_store_path, environment_catalog=True)
    if store.path in {Path(p).absolute() for p in other_paths if p is not None}:
        store = RunStore(None, environment_catalog=True)

    def controlled(work):
        try:
            return work()
        except RunStoreError as exc:
            code = str(exc)
            status = (
                404
                if code == "not_found"
                else 409
                if code in ("capacity", "intent_conflict")
                else 503
            )
            raise unavailable(status, "Owner catalog record unavailable") from None

    def frozen():
        from . import environment_catalog as science

        try:
            return science.freeze_environment_catalog(
                raw_data_dir=settings.raw_data_dir,
                registry_path=settings.owner_preparation_registry_path,
            )
        except (OSError, ValueError, TypeError, KeyError):
            raise unavailable(409, "Registered catalog inputs unavailable") from None

    def authorized_policy():
        from . import environment_catalog as science

        try:
            return science.public_policy_id(registry_path=settings.owner_preparation_registry_path)
        except (OSError, ValueError, TypeError, KeyError):
            raise unavailable(404, "Environment catalog unavailable") from None

    def authorized_record(record, policy):
        from . import environment_catalog as science

        result = record["result"]
        if (result is not None and not science.public_projection_valid(
                result["catalog"], policy_id=record["request"]["policy_id"])):
            raise unavailable(404, "Environment catalog unavailable")
        if authorized_policy() != policy:
            raise unavailable(404, "Environment catalog unavailable")
        return record

    @router.post("/owner/options", dependencies=auth)
    def options(response: Response):
        from . import environment_catalog as science

        response.headers["Cache-Control"] = "no-store"
        controlled(store.check_available)
        material = frozen()
        return {
            "input_sha256": material.input_id,
            "request": CatalogRequest(
                purpose="build_environment_catalog",
                library_id=science.LIBRARY_ID,
                method_version=science.METHOD_VERSION,
                input_version=material.input_id,
                policy_id=material.policy_id,
            ).model_dump(),
        }

    @router.post("/owner/runs", dependencies=auth)
    def submit(submission: CatalogSubmission, response: Response):
        from . import environment_catalog as science

        response.headers["Cache-Control"] = "no-store"
        policy = authorized_policy()
        body = submission.model_dump(mode="json")
        previous = controlled(lambda: store.find(submission.intent_id, content_id(body)))
        if previous is not None:
            return authorized_record(previous, policy)
        request = submission.request

        def work():
            material = frozen()
            if (
                material.input_id != submission.input_sha256
                or material.input_id != request.input_version
                or material.policy_id != request.policy_id
                or request.method_version != science.METHOD_VERSION
            ):
                raise unavailable(409, "Prepared catalog conditions changed")
            try:
                catalog = science.build_environment_catalog(material)
                if (
                    not science.public_projection_valid(catalog, policy_id=material.policy_id)
                    or catalog["input_id"] != material.input_id
                ):
                    raise ValueError("Invalid public projection")
                if all(
                    row["status"] in {"not_prepared", "read_failed"}
                    for row in catalog["candidates"]
                ):
                    raise ValueError("No archive day could be read")
                fresh = frozen()
                if fresh.input_id != material.input_id or fresh.policy_id != material.policy_id:
                    raise ValueError("Source changed")
            except (HTTPException, OSError, ValueError, TypeError, KeyError, ArithmeticError):
                return None, {"code": "calculation_failed"}
            result = {"parameters": body["request"], "catalog": catalog, "research_ready": False}
            result["result_id"] = content_id(result)
            return result, None

        return authorized_record(controlled(lambda: store.submit(body, work)), policy)

    @router.get("/owner/intents/{intent_id}", dependencies=auth)
    def recover(intent_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")], response: Response):
        response.headers["Cache-Control"] = "no-store"
        policy = authorized_policy()
        return authorized_record(controlled(lambda: store.read_intent(intent_id)), policy)

    def published_catalog_record():
        from . import environment_catalog as science

        try:
            policy = authorized_policy()
            record = store.latest_completed()
            catalog = record["result"]["catalog"] if record else None
            if (
                catalog is None
                or not science.public_projection_valid(catalog, policy_id=policy)
                or authorized_policy() != policy
            ):
                raise ValueError("Unavailable")
        except (RunStoreError, OSError, ValueError, KeyError, TypeError):
            raise unavailable(404, "Environment catalog unavailable") from None
        return record

    def published_catalog():
        return published_catalog_record()["result"]["catalog"]

    @router.get("/catalog")
    def public_catalog(reference_date: date, response: Response):
        response.headers["Cache-Control"] = "no-store"
        catalog = published_catalog()
        cutoff = reference_date.isoformat()
        page = {
            "schema_version": "ocean-public-environment-catalog-page/v1",
            "library_id": catalog["library_id"],
            "library_version": catalog["library_version"],
            "method_version": catalog["method_version"],
            "scope": catalog["scope"],
            "research_ready": False,
            "exploration_only": True,
            "reference_date": cutoff,
            "candidates": [entry for entry in catalog["candidates"] if entry["date"] < cutoff],
        }
        return {**page, "page_id": content_id(page)}

    @router.get("/catalog/seasonal")
    def public_seasonal(query: Annotated[SeasonalQuery, Query()], response: Response):
        from . import environment_catalog as science

        response.headers["Cache-Control"] = "no-store"
        catalog = published_catalog()
        request = query.model_dump(mode="json", exclude={"cursor"})
        if query.feature_profile is None:
            del request["feature_profile"]
        elif not (query.exclude_case_id and query.exclude_result_id):
            raise unavailable(422, "Select a frozen reference candidate for feature comparison")
        comparison_inputs = {}
        if query.feature_profile == "sst-with-front-grid-count/v1":
            from .environment_features import public_sst_policy_id, published_sst

            comparison_inputs["sst_context"] = published_sst(
                settings.owner_preparation_registry_path
            )
        try:
            page = science.seasonal_page(catalog, request, query.cursor, **comparison_inputs)
            if query.feature_profile:
                try:
                    policy = science.public_policy_id(
                        registry_path=settings.owner_preparation_registry_path
                    )
                except (OSError, ValueError, KeyError, TypeError):
                    policy = None
                if policy != catalog["policy_id"]:
                    raise unavailable(404, "Environment catalog unavailable")
            sst = comparison_inputs.get("sst_context", (None, None))[0]
            if (
                sst
                and public_sst_policy_id(settings.owner_preparation_registry_path)
                != sst["policy_id"]
            ):
                page = science.seasonal_page(
                    catalog, request, query.cursor, (None, "sst_public_grant_unavailable")
                )
            return page
        except science.StaleSeasonalCursor:
            raise unavailable(
                409, "Seasonal query or catalog changed; start a new search"
            ) from None

    from .environment_query_history import attach_environment_query_history

    attach_environment_query_history(router, settings, store, authorized_policy,
                                     published_catalog_record, auth)
    return router
