"""Owner short-window exploration of fixed, publicly licensed archive members."""

import io
from dataclasses import dataclass
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path

import numpy as np
import xarray as xr
from pyproj import Geod

from .analysis_support import content_id, decode_controlled_json, read_regular_bytes
from .data_access import extract_front_objects
from .front_objects import (
    TRACKING_AMBIGUITY_MARGIN,
    TRACKING_WEIGHTS,
    review_tracking_candidates,
    track_daily_objects,
    tracking_proxy_values,
)
from .owner_preparation import EXAMPLE, REGISTRY_LIMIT, SourceRegistry

METHOD_VERSION = "zenodo-grid-centre-tracking/v2"
EXTRACTION_VERSION = "wgs84-grid-centre-components/v1"
CANDIDATE_LIMIT = 5
MATCH_DISTANCE_KM = 80.0
REGISTRATION = Path(__file__).parent / "examples/tracking-front-members.json"
GEOD = Geod(ellps="WGS84")
# Matches the authorized exploration box in the source registry and the display preparation.
REGION = (120.0, 27.0, 128.0, 34.0)
MAX_MEMBER_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True)
class FrozenTrackingWindow:
    start: date
    catalog_id: str
    members: tuple[tuple[date, bytes | None], ...]

    @property
    def source(self):
        return {
            "source_id": "zenodo_front_location",
            "record": 20356239,
            "license": "CC BY 4.0",
            "citation": "https://doi.org/10.5281/zenodo.20356239",
            "source_version": self.catalog_id,
            "date_basis": "archive_member_name",
            "observation_time_verified": False,
            "cell_bounds_verified": False,
            "evidence_kind": "public_archive_exploration",
            "members": [
                {
                    "date": day.isoformat(),
                    "name": f"front_location{day:%Y%m%d}.nc",
                    "sha256": "sha256:" + sha256(raw).hexdigest() if raw is not None else None,
                    "state": "verified" if raw is not None else "missing",
                }
                for day, raw in self.members
            ],
        }

    @property
    def input_id(self):
        return content_id(self.source)


def freeze_tracking_window(
    *, raw_data_dir: Path, observation_date: date, days: int = 3, registry_path: Path | None = None
):
    if (
        type(days) is not int
        or not 1 <= days <= 7
        or not (
            date(2024, 8, 1) <= observation_date <= date(2024, 8, 31) - timedelta(days=days - 1)
        )
    ):
        raise ValueError("Outside registered short window")
    registration = decode_controlled_json(read_regular_bytes(REGISTRATION, 8192))
    registry = SourceRegistry.model_validate(
        decode_controlled_json(
            read_regular_bytes(registry_path or EXAMPLE, REGISTRY_LIMIT), REGISTRY_LIMIT
        )
    )
    source = next(
        (source for source in registry.sources if source.source_id == registration["source_id"]),
        None,
    )
    if source is None:
        raise ValueError("Registered public front source unavailable")
    coverage = source.date_coverage
    end = observation_date + timedelta(days=days - 1)
    if (
        source.source_type != "front"
        or source.access_level != "public"
        or source.license != registration["license"]
        or source.authorization_scope != "public_open_data"
        or coverage.status != "historical_archive"
        or coverage.start is None
        or coverage.end is None
        or not (coverage.start <= observation_date <= end <= coverage.end)
        or source.spatial_coverage.prototype_bbox != REGION
    ):
        raise ValueError("Front exploration source unavailable")
    root = Path(raw_data_dir).resolve()
    members = []
    for offset in range(days):
        day = observation_date + timedelta(days=offset)
        path = root / f"front/{day:%Y}/front_location{day:%Y%m%d}.nc"
        if path.resolve() != path:
            raise ValueError("Archive member cannot be redirected")
        try:
            raw = read_regular_bytes(path, MAX_MEMBER_BYTES)
        except FileNotFoundError:
            raw = None
        if raw is not None and sha256(raw).hexdigest() != registration["member_sha256"].get(
            day.isoformat()
        ):
            raise ValueError("Unregistered archive member bytes")
        members.append((day, raw))
    if not any(raw is not None for _, raw in members):
        raise ValueError("No verified archive member in window")
    return FrozenTrackingWindow(observation_date, registration["source_version"], tuple(members))


def validate_tracking_geometry(*, longitude, latitude, radius_km):
    if (
        type(radius_km) is not int
        or radius_km not in (10, 20, 30)
        or not (REGION[0] <= longitude <= REGION[2] and REGION[1] <= latitude <= REGION[3])
    ):
        raise ValueError("Outside registered exploration geometry")
    # The entire circle must fit. In the registered East China Sea box one degree of
    # longitude spans over 92 km and one of latitude over 110 km. This rectangle is
    # only a conservative read window. Per-centre WGS84 inverse distances define membership.
    pad = radius_km / 90.0
    bbox = [longitude - pad, latitude - pad, longitude + pad, latitude + pad]
    if not (
        REGION[0] <= bbox[0]
        and REGION[1] <= bbox[1]
        and bbox[2] <= REGION[2]
        and bbox[3] <= REGION[3]
    ):
        raise ValueError("Exploration read window extends outside registered region")
    return {
        "type": "wgs84_circle",
        "longitude": longitude,
        "latitude": latitude,
        "radius_km": radius_km,
        "read_bbox": bbox,
        "membership": "WGS84 geodesic distance to native grid centre <= radius",
        "cell_bounds_verified": False,
    }


def extract_registered_front_day(raw, day, geometry, *, include_grid_spacing=False):
    west, south, east, north = geometry["read_bbox"]
    with xr.open_dataset(io.BytesIO(raw), engine="h5netcdf", decode_times=False) as dataset:
        front = dataset["front"]
        if front.sizes.get("time") != 1:
            raise ValueError("Expected one reference time per archive member")
        grid = (
            front.isel(time=0)
            .sel(lat=slice(south, north), lon=slice(west, east))
            .transpose("lat", "lon")
            .load()
        )
    lons, lats = grid.lon.values, grid.lat.values
    x, y = np.meshgrid(lons.astype(float), lats.astype(float))
    center_lon, center_lat = geometry["longitude"], geometry["latitude"]
    _, _, distance = GEOD.inv(np.full_like(x, center_lon), np.full_like(y, center_lat), x, y)
    inside = distance <= geometry["radius_km"] * 1000
    values = np.asarray(grid.values)
    valid = inside & np.isfinite(values) & (values != -128)
    objects = extract_front_objects(
        np.where(valid, values, -128),
        lons,
        lats,
        observation_date=day,
        query_longitude=center_lon,
        query_latitude=center_lat,
    )
    bounds = (
        [float(lons.min()), float(lats.min()), float(lons.max()), float(lats.max())]
        if x.size
        else None
    )
    support = {
        "read_grid_centres_bbox": bounds,
        "read_shape": list(values.shape),
        "inside_grid_centres": int(inside.sum()),
        "valid_grid_centres": int(valid.sum()),
    }
    if include_grid_spacing:
        support["read_grid_spacing_deg"] = [
            float(np.median(np.diff(axis))) if axis.size > 1 else None for axis in (lons, lats)
        ]
    return objects, support


def _object_reference(obj, day, source, geometry, support, members):
    scope = {
        "date": day.isoformat(),
        "source_id": source["source_id"],
        "source_version": source["source_version"],
        "member_sha256": members[day.isoformat()],
        "crop_id": content_id({"geometry": geometry, "read_support": support[day.isoformat()],
                               "extraction_version": EXTRACTION_VERSION}),
        "extraction_version": EXTRACTION_VERSION,
        "method_version": METHOD_VERSION,
        "front_id": str(obj["front_id"]),
    }
    length, pixels, bbox = tracking_proxy_values(obj)
    return {
        **scope, "id": content_id(scope), "length_km": length, "pixel_count": pixels,
        "bbox": bbox, "centroid": [obj["centroid_longitude"], obj["centroid_latitude"]],
    }


def _empty_review():
    return {"object": None, "previous": None, "candidate_count": 0, "eligible_count": 0,
            "unscored_eligible_count": 0, "score_gap": None, "fully_observed": None, "candidates": []}


def compute_registered_front_tracking(*, material, longitude, latitude, radius_km):
    geometry = validate_tracking_geometry(
        longitude=longitude, latitude=latitude, radius_km=radius_km
    )
    members = dict(material.members)
    coverage = {}
    source = material.source
    hashes = {member["date"]: member["sha256"] for member in source["members"]}
    reviews = {}

    def load_day(*, observation_date):
        raw = members[observation_date]
        if raw is None:
            raise FileNotFoundError
        objects, support = extract_registered_front_day(
            raw, observation_date, geometry, include_grid_spacing=True
        )
        coverage[observation_date.isoformat()] = support
        return {
            "objects": objects,
            "source_files": [f"front_location{observation_date:%Y%m%d}.nc"],
            "observed": support["valid_grid_centres"] > 0,
        }

    def select(day, previous, objects, threshold):
        def reference(obj, date_):
            return _object_reference(obj, date_, source, geometry, coverage, hashes)

        row = _empty_review()
        reviews[day.isoformat()] = row
        if previous is None:
            row["object"] = reference(objects[0], day)
            return objects[0], "query_anchor", None, None, None, None
        yesterday = day - timedelta(days=1)
        supports = [coverage[date_.isoformat()] for date_ in (yesterday, day)]
        fully_observed = all(s["inside_grid_centres"] == s["valid_grid_centres"] for s in supports)
        state, ranked, eligible_count, gap = review_tracking_candidates(
            previous, objects, threshold, fully_observed=fully_observed
        )
        selected, metrics = ranked[0]
        if state != "possible_association":
            selected = objects[0]
        row.update(
            state=state, object=reference(selected, day), previous=reference(previous, yesterday),
            candidate_count=len(ranked), eligible_count=eligible_count, fully_observed=fully_observed,
            unscored_eligible_count=sum(
                item["within_threshold"] and item["score"] is None for _, item in ranked
            ),
            score_gap=gap,
            candidates=[{
                "object": reference(obj, day),
                **{key: round(value, 6) if type(value) is float else value
                   for key, value in item.items()},
            } for obj, item in ranked[:CANDIDATE_LIMIT]],
        )
        if state == "possible_association":
            return (selected, "reviewed_possible_association",
                    *(round(metrics[key], 3) for key in
                      ("distance_km", "score", "shape_similarity", "bbox_overlap_ratio")))
        method = {"ambiguous": "query_anchor_ambiguous",
                  "insufficient_evidence": "query_anchor_insufficient_evidence",
                  "no_eligible_candidate": "query_anchor_reset"}[state]
        return selected, method, None, None, None, None

    tracking = track_daily_objects(
        observation_date=material.start,
        longitude=longitude,
        latitude=latitude,
        radius_deg=None,
        days=len(members),
        match_distance_km=MATCH_DISTANCE_KM,
        load_day=load_day,
        select_with_review=select,
    )
    days = []
    for step in tracking.steps:
        day = step.date.isoformat()
        row = reviews.get(day) or _empty_review()
        days.append({"date": day, "state": step.matched_by, **row})
    return {
        "tracking": tracking.model_dump(mode="json"),
        "source": source,
        "geometry": geometry,
        "read_support_by_date": coverage,
        "algorithm_version": METHOD_VERSION,
        "candidate_review": {
            "schema_version": "ocean-tracking-candidate-review/v1",
            "policy": {"method_version": METHOD_VERSION, "match_distance_km": MATCH_DISTANCE_KM,
                       "ambiguity_margin": TRACKING_AMBIGUITY_MARGIN,
                       "weights": TRACKING_WEIGHTS, "candidate_limit": CANDIDATE_LIMIT},
            "days": days,
        },
        "research_ready": False,
    }
