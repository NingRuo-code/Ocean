from __future__ import annotations

from datetime import date, timedelta
from functools import partial
from pathlib import Path

import numpy as np

from .config import settings
from .data_access import (
    build_front_object_layers,
    extract_front_objects,
    load_front_subset,
    load_sst_subset,
    match_front_record,
    match_sst_record,
)
from .history import get_history_index
from .schemas import FrontObjectResponse, FrontTrackingResponse, FrontTrackStep

TRACKING_WEIGHTS = {"distance": 0.60, "shape": 0.25, "bbox": 0.15}
TRACKING_AMBIGUITY_MARGIN = 0.05


def compute_front_object_response(
    *,
    observation_date: date,
    longitude: float,
    latitude: float,
    radius_deg: float,
    raw_data_dir: Path | None = None,
    cache_dir: Path | None = None,
) -> FrontObjectResponse:
    raw_data_dir = raw_data_dir or settings.raw_data_dir
    cache_dir = cache_dir or settings.cache_dir
    daily = _load_daily_objects(
        observation_date=observation_date,
        longitude=longitude,
        latitude=latitude,
        radius_deg=radius_deg,
        raw_data_dir=raw_data_dir,
        cache_dir=cache_dir,
    )
    objects = daily["objects"]
    if not isinstance(objects, list):
        objects = []
    return FrontObjectResponse(
        date=observation_date,
        longitude=longitude,
        latitude=latitude,
        radius_deg=radius_deg,
        object_count=len(objects),
        nearest_front_id=str(objects[0]["front_id"]) if objects else None,
        objects=objects,
        layers=build_front_object_layers(objects),
        source_files=list(daily["source_files"]),
    )


def compute_front_tracking_response(
    *,
    observation_date: date,
    longitude: float,
    latitude: float,
    radius_deg: float,
    days: int = 3,
    match_distance_km: float = 80.0,
    raw_data_dir: Path | None = None,
    cache_dir: Path | None = None,
) -> FrontTrackingResponse:
    load_day = partial(
        _load_daily_objects, longitude=longitude, latitude=latitude, radius_deg=radius_deg,
        raw_data_dir=raw_data_dir or settings.raw_data_dir, cache_dir=cache_dir or settings.cache_dir,
    )
    return track_daily_objects(observation_date=observation_date, longitude=longitude, latitude=latitude,
                               radius_deg=radius_deg, days=days, match_distance_km=match_distance_km, load_day=load_day)


def track_daily_objects(*, observation_date, longitude, latitude, radius_deg, days,
                        match_distance_km, load_day, select_with_review=None):
    bounded_days = max(1, min(31, days))
    bounded_match_distance = max(1.0, min(500.0, match_distance_km))
    steps: list[FrontTrackStep] = []
    source_files: set[str] = set()
    previous_object: dict[str, object] | None = None
    segment_id = 0

    for offset in range(bounded_days):
        current_date = observation_date + timedelta(days=offset)
        try:
            daily = load_day(observation_date=current_date)
        except (KeyError, ValueError, OSError) as exc:
            previous_object = None
            if isinstance(exc, FileNotFoundError):
                steps.append(_gap_step(current_date, "missing_file", "缺少观测文件", []))
            else:
                steps.append(_gap_step(current_date, "read_failed", "当日观测读取或提取失败", []))
            continue

        for source in daily["source_files"]:
            source_files.add(str(source))
        objects = daily["objects"]
        if daily.get("observed") is False:
            previous_object = None
            steps.append(_gap_step(current_date, "no_observation", "圆域内没有有效观测格心", daily["source_files"]))
            continue
        if not isinstance(objects, list) or not objects:
            previous_object = None
            steps.append(_gap_step(current_date, "no_candidate", "范围内未检测到锋面对象", daily["source_files"]))
            continue

        (
            nearest,
            matched_by,
            distance_from_previous,
            match_score,
            shape_similarity,
            bbox_overlap_ratio,
        ) = (
            _select_tracking_object(
                objects=objects, previous_object=previous_object,
                match_distance_km=bounded_match_distance,
            ) if select_with_review is None else
            select_with_review(current_date, previous_object, objects, bounded_match_distance)
        )
        centroid = (
            float(nearest["centroid_longitude"]),
            float(nearest["centroid_latitude"]),
        )
        if distance_from_previous is None:
            if previous_object is None and segment_id:
                matched_by = "query_anchor_after_gap"
            segment_id += 1
        previous_object = nearest
        steps.append(
            FrontTrackStep(
                date=current_date,
                segment_id=segment_id,
                front_id=str(nearest["front_id"]),
                centroid_longitude=centroid[0],
                centroid_latitude=centroid[1],
                bbox=list(nearest.get("bbox") or []),
                pixel_count=int(nearest.get("pixel_count") or 0),
                length_km=_optional_float(nearest.get("length_km")),
                mean_sst_celsius=_optional_float(nearest.get("mean_sst_celsius")),
                nearest_to_query_km=_optional_float(nearest.get("nearest_to_query_km")),
                distance_from_previous_km=distance_from_previous,
                matched_by=matched_by,
                match_score=match_score,
                shape_similarity=shape_similarity,
                bbox_overlap_ratio=bbox_overlap_ratio,
                candidates_considered=len(objects),
                status=_step_status(
                    matched_by,
                    distance_from_previous,
                    bounded_match_distance,
                    match_score,
                ),
                source_files=list(daily["source_files"]),
            )
        )

    tracked_steps = [step for step in steps if step.front_id is not None]
    distances = [step.distance_from_previous_km for step in tracked_steps if step.distance_from_previous_km is not None]
    return FrontTrackingResponse(
        date=observation_date,
        longitude=longitude,
        latitude=latitude,
        radius_deg=radius_deg,
        days=bounded_days,
        match_distance_km=bounded_match_distance,
        algorithm="centroid-shape-overlap",
        algorithm_notes=[
            "各段起点按查询点最近对象锚定，不产生跨日匹配分数。",
            "后续日期综合质心距离、对象长度/像元数相似度与 bbox 重叠率打分。",
            "分数描述匹配相似度。缺观测、无对象、读取失败或超出阈值均断开，累计位移仅合计各段内相邻日期。",
        ],
        available_step_count=sum(step.matched_by not in {"missing_file", "read_failed", "no_observation"} for step in steps),
        tracked_step_count=len(tracked_steps),
        cumulative_displacement_km=round(sum(distances), 3) if distances else None,
        status=_tracking_status(steps),
        steps=steps,
        layers=_build_tracking_layers(steps),
        source_files=sorted(source_files),
    )


def _gap_step(day: date, method: str, status: str, sources: list[str]) -> FrontTrackStep:
    return FrontTrackStep(
        date=day, front_id=None, centroid_longitude=None, centroid_latitude=None,
        bbox=[], pixel_count=0, length_km=None, mean_sst_celsius=None, nearest_to_query_km=None,
        distance_from_previous_km=None, matched_by=method, candidates_considered=0,
        status=status, source_files=sources,
    )


def _load_daily_objects(
    *,
    observation_date: date,
    longitude: float,
    latitude: float,
    radius_deg: float,
    raw_data_dir: Path,
    cache_dir: Path,
) -> dict[str, object]:
    index = get_history_index(raw_data_dir, cache_dir)
    front_record = match_front_record(list(index.front_records), observation_date)
    if front_record is None:
        raise FileNotFoundError(f"未找到 {observation_date} 的锋面文件")
    sst_record = match_sst_record(list(index.sst_records), observation_date)
    front_var = load_front_subset(front_record.path, longitude, latitude, radius_deg)
    front_values = np.asarray(front_var.values)
    sst_celsius = None
    source_files = [front_record.path.relative_to(raw_data_dir).as_posix()]
    if sst_record is not None:
        source_files.append(sst_record.path.relative_to(raw_data_dir).as_posix())
        sst_var = load_sst_subset(
            sst_record.path,
            observation_date,
            longitude,
            latitude,
            radius_deg,
        )
        if sst_var is not None:
            sst_celsius = np.asarray(sst_var.values) - 273.15
    objects = extract_front_objects(
        front_values,
        front_var.lon.values,
        front_var.lat.values,
        observation_date=observation_date,
        query_longitude=longitude,
        query_latitude=latitude,
        sst_celsius=sst_celsius,
    )
    return {"objects": objects, "source_files": source_files}


def _build_tracking_layers(steps: list[FrontTrackStep]) -> dict[str, object]:
    point_features = []
    line_features = []
    previous: FrontTrackStep | None = None
    for step in steps:
        if step.front_id is None or step.centroid_longitude is None or step.centroid_latitude is None:
            previous = None
            continue
        coordinates = [step.centroid_longitude, step.centroid_latitude]
        point_features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": coordinates},
                "properties": {
                    "date": step.date.isoformat(),
                    "segment_id": step.segment_id,
                    "front_id": step.front_id,
                    "pixel_count": step.pixel_count,
                    "length_km": step.length_km,
                    "nearest_to_query_km": step.nearest_to_query_km,
                    "distance_from_previous_km": step.distance_from_previous_km,
                    "matched_by": step.matched_by,
                    "match_score": step.match_score,
                    "shape_similarity": step.shape_similarity,
                    "bbox_overlap_ratio": step.bbox_overlap_ratio,
                    "candidates_considered": step.candidates_considered,
                },
            }
        )
        if (
            previous is not None
            and previous.segment_id == step.segment_id
            and step.distance_from_previous_km is not None
        ):
            line_features.append(
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [
                            [previous.centroid_longitude, previous.centroid_latitude],
                            coordinates,
                        ],
                    },
                    "properties": {
                        "from_date": previous.date.isoformat(),
                        "segment_id": step.segment_id,
                        "to_date": step.date.isoformat(),
                        "distance_km": step.distance_from_previous_km,
                        "match_score": step.match_score,
                        "matched_by": step.matched_by,
                    },
                }
            )
        previous = step
    return {
        "track_points": {"type": "FeatureCollection", "features": point_features},
        "track_lines": {"type": "FeatureCollection", "features": line_features},
    }


def _distance_km(lon_a: float, lat_a: float, lon_b: float, lat_b: float) -> float:
    reference_latitude = (lat_a + lat_b) / 2
    return float(
        np.sqrt(
            ((lon_b - lon_a) * np.cos(np.deg2rad(reference_latitude))) ** 2
            + (lat_b - lat_a) ** 2
        )
        * 111.195
    )


def _select_tracking_object(
    *,
    objects: list[dict[str, object]],
    previous_object: dict[str, object] | None,
    match_distance_km: float,
) -> tuple[dict[str, object], str, float | None, float | None, float | None, float | None]:
    if previous_object is None:
        return objects[0], "query_anchor", None, None, None, None

    previous_centroid = (
        float(previous_object["centroid_longitude"]),
        float(previous_object["centroid_latitude"]),
    )

    ranked = sorted(
        (
            (
                *_tracking_match_metrics(
                    previous_object,
                    item,
                    match_distance_km,
                    _distance_km(
                        previous_centroid[0],
                        previous_centroid[1],
                        float(item["centroid_longitude"]),
                        float(item["centroid_latitude"]),
                    ),
                ),
                item,
            )
            for item in objects
        ),
        key=lambda pair: (-pair[0], pair[1]),
    )
    best_score, best_distance, best_shape_similarity, best_bbox_overlap_ratio, best_object = ranked[0]
    if best_distance <= match_distance_km:
        return (
            best_object,
            "centroid_shape_overlap",
            round(best_distance, 3),
            round(best_score, 3),
            round(best_shape_similarity, 3),
            round(best_bbox_overlap_ratio, 3),
        )
    return objects[0], "query_anchor_reset", None, None, None, None


def _tracking_match_metrics(
    previous_object: dict[str, object],
    current_object: dict[str, object],
    match_distance_km: float,
    distance_km: float,
) -> tuple[float, float, float, float]:
    shape_similarity = _shape_similarity(previous_object, current_object)
    bbox_overlap_ratio = _bbox_overlap_ratio(
        list(previous_object.get("bbox", [])),
        list(current_object.get("bbox", [])),
    )
    score = _weighted_tracking_score(distance_km, match_distance_km, shape_similarity, bbox_overlap_ratio)
    return score, distance_km, shape_similarity, bbox_overlap_ratio


def _weighted_tracking_score(distance_km, limit_km, shape, overlap):
    distance_score = max(0.0, 1.0 - distance_km / limit_km)
    return (TRACKING_WEIGHTS["distance"] * distance_score + TRACKING_WEIGHTS["shape"] * shape
            + TRACKING_WEIGHTS["bbox"] * overlap)


def tracking_proxy_values(obj):
    """Known scale and extent proxies; missing data must stay distinct from zero overlap."""
    length = obj.get("length_km")
    count = obj.get("pixel_count")
    bbox = obj.get("bbox")
    length = length if isinstance(length, (int, float)) and np.isfinite(length) and length > 0 else None
    count = count if type(count) is int and count > 0 else None
    bbox = bbox if isinstance(bbox, (list, tuple)) and len(bbox) == 4 and all(
        isinstance(value, (int, float)) and np.isfinite(value) for value in bbox
    ) and bbox[0] < bbox[2] and bbox[1] < bbox[3] else None
    return length, count, bbox


def review_tracking_candidates(previous, objects, threshold, *, fully_observed):
    """Rank inspectable proxies before deciding whether a short-window link is supported."""
    previous_length, previous_count, previous_bbox = tracking_proxy_values(previous)
    ranked = []
    for obj in objects:
        length, count, bbox = tracking_proxy_values(obj)
        distance = _distance_km(previous["centroid_longitude"], previous["centroid_latitude"],
                                obj["centroid_longitude"], obj["centroid_latitude"])
        pixels = _ratio_similarity(previous_count, count) if previous_count and count else None
        lengths = _ratio_similarity(previous_length, length) if previous_length and length else None
        overlap = _bbox_overlap_ratio(previous_bbox, bbox) if previous_bbox and bbox else None
        shape = (pixels + lengths) / 2 if pixels is not None and lengths is not None else None
        score = _weighted_tracking_score(distance, threshold, shape, overlap) if (
            shape is not None and overlap is not None
        ) else None
        ranked.append((obj, {
            "distance_km": distance, "within_threshold": distance <= threshold,
            "pixel_similarity": pixels, "length_similarity": lengths,
            "bbox_overlap_ratio": overlap, "shape_similarity": shape, "score": score,
        }))

    def ordering(entry):
        obj, metrics = entry
        score = metrics["score"]
        return (not metrics["within_threshold"], score is None, -score if score is not None else 0,
                metrics["distance_km"], obj["centroid_longitude"], obj["centroid_latitude"],
                str(obj["front_id"]))

    ranked.sort(key=ordering)
    eligible = [metrics for _, metrics in ranked if metrics["within_threshold"]]
    scores = [metrics["score"] for metrics in eligible if metrics["score"] is not None]
    gap = round(scores[0] - scores[1], 6) if len(scores) >= 2 else None
    if not fully_observed or len(scores) != len(eligible):
        state = "insufficient_evidence"
    elif not eligible:
        state = "no_eligible_candidate"
    elif gap is not None and gap <= TRACKING_AMBIGUITY_MARGIN:
        state = "ambiguous"
    else:
        state = "possible_association"
    return state, ranked, len(eligible), gap


def _shape_similarity(previous_object: dict[str, object], current_object: dict[str, object]) -> float:
    pixel_similarity = _ratio_similarity(
        float(previous_object.get("pixel_count", 0) or 0),
        float(current_object.get("pixel_count", 0) or 0),
    )
    length_similarity = _ratio_similarity(
        float(previous_object.get("length_km", 0) or 0),
        float(current_object.get("length_km", 0) or 0),
    )
    return float((pixel_similarity + length_similarity) / 2)


def _ratio_similarity(previous_value: float, current_value: float) -> float:
    denominator = max(abs(previous_value), abs(current_value), 1.0)
    return max(0.0, 1.0 - abs(previous_value - current_value) / denominator)


def _bbox_overlap_ratio(previous_bbox: list[object], current_bbox: list[object]) -> float:
    if len(previous_bbox) != 4 or len(current_bbox) != 4:
        return 0.0
    try:
        prev_west, prev_south, prev_east, prev_north = [float(value) for value in previous_bbox]
        curr_west, curr_south, curr_east, curr_north = [float(value) for value in current_bbox]
    except (TypeError, ValueError):
        return 0.0

    west = max(prev_west, curr_west)
    south = max(prev_south, curr_south)
    east = min(prev_east, curr_east)
    north = min(prev_north, curr_north)
    if east <= west or north <= south:
        return 0.0

    intersection = (east - west) * (north - south)
    previous_area = max(0.0, (prev_east - prev_west) * (prev_north - prev_south))
    current_area = max(0.0, (curr_east - curr_west) * (curr_north - curr_south))
    union = previous_area + current_area - intersection
    if union <= 0:
        return 0.0
    return float(intersection / union)


def _step_status(
    matched_by: str,
    distance_from_previous_km: float | None,
    match_distance_km: float,
    match_score: float | None = None,
) -> str:
    if matched_by == "query_anchor":
        return "首次观测按查询点最近对象锚定"
    if matched_by == "query_anchor_after_gap":
        return "中断后按查询点最近对象重新锚定，开始新段"
    if matched_by == "centroid_continuity":
        return (
            f"按上一日质心连续性匹配，位移 {distance_from_previous_km:.2f} km"
            if distance_from_previous_km is not None
            else "按上一日质心连续性匹配"
        )
    if matched_by == "centroid_shape_overlap":
        suffix = f"，匹配分数 {match_score:.2f}" if match_score is not None else ""
        return (
            f"综合质心/形态/bbox 匹配，位移 {distance_from_previous_km:.2f} km{suffix}"
            if distance_from_previous_km is not None
            else f"综合质心/形态/bbox 匹配{suffix}"
        )
    if matched_by == "query_anchor_reset":
        return f"上一日对象超过 {match_distance_km:.0f} km 阈值，已重新按查询点最近对象锚定"
    if matched_by == "query_anchor_ambiguous":
        return "跨日候选难以区分，已按查询点重新锚定并开始新段"
    if matched_by == "query_anchor_insufficient_evidence":
        return "匹配代理或有效覆盖不足，已按查询点重新锚定并开始新段"
    if matched_by == "reviewed_possible_association":
        return f"段内可能关联，质心位移 {distance_from_previous_km:.2f} km"
    return "已匹配最近锋面对象"


def _optional_float(value: object) -> float | None:
    if value is None:
        return None
    result = float(value)
    return result if np.isfinite(result) else None


def _tracking_status(steps: list[FrontTrackStep]) -> str:
    tracked = [step for step in steps if step.front_id is not None]
    if not tracked:
        return "窗口内无可追踪节点，逐日状态见下"
    if len(tracked) == 1:
        return "仅检测到单日锋面对象，暂不能形成位移趋势"
    segments = len({step.segment_id for step in tracked})
    return f"{len(tracked)} 个观测日分为 {segments} 段，段内有 {len(tracked) - segments} 次相邻日期匹配"
