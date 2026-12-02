"""Integration checks against immutable day archives and two independent credentials."""

import hashlib

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.monthly_plans import create_router


def test_authenticated_frozen_choice_survives_default_change(tmp_path):
    from tools.regional_archive import DAY, wrapped
    import base64
    import struct

    db = tmp_path / "private.sqlite"
    archive = tmp_path / "monthly"
    archive.mkdir()
    day = "2024-08-22"
    n = 128 * 108
    mask = bytearray(n)
    hours = [0.0] * n
    for cell, value in [(48 * 128 + 24, 200), (47 * 128 + 23, 190), (49 * 128 + 23, 150)]:
        mask[cell], hours[cell] = 1, value

    def publish(weights):
        row = dict(
            day=day,
            model="test",
            inputs={day: "test-source"},
            weights_sha256=weights,
            valid=base64.b64encode(mask).decode(),
            shape=[108, 128],
            hours=base64.b64encode(struct.pack("<%df" % n, *hours)).decode(),
            prob=base64.b64encode(struct.pack("<%df" % n, *[0.6] * n)).decode(),
        )
        data = wrapped(f'{DAY}["{day}"]=', row)
        name = day + "-" + hashlib.sha256(data).hexdigest() + ".js"
        (archive / name).write_bytes(data)
        return name

    revision = publish("original")

    def index(current):
        (archive / "index.js").write_bytes(
            wrapped(
                "window.OceanMonthlyArchive=",
                {
                    "days": {
                        day: {
                            "file": current,
                            "revisions": list(dict.fromkeys([revision, current])),
                        }
                    }
                },
            )
        )

    index(revision)
    app = FastAPI()
    accounts = {
        name: {"sha256": hashlib.sha256(token.encode()).hexdigest(), "role": "member"}
        for name, token in [("alpha", "first"), ("beta", "second")]
    }
    app.include_router(create_router(archive, db, accounts))
    client = TestClient(app)

    def auth(token):
        return {"Authorization": "Bearer " + token}

    payload = dict(
        day=day,
        lon=124,
        lat=30,
        radius=50,
        revision=revision,
        choice=47 * 128 + 23,
        reason="private note",
    )
    prefix = "/api/selection/plans"
    assert client.post(prefix, json=payload).status_code == 401
    result = client.post(prefix, headers=auth("first"), json=payload)
    assert result.status_code == 201, result.text
    case = result.json()
    assert case["candidates"][0]["id"] == 48 * 128 + 24
    assert case["choice"] == case["candidates"][1]["id"]
    new = publish("revised")
    index(new)
    assert client.get(prefix + "/" + case["id"], headers=auth("first")).json() == case
    assert client.get(prefix + "/" + case["id"], headers=auth("second")).status_code == 404
    assert client.get(prefix, headers=auth("second")).json() == []
    assert (
        client.post(prefix, json=dict(payload, choice=10), headers=auth("first")).status_code == 422
    )
