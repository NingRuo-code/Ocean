"""Append-only daily decisions. A saved forecast is fenced from later observations."""

import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, time, timedelta, timezone
from pathlib import Path
from uuid import uuid4


def utcnow():
    return datetime.now(UTC)


def canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False, ensure_ascii=False
    )


def fingerprint(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def deadline(day):
    return datetime.combine(day - timedelta(days=1), time(12), UTC)


class IssueJournal:
    def __init__(self, path: Path, clock=utcnow):
        self.path = path
        self.clock = clock
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY,t TEXT,kind TEXT,body TEXT);
            CREATE TABLE IF NOT EXISTS activation(slot INTEGER PRIMARY KEY CHECK(slot=1),body TEXT,hash TEXT);
            CREATE TABLE IF NOT EXISTS drafts(id TEXT PRIMARY KEY,day TEXT,mode TEXT,body TEXT,hash TEXT,UNIQUE(day,mode));
            CREATE TABLE IF NOT EXISTS seals(id TEXT PRIMARY KEY,body TEXT,hash TEXT);
            CREATE TABLE IF NOT EXISTS observations(id TEXT,revision TEXT,body TEXT,hash TEXT,PRIMARY KEY(id,revision));
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.execute("PRAGMA synchronous=FULL")
        return db

    def event(self, db, kind, value):
        db.execute(
            "INSERT INTO events(t,kind,body) VALUES(?,?,?)",
            (self.clock().isoformat(), kind, canonical(value)),
        )

    def configure(self, policy, enabled):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            entry = db.execute("SELECT body,hash FROM activation WHERE slot=1").fetchone()
            if entry and (
                fingerprint(json.loads(entry[0])) != entry[1] or entry[1] != fingerprint(policy)
            ):
                raise ValueError("frozen policy mismatch; use a separate experiment")
            db.execute(
                "INSERT OR IGNORE INTO activation VALUES(1,?,?)",
                (canonical(policy), fingerprint(policy)),
            )
            self.event(db, "enabled" if enabled else "paused", {"policy": fingerprint(policy)})

    def policy(self, db):
        row = db.execute("SELECT body,hash FROM activation WHERE slot=1").fetchone()
        if not row:
            return None, False
        value = json.loads(row[0])
        if fingerprint(value) != row[1]:
            raise ValueError("damaged protocol")
        last = db.execute(
            "SELECT kind FROM events WHERE kind IN ('enabled','paused') ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        return value, last == ("enabled",)

    def issue(self, day, mode, policy, prepare):
        if mode not in ("prospective", "trial", "historical-replay"):
            raise ValueError("invalid issue mode")
        day = date.fromisoformat(day)
        limit = deadline(day)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute(
                "SELECT id,hash FROM drafts WHERE day=? AND mode=?", (str(day), mode)
            ).fetchone()
            if previous:
                self.event(
                    db, "repeated", {"id": previous[0], "requested_policy": fingerprint(policy)}
                )
                key = previous[0]
            else:
                start = self.clock()
                active, enabled = self.policy(db)
                if mode != "trial" and (not enabled or active != policy):
                    self.event(
                        db,
                        "blocked",
                        {"day": str(day), "mode": mode, "reason": "activation_required"},
                    )
                    return {"status": "paused", "day": str(day)}
                if mode == "prospective" and (start.date() != limit.date() or start > limit):
                    self.event(
                        db,
                        "outside_window",
                        {"day": str(day), "mode": mode, "started": start.isoformat()},
                    )
                    return {"status": "outside_window", "day": str(day)}
                try:
                    record = prepare()
                except (ValueError, OSError, KeyError) as error:
                    self.event(db, "failed", {"day": str(day), "mode": mode, "reason": str(error)})
                    return {"day": str(day), "status": "failed", "reason": str(error)}
                if not record.get("available_methods"):
                    self.event(
                        db, "missing_input", {"day": str(day), "mode": mode, "details": record}
                    )
                    return {"status": "missing_input", "day": str(day), "details": record}
                key = uuid4().hex
                body = dict(
                    id=key,
                    day=str(day),
                    mode=mode,
                    policy=policy,
                    policy_sha256=fingerprint(policy),
                    cutoff_utc=limit.isoformat(),
                    cutoff_beijing=limit.astimezone(timezone(timedelta(hours=8))).isoformat(),
                    computed_at=self.clock().isoformat(),
                    decision=record,
                )
                db.execute(
                    "INSERT INTO drafts VALUES(?,?,?,?,?)",
                    (key, str(day), mode, canonical(body), fingerprint(body)),
                )
                self.event(db, "prepared", {"id": key})
        # FULL synchronous commit above returned. Following timestamp bounds actual durability.
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            stored = self.clock()
            status = (
                "trial"
                if mode == "trial"
                else "historical_replay"
                if mode == "historical-replay"
                else "on_time"
                if stored <= limit
                else "late"
            )
            seal = dict(saved_by=stored.isoformat(), status=status)
            db.execute(
                "INSERT OR IGNORE INTO seals VALUES(?,?,?)",
                (key, canonical(seal), fingerprint(seal)),
            )
        return self.read(key)

    def read(self, key):
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT d.body,d.hash,s.body,s.hash FROM drafts d JOIN seals s ON s.id=d.id WHERE d.id=?",
                (key,),
            ).fetchone()
        if not row:
            raise ValueError("decision not sealed")
        decision, seal = json.loads(row[0]), json.loads(row[2])
        if fingerprint(decision) != row[1] or fingerprint(seal) != row[3]:
            raise ValueError("damaged decision or seal")
        return dict(**decision, **seal, decision_sha256=row[1])

    def reveal(self, key, revision, load_observation):
        decision = self.read(key)
        if decision["mode"] == "prospective" and self.clock() < datetime.combine(
            date.fromisoformat(decision["day"]) + timedelta(days=1), time(), UTC
        ):
            raise ValueError("target observation day incomplete")
        observation = load_observation(decision)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT hash FROM observations WHERE id=? AND revision=?", (key, revision)
            ).fetchone()
            if existing and existing[0] != fingerprint(observation):
                raise ValueError("conflicting observation revision")
            db.execute(
                "INSERT OR IGNORE INTO observations VALUES(?,?,?,?)",
                (key, revision, canonical(observation), fingerprint(observation)),
            )
        return observation

    def status(self):
        with closing(self.connect()) as db:
            _, enabled = self.policy(db)
            days = [self.read(r[0]) for r in db.execute("SELECT id FROM seals ORDER BY rowid")]
            return {
                "enabled": enabled,
                "decisions": [
                    {
                        k: v[k]
                        for k in ("id", "day", "mode", "status", "saved_by", "decision_sha256")
                    }
                    for v in days
                ],
                "recent_events": [
                    dict(time=t, kind=k, detail=json.loads(b))
                    for t, k, b in db.execute(
                        "SELECT t,kind,body FROM events ORDER BY seq DESC LIMIT 12"
                    )
                ],
            }
