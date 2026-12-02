"""Versioned September decisions share the selection account, session and private plan store."""

import csv
import hashlib
import io
import json
import re
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

Experiment = Literal["A", "B"]
SHA = r"^[0-9a-f]{64}$"
FILES = {"monthly.csv", "grid.csv", "report.json", "samples.json", "prediction-seal.json"}
MEMBER = re.compile(r"(?:days/2024-09-(?:0[1-9]|[12][0-9]|30)|fields/[a-f0-9]{64})\.json")
COORDINATE = r"-?\d{1,3}(?:\.\d{1,24})?(?:e[+-]?\d{1,3})?"
QUERY_CIRCLE = re.compile(rf"q:({COORDINATE}),({COORDINATE}),(10|20|30|50|100)")


class SeptemberChoice(BaseModel):
    experiment: Experiment
    day: date
    area: str = Field(min_length=1, max_length=80)
    revision: str = Field(pattern=SHA)
    method: Literal["candidate", "baseline"]
    choice: int = Field(ge=0, lt=13824)
    reason: str = Field(default="", max_length=1500)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def query_circle(field, lon, lat, radius):
    """Rank the published field at the exact query circle; targets exist only in registered reports."""
    from .monthly_plans import distance, separated

    inside = []
    for index, cell in enumerate(field["cells"]):
        x, y = 118.125 + (cell % 128) / 4, 18.125 + (cell // 128) / 4
        km = distance((lon, lat), (x, y))
        if km <= radius + 1e-9:
            inside.append((index, dict(id=cell, lon=x, lat=y, km=km)))

    def picks(values, probabilities=None):
        if values is None:
            return []
        ranked = separated([dict(point, hours=values[i], prob=probabilities[i] if probabilities is not None else None)
                            for i, point in inside])
        return [dict(cell=p["id"], lon=p["lon"], lat=p["lat"], distance_km=p["km"],
                     hours=p["hours"], prob=p["prob"]) for p in ranked]

    return dict(lon=lon, lat=lat, radius_km=radius, eligible=len(inside),
                candidate=picks(field["model"], field["prob"]), baseline=picks(field["baseline"]),
                status="unscored_circle", observed=None, best=None, model_actual=None, baseline_actual=None,
                model_loss=None, baseline_loss=None)


def tables(conn):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS september_versions (experiment TEXT, revision TEXT, manifest BLOB NOT NULL, PRIMARY KEY(experiment,revision))"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS september_files (digest TEXT PRIMARY KEY, body BLOB NOT NULL)"
    )


class Archive:
    def __init__(self, root, connect):
        self.root = root
        self.connect = connect

    def manifest(self, exp, rev):
        if exp not in ("A", "B") or (rev is not None and not re.fullmatch(SHA, rev)):
            raise HTTPException(422, "实验或版本格式无效")
        path = self.root / exp / "site-seal.json"
        current = path.read_bytes() if path.is_file() else None
        if current and (rev is None or sha(current) == rev):
            return sha(current), json.loads(current), True
        if rev is not None:
            with closing(self.connect()) as db:
                tables(db)
                item = db.execute(
                    "SELECT manifest FROM september_versions WHERE experiment=? AND revision=?",
                    (exp, rev),
                ).fetchone()
            if item and sha(item[0]) == rev:
                return rev, json.loads(item[0]), False
        raise HTTPException(404, "未找到该实验版本")

    def read(self, exp, manifest, current, name):
        if name not in manifest or not (name in FILES or MEMBER.fullmatch(name)):
            raise HTTPException(404, "未登记此证据")
        expected = manifest[name]
        if current:
            root = (self.root / exp).resolve()
            path = (root / name).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                raise HTTPException(503, "实验文件缺失")
            raw = path.read_bytes()
        else:
            with closing(self.connect()) as db:
                item = db.execute(
                    "SELECT body FROM september_files WHERE digest=?", (expected,)
                ).fetchone()
            if not item:
                raise HTTPException(503, "原版本文件缺失")
            raw = item[0]
        if sha(raw) != expected:
            raise HTTPException(503, "实验文件与登记摘要不一致")
        return raw

    def context(self, exp, day, area, revision=None):
        rev, manifest, current = self.manifest(exp, revision)
        day_path = f"days/{day}.json"
        row = json.loads(self.read(exp, manifest, current, day_path))
        if row["day"] != day or row["experiment"] != exp:
            raise HTTPException(404, "实验中没有该日期或海域")
        field = row["field_file"].removeprefix("../")
        if (
            not re.fullmatch(r"fields/[a-f0-9]{64}\.json", field)
            or manifest.get(field) != Path(field).stem
        ):
            raise HTTPException(503, "日场引用无效")
        base = f"/api/selection/september/evidence/{exp}/{rev}/"
        day_url = base + day_path
        if area not in row["areas"]:
            match = QUERY_CIRCLE.fullmatch(area)
            if not match:
                raise HTTPException(404, "实验中没有该海域")
            lon, lat = map(float, match.groups()[:2])
            radius = int(match[3])
            if abs(lon) > 180 or abs(lat) > 90:
                raise HTTPException(422, "坐标超出范围")
            raw_field = json.loads(self.read(exp, manifest, current, field))
            row["areas"][area] = query_circle(raw_field, lon, lat, radius)
            day_url = "/api/selection/september/context?" + urlencode(dict(experiment=exp,day=day,area=area,revision=rev))
        return {
            "revision": rev,
            "row": row,
            "report": json.loads(self.read(exp, manifest, current, "report.json")),
            "field_url": base + field,
            "day_url": day_url,
            "report_url": base + "report.json",
            "csv_url": base + "monthly.csv",
            "grid_url": base + "grid.csv",
            "samples_url": base + "samples.json",
            "seal_url": base + "prediction-seal.json",
        }

    def pin(self, db, exp, revision):
        tables(db)
        if db.execute(
            "SELECT 1 FROM september_versions WHERE experiment=? AND revision=?", (exp, revision)
        ).fetchone():
            return
        rev, manifest, current = self.manifest(exp, revision)
        for name, digest in manifest.items():
            body = self.read(exp, manifest, current, name)
            db.execute("INSERT OR IGNORE INTO september_files VALUES (?,?)", (digest, body))
        raw = (self.root / exp / "site-seal.json").read_bytes()
        if sha(raw) != rev:
            raise HTTPException(409, "实验版本已变更，请重新查看")
        db.execute("INSERT OR IGNORE INTO september_versions VALUES (?,?,?)", (exp, rev, raw))


def install(router, connect, identify, site, save_snapshot, *, persistent):
    from .september_questions import install_questions

    sub = APIRouter(prefix="/september")
    archive = Archive(site, connect)
    member = Depends(identify)
    # Preserve published research links even if no member ever saved a private plan.
    if persistent:
        with closing(connect()) as db, db:
            for experiment in ("A", "B"):
                revision, _, _ = archive.manifest(experiment, None)
                archive.pin(db, experiment, revision)

    @sub.get("/context")
    def current(experiment: Experiment, day: date, area: str, revision: str | None = None):
        return archive.context(experiment, day.isoformat(), area, revision)

    @sub.get("/evidence/{experiment}/{revision}/{name:path}")
    def evidence(experiment: Experiment, revision: str, name: str):
        _, manifest, current = archive.manifest(experiment, revision)
        data = archive.read(experiment, manifest, current, name)
        headers = {
            "Cache-Control": "public, max-age=31536000, immutable",
            "ETag": '"' + sha(data) + '"',
        }
        if name.endswith(".csv"):
            headers["Content-Disposition"] = f'attachment; filename="SEP24-{experiment}-{name}"'
        return Response(
            data,
            media_type="text/csv" if name.endswith(".csv") else "application/json",
            headers=headers,
        )

    @sub.post("/plans", status_code=201)
    def save(form: SeptemberChoice, response: Response, person=member):
        day = form.day.isoformat()
        ctx = archive.context(form.experiment, day, form.area, form.revision)
        row = ctx["row"]
        a = row["areas"][form.area]
        if form.choice not in [p["cell"] for p in a[form.method]]:
            raise HTTPException(422, "选择不属于该方法在原海域的候选")
        _, manifest, current = archive.manifest(form.experiment, form.revision)

        def file(name):
            return archive.read(form.experiment, manifest, current, name)

        scores = csv.DictReader(io.StringIO(file("monthly.csv").decode("utf8")))
        record = next((r for r in scores if r["day"] == day and r["area"] == form.area), None)
        if not record and a["status"] != "unscored_circle":
            raise HTTPException(503, "逐日评分记录缺失")
        observed = dict(
            zip(
                json.loads(record["observed_cells"]),
                json.loads(record["observed_hours"]),
                strict=True,
            )
        ) if record else {}
        actual = observed.get(form.choice)
        best = max(observed.values(), default=None)
        loss = best - actual if len(observed) >= 2 and actual is not None else None
        outcome = {
            "actual": actual,
            "best": best,
            "loss": loss,
            "observed": len(observed) if record else None,
            "eligible": a["eligible"],
            "unit": "船·小时",
            "status": ("verified" if loss is not None else "insufficient_observations") if record else "unscored_circle",
            "paired_status": a["status"],
        }
        snapshot = dict(
            **form.model_dump(mode="json"),
            scope="september",
            mode="archive-simulation",
            version=row["version"],
            lon=a["lon"],
            lat=a["lat"],
            radius=a["radius_km"],
            cutoff=row["cutoff"],
            inputs=row["inputs"],
            weights=json.loads(file("prediction-seal.json"))["weight"],
            original=a["candidate"][0]["cell"] if a["candidate"] else None,
            candidate=a["candidate"],
            baseline=a["baseline"],
            outcome=outcome,
            field_sha256=Path(row["field_file"]).stem,
            target_sha256=row["target_sha256"],
            evidence={k: v for k, v in ctx.items() if k.endswith("_url")},
        )
        with closing(connect()) as conn, conn:
            archive.pin(conn, form.experiment, form.revision)
            result = save_snapshot(conn, person["name"], snapshot)
        response.headers["Cache-Control"] = "no-store"
        return result

    def read_reason(person, key, exp, day, area, rev):
        with closing(connect()) as db:
            row = db.execute(
                "SELECT snapshot FROM plans WHERE id=? AND owner=?", (key, person["name"])
            ).fetchone()
        plan = json.loads(row[0]) if row else {}
        if not (
            plan.get("scope") == "september"
            and plan["experiment"] == exp
            and plan["day"] == str(day)
            and plan["area"] == area
            and plan["revision"] == rev
        ):
            raise HTTPException(404, "没有当前实验条件下本人授权的方案")
        return plan["reason"]

    install_questions(sub, identify, archive.context, read_reason)
    router.include_router(sub)
