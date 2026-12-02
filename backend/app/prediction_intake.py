"""Normalize a digest-pinned operator batch on the fixed P03 fishing-activity support."""

from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from itertools import pairwise
from typing import Annotated, Literal

from pydantic import Field, FiniteFloat, StrictBool

from .analysis_support import content_id
from .monthly_models import ClosedModel
from .prediction_labels import activity_label

GEOMETRY = {"longitude": 124.0, "latitude": 30.0, "radius_km": 20.0}
DAY = timedelta(days=1)
Quantity = Annotated[FiniteFloat, Field(strict=True, ge=0)]


class Day(ClosedModel):
    date: date
    available_at: str | None
    coverage_complete: StrictBool
    activity_complete: StrictBool


class Daily(Day):
    hours: Quantity | None
    area_time: Quantity | None
    hours_support: str
    area_time_support: str


class Cell(ClosedModel):
    id: str = Field(min_length=1)
    wet_rectangle_m: tuple[FiniteFloat, FiniteFloat, FiniteFloat, FiniteFloat]


class Span(ClosedModel):
    cell: str
    start: str
    end: str


class Dwell(Span):
    # The provider warrants continuous apparent fishing at this location for the interval.
    # A daily cell total or an unsegmented moving trajectory cannot fulfill this contract.
    record_id: str = Field(min_length=1)
    vessel: str = Field(min_length=1)
    position_m: tuple[FiniteFloat, FiniteFloat]


class Batch(ClosedModel):
    schema_version: Literal["ocean-fixed-circle-he/v1"]
    source: str = Field(min_length=1)
    version: str = Field(min_length=1)
    license: str = Field(min_length=1)
    permissions: list[str]
    evidence_kind: Literal["development_fixture", "provider_observation"]
    geometry: dict[str, FiniteFloat]
    support_id: str = Field(min_length=1)
    support_definition: str = Field(min_length=1)
    quality_note: str | None = Field(default=None, min_length=1, max_length=2048)
    day_boundary: Literal["UTC"]
    hours_unit: Literal["h"]
    area_time_unit: Literal["km2.day"]
    activity_definition: Literal["AIS apparent fishing"]
    received_at: str
    environment: list[dict] = Field(default_factory=list, max_length=5000)


class DailyBatch(Batch):
    mode: Literal["provider_daily"]
    days: list[Daily] = Field(min_length=1, max_length=366)


class IntervalBatch(Batch):
    mode: Literal["intervals"]
    coordinate_system: Literal["WGS84-LAEA:124E,30N:metres"]
    cells: list[Cell] = Field(min_length=1, max_length=128)
    coverage: list[Span] = Field(max_length=5000)
    activity: list[Dwell] = Field(max_length=5000)
    days: list[Day] = Field(min_length=1, max_length=366)


def _utc(value):
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None or moment.utcoffset() != timedelta(0):
        raise ValueError("Expected timestamp with explicit UTC offset")
    return moment.astimezone(UTC)


def _text(moment):
    return moment.isoformat().replace("+00:00", "Z")


def _span(record):
    start, end = _utc(record.start), _utc(record.end)
    if start >= end:
        raise ValueError("Invalid half-open interval")
    return start, end


def _union(spans):
    merged = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    return merged


def _clip_hours(spans, start, end):
    return (
        sum(max(timedelta(0), min(b, end) - max(a, start)).total_seconds() for a, b in spans) / 3600
    )


@lru_cache(maxsize=1)
def _circle():
    """Equal-area projection of the WGS84 geodesic 20 km disk, 8192 boundary vertices."""
    from pyproj import Geod, Transformer
    from shapely.geometry import Polygon

    steps = 8192
    az = [360 * i / steps for i in range(steps)]
    lon, lat, _ = Geod(ellps="WGS84").fwd([124.0] * steps, [30.0] * steps, az, [20000.0] * steps)
    project = Transformer.from_crs(
        "EPSG:4326", "+proj=laea +lat_0=30 +lon_0=124 +datum=WGS84 +units=m", always_xy=True
    )
    x, y = project.transform(lon, lat)
    return Polygon(zip(x, y))


def _interval_support(batch):
    """Union reception by disjoint wet cell and intersect supported fishing by vessel."""
    from shapely.geometry import Point, box

    wet, areas = {}, {}
    for cell in batch.cells:
        x1, y1, x2, y2 = cell.wet_rectangle_m
        if x1 >= x2 or y1 >= y2 or cell.id in wet:
            raise ValueError("Invalid or repeated wet cell")
        rectangle = box(x1, y1, x2, y2)
        if any(rectangle.intersection(other).area > 0 for other in wet.values()):
            raise ValueError("Wet cells must have disjoint interiors")
        wet[cell.id] = rectangle
        areas[cell.id] = _circle().intersection(rectangle).area / 1e6
    coverage = defaultdict(list)
    for record in batch.coverage:
        if record.cell not in wet:
            raise ValueError("Unknown reception cell")
        coverage[record.cell].append(_span(record))
    coverage = {cell: _union(spans) for cell, spans in coverage.items()}

    identities, vessel_spans, supported = {}, defaultdict(list), defaultdict(list)
    for record in batch.activity:
        if record.record_id in identities:
            if record != identities[record.record_id]:
                raise ValueError("Conflicting activity retransmission")
            continue
        identities[record.record_id] = record
        start, end = _span(record)
        point = Point(record.position_m)
        if record.cell not in wet or not wet[record.cell].covers(point):
            raise ValueError("Fishing location outside registered wet cell")
        vessel_spans[record.vessel].append((start, end, record.position_m, record.cell))
        if _circle().covers(point) and areas[record.cell] > 0:
            for a, b in coverage.get(record.cell, ()):
                if max(a, start) < min(b, end):
                    supported[record.vessel].append((max(a, start), min(b, end)))
    for records in vessel_spans.values():
        by_location = defaultdict(list)
        for a, b, point, cell in records:
            by_location[point, cell].append((a, b))
        unique = sorted(segment for spans in by_location.values() for segment in _union(spans))
        if any(left[1] > right[0] for left, right in pairwise(unique)):
            raise ValueError("Conflicting simultaneous fishing locations")
    return areas, coverage, [_union(spans) for spans in supported.values()]


def normalize_batch(document: dict) -> dict:
    """Input must come from an authorized, integrity-checked operator catalog."""
    daily = isinstance(document, dict) and document.get("mode") == "provider_daily"
    batch_type = DailyBatch if daily else IntervalBatch
    batch = batch_type.model_validate(document)
    for field in ("license", "source", "version", "support_id", "support_definition"):
        if not getattr(batch, field).strip():
            raise ValueError(f"{field}: nonblank provider declaration required")
    if batch.geometry != GEOMETRY:
        raise ValueError("geometry: expected a 20 km circle centred at 124E, 30N")
    if not {"local_compute", "owner_aggregate"} <= set(batch.permissions):
        raise ValueError("permissions: local_compute and owner_aggregate are required")
    received = _utc(batch.received_at)
    seen_dates = set()
    for day in batch.days:
        if day.date in seen_dates:
            raise ValueError(f"{day.date}.date: duplicate UTC day")
        seen_dates.add(day.date)
    interval = _interval_support(batch) if isinstance(batch, IntervalBatch) else None
    rows = []
    for day in sorted(batch.days, key=lambda row: row.date):
        start = datetime.combine(day.date, time.min, UTC)
        end = start + DAY
        try:
            available = _utc(day.available_at) if day.available_at is not None else None
        except ValueError:
            raise ValueError(f"{day.date}.available_at: expected timestamp with explicit UTC offset") from None
        if available and not end <= available <= received:
            raise ValueError(f"{day.date}.available_at: outside observation end / receipt bounds")
        support_ok = day.coverage_complete
        reason = None if support_ok else "reception_support_unconfirmed"
        if isinstance(day, Daily):
            hours, area = day.hours, day.area_time
            if area == 0 and hours is not None and hours > 0:
                raise ValueError(f"{day.date}.hours: positive H with zero E")
            if day.hours_support != batch.support_id or day.area_time_support != batch.support_id:
                reason, support_ok = "different_activity_and_reception_support", False
            if area is not None and area > _circle().area / 1e6 + 0.01:
                raise ValueError(f"{day.date}.area_time: exceeds circle area over a UTC day")
        else:
            areas, coverage, vessel_spans = interval
            area = sum(
                areas[cell] * _clip_hours(spans, start, end) / 24
                for cell, spans in coverage.items()
            )
            hours = sum(_clip_hours(spans, start, end) for spans in vessel_spans)
        if not support_ok:
            hours, area = None, None
        elif not day.activity_complete or not area:
            hours = None
        label = activity_label(hours, area, support_verified=support_ok)
        rows.append(
            {
                "date": day.date.isoformat(),
                "observed_start": _text(start),
                "observed_end": _text(end),
                "available_at": _text(available) if available else None,
                "source": batch.source,
                "version": batch.version,
                "support_id": batch.support_id,
                "hours": hours,
                "area_time": area,
                "reason": reason or label["status"],
                **label,
            }
        )
    return {
        "mode": batch.mode,
        "evidence_kind": batch.evidence_kind,
        "source": batch.source,
        "version": batch.version,
        "license": batch.license,
        "received_at": _text(received),
        "permissions": sorted(set(batch.permissions)),
        "geometry": GEOMETRY.copy(),
        "support_id": batch.support_id,
        "support_definition": batch.support_definition,
        "environment": batch.environment,
        "batch_digest": content_id(document),
        "rows": rows,
    }
