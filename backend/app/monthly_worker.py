"""Scoped worker transport. A lease permits exactly one outstanding job day result."""

import base64
import hashlib
import json
import os
import secrets
import struct
import time
from contextlib import closing
from uuid import uuid4

from fastapi import Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, Field

from .monthly_operations import complete_day, now, registered_sources, source_days


class Result(BaseModel):
    lease: str = Field(pattern="^[a-f0-9]{32}$")
    data: str | None = Field(default=None, max_length=350000)
    error: str | None = Field(default=None, max_length=400)


def install_worker(router, connection):
    bearer = HTTPBearer(auto_error=False)

    def worker(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        expected = os.environ.get("OCEAN_SELECTION_WORKER_SHA256", "")
        if (
            not expected
            or not credentials
            or not secrets.compare_digest(
                expected, hashlib.sha256(credentials.credentials.encode()).hexdigest()
            )
        ):
            raise HTTPException(403, "仅限配置的校内计算身份")

    def setup(db):
        db.execute(
            "CREATE TABLE IF NOT EXISTS remote_leases(id TEXT PRIMARY KEY,job TEXT,day TEXT,expires REAL,state TEXT,digest TEXT)"
        )

    @router.post("/worker/lease", dependencies=[Depends(worker)])
    def lease():
        with closing(connection()) as db, db:
            setup(db)
            db.execute("BEGIN IMMEDIATE")
            for k, d in db.execute(
                "SELECT job,day FROM remote_leases WHERE state='held' AND expires<=?",
                (time.time(),),
            ).fetchall():
                db.execute(
                    "UPDATE jobdays SET status='queued' WHERE job=? AND day=? AND status='running'",
                    (k, d),
                )
            db.execute(
                "UPDATE remote_leases SET state='expired' WHERE state='held' AND expires<=?",
                (time.time(),),
            )
            row = db.execute(
                "SELECT job,day FROM jobdays WHERE status='queued' ORDER BY rowid LIMIT 1"
            ).fetchone()
            db.execute(
                "INSERT OR REPLACE INTO incidents VALUES(?,?,?)",
                ("school", "最近一次工作进程连接成功", now()),
            )
            if not row:
                return {"state": "idle"}
            key, day = row
            ticket = uuid4().hex
            until = time.time() + 1800
            db.execute(
                "INSERT INTO remote_leases VALUES(?,?,?,?,?,NULL)",
                (ticket, key, day, until, "held"),
            )
            db.execute(
                "UPDATE jobdays SET status='running',attempts=attempts+1 WHERE job=? AND day=?", row
            )
            contract = db.execute(
                "SELECT weights,inputs FROM job_sources WHERE job=? AND day=?", row
            ).fetchone()
            if contract is None:
                # A queue created before per-day contracts can still compute. Publication
                # over an existing default needs a newly reviewed job with a recorded origin.
                weights, pins = registered_sources()
                contract = (weights, json.dumps(source_days(day, pins), sort_keys=True))
                db.execute(
                    "INSERT INTO job_sources(job,day,weights,inputs) VALUES(?,?,?,?)",
                    (*row, *contract),
                )
            return dict(
                state="leased",
                job=key,
                day=day,
                lease=ticket,
                expires=until,
                weights=contract[0] if contract else None,
                inputs=json.loads(contract[1]) if contract else {},
            )

    @router.post("/worker/result", dependencies=[Depends(worker)])
    def receive(result: Result):
        if bool(result.data) == bool(result.error):
            raise HTTPException(422, "需要一个日场或具体失败原因")
        try:
            raw = base64.b64decode(result.data, validate=True) if result.data else None
        except ValueError as exc:
            raise HTTPException(422, "日场编码无效") from exc
        digest = hashlib.sha256(raw if raw is not None else result.error.encode()).hexdigest()
        with closing(connection()) as db, db:
            setup(db)
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT job,day,expires,state,digest FROM remote_leases WHERE id=?", (result.lease,)
            ).fetchone()
            if not row:
                raise HTTPException(404, "未知作业租约")
            key, day, until, status, existing = row
            if status == "done" and existing == digest:
                return dict(state="acknowledged", job=key, day=day)
            if status != "held" or time.time() > until:
                raise HTTPException(409, "租约已到期或已有不同结果")
            if raw is None:
                db.execute(
                    "UPDATE jobdays SET status='failed',error=? WHERE job=? AND day=?",
                    (result.error, key, day),
                )
            else:
                try:
                    complete_day(db, key, day, raw)
                except (ValueError, KeyError, TypeError, struct.error) as exc:
                    raise HTTPException(422, "日场校验失败") from exc
            db.execute(
                "UPDATE remote_leases SET state='done',digest=? WHERE id=?", (digest, result.lease)
            )
            db.execute(
                "INSERT OR REPLACE INTO incidents VALUES(?,?,?)",
                ("sync", result.error or "ready", now()),
            )
            return dict(state="acknowledged", job=key, day=day)
