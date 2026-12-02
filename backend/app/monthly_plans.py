"""Member-only, immutable decisions over versioned simulation fields."""

import base64
import hashlib
import json
import math
import secrets
import sqlite3
import struct
import time
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field


class MapView(BaseModel):
    metric: Literal["base", "hours", "prob"] = "hours"
    sort: Literal["hours", "distance"] = "hours"
    zoom: float | None = Field(default=None, gt=0, le=10000)
    center_lon: float | None = Field(default=None, ge=-180, le=180)
    center_lat: float | None = Field(default=None, ge=-90, le=90)
    layers: dict[str, bool] = Field(default_factory=dict, max_length=16)


class Decision(BaseModel):
    day: date
    lon: float = Field(ge=118, lt=150)
    lat: float = Field(ge=18, lt=45)
    radius: Literal[10, 20, 30, 50, 100]
    revision: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}-[0-9a-f]{64}\.js$")
    choice: int = Field(ge=0, lt=13824)
    reason: str = Field(default="", max_length=1500)
    view: MapView = Field(default_factory=MapView)


def wrapped_json(data, prefix):
    prefix = prefix.encode()
    if not data.startswith(prefix) or not data.endswith(b";\n"):
        raise ValueError("invalid archive wrapper")
    return json.loads(data[len(prefix) : -2])


def distance(a, b):
    lat1, lat2 = math.radians(a[1]), math.radians(b[1])
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(math.radians(b[0] - a[0]) / 2) ** 2
    )
    return 12742 * math.asin(min(1, math.sqrt(h)))


def eligible(row, lon, lat, radius):
    mask = base64.b64decode(row["valid"], validate=True)
    if row["shape"] != [108, 128] or len(mask) != 13824:
        raise ValueError("invalid day dimensions")
    hours, probability = [
        struct.unpack("<13824f", base64.b64decode(row[k], validate=True)) for k in ("hours", "prob")
    ]
    candidates = []
    for i, valid in enumerate(mask):
        if not valid:
            continue
        point = (118.125 + (i % 128) / 4, 18.125 + (i // 128) / 4)
        km = distance((lon, lat), point)
        if (
            km <= radius + 1e-9
            and math.isfinite(hours[i])
            and hours[i] >= 0
            and 0 <= probability[i] <= 1
        ):
            candidates.append(
                dict(
                    id=i,
                    lon=point[0],
                    lat=point[1],
                    km=km,
                    hours=hours[i],
                    probability=probability[i],
                )
            )
    return candidates


def ranked(row, lon, lat, radius):
    return separated(eligible(row, lon, lat, radius))


def separated(candidates):
    result = []
    for p in sorted(candidates, key=lambda p: (-p["hours"], round(p["km"], 9), p["id"])):
        if all(distance((p["lon"], p["lat"]), (q["lon"], q["lat"])) >= 30 - 1e-9 for q in result):
            result.append(p)
            if len(result) == 3:
                break
    return result


def create_router(archive: Path, database: Path | None, accounts: dict):
    from . import monthly_operations
    from .monthly_questions import install_questions

    router = APIRouter(prefix="/api/selection")
    bearer = HTTPBearer(auto_error=False)

    def authenticate(token):
        for name, account in accounts.items():
            if account["role"] in ("member", "publisher") and secrets.compare_digest(
                account["sha256"], token
            ):
                return {"name": name, "role": account["role"]}
        raise HTTPException(401, "组员身份无效", headers={"Cache-Control": "no-store"})

    def connect():
        if database is None:
            raise HTTPException(503, "本环境尚未配置私人方案存储")
        conn = sqlite3.connect(database, timeout=12)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS plans (id TEXT PRIMARY KEY, owner TEXT NOT NULL, snapshot TEXT NOT NULL, UNIQUE(owner,snapshot))"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, account_digest TEXT NOT NULL, expires INTEGER NOT NULL)"
        )
        return conn

    cookie = "ocean_selection_session"

    def identify(
        request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)
    ):
        if credentials:
            return authenticate(hashlib.sha256(credentials.credentials.encode()).hexdigest())
        session = request.cookies.get(cookie)
        if session:
            if request.method not in ("GET", "HEAD") and request.headers.get("origin") != str(
                request.base_url
            ).rstrip("/"):
                raise HTTPException(403, "请求来源与本站不一致")
            with closing(connect()) as conn:
                row = conn.execute(
                    "SELECT account_digest FROM sessions WHERE id=? AND expires>?",
                    (hashlib.sha256(session.encode()).hexdigest(), int(time.time())),
                ).fetchone()
            if row:
                return authenticate(row[0])
        raise HTTPException(401, "请先登录组员身份", headers={"Cache-Control": "no-store"})

    @router.post("/session")
    def login(
        request: Request,
        response: Response,
        credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    ):
        if not credentials:
            raise HTTPException(401, "缺少组员凭据")
        digest = hashlib.sha256(credentials.credentials.encode()).hexdigest()
        member = authenticate(digest)
        session = secrets.token_urlsafe(32)
        with closing(connect()) as conn, conn:
            conn.execute("DELETE FROM sessions WHERE expires<=?", (int(time.time()),))
            conn.execute(
                "INSERT INTO sessions VALUES (?,?,?)",
                (hashlib.sha256(session.encode()).hexdigest(), digest, int(time.time()) + 8 * 3600),
            )
        response.set_cookie(
            cookie,
            session,
            path="/api/selection",
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
        )
        response.headers["Cache-Control"] = "no-store"
        return member

    @router.delete("/session")
    def logout(request: Request, response: Response, person=Depends(identify)):
        session = request.cookies.get(cookie, "")
        with closing(connect()) as conn, conn:
            conn.execute(
                "DELETE FROM sessions WHERE id=?", (hashlib.sha256(session.encode()).hexdigest(),)
            )
        response.delete_cookie(cookie, path="/api/selection")
        return {"closed": True}

    @router.get("/me")
    def me(response: Response, person=Depends(identify)):
        response.headers["Cache-Control"] = "no-store"
        return person

    def save_snapshot(conn, owner, snapshot):
        data = json.dumps(snapshot, sort_keys=True, ensure_ascii=False)
        conn.execute("INSERT OR IGNORE INTO plans VALUES (?,?,?)", (uuid4().hex, owner, data))
        (key,) = conn.execute("SELECT id FROM plans WHERE owner=? AND snapshot=?", (owner, data)).fetchone()
        return dict(id=key, **snapshot)

    @router.post("/plans", status_code=201)
    def save(form: Decision, response: Response, person=Depends(identify)):
        with closing(connect()) as conn:
            monthly_operations.schema(conn)
            row = monthly_operations.field(archive, form.day.isoformat(), form.revision, conn)
        candidates = ranked(row, form.lon, form.lat, form.radius)
        if form.choice not in [p["id"] for p in candidates]:
            raise HTTPException(422, "所选格不属于此版本的原候选")
        snapshot = form.model_dump(mode="json")
        snapshot.update(
            mode="archive-simulation",
            model=row["model"],
            inputs=row["inputs"],
            weights=row["weights_sha256"],
            cutoff=row.get("cutoff"),
            candidates=candidates,
        )
        with closing(connect()) as conn, conn:
            result = save_snapshot(conn, person["name"], snapshot)
        response.headers["Cache-Control"] = "no-store"
        return result

    @router.get("/plans")
    def listing(response: Response, person=Depends(identify)):
        response.headers["Cache-Control"] = "no-store"
        with closing(connect()) as conn:
            rows = conn.execute(
                "SELECT id,snapshot FROM plans WHERE owner=? ORDER BY rowid DESC", (person["name"],)
            )
            return [dict(id=k, **json.loads(s)) for k, s in rows]

    @router.get("/plans/{key}")
    def read(key: str, response: Response, person=Depends(identify)):
        response.headers["Cache-Control"] = "no-store"
        with closing(connect()) as conn:
            row = conn.execute(
                "SELECT snapshot FROM plans WHERE id=? AND owner=?", (key, person["name"])
            ).fetchone()
        if not row:
            raise HTTPException(404, "未找到可读取的方案")
        return dict(id=key, **json.loads(row[0]))

    @router.get("/plans/{key}/outcome")
    def outcome(key: str, response: Response, person=Depends(identify)):
        plan = read(key, response, person)
        if plan.get("scope") == "september":
            return plan["outcome"]
        directory = archive / "observations"
        index = directory / "index.json"
        filename = json.loads(index.read_bytes()).get(plan["day"]) if index.is_file() else None
        if not filename:
            return {"status": "missing_target_observation", "actual": None, "loss": None}
        raw = (directory / filename).read_bytes()
        expected = plan["day"] + "-" + hashlib.sha256(raw).hexdigest() + ".json"
        if expected != filename:
            raise HTTPException(503, "事后资料摘要不一致")
        label = json.loads(raw)
        with closing(connect()) as db:
            monthly_operations.schema(db)
            row = monthly_operations.field(archive, plan["day"], plan["revision"], db)
        points = eligible(row, plan["lon"], plan["lat"], plan["radius"])
        observations = label["observed"]
        verified = [observations[str(p["id"])] for p in points if str(p["id"]) in observations]
        actual = observations.get(str(plan["choice"]))
        best = max(verified) if verified else None
        loss = best - actual if actual is not None and len(verified) > 1 else None
        return dict(
            status="verified" if loss is not None else "insufficient_observations",
            choice=plan["choice"],
            actual=actual,
            best=best,
            loss=loss,
            eligible=len(points),
            observed=len(verified),
            unit="船·小时",
            observation_version=filename,
            decision_revision=plan["revision"],
        )

    monthly_operations.install(router, connect, identify, archive, database)
    install_questions(router, connect, identify, archive)
    if (archive.parent / "september").is_dir():
        from .september_plans import install
        install(router, connect, identify, archive.parent / "september", save_snapshot, persistent=database is not None)
    return router
