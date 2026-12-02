"""A free-form planner may choose read-only Ocean statistics; Ocean computes the answer."""

import csv
import json
import os
from contextlib import closing
from datetime import date
from typing import Literal
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field

from .monthly_operations import catalog, field, schema, now
from .monthly_plans import ranked


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=1500)
    day: date
    lon: float = Field(ge=-180, le=180)
    lat: float = Field(ge=-90, le=90)
    radius: Literal[10, 20, 30, 50, 100]
    revision: str | None = None
    include_reason: bool = False
    plan_id: str | None = Field(default=None, max_length=64)


class QueryIntent(BaseModel):
    operation: Literal["ranking", "compare", "month", "draft", "unsupported"]
    other_day: date | None = None


def model_intent(question, note):
    url = os.environ.get("OCEAN_SELECTION_AI_ENDPOINT")
    model = os.environ.get("OCEAN_SELECTION_AI_MODEL")
    if not url or not model:
        return None, "unconfigured"
    prompt = "Select exactly one Ocean tool. Respond only with JSON {operation,other_day}. ranking explains hours, probability, distance and ranking; compare requires another ISO day; month reads paired selection loss; draft proposes new calculation; unsupported for catch, profit, causality or unrelated questions. Never change any conditions or write."
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": prompt},
            {
                "role": "user",
                "content": json.dumps(
                    {"question": question, "user_authorized_note": note}, ensure_ascii=False
                ),
            },
        ],
        "temperature": 0,
        "max_tokens": 180,
    }
    headers = {"Content-Type": "application/json"}
    secret = os.environ.get("OCEAN_SELECTION_AI_KEY")
    if secret:
        headers["Authorization"] = "Bearer " + secret
    try:
        req = Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
        with urlopen(req, timeout=8) as stream:
            response = json.loads(stream.read(128000))
        intent = QueryIntent.model_validate_json(response["choices"][0]["message"]["content"])
        return intent, "live"
    except (OSError, URLError, ValueError, TypeError, KeyError, IndexError):
        return None, "unavailable"


def install_questions(router, connect, identify, archive, planner=model_intent):
    @router.post("/questions")
    def ask(form: Question, person=Depends(identify)):
        note = None
        with closing(connect()) as db:
            schema(db)
            if form.include_reason:
                row = db.execute(
                    "SELECT snapshot FROM plans WHERE id=? AND owner=?",
                    (form.plan_id, person["name"]),
                ).fetchone()
                if not row:
                    raise HTTPException(404, "未找到本人授权的方案")
                note = json.loads(row[0])["reason"]
        intent, state = planner(form.question, note)
        links = []
        facts = []
        draft = None
        if intent is None:
            message = "模型接口未配置" if state == "unconfigured" else "模型接口暂时不可用"
            # Only deterministic context facts are available on disconnect.
            intent = QueryIntent(operation="ranking")
            message += "。当前选区资料仍可读取。"
        else:
            message = ""
        op = intent.operation
        with closing(connect()) as db, db:
            if state in ("live", "unavailable"):
                db.execute(
                    "INSERT OR REPLACE INTO incidents VALUES(?,?,?)",
                    ("ai", "ready" if state == "live" else "模型调用失败或超时", now()),
                )
            if op in ("ranking", "compare"):
                days = [form.day]
                if op == "compare":
                    if not intent.other_day:
                        return dict(
                            state=state,
                            answer="需要第二个目标日期才能比较。",
                            sources=[],
                            facts=[],
                            draft=None,
                        )
                    days.append(intent.other_day)
                for day in days:
                    iso = str(day)
                    entry = catalog(archive, db)["days"].get(iso)
                    if not entry:
                        facts.append({"day": iso, "status": "missing_day"})
                        message += f" {iso} 缺少日场。"
                        continue
                    rev = form.revision if day == form.day and form.revision else entry["file"]
                    row = field(archive, iso, rev, db)
                    picks = (
                        ranked(row, form.lon, form.lat, form.radius)
                        if 118 <= form.lon < 150 and 18 <= form.lat < 45
                        else []
                    )
                    facts.append(
                        dict(
                            day=iso,
                            model=row["model"],
                            revision=rev,
                            picks=picks,
                            inputs=row["inputs"],
                        )
                    )
                    query = urlencode(
                        dict(
                            day=iso,
                            lon=form.lon,
                            lat=form.lat,
                            radius_km=form.radius,
                            region_mode="monthly",
                            region_rev=rev,
                        )
                    )
                    links.append({"label": iso + " 原版本", "href": "/?" + query + "#region"})
                    if picks:
                        p = picks[0]
                        message += f" {iso}：首选格 {p['id']}，预计 {p['hours']:.2f} 船·小时，距选点 {p['km']:.1f} km，活动概率 {p['probability']:.1%}。"
                        if len(picks) > 1:
                            message += f" 相比第二格多 {p['hours'] - picks[1]['hours']:.2f} 船·小时，距离差 {p['km'] - picks[1]['km']:+.1f} km。"
                    else:
                        message += f" {iso} 的查询范围内没有候选格。"
            elif op == "month":
                month = form.day.isoformat()[:7]
                with (archive / "monthly.csv").open(encoding="utf8", newline="") as stream:
                    records = [
                        r
                        for r in csv.DictReader(stream)
                        if r["day"].startswith(month) and r["status"] == "paired"
                    ]
                for area in ("main", "comparison"):
                    for method in ("candidate", "baseline"):
                        subset = [r for r in records if r["area"] == area and r["method"] == method]
                        if subset:
                            avg = sum(float(r["loss"]) for r in subset) / len(subset)
                            facts.append(
                                dict(area=area, method=method, paired=len(subset), mean_loss=avg)
                            )
                            message += f" {'主海域' if area == 'main' else '对照海域'}{'模型' if method == 'candidate' else '基线'} {len(subset)} 个配对日，平均选择损失 {avg:.2f} 船·小时。"
                if facts:
                    links.append(dict(label=month + " 冻结月报", href="/monthly-report.html"))
                else:
                    message += "该月尚无可复核的配对成绩。"
            elif op == "draft":
                draft = dict(
                    period=str(form.day),
                    model="ocean-lagged-activity-202408/v1",
                    mode="archive-simulation",
                    force_revision=False,
                )
                message = "已准备当前日期的计算草稿。请核对条件后主动提交。"
            else:
                message = "当前证据支持活动概率、预计作业小时、选区排序和配对统计。渔获、收益或因果关系需要其他资料。"
        return dict(state=state, answer=message.strip(), sources=links, facts=facts, draft=draft)
