import csv
import hashlib
import io
import json
import shutil

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.monthly_plans import create_router


def revision(site, exp, model_hours=100):
    root = site / exp

    def write(name, data):
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())

    field = json.dumps(
        {"cells": [12, 10], "model": [model_hours, 80], "baseline": [50, 99], "prob": [1, 0.5]}
    ).encode()
    field_name = "fields/" + hashlib.sha256(field).hexdigest() + ".json"
    write(field_name, field)
    model = [{"cell": 12, "hours": model_hours, "lon": 121.125, "lat": 18.125}]
    base = [{"cell": 10, "hours": 99, "lon": 120.625, "lat": 18.125}]
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=["day", "area", "observed_cells", "observed_hours"])
    writer.writeheader()
    for d, area, observed in [("2024-09-01", "comparison", [10, 12]), ("2024-09-15", "main", [])]:
        writer.writerow(
            {
                "day": d,
                "area": area,
                "observed_cells": json.dumps(observed),
                "observed_hours": json.dumps([80, 90] if observed else []),
            }
        )
        a = {
            "candidate": model,
            "baseline": base,
            "lon": 121,
            "lat": 18.125,
            "radius_km": 50,
            "eligible": 2,
            "status": "paired" if observed else "insufficient_observations",
        }
        write(
            "days/" + d + ".json",
            {
                "day": d,
                "experiment": exp,
                "version": f"sep-{exp}",
                "cutoff": d,
                "inputs": {},
                "target_sha256": "af" * 32,
                "field_file": "../" + field_name,
                "areas": {area: a},
            },
        )
    write("monthly.csv", output.getvalue().encode())
    for name in ("report.json", "samples.json", "grid.csv", "prediction-seal.json"):
        write(name, {"weight": "ab" * 32})
    write(
        "site-seal.json",
        {
            p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*")
            if p.is_file() and p.name != "site-seal.json"
        },
    )


def test_september_plans_restore_a_and_b_and_unscored_day_after_upgrade(tmp_path):
    site = tmp_path / "september"
    for exp in "AB":
        revision(site, exp)
    database = tmp_path / "private.db"

    def start():
        app = FastAPI()
        accounts = {
            k: {"role": "member", "sha256": hashlib.sha256(k.encode()).hexdigest()}
            for k in ("alice", "bob")
        }
        app.include_router(create_router(tmp_path / "monthly", database, accounts))
        return TestClient(app)

    client = start()
    api = "/api/selection/"
    a = {"Authorization": "Bearer alice"}
    b = {"Authorization": "Bearer bob"}

    def save(exp, day, area):
        q = {"experiment": exp, "day": day, "area": area}
        c = client.get(api + "september/context", params=q)
        assert c.status_code == 200, c.text
        ctx = c.json()
        form = dict(
            **q, method="baseline", choice=10, reason="private-test-only", revision=ctx["revision"]
        )
        assert client.post(api + "september/plans", json=form).status_code == 401
        assert (
            client.post(api + "september/plans", headers=a, json=dict(form, choice=12)).status_code
            == 422
        )
        res = client.post(api + "september/plans", headers=a, json=form)
        assert res.status_code == 201, res.text
        assert client.post(api + "september/plans", headers=a, json=form).json() == res.json()
        return res.json(), ctx

    plan, initial = save("A", "2024-09-01", "comparison")
    other, _ = save("B", "2024-09-01", "comparison")
    unknown, _ = save("A", "2024-09-15", "main")
    circle = "q:120.62500000000003,18.125000000000007,20"
    custom, custom_ctx = save("B", "2024-09-01", circle)
    assert [p["cell"] for p in custom["candidate"]] == [10]
    assert custom["outcome"]["loss"] is custom["outcome"]["observed"] is None
    assert custom["radius"] == 20 and custom["outcome"]["status"] == "unscored_circle"
    assert (custom["lon"],custom["lat"]) == (120.62500000000003,18.125000000000007)
    assert client.get(custom_ctx["day_url"]).json()["row"]["areas"][circle]["baseline"][0]["cell"] == 10
    outside = client.get(api + "september/context", params=dict(experiment="B", day="2024-09-01", area="q:0,0,30"))
    assert outside.json()["row"]["areas"]["q:0,0,30"]["candidate"] == []
    assert len({plan["id"], other["id"], unknown["id"]}) == 3
    assert (plan["original"], plan["choice"], plan["outcome"]["loss"]) == (12, 10, 10)
    assert unknown["outcome"]["actual"] is unknown["outcome"]["loss"] is None
    urls = {key: value for key, value in initial.items() if key.endswith("_url")}
    evidence = {k: client.get(v).content for k, v in urls.items()}
    assert "private-test-only" not in str(evidence)
    shutil.rmtree(site / "A")
    revision(site, "A", 200)
    client = start()
    params = {"experiment": "A", "day": "2024-09-01", "area": "comparison"}
    assert (
        client.get(api + "september/context", params=params).json()["revision"] != plan["revision"]
    )
    assert (
        client.get(api + "september/context", params=dict(params, revision=plan["revision"])).json()
        == initial
    )
    assert all(client.get(url).content == evidence[k] for k, url in urls.items())
    assert client.get(api + "plans/" + plan["id"], headers=a).json() == plan
    assert (
        client.get(api + "plans/" + unknown["id"] + "/outcome", headers=a).json()
        == unknown["outcome"]
    )
    assert client.get(api + "plans/" + plan["id"], headers=b).status_code == 404
    assert client.get(api + "plans", headers=b).json() == []
    # The replacement revision has had no member saves, only anonymous reads.
    guest = client.get(api + "september/context", params=params).json()
    body = client.get(guest["csv_url"]).content
    shutil.rmtree(site / "A")
    revision(site, "A", 350)
    client = start()
    assert (
        client.get(
            api + "september/context", params=dict(params, revision=guest["revision"])
        ).json()
        == guest
    )
    assert client.get(guest["csv_url"]).content == body
    assert (
        client.get(
            api + "september/context",
            params=dict(params, experiment="B", revision=plan["revision"]),
        ).status_code
        == 404
    )
