"""Public, aggregate-only exploration catalog for one registered three-day WGS84 circle."""

import math
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from . import registered_front_tracking as tracking
from .analysis_support import content_id, decode_controlled_json, read_regular_bytes
from .owner_preparation import EXAMPLE, REGISTRY_LIMIT, SourceRegistry

LIBRARY_ID = "zenodo-front-exploration/v1"
METHOD_VERSION = "fixed-circle-front-day-summary/v1"
REGION_VERSION = "east-china-sea-120-128E-27-34N/v1"
RANGE_VERSION = "wgs84-circle-grid-centres/v1"
SEASONAL_METHOD = "fixed-circle-seasonal-search/v1"
SEASON_DAYS = 15
SEASON_YEAR = 2000
FIRST = date(2024, 8, 5)
DAYS = tuple(FIRST + timedelta(days=i) for i in range(3))
SOURCE_ID = "zenodo_front_location"
PUBLIC_BOUNDARY = "Public artifacts may expose front lines, cold/warm side, nodata masks, and aggregated object metadata."
UNITS = {
    "object_count": "connected components",
    "front_grid_centres": "native grid centres",
    "support": "native grid centres",
    "radius": "km",
}


def _geometry():
    return tracking.validate_tracking_geometry(longitude=124.0, latitude=30.0, radius_km=20)


def _scope():
    return {
        "region_version": REGION_VERSION,
        "first_date": DAYS[0].isoformat(),
        "last_date": DAYS[-1].isoformat(),
        "date_basis": "archive_member_name",
        "geometry": _geometry(),
        "front_support": "finite native grid centres excluding -128 within the circle",
        "response_support": "unavailable",
        "sst_support": "unavailable",
    }


def _registration():
    loaded = decode_controlled_json(read_regular_bytes(tracking.REGISTRATION, 8192))
    if (loaded["source_id"], loaded["record"], loaded["license"]) != (
        SOURCE_ID,
        20356239,
        "CC BY 4.0",
    ):
        raise ValueError("Unrecognized public catalog source")
    return loaded


def public_policy_id(*, registry_path: Path | None = None):
    raw = decode_controlled_json(
        read_regular_bytes(registry_path or EXAMPLE, REGISTRY_LIMIT), REGISTRY_LIMIT
    )
    registry = SourceRegistry.model_validate(raw)
    matching = [s for s in raw["sources"] if s["source_id"] == SOURCE_ID]
    if len(matching) != 1:
        raise ValueError("Public catalog source must be uniquely registered")
    source = matching[0]
    expected = {
        "source_type": "front",
        "access_level": "public",
        "license": "CC BY 4.0",
        "credential_mode": "none",
        "authorization_scope": "public_open_data",
        "public_display_boundary": PUBLIC_BOUNDARY,
    }
    if (
        any(source.get(key) != value for key, value in expected.items())
        or source.get("publish_requires_go_no_go") is not False
        or source.get("credential_env_var") is not None
    ):
        raise ValueError("Source does not allow public aggregate projection")
    typed = next(s for s in registry.sources if s.source_id == SOURCE_ID)
    coverage = typed.date_coverage
    if (
        coverage.status != "historical_archive"
        or coverage.start is None
        or coverage.end is None
        or not coverage.start <= DAYS[0] <= DAYS[-1] <= coverage.end
        or typed.spatial_coverage.prototype_bbox != tracking.REGION
    ):
        raise ValueError("Public catalog scope outside registered coverage")
    return content_id(
        {
            "source": source,
            "archive": _registration(),
            "scope": _scope(),
            "library": LIBRARY_ID,
            "method": METHOD_VERSION,
        }
    )


@dataclass(frozen=True)
class FrozenEnvironmentCatalog:
    window: tracking.FrozenTrackingWindow
    policy_id: str

    @property
    def input_id(self):
        return _input_id(
            self.policy_id, [member["sha256"] for member in self.window.source["members"]]
        )


def _input_id(policy_id, member_hashes):
    return content_id(
        {
            "policy": policy_id,
            "members": dict(zip((day.isoformat() for day in DAYS), member_hashes, strict=True)),
        }
    )


def freeze_environment_catalog(*, raw_data_dir: Path, registry_path: Path | None = None):
    policy = public_policy_id(registry_path=registry_path)
    window = tracking.freeze_tracking_window(
        raw_data_dir=raw_data_dir,
        registry_path=registry_path,
        observation_date=FIRST,
        days=len(DAYS),
    )
    if public_policy_id(registry_path=registry_path) != policy:
        raise ValueError("Public source policy changed while freezing inputs")
    return FrozenEnvironmentCatalog(window, policy)


def _row(day, source_version, member_hash, status, support, count, pixels):
    source = {
        "source_id": SOURCE_ID,
        "record": 20356239,
        "citation": "https://doi.org/10.5281/zenodo.20356239",
        "license": "CC BY 4.0",
        "source_version": source_version,
        "member_sha256": member_hash,
        "date_basis": "archive_member_name",
        "observation_time_verified": False,
    }
    row = {
        "case_id": f"{LIBRARY_ID}/{day.isoformat()}",
        "case_type": "environment",
        "method_version": METHOD_VERSION,
        "date": day.isoformat(),
        "status": status,
        "source": source,
        "geometry": _geometry(),
        "units": dict(UNITS),
        "support": support,
        "object_count": count,
        "front_grid_centres": pixels,
        "response_status": "unavailable",
        "sst_status": "unavailable",
        "research_ready": False,
    }
    return {**row, "source_result_id": content_id(row)}


def _catalog(input_id, policy_id, candidates):
    body = {
        "schema_version": 1,
        "library_id": LIBRARY_ID,
        "method_version": METHOD_VERSION,
        "policy_id": policy_id,
        "input_id": input_id,
        "scope": _scope(),
        "candidates": candidates,
        "research_ready": False,
        "exploration_only": True,
    }
    return {**body, "library_version": content_id(body)}


def build_environment_catalog(material):
    rows = []
    for (day, raw), member in zip(
        material.window.members, material.window.source["members"], strict=True
    ):
        status, support, count, pixels = "not_prepared", None, None, None
        if raw is not None:
            try:
                objects, support = tracking.extract_registered_front_day(raw, day, _geometry())
            except (OSError, ValueError, KeyError, IndexError, RuntimeError):
                status = "read_failed"
            else:
                if support["valid_grid_centres"]:
                    count = len(objects)
                    pixels = sum(o["pixel_count"] for o in objects)
                    status = "observed" if count else "no_object"
                else:
                    status = "no_observation"
        rows.append(
            _row(day, material.window.catalog_id, member["sha256"], status, support, count, pixels)
        )
    return _catalog(material.input_id, material.policy_id, rows)


def _natural(value):
    return type(value) is int and value >= 0


def _valid_support(support):
    if not isinstance(support, dict) or set(support) != {
        "read_grid_centres_bbox",
        "read_shape",
        "inside_grid_centres",
        "valid_grid_centres",
    }:
        return False
    shape, bounds = support["read_shape"], support["read_grid_centres_bbox"]
    inside, valid = support["inside_grid_centres"], support["valid_grid_centres"]
    if not (
        isinstance(shape, list)
        and len(shape) == 2
        and all(_natural(x) for x in shape)
        and _natural(inside)
        and _natural(valid)
        and valid <= inside <= math.prod(shape)
    ):
        return False
    if not math.prod(shape):
        return bounds is None
    clip = _geometry()["read_bbox"]
    return (
        isinstance(bounds, list)
        and len(bounds) == 4
        and all(type(x) in (float, int) for x in bounds)
        and clip[0] <= bounds[0] <= bounds[2] <= clip[2]
        and clip[1] <= bounds[1] <= bounds[3] <= clip[3]
    )


def _public_row(day, row, registration):
    status, support = row["status"], row["support"]
    count, pixels = row["object_count"], row["front_grid_centres"]
    if status in ("read_failed", "not_prepared"):
        if any(value is not None for value in (support, count, pixels)):
            return False
    elif not _valid_support(support):
        return False
    elif status == "no_observation":
        if support["valid_grid_centres"] or count is not None or pixels is not None:
            return False
    elif status in ("observed", "no_object"):
        if not (
            _natural(count)
            and _natural(pixels)
            and support["valid_grid_centres"] > 0
            and count <= pixels <= support["valid_grid_centres"]
            and (count > 0) == (pixels > 0) == (status == "observed")
        ):
            return False
    else:
        return False
    digest = (
        None
        if status == "not_prepared"
        else "sha256:" + registration["member_sha256"][day.isoformat()]
    )
    expected = _row(day, registration["source_version"], digest, status, support, count, pixels)
    return content_id(row) == content_id(expected)


def public_projection_valid(catalog, *, policy_id):
    """Only the complete allowlisted public aggregate may leave the owner run store."""
    try:
        rows = catalog["candidates"]
        if not isinstance(rows, list) or len(rows) != len(DAYS):
            return False
        registration = _registration()
        if not all(_public_row(day, row, registration) for day, row in zip(DAYS, rows)):
            return False
        input_id = _input_id(policy_id, [row["source"]["member_sha256"] for row in rows])
        expected = _catalog(input_id, policy_id, rows)
        return content_id(catalog) == content_id(expected)
    except (KeyError, TypeError, ValueError, OSError, OverflowError, RecursionError):
        return False


class StaleSeasonalCursor(ValueError):
    pass


def _seasonal_distance(anchor, reference):
    # The same 366-day calendar is used for every year. Feb 29 keeps its own slot.
    delta = abs(anchor.replace(year=SEASON_YEAR) - reference.replace(year=SEASON_YEAR)).days
    return min(delta, 366 - delta)


def _related_identities(rows, cases, results):
    for _ in rows:
        for row in rows:
            case, result = row["case_id"], row["source_result_id"]
            if case in cases or result in results:
                cases.add(case)
                results.add(result)
    return cases, results


def _seasonal_matches(rows, reference, geometry, exclude_case, exclude_result):
    same_range = [row for row in rows if row["geometry"] == geometry]
    own_cases, own_results = _related_identities(same_range, {exclude_case}, {exclude_result})
    ordered = sorted(
        rows,
        key=lambda row: (
            -date.fromisoformat(row["date"]).toordinal(),
            row["case_id"],
            row["source_result_id"],
        ),
    )
    seen_cases, seen_results = set(), set()
    candidates, excluded = [], []
    for row in ordered:
        case, result = row["case_id"], row["source_result_id"]
        anchor = date.fromisoformat(row["date"])
        distance = _seasonal_distance(anchor, reference)
        reason = None
        if row["geometry"] != geometry:
            reason = "different_range"
        elif case in own_cases or result in own_results:
            reason = "query_source"
        elif anchor >= reference:
            reason = "not_before_reference"
        elif distance > SEASON_DAYS:
            reason = "outside_season"
        elif row["status"] not in {"observed", "no_object"}:
            reason = row["status"]
        elif case in seen_cases or result in seen_results:
            reason = "duplicate"
        if reason is not None:
            record = {
                key: row[key]
                for key in ("case_id", "source_result_id", "case_type", "date", "status")
            }
            excluded.append({**record, "seasonal_distance_days": distance, "reason": reason})
            continue
        related_cases, related_results = _related_identities(same_range, {case}, {result})
        seen_cases.update(related_cases)
        seen_results.update(related_results)
        candidates.append(
            {
                **row,
                "anchor_date": row["date"],
                "seasonal_distance_days": distance,
                "reason": "same_range_earlier_in_season",
            }
        )
    return candidates, excluded


def seasonal_page(catalog, request, cursor, sst_context=(None, "sst_summary_unavailable")):
    """Filter only the already-validated bounded public projection."""
    rows = catalog["candidates"]
    if len(rows) > len(DAYS):
        raise ValueError("Seasonal scan exceeds registered catalog bound")
    scope = {
        **catalog["scope"],
        "region_bbox": list(tracking.REGION),
        "range_version": RANGE_VERSION,
        "indexed_days": {row["date"]: row["status"] for row in rows},
    }
    geometry = scope["geometry"]
    supported = (
        request["region_version"] == scope["region_version"]
        and request["range_version"] == scope["range_version"]
        and all(request[key] == geometry[key] for key in ("longitude", "latitude", "radius_km"))
    )
    comparison = None
    candidates, excluded = [], []
    if supported:
        candidates, excluded = _seasonal_matches(
            rows,
            date.fromisoformat(request["reference_date"]),
            geometry,
            request["exclude_case_id"],
            request["exclude_result_id"],
        )
        if profile := request.get("feature_profile"):
            from .environment_features import compare_environment

            reference = next(
                (
                    row
                    for row in rows
                    if (row["case_id"], row["source_result_id"], row["date"])
                    == (
                        request["exclude_case_id"],
                        request["exclude_result_id"],
                        request["reference_date"],
                    )
                ),
                None,
            )
            if reference is None:
                raise StaleSeasonalCursor(
                    "Reference candidate is no longer available for comparison"
                )
            candidates, rejected, comparison = compare_environment(
                candidates, reference, profile, sst_context
            )
            excluded.extend(rejected)
    identity = {
        "request": request,
        "library_version": catalog["library_version"],
        "method": SEASONAL_METHOD,
    }
    if comparison is not None:
        identity["comparison"] = comparison
    query_id = content_id(identity)
    limit = request["limit"]

    def token(offset):
        return f"{query_id[7:]}.{offset}"

    offsets = {token(offset): offset for offset in range(limit, len(candidates), limit)}
    if cursor is not None and cursor not in offsets:
        raise StaleSeasonalCursor("Seasonal cursor no longer applies")
    offset = offsets[cursor] if cursor is not None else 0
    partial = any(row["status"] not in {"observed", "no_object"} for row in rows)
    status = (
        "unsupported_condition"
        if not supported
        else "partial"
        if partial
        else "available"
        if candidates
        else "empty"
    )
    page = {
        "schema_version": "ocean-public-environment-seasonal-page/v1",
        "library_id": catalog["library_id"],
        "library_version": catalog["library_version"],
        "method_version": SEASONAL_METHOD,
        "aggregate_method_version": catalog["method_version"],
        "query_id": query_id,
        "request": request,
        "scope": scope,
        "season_days": SEASON_DAYS,
        "season_calendar": "gregorian-leap-year-366-ring/v1",
        "research_ready": False,
        "exploration_only": True,
        "status": status,
        "total": len(candidates),
        "offset": offset,
        "candidates": candidates[offset : offset + limit],
        "excluded": excluded,
        "next_cursor": token(offset + limit) if offset + limit < len(candidates) else None,
    }
    if comparison is not None:
        page["comparison"] = comparison
    return {**page, "page_id": content_id(page)}
