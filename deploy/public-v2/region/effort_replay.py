"""Observed effort for the published fixed-circle replay and approved regional queries."""
import math
from datetime import date
from functools import lru_cache

from fastapi import APIRouter, Query, Response

from app.analysis_support import content_id
from app.fishing_advice import FOOTPRINT, read_verified, retrospective_front
from app.monthly_plans import distance


def display_hours(hours):
    return f"{hours:.6g}" if 0 < hours < 0.005 else f"{hours:,.2f}"


def create_effort_router(catalog, read_effort, release_id, annual_circle=None, read_front=retrospective_front):
    if catalog["stage"] != "scoped-public":
        raise ValueError("Expected a public date allowlist")
    router = APIRouter()
    archive = read_verified(FOOTPRINT)
    fixed_circle = {r["date"]: r for r in archive["days"] if "2024-08-22" <= r["date"] <= "2024-08-28"}
    if len(fixed_circle) != 7 or archive["allocation"] != "overlap_uniform":
        raise ValueError("Unexpected fixed-circle archive")
    days = sorted(catalog["days"])
    if annual_circle is not None:
        if annual_circle["geometry"] != archive["geometry"] or annual_circle["allocation"] != archive["allocation"]:
            raise ValueError("Annual geometry or allocation differs")
        fixed_circle = {r["date"]:r for r in annual_circle["days"]}
        days = sorted(fixed_circle)
    available = frozenset(days)

    @router.get("/api/effort-dates")
    def effort_dates():
        return {"days":days, "unit":"fishing_hours", "release_id":release_id}

    @lru_cache(maxsize=4)
    def regional_day(iso):
        return read_effort(date.fromisoformat(iso))

    @router.get("/api/effort-replay/{day}")
    def replay(day: date, response: Response, lon: float = Query(124, ge=-180, le=180),
               lat: float = Query(30, ge=-90, le=90), radius_km: float = Query(20, gt=0, le=100)):
        response.headers["Cache-Control"] = "no-store"
        iso = day.isoformat()
        area = {"center": [lon, lat], "radius_km": radius_km}
        hours = estimated = None
        recorded = zeros = estimates = 0
        absent = source_digest = None
        no_grid_center = False
        if area == archive["geometry"] and iso in fixed_circle:
            row = fixed_circle[iso]
            method = "overlap_uniform"
            recorded, zeros, absent = row["observed_cells"], row["zero_record_cells"], row["absent_cells"]
            hours = row["reported_hours"] if recorded else None
            source_digest = row["source_sha256"]
        elif iso not in available:
            method = "fixed_circle_only" if iso in fixed_circle else "date_unavailable"
        elif not (118 <= lon < 150 and 18 <= lat < 45 and radius_km in (10, 20, 30, 50, 100)):
            method = "outside_scope"
        else:
            method = "grid_centers"
            product = regional_day(iso)
            source_digest = product["source_sha256"]
            def inside(x, y):
                return abs(lat - y) <= radius_km / 110 and distance((lon, lat), (x, y)) <= radius_km + 1e-9
            values = [cell["hours"] for cell in product["cells"] if inside(cell["lon"], cell["lat"])]
            inferred = [p["hours"] for p in product.get("estimated_cells", [])
                        if inside(118.125 + p["cell"] % 128 / 4, 18.125 + (p["cell"] // 128) / 4)]
            recorded, zeros, estimates = len(values), values.count(0), len(inferred)
            hours = math.fsum(values) if values else None
            estimated = math.fsum(inferred) if inferred else None
            if not recorded and not estimates:
                ix = math.floor((lon-118.125)*4)
                iy = math.floor((lat-18.125)*4)
                no_grid_center = not any(inside(118.125+x/4,18.125+y/4)
                                         for x in (ix,ix+1) for y in (iy,iy+1)
                                         if 0<=x<128 and 0<=y<108)
        status = ("no_grid_center" if no_grid_center else "observed" if hours is not None and hours > 0 else "recorded_zero" if recorded
                  else "estimate_only" if estimates else "unknown" if method in ("grid_centers", "overlap_uniform") else method)
        if recorded:
            verdict = f"{display_hours(hours)} 船·小时"
            allocation = "按原生格与圆的重叠面积分摊" if method == "overlap_uniform" else "按圈内 0.25° 海格格心汇总"
            reason = f"{allocation}。{recorded} 个格有记录，其中 {zeros} 个记录为零。"
            if absent is not None:
                reason += f"另有 {absent} 个格无记录。"
            else:
                reason += "覆盖未知的格未计入。"
            if estimates:
                reason += f"另有 {estimates} 个估算格，单独计量。"
        elif estimates:
            verdict = f"估算 {display_hours(estimated)} 船·小时"
            reason = f"圈内 {estimates} 个格有合格估算，缺少实测小时。"
        else:
            verdict, reason = {
                "no_grid_center": ("圈内没有 0.25° 海格格心", "可以扩大半径或把选点移到附近格心，再查看归档努力量。"),
                "fixed_circle_only": ("所选范围暂无公开汇总", "该日可查看 124°E、30°N 周边 20 km 的努力量回放。"),
                "date_unavailable": ("该日暂无公开努力量", "可在区域预测日历选择已开放日期。"),
                "outside_scope": ("所选范围未开放", "可在区域预测中选择研究海域内的中心和半径。"),
            }.get(status, ("圈内无作业记录", "该圈未返回有实测小时的格，观测覆盖未知。"))
        evidence = dict(scope="public_effort_replay", source="Global Fishing Watch",
                        version="AIS apparent fishing effort v3.0.0", source_sha256=source_digest,
                        unit="fishing_hours", method=method, reported_hours=hours,
                        recorded_cells=recorded, zero_record_cells=zeros, absent_cells=absent,
                        estimated_hours=estimated, estimated_cells=estimates)
        view = dict(date=iso, area=area, status=status, evidence=evidence, release_id=release_id)
        return {**view, "evidence_id": content_id(view), "verdict": verdict, "reason": reason,
                "retrospective_front": read_front(day, area)}

    return router
