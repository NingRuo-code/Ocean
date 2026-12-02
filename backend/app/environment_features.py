"""Explain comparisons of already-published environmental observations."""

import re
from pathlib import Path

from .analysis_support import content_id, decode_controlled_json, read_regular_bytes
from .owner_preparation import EXAMPLE, REGISTRY_LIMIT, SourceRegistry

VERSION = "fixed-circle-environment-features/v1"
SST = "sst_grid_mean"
FRONT = "front_grid_centres"
PROFILES = {
    "front-grid-count/v1": ((FRONT, True),),
    "sst-with-front-grid-count/v1": ((SST, True), (FRONT, False)),
}
DEFINITIONS = {
    SST: {
        "unit": "degree_C",
        "definition": "equal-weight mean of all valid native ocean grid centres in the registered WGS84 circle",
    },
    FRONT: {
        "unit": "native grid centres",
        "definition": "count of classified front grid centres in the fully observed registered WGS84 circle",
    },
}
SST_SOURCE = "noaa_sst_blended_daily"
SST_PRODUCT = "Geo_Polar_Blended_Night-OSPO-L4-GLOB-v2.0"
SST_FILE = Path(__file__).parent / "examples/environment-sst-three-day.json"
SST_CIRCLE = {"longitude": 124, "latitude": 30, "radius_km": 20}
SST_DAYS = {"2024-08-05", "2024-08-06", "2024-08-07"}
SST_GRANT = {
    "source_type": "sst",
    "access_level": "public",
    "license": "free and open",
    "credential_mode": "none",
    "credential_env_var": None,
    "authorization_scope": "public_open_data",
    "publish_requires_go_no_go": False,
    "public_display_boundary": "Public artifacts may expose binned 0.5 degree C SST runs and aggregate statistics.",
}


def _sst_grant(registry_path):
    try:
        raw = decode_controlled_json(
            read_regular_bytes(registry_path or EXAMPLE, REGISTRY_LIMIT), REGISTRY_LIMIT
        )
        registry = SourceRegistry.model_validate(raw)
        grants = [s for s in raw["sources"] if s["source_id"] == SST_SOURCE]
        if len(grants) != 1 or any(grants[0].get(key) != value for key, value in SST_GRANT.items()):
            return None
        source = next(s for s in registry.sources if s.source_id == SST_SOURCE)
        coverage = source.date_coverage
        if (
            source.spatial_coverage.prototype_bbox != (120.0, 27.0, 128.0, 34.0)
            or coverage.status != "ongoing_service"
            or coverage.start is None
            or coverage.start.isoformat() > min(SST_DAYS)
            or (coverage.end is not None and coverage.end.isoformat() < max(SST_DAYS))
        ):
            return None
        return grants[0]
    except (OSError, KeyError, TypeError, ValueError):
        return None


def public_sst_policy_id(registry_path):
    grant = _sst_grant(registry_path)
    return content_id(grant) if grant is not None else None


def published_sst(registry_path):
    """Read the bounded frozen aggregates only while their own public grant allows it."""
    policy = public_sst_policy_id(registry_path)
    if policy is None:
        return None, "sst_public_grant_unavailable"
    try:
        frozen = decode_controlled_json(read_regular_bytes(SST_FILE, 4096), 4096)
        expected = {
            "schema_version": "ocean-registered-sst-circle-summary/v1",
            "method_version": "wgs84-circle-sst-native-centre-mean-milli/v1",
            "source_id": SST_SOURCE,
            "product": SST_PRODUCT,
            "upstream": "noaacwBLENDEDCsstDaily",
            "license": "free and open",
            "geometry": SST_CIRCLE,
            "grid_step_degrees": 0.05,
            "mask_value": 1,
        }
        if set(frozen) != {*expected, "rows"} or any(
            frozen[key] != value for key, value in expected.items()
        ):
            return None, "sst_summary_unavailable"
        rows = frozen["rows"]
        if set(rows) != SST_DAYS or any(
            set(row)
            != {
                "member_sha256",
                "analysis_time_utc",
                "file_time_coverage_utc",
                "mean_milli_c",
                "valid_centres",
            }
            or not re.fullmatch(r"[0-9a-f]{64}", row["member_sha256"])
            or row["analysis_time_utc"] != day + "T12:00:00Z"
            or row["file_time_coverage_utc"] != [row["analysis_time_utc"]] * 2
            or type(row["mean_milli_c"]) is not int
            or not -3000 <= row["mean_milli_c"] <= 50000
            or row["valid_centres"] != 48
            for day, row in rows.items()
        ):
            return None, "sst_summary_unavailable"
        return {
            "id": content_id({"summary": frozen, "policy": policy}),
            "policy_id": policy,
            "rows": rows,
        }, None
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        return None, "sst_summary_unavailable"


def _measure(feature, row, sst, sst_reason):
    if feature == SST:
        if sst is None:
            return None, sst_reason
        day = row["date"]
        summary = sst["rows"].get(day)
        if summary is None:
            return None, "sst_day_unavailable"
        return {
            "value": summary["mean_milli_c"],
            "support": {
                "valid_centres": summary["valid_centres"],
                "inside_centres": 48,
                "grid_step_degrees": 0.05,
                "mask_value": 1,
            },
            "source": {
                "id": SST_SOURCE,
                "product": SST_PRODUCT,
                "license": "free and open",
                "snapshot_id": sst["id"],
                "member_sha256": "sha256:" + summary["member_sha256"],
                "analysis_time_utc": summary["analysis_time_utc"],
                "time_basis": "nominal_l4_analysis_time",
                "file_time_coverage_utc": summary["file_time_coverage_utc"],
                "composite_input_window_utc": None,
                "grid_centre_observation_time_utc": None,
            },
        }, None
    support = row.get("support")
    count = row.get("front_grid_centres")
    if (
        not support
        or not support["inside_grid_centres"]
        or support["inside_grid_centres"] != support["valid_grid_centres"]
        or count is None
    ):
        return None, "front_support_incomplete"
    return {"value": count, "support": support, "source": row["source"]}, None


def _contrast(feature, reference, candidate, sst, sst_reason):
    base, base_reason = _measure(feature, reference, sst, sst_reason)
    value, value_reason = _measure(feature, candidate, sst, sst_reason)
    difference, reason = None, base_reason or value_reason
    if base is not None and value is not None:
        if feature == FRONT and (
            base["support"] != value["support"]
            or base["source"]["source_version"] != value["source"]["source_version"]
        ):
            reason = "front_support_not_comparable"
        else:
            difference = abs(base["value"] - value["value"])
    scale = 1000 if feature == SST else 1

    def display(observation):
        if observation is None:
            return None
        return {
            **observation,
            "value": observation["value"] / scale if scale != 1 else observation["value"],
        }

    return {
        "reference": display(base),
        "candidate": display(value),
        "difference": (difference / scale if scale != 1 else difference)
        if difference is not None
        else None,
        "reason": reason,
    }


def compare_environment(candidates, reference, profile, sst_context):
    """Partition optional gaps before ordering complete, common-dimension differences."""
    sst, sst_reason = sst_context
    features = PROFILES[profile]
    reference_features = {key: _measure(key, reference, sst, sst_reason)[1] for key, _ in features}
    complete, incomplete, rejected = [], [], []
    for candidate in candidates:
        values = {key: _contrast(key, reference, candidate, sst, sst_reason) for key, _ in features}
        gaps = {key for key, value in values.items() if value["difference"] is None}
        if any(required and key in gaps for key, required in features):
            identity = {
                key: candidate[key]
                for key in (
                    "case_id",
                    "source_result_id",
                    "case_type",
                    "date",
                    "status",
                    "seasonal_distance_days",
                )
            }
            rejected.append(
                {**identity, "reason": "required_feature_unavailable", "features": values}
            )
            continue
        status = "insufficient_optional" if gaps else "comparable"
        annotated = {**candidate, "comparison": {"status": status, "features": values}}
        if gaps:
            incomplete.append(annotated)
        else:
            complete.append(annotated)
    # Stable sort retains the seasonal identity order for exact ties.
    complete.sort(
        key=lambda row: tuple(
            row["comparison"]["features"][key]["difference"] for key, _ in features
        )
    )
    identity = {key: reference[key] for key in ("date", "case_id", "source_result_id")}
    metadata = {
        "schema_version": VERSION,
        "profile": profile,
        "reference": identity,
        "status": "reference_unavailable"
        if any(required and reference_features[key] for key, required in features)
        else "available",
        "features": {
            key: {
                **DEFINITIONS[key],
                "required": required,
                "reference_issue": reference_features[key],
            }
            for key, required in features
        },
        "feature_order": [key for key, _ in features],
        "sst_snapshot_id": sst["id"] if sst else None,
        "comparable_total": len(complete),
        "insufficient_optional_total": len(incomplete),
        "required_excluded_total": len(rejected),
        "unavailable_features": [
            "nearest_front_distance",
            "front_side",
            "front_shape",
            "front_length",
            "front_orientation",
            "front_intensity",
        ],
    }
    return complete + incomplete, rejected, metadata
