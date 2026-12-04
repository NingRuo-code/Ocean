"""Read approved release queries in process. All metrics retain their original scope."""
import json
from datetime import date, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode

from fastapi import Response
from pydantic import BaseModel, ConfigDict, Field


CENTERS = {"对照圈": (119.125, 24.875), "主圈": (124.0, 30.0)}
DOCS = {
    "effort": ("努力量与覆盖", "GFW v3.0.0 · 数据字典", "捕捞努力量是 AIS 表观捕捞活动的船·小时。有记录的零小时、无记录且覆盖未知、带标记的估算分别保留。实测评分只计真实记录。圈内汇总的格网和面积分摊方法见对应查询的 method。", "https://zenodo.org/records/14982712"),
    "selection": ("首选格与事后排名", "区域推荐 · 选格规则", "在查询半径内筛选合格海格，首选取预计努力量最高者。排序相同时按距圈心距离、格号处理。实测名次只比较有真实记录的合格候选格；并列情况单列。七天历史为同一格截至目标日的七个日历日。", "/api/classroom/dates"),
    "front": ("锋面与模型输入", "环境观测 · 使用范围", "页面的事后锋面强度是历史环境观测。单格详情记录冻结预测的截止时点和当时使用的历史努力量。不能从目标日出现锋面或两组值同时变化推断锋面导致了作业量差异。", "https://zenodo.org/records/20356239"),
    "release": ("当前发行与数据范围", "全年区域推荐 · 发布说明", "当前公开查询提供 2024 年区域推荐、单格和圈内回放。各日均有一个已核 50 km 示例；其他查询圈按实际覆盖返回，空圈可以另选已核示例。学校计算的未公开成果须经过发布核验。", "/api/release"),
}


class Area(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    lon: float = Field(ge=118, lt=150)
    lat: float = Field(ge=18, lt=45)
    radius: Literal[10, 20, 30, 50, 100]

    def label(self):
        name = next((n for n, xy in CENTERS.items() if xy == (self.lon, self.lat)), "自由圈")
        return f"{name}（{self.lon:g}°E、{self.lat:g}°N，{self.radius} km）"


class Intent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation: Literal["recommendation", "cell", "effort", "compare", "dates", "docs", "clarify"]
    start: date | None = None
    end: date | None = None
    areas: list[Area] = Field(default_factory=list, max_length=2)
    cell: int | None = Field(default=None, ge=0, lt=13824)
    topics: list[Literal["effort", "selection", "front", "release"]] = Field(default_factory=list, max_length=4)
    clarification: str = Field(default="", max_length=220)


def citation(title, href):
    return {"title": title, "href": href}


@lru_cache(maxsize=1)
def excerpts():
    return json.loads(Path(__file__).with_name("ai_public_sources.json").read_bytes())


def document(key, release):
    title, section, body, source = DOCS[key]
    return dict(id=key, title=title, section=section, text=body, source=source,
                release_id=release, applies="2024 年当前公开海域", repository=excerpts()[key])


def result(text, links=(), *, columns=(), rows=()):
    return dict(text=text, sources=list(links), columns=list(columns), rows=list(rows))


def hours(x):
    return "缺实测" if x is None else f"{x:,.2f}"


def daily_route(day, area, name="recommendation"):
    params = urlencode(dict(lon=area.lon, lat=area.lat, radius_km=area.radius))
    if name == "effort":
        return f"/api/effort-replay/{day}?{params}"
    return f"/api/classroom/dates/{day}/{name}?{params}"


def daily(reader, plan, area, day):
    if plan.operation == "effort":
        row = reader["replay"](day, Response(), area.lon, area.lat, area.radius)
        front = row.get("retrospective_front") or {}
        average = (front.get("statistics") or {}).get("mean")
        measured_front = f"当日圈内事后锋面均值 {average:.3f} °C/100 km。" if average is not None else ""
        return result(f"{day} {area.label()}，圈内归档努力量：{row['verdict']}。{row['reason']}{measured_front}",
                      [citation("圈内汇总与覆盖", daily_route(day, area, "effort"))])
    q = reader["recommendation"](day, Response(), area.lon, area.lat, area.radius)
    prefix = f"{day} {area.label()}"
    links = [citation("查询圈、候选格和排名", daily_route(day, area))]
    p = q["recommendation"]
    if p is None:
        return result(f"{prefix}没有合格候选格。可以保留日期，另选当日已核海域。", links)
    cell = p["cell"]
    observed = q["observed_hours"]
    links.append(citation(f"格 {cell} 与七天历史", f"/api/classroom/dates/{day}/cells/{cell}"))
    message = f"{prefix}推荐格 {cell}，预计 {hours(p['hours'])} 船·小时。"
    if observed is None:
        message += "首选格缺实测。可以查看同格其他日期或同日其他格。"
    else:
        difference = Decimal(str(observed)) - Decimal(str(p["hours"]))
        message += f"实测 {hours(observed)} 船·小时，实测减预计为 {difference:+,.2f} 船·小时。"
        tie = "并列" if q["observed_tie"] else ""
        message += f"实测{tie}第 {q['observed_rank']} 名。"
    message += f"合格候选 {q['eligible_count']} 格，其中 {q['observed_count']} 格有实测。"
    return result(message, links)


def cell_result(reader, day, cell):
    row = reader["cell_detail"](day, Response(), cell)
    link = f"/api/classroom/dates/{day}/cells/{cell}"
    actual, estimate = row["observed_hours"], row["estimated_hours"]
    value = f"实测 {hours(actual)} 船·小时" if actual is not None else "无实测记录，覆盖未知"
    if estimate is not None:
        value += f"，估算 {hours(estimate)} 船·小时（单列）"
    message = f"{day} 格 {cell}（{row['lon']}°E、{row['lat']}°N），{value}。"
    if row["prediction"]:
        message += f"冻结预计 {hours(row['prediction']['hours'])} 船·小时。"
    env = row["environment"] or {}
    if env.get("sst_center_c") is not None:
        message += f"格心水温 {env['sst_center_c']} °C。"
    if env.get("front_positive_pixels") is not None:
        message += f"原锋线检出 {env['front_positive_pixels']} 个像元，未知 {env['front_missing_pixels']} 个。"
    return result(message, [citation("同格观测、输入时点与历史", link)],
                  columns=["同格日期", "实测（船·小时）"],
                  rows=[[h["date"], hours(h["hours"])] for h in row["history"]])


def period_rows(reader, area, start, end):
    rows = {}
    for offset in range((end-start).days+1):
        day = start + timedelta(days=offset)
        q = reader["recommendation"](day, Response(), area.lon, area.lat, area.radius)
        p = q["recommendation"]
        delta = None
        if p is not None and q["observed_hours"] is not None:
            delta = Decimal(str(q["observed_hours"])) - Decimal(str(p["hours"]))
        rows[day] = (p is not None, delta)
    return rows


def period_result(area, rows, start, end):
    valid = {d: delta for d, (_, delta) in rows.items() if delta is not None}
    above = sum(x > 0 for x in valid.values())
    missing = sum(present and delta is None for present, delta in rows.values())
    empty = sum(not present for present, _ in rows.values())
    top = sorted(valid, key=lambda d: (-abs(valid[d]), d))[:3]
    message = (f"{start} 至 {end}，{area.label()}，每日首选格实测高于预计 {above}/{len(valid)} 个可比日。"
               f"首选格缺实测 {missing} 天，无合格候选 {empty} 天。")
    links = [citation(f"{d} 首选格原始读数", daily_route(d, area)) for d in (top or [start])]
    return result(message, links, columns=["绝对偏差最大的日期", "实测减预计（船·小时）"],
                  rows=[[str(d), f"{valid[d]:+,.2f}"] for d in top])
