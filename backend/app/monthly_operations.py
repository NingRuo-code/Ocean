"""Durable compute requests, school result intake and versioned preview publication."""

import calendar
import base64
import hashlib
import json
import re
import os
import struct
import math
from contextlib import closing
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from uuid import uuid4
from pathlib import Path

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field

from .monthly_plans import ranked, wrapped_json

MODEL = "ocean-lagged-activity-202408/v1"


class JobRequest(BaseModel):
    period: str = Field(pattern=r"^\d{4}-\d{2}(-\d{2})?$")
    model: Literal["ocean-lagged-activity-202408/v1"] = MODEL
    mode: Literal["archive-simulation"] = "archive-simulation"
    force_revision: bool = False
    request_id: str | None = Field(default=None, pattern=r"^[a-f0-9-]{36}$")


class RestoreVersion(BaseModel):
    expected_current: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}-[a-f0-9]{64}\.js$")


def now():
    return datetime.now(UTC).isoformat()


def schema(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,owner TEXT,request TEXT,created TEXT,UNIQUE(owner,request));
    CREATE TABLE IF NOT EXISTS jobdays(job TEXT,day TEXT,status TEXT,revision TEXT,error TEXT,attempts INTEGER DEFAULT 0,PRIMARY KEY(job,day));
    CREATE TABLE IF NOT EXISTS artifacts(revision TEXT PRIMARY KEY,day TEXT,raw BLOB);
    CREATE TABLE IF NOT EXISTS daystats(revision TEXT PRIMARY KEY,cells INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS publications(seq INTEGER PRIMARY KEY,day TEXT,revision TEXT,actor TEXT,at TEXT);
    CREATE TABLE IF NOT EXISTS job_sources(job TEXT,day TEXT,previous TEXT,weights TEXT,inputs TEXT,PRIMARY KEY(job,day));
    CREATE TABLE IF NOT EXISTS publication_receipts(job TEXT PRIMARY KEY,actor TEXT,at TEXT,body TEXT);
    CREATE TABLE IF NOT EXISTS incidents(component TEXT PRIMARY KEY,detail TEXT,at TEXT);
    """)


def registered_sources():
    directory = Path(__file__).resolve().parents[2] / "docs/reports/monthly-selection"
    weights = json.loads((directory / "model.json").read_bytes())["weight_sha256"]
    path = os.getenv("OCEAN_SELECTION_REVIEWED_PINS")
    pins = json.loads((Path(path) if path else directory / "activity-pins.json").read_bytes())
    return weights, pins


def source_days(day, pins):
    target = date.fromisoformat(day)
    dates = [str(target - timedelta(days=i)) for i in (5, 6, 7)]
    return {d: pins.get(f"fleet-daily-csvs-100-v3-{d}.csv") for d in dates}


def catalog(archive, db=None):
    result = wrapped_json((archive / "index.js").read_bytes(), "window.OceanMonthlyArchive=")
    if db:
        for day, revision, count in db.execute(
            "SELECT p.day,p.revision,s.cells FROM publications p LEFT JOIN daystats s ON s.revision=p.revision ORDER BY seq"
        ):
            entry = result["days"].setdefault(day, {"revisions": []})
            if revision not in entry["revisions"]:
                entry["revisions"].append(revision)
            entry["file"] = revision
            if count is not None:
                entry["count"] = count
    return result


def content(archive, revision, db):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}-[0-9a-f]{64}\.js", revision):
        raise HTTPException(404, "版本不存在")
    data = (
        db.execute("SELECT raw FROM artifacts WHERE revision=?", (revision,)).fetchone()
        if db
        else None
    )
    if data:
        raw = data[0]
    elif (archive / revision).is_file():
        raw = (archive / revision).read_bytes()
    else:
        raise HTTPException(404, "归档文件未到达")
    if hashlib.sha256(raw).hexdigest() != revision[-67:-3]:
        raise HTTPException(503, "归档校验失败")
    return raw


def field(archive, day, revision, db):
    if revision not in catalog(archive, db)["days"].get(day, {}).get("revisions", []):
        raise HTTPException(404, "未找到此日已发布版本")
    return wrapped_json(
        content(archive, revision, db), f'(window.OceanRegionalDays ||= {{}})["{day}"]='
    )


def job_view(db, key, person):
    job = db.execute("SELECT owner,request,created FROM jobs WHERE id=?", (key,)).fetchone()
    if not job or (job[0] != person["name"] and person["role"] != "publisher"):
        raise HTTPException(404, "未找到可读任务")
    days = [
        dict(day=d, status=s, revision=r, error=e, attempts=n)
        for d, s, r, e, n in db.execute(
            "SELECT day,status,revision,error,attempts FROM jobdays WHERE job=? ORDER BY day",
            (key,),
        )
    ]
    states = {d["status"] for d in days}
    source_rows = db.execute(
        "SELECT day,inputs FROM job_sources WHERE job=? ORDER BY day", (key,)
    ).fetchall()
    known_inputs, missing_inputs = set(), set()
    for _, encoded in source_rows:
        for iso, digest in json.loads(encoded).items():
            (known_inputs if digest else missing_inputs).add(iso)
    status = (
        "complete"
        if states == {"ready"}
        else "failed"
        if states == {"failed"}
        else "partial_failure"
        if "failed" in states
        else "running"
        if "running" in states
        else "queued"
    )
    return dict(
        id=key,
        created=job[2],
        request=json.loads(job[1]),
        days=days,
        status=status,
        computations=sum(d["attempts"] for d in days),
        input_dates=sorted(known_inputs | missing_inputs),
        missing_input_versions=sorted(missing_inputs),
    )


def complete_day(db, key, day, raw):
    status = db.execute(
        "SELECT status,revision FROM jobdays WHERE job=? AND day=?", (key, day)
    ).fetchone()
    if not status:
        raise ValueError("day outside requested job")
    revision = day + "-" + hashlib.sha256(raw).hexdigest() + ".js"
    if status == ("ready", revision):
        return revision
    if status[0] not in ("queued", "running"):
        raise ValueError("result conflicts with completed or failed day")
    row = wrapped_json(raw, f'(window.OceanRegionalDays ||= {{}})["{day}"]=')
    frozen = db.execute(
        "SELECT weights,inputs FROM job_sources WHERE job=? AND day=?", (key, day)
    ).fetchone()
    if (
        not frozen
        or row.get("weights_sha256") != frozen[0]
        or row.get("inputs") != json.loads(frozen[1])
    ):
        raise ValueError("unregistered weights or input provenance for this job")
    target = date.fromisoformat(day)
    cutoff = datetime.combine(target - timedelta(days=1), time(12), UTC)
    inputs = row.get("inputs")
    prior_dates = {str(target - timedelta(days=lag)) for lag in (5, 6, 7)}
    if (
        row["day"] != day
        or row["model"] != MODEL
        or row["grid"] != {"lon0": 118.125, "lat0": 18.125, "res": 0.25}
        or not isinstance(inputs, dict)
        or set(inputs) != prior_dates
        or any(
            not isinstance(v, str) or not re.fullmatch("[0-9a-f]{64}", v) for v in inputs.values()
        )
        or datetime.fromisoformat(row["cutoff"]) != cutoff
        or not row["weights_sha256"]
    ):
        raise ValueError("wrong day, grid, model or provenance")
    mask = base64.b64decode(row["valid"], validate=True)
    if (
        len(mask) != 13824
        or set(mask) - {0, 1}
        or row["shape"] != [108, 128]
        or sum(mask) != row["count"]
    ):
        raise ValueError("invalid published coverage")
    values = [
        struct.unpack("<13824f", base64.b64decode(row[k], validate=True)) for k in ("hours", "prob")
    ]
    if any(not math.isfinite(h) or h < 0 or not 0 <= p <= 1 for h, p in zip(*values)):
        raise ValueError("invalid forecast value")
    if row.get("rule") != "lagged-recorded-sea/hours-distance-gridid/v1" or not re.fullmatch(
        "[a-f0-9]{64}", row["weights_sha256"]
    ):
        raise ValueError("invalid forecast rule or weights")
    db.execute("INSERT OR IGNORE INTO daystats VALUES(?,?)", (revision, row["count"]))
    db.execute("INSERT OR IGNORE INTO artifacts VALUES(?,?,?)", (revision, day, raw))
    db.execute(
        "UPDATE jobdays SET status='ready',revision=?,error=NULL,attempts=attempts+? WHERE job=? AND day=?",
        (revision, int(status[0] == "queued"), key, day),
    )
    return revision


def install(router, connect, identify, archive, database):
    from .monthly_worker import install_worker

    def connection():
        db = connect()
        schema(db)
        return db

    install_worker(router, connection)

    @router.get("/archive")
    def index():
        if database is None:
            return catalog(archive)
        with closing(connection()) as db:
            return catalog(archive, db)

    @router.get("/archive/{revision}")
    def asset(revision: str):
        if database is None:
            data = field(archive, revision[:10], revision, None)
        else:
            with closing(connection()) as db:
                data = field(archive, revision[:10], revision, db)
        return data

    @router.post("/jobs", status_code=201)
    def submit(form: JobRequest, person=Depends(identify)):
        try:
            first = date.fromisoformat(
                form.period if len(form.period) == 10 else form.period + "-01"
            )
            days = 1 if len(form.period) == 10 else calendar.monthrange(first.year, first.month)[1]
        except ValueError as exc:
            raise HTTPException(422, "日期无效") from exc
        request = form.model_dump_json(exclude_none=True)
        with closing(connection()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT id FROM jobs WHERE owner=? AND request=?", (person["name"], request)
            ).fetchone()
            if existing:
                return job_view(db, existing[0], person)
            key = uuid4().hex
            published = catalog(archive, db)["days"]
            weights, pins = registered_sources()
            db.execute("INSERT INTO jobs VALUES(?,?,?,?)", (key, person["name"], request, now()))
            for offset in range(days):
                day = str(first + timedelta(days=offset))
                db.execute(
                    "INSERT INTO job_sources VALUES(?,?,?,?,?)",
                    (
                        key,
                        day,
                        published.get(day, {}).get("file"),
                        weights,
                        json.dumps(source_days(day, pins), sort_keys=True),
                    ),
                )
                revision = None if form.force_revision else published.get(day, {}).get("file")
                db.execute(
                    "INSERT INTO jobdays(job,day,status,revision) VALUES(?,?,?,?)",
                    (key, day, "ready" if revision else "queued", revision),
                )
            return job_view(db, key, person)

    @router.get("/jobs")
    def jobs(person=Depends(identify)):
        with closing(connection()) as db:
            return [
                job_view(db, k, person)
                for (k,) in db.execute(
                    "SELECT id FROM jobs WHERE owner=? OR ?='publisher' ORDER BY rowid DESC",
                    (person["name"], person["role"]),
                )
            ]

    @router.get("/jobs/{key}")
    def job(key: str, person=Depends(identify)):
        with closing(connection()) as db:
            return job_view(db, key, person)

    @router.post("/jobs/{key}/retry")
    def retry(key: str, person=Depends(identify)):
        with closing(connection()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            job_view(db, key, person)
            _, pins = registered_sources()
            for d, encoded in db.execute(
                "SELECT s.day,s.inputs FROM job_sources s JOIN jobdays j ON s.job=j.job AND s.day=j.day WHERE s.job=? AND j.status='failed'",
                (key,),
            ).fetchall():
                previous = json.loads(encoded)
                if any(not digest for digest in previous.values()):
                    available = source_days(d, pins)
                    updated = {
                        iso: digest or available.get(iso) for iso, digest in previous.items()
                    }
                    db.execute(
                        "UPDATE job_sources SET inputs=? WHERE job=? AND day=?",
                        (json.dumps(updated, sort_keys=True), key, d),
                    )
            db.execute(
                "UPDATE jobdays SET status='queued',error=NULL WHERE job=? AND status='failed'",
                (key,),
            )
            return job_view(db, key, person)

    @router.get("/jobs/{key}/preview/{day}")
    def preview(key: str, day: date, person=Depends(identify)):
        with closing(connection()) as db:
            job_view(db, key, person)
            result = db.execute(
                "SELECT revision FROM jobdays WHERE job=? AND day=? AND status='ready'",
                (key, str(day)),
            ).fetchone()
            if not result:
                raise HTTPException(404, "该日结果尚未就绪")
            revision = result[0]
            published = catalog(archive, db)["days"].get(str(day), {})
            raw = content(archive, revision, db)
            row = wrapped_json(raw, f'(window.OceanRegionalDays ||= {{}})["{day}"]=')
            return dict(
                day=day,
                revision=revision,
                model=row["model"],
                weights_sha256=row["weights_sha256"],
                inputs=row["inputs"],
                valid_cells=row["count"],
                published_default=published.get("file"),
                previously_published=revision in published.get("revisions", []),
                main=ranked(row, 124, 30, 50),
                comparison=ranked(row, 119.125, 24.875, 50),
            )

    @router.post("/jobs/{key}/publish")
    def publish(key: str, person=Depends(identify)):
        if person["role"] != "publisher":
            raise HTTPException(403, "仅指定发布人可发布")
        with closing(connection()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            job = job_view(db, key, person)
            receipt = db.execute(
                "SELECT body FROM publication_receipts WHERE job=?", (key,)
            ).fetchone()
            if receipt:
                return json.loads(receipt[0])
            if job["status"] != "complete":
                raise HTTPException(409, "仍有未完成日期")
            published = catalog(archive, db)["days"]
            failure = None
            for item in job["days"]:
                current = published.get(item["day"], {}).get("file")
                if item["attempts"] and current != item["revision"]:
                    recorded = db.execute(
                        "SELECT previous FROM job_sources WHERE job=? AND day=?", (key, item["day"])
                    ).fetchone()
                    if not recorded or recorded[0] != current:
                        raise HTTPException(
                            409, "该日期已发布其他版本，请基于当前版本重新提交并核对"
                        )
                try:
                    content(archive, item["revision"], db)
                except HTTPException as exc:
                    failure = exc
                    break
            if failure:
                db.execute(
                    "INSERT OR REPLACE INTO incidents VALUES(?,?,?)",
                    ("publish", "归档校验失败，访客继续读取上一版本", now()),
                )
                db.commit()
                raise failure
            for item in job["days"]:
                day, revision = item["day"], item["revision"]
                if item["attempts"] and published.get(day, {}).get("file") != revision:
                    db.execute(
                        "INSERT INTO publications(day,revision,actor,at) VALUES(?,?,?,?)",
                        (day, revision, person["name"], now()),
                    )
            db.execute(
                "INSERT OR REPLACE INTO incidents VALUES(?,?,?)", ("publish", "ready", now())
            )
            receipt = {"id": key, "days": len(job["days"]), "published": True, "at": now()}
            db.execute(
                "INSERT INTO publication_receipts VALUES(?,?,?,?)",
                (key, person["name"], receipt["at"], json.dumps(receipt)),
            )
            return receipt

    @router.post("/jobs/{key}/restore/{day}")
    def restore(key: str, day: date, form: RestoreVersion, person=Depends(identify)):
        if person["role"] != "publisher":
            raise HTTPException(403, "仅指定发布人可回退")
        with closing(connection()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            job = job_view(db, key, person)
            target = next(
                (
                    r["revision"]
                    for r in job["days"]
                    if r["day"] == str(day) and r["status"] == "ready"
                ),
                None,
            )
            pub = catalog(archive, db)["days"].get(str(day), {})
            if not target or target not in pub.get("revisions", []):
                raise HTTPException(409, "这个任务日期没有可回退的已发布版本")
            current = pub["file"]
            if current != target:
                if current != form.expected_current:
                    raise HTTPException(409, "当前默认版本已变，请重新预览")
                content(archive, target, db)
                db.execute(
                    "INSERT INTO publications(day,revision,actor,at) VALUES(?,?,?,?)",
                    (str(day), target, person["name"], now()),
                )
            return dict(day=str(day), revision=target)

    @router.get("/status")
    def public_status(period: str | None = None):
        incidents = {}
        if database is None:
            current = catalog(archive)["days"]
        else:
            with closing(connection()) as db:
                current = catalog(archive, db)["days"]
                incidents = {c: (m, t) for c, m, t in db.execute("SELECT * FROM incidents")}
        worker = incidents.get("school")
        fresh = bool(
            worker
            and (datetime.now(UTC) - datetime.fromisoformat(worker[1])).total_seconds() <= 1800
        )
        sync_ok = incidents.get("sync", ("ready",))[0] == "ready"
        publish_ok = incidents.get("publish", ("ready",))[0] == "ready"
        ai = incidents.get("ai", (None,))[0]
        result = {
            "published_days": sorted(current),
            "count": len(current),
            "access": "visitor",
            "capabilities": {
                "compute": "recent_worker_contact" if fresh else "awaiting_worker",
                "sync": "no_reported_error" if sync_ok else "delayed",
                "publication": "no_reported_error" if publish_ok else "previous_version_served",
                "ai": (
                    "unconfigured"
                    if not os.environ.get("OCEAN_SELECTION_AI_ENDPOINT")
                    else "recent_success"
                    if ai == "ready"
                    else "unavailable"
                    if ai
                    else "unverified"
                ),
            },
            "published_version": hashlib.sha256(
                json.dumps({k: v["file"] for k, v in current.items()}, sort_keys=True).encode()
            ).hexdigest(),
        }
        if period:
            try:
                first = date.fromisoformat(period + "-01")
            except ValueError as exc:
                raise HTTPException(422, "自然月格式无效") from exc
            planned = [
                str(first + timedelta(days=i))
                for i in range(calendar.monthrange(first.year, first.month)[1])
            ]
            result["missing_days"] = [d for d in planned if d not in current]
        return result

    @router.get("/member-status")
    def status(person=Depends(identify)):
        with closing(connection()) as db:
            alerts = {c: dict(detail=m, at=t) for c, m, t in db.execute("SELECT * FROM incidents")}
            school = alerts.get("school")
            if (
                school
                and (datetime.now(UTC) - datetime.fromisoformat(school["at"])).total_seconds()
                > 1800
            ):
                school["detail"] = "最近 30 分钟没有计算端连接；新任务等待校内进程"
            return {
                **public_status(),
                "access": person["role"],
                "incidents": alerts,
                "queue": {
                    s: n
                    for s, n in db.execute("SELECT status,count(*) FROM jobdays GROUP BY status")
                },
            }
