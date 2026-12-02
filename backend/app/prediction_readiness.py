"""Read the checked-in, blind research inventory without opening target files."""

import hashlib
import json
from datetime import date, timedelta
from typing import Literal

from fastapi import HTTPException

from .config import PROJECT_ROOT
from .analysis_support import content_id
from .comparison_models import Identity
from .monthly_models import ClosedModel
from .prediction_labels import activity_label

REPORTS = PROJECT_ROOT / "docs" / "reports"
SOURCES = {
    "ocean-public-retrospective-front-2024-08.json": "544b3eeba71495b71f0f2ed2deb5769260494c089a8eb11b8ceadaaf8aa876af",
    "ocean-public-p08-review.json": "4549a8a23d0a0929c38589f9fb184a06b0018fc72b589a1860d4e7a744ed1e8d",
    "ocean-public-august-record-bounds.json": "fa679a3c0c0dc6cff61edfd26f77ebc9360f31e6a96f7b7bd8b8972f6a992759",
    "ocean-central20-gshhg-water.json": "fbeb65c63bd3e08cc288bc94ccad554014112f59e3b6c05e2ea15fbc6eca3b2f",
    "ocean-central20-noaa-water-flags.json": "508e0ae0d5bc5e118d1e56a11d0b51e1f3daaed1de8b701941e17c1c0a62f53c",
    "ocean-central20-august-day-boundary.json": "eeb24ac7900a62e132046b57dc78d5bd5b193ae82135bcc8020db86808190f49",
    "ocean-local-holdout-register.json": "8621912eecb7efc5bae9b74bc8548e393a0c3822993e037635128cd95a14bc21",
    "ocean-central20-august-record-footprint.json": "c62db16a4671b19060f33e552ccb9171f9e05037cedf22998ec731f2f06dffa1",
    "ocean-sothis-2024-08-coverage.json": "3a5ed0f584fab4b32da3f576110a504172a9979aba6f7f7fa801b918d112e57c",
    "ocean-blind-2024-oct-dec-input-evidence.json": "29fb84247c125790beefaeddc20a8d7a774d35780b2fb19bdb9f49cee62974d9",
    "ocean-candidate-support-verification-2026-11-05.json": "5c8308b48ba95108eb778e459af364cf403952c42748c9c63a89c71850b01691",
}


def read_verified(name):
    try:
        data = (REPORTS / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != SOURCES[name]:
            raise ValueError("unrecognized evidence revision")
        return json.loads(data)
    except (OSError, ValueError) as exc:
        raise HTTPException(
            503, "Prediction source inventory unavailable", headers={"Cache-Control": "no-store"}
        ) from exc


def inventory():
    august = read_verified("ocean-sothis-2024-08-coverage.json")
    blind = read_verified("ocean-blind-2024-oct-dec-input-evidence.json")
    support = read_verified("ocean-candidate-support-verification-2026-11-05.json")
    circle = read_verified("ocean-central20-august-record-footprint.json")
    boundary = read_verified("ocean-central20-august-day-boundary.json")
    checks = {d["date"]: d for d in boundary["days"]}
    water = read_verified("ocean-central20-noaa-water-flags.json")
    shoreline = read_verified("ocean-central20-gshhg-water.json")
    public = read_verified("ocean-public-p08-review.json")
    allocation = read_verified("ocean-public-august-record-bounds.json")
    if any(e["geometry"] != circle["geometry"] for e in (water, shoreline, allocation, public)):
        raise HTTPException(
            503,
            "Water mask geometry differs from activity circle",
            headers={"Cache-Control": "no-store"},
        )
    water_days = {d["date"]: d for d in water["days"]}
    allocations = {d["date"]: d for d in allocation["days"]}
    daily = {d["date"]: d for d in august["coverage"]}
    for row in circle["days"]:
        day = row["date"]
        check = checks[day]
        bounds = allocations.get(day)
        if not (
            bounds
            and row["source_sha256"]
            == check["source_sha256"]
            == daily[day]["gfw_sha256"]
            == bounds["source_sha256"]
            and bounds["uniform_allocation_hours"] == row["reported_hours"]
        ):
            raise HTTPException(
                503,
                "Circle evidence refers to different source revisions",
                headers={"Cache-Control": "no-store"},
            )
        row["boundary_check"] = check
        row["record_bounds"] = [bounds["fully_inside_hours"], bounds["intersecting_hours"]]
        row["water_mask"] = water_days.get(day)
        row["utc_day_boundary"] = daily[day]["gfw_utc_day_boundary"]
        row["ais_reception_mask"] = daily[day]["ais_reception_mask"]
        # The fleet archive has no hours filtered to verified reception intervals.
        row["supported_hours"] = None
        row["label"] = activity_label(
            row["supported_hours"],
            row["effective_area_time"],
            support_verified=row["utc_day_boundary"] == "verified"
            and row["ais_reception_mask"] == "verified",
        )
    circles = [
        r["geometry"]
        for run in support["runs"]
        if run["support_snapshot_id"] in august["frozen_snapshot_ids"]
        for r in run["regions"]
    ]
    candidates = []
    for c in blind["candidates"]:
        days = []
        for timestamp, check in c["example_noon_utc_cutoffs"].items():
            issue = date.fromisoformat(timestamp[:10])
            headers = c["sst_headers_by_observation_day"]
            vintages = []
            for lag in (0, 1):
                field = headers[str(issue - timedelta(days=lag))]
                before = check[f"lag_{lag}_created_by_cutoff"]
                vintages.append(
                    {
                        "lag_days": lag,
                        "version": field["id"],
                        "header_sha256": field["header_sha256"],
                        "observed_from": field["start_time"],
                        "observed_until": field["stop_time"],
                        "created": field["date_created"],
                        "modified": field["last_modified"],
                        "first_publication": None,
                        "at_issue": "created_after_issue"
                        if before is False
                        else "first_access_unverified",
                    }
                )
            targets = []
            for lead in c["lead_days"]:
                target = (issue + timedelta(days=lead)).isoformat()
                member = c["directory_by_date"][target]
                targets.append(
                    {
                        "lead": lead,
                        "date": target,
                        "listed": all(member[k] == 1 for k in ("front_entries", "gfw_entries")),
                    }
                )
            days.append(
                {
                    "issue": timestamp,
                    "targets": targets,
                    "timing": check,
                    "sst_vintages": vintages,
                    "sst_created": headers[str(issue)]["date_created"],
                    "prior_sst_created": headers[str(issue - timedelta(days=1))]["date_created"],
                }
            )
        candidates.append({"start": c["first_issue"], "end": c["last_issue"], "days": days})
    return {
        "scope": "blind_feasibility",
        "register": read_verified("ocean-local-holdout-register.json"),
        "real_scoring_enabled": False,
        "activity_circle": circle,
        "public_evidence": public,
        "shoreline": shoreline,
        "sources": SOURCES,
        "geometries": circles,
        "candidates": candidates,
        "archive_days": sum(
            r["gfw_archive"] == r["front_archive"] == "matched" for r in august["coverage"]
        ),
        "common_days": sum(r["frozen_circles_with_common_support"] > 0 for r in august["coverage"]),
        "fixed_vintages": {"activity": "2025-03-11", "front": "2026-05-23"},
    }


def review_issue(issue: date):
    evidence = inventory()
    activity = {r["date"]: r for r in evidence["activity_circle"]["days"]}
    candidate = next(
        (
            day
            for c in evidence["candidates"]
            for day in c["days"]
            if day["issue"][:10] == str(issue)
        ),
        None,
    )
    if str(issue) not in activity and candidate is None:
        raise HTTPException(
            422, "Issue date outside audited inventory", headers={"Cache-Control": "no-store"}
        )
    targets = []
    for lead in (1, 2, 3):
        day = str(issue + timedelta(days=lead))
        row = activity.get(day)
        label = row["label"] if row else None
        targets.append(
            {
                "lead": lead,
                "date": day,
                "status": "blind"
                if candidate
                else "missing_support"
                if row
                else "outside_activity_audit",
                "reported_hours": row["reported_hours"] if row else None,
                "record_bounds": row["record_bounds"] if row else None,
                "boundary_check": row["boundary_check"] if row else None,
                "water_mask": row["water_mask"] if row else None,
                "label_status": "sealed"
                if candidate
                else label["status"]
                if row
                else "outside_audit",
                "intensity": label["intensity"] if label and not candidate else None,
                "mae": None,
            }
        )
    register = evidence["register"]
    window = next(
        (w for w in register["windows"] if w["first_issue"] <= str(issue) <= w["last_issue"]), None
    )
    label_gaps = [
        "同一 0.01° 格、同一有效时段的表观捕捞小时 H 待核。",
        "GSHHG 已核静态海域；逐格有效接收时段和缺测原因仍未知，无法合计有效面积时间 E。",
        "缺少固定 v3 跨午夜间隔分摊及 UTC 自然日重建依据。",
    ]
    split_gaps = []
    if not register["training_manifest"] or not register["validation_manifest"]:
        split_gaps.append("缺训练和时间验证的签发、输入与目标窗口及空间成员清单。")
    if not register["event_and_spatial_isolation"]:
        split_gaps.append("共享事件、航次、空间支持和对照分组的隔离待核。")
    contact = window["contact"] if window else "development_exposed"
    contact_gap = {
        "uncertain_by_group": "研究组已将十月接触状态记为不确定。",
        "no_group_record": "十二月缺研究组看图、选点、调参与比较的接触登记。",
        "development_exposed": "八月记录已用于开发核查。",
    }[contact]
    gates = [
        {"ticket": 184, "stage": "P08 真实基线", "missing": label_gaps + split_gaps[:1]},
        {
            "ticket": 190,
            "stage": "P14 选择与冻结",
            "missing": split_gaps
            + (
                []
                if register["paired_selection_record"]
                else ["缺合格训练与时间验证上的基线和成对模型选择结果。"]
            ),
        },
        {
            "ticket": 191,
            "stage": "P15 独立回测",
            "missing": [contact_gap, *label_gaps, *split_gaps]
            + (
                []
                if register["frozen_experiment"]
                else ["尚无已封存的输入版本、基线、模型及评分规则。"]
            ),
        },
        {
            "ticket": 193,
            "stage": "P17 本人回放",
            "missing": ["缺已保存的真实预测及其首次揭示后生成的逐提前量配对评分。"],
        },
    ]
    review = {
        "issue": str(issue),
        "geometry": evidence["activity_circle"]["geometry"],
        "inputs_mode": "retrospective",
        "sample_role": "unverified" if candidate else "development_exposed",
        "target_access": "directory_only" if candidate else "activity_archive",
        "candidate_sst": candidate["timing"] if candidate else None,
        "sst_vintages": candidate["sst_vintages"] if candidate else [],
        "targets": targets,
        "contact": contact,
        "gates": gates,
        "source_versions": evidence["sources"],
        "eligible": False,
        "scored_count": 0,
    }
    return {**review, "review_id": content_id(review)}


class ReviewRequest(ClosedModel):
    issue: date
    input_version: Identity
    purpose: Literal["local_backtest_admission"] = "local_backtest_admission"


def save_review(store, request):
    review = review_issue(request.issue)
    if request.input_version != review["review_id"]:
        raise HTTPException(
            409, "Admission evidence changed", headers={"Cache-Control": "no-store"}
        )
    params = request.model_dump(mode="json")
    body = {
        "request": params,
        "input_sha256": review["review_id"],
        "intent_id": review["review_id"][7:39],
    }
    result = {"parameters": params, "research_ready": False, "review": review}
    return store.submit(body, lambda: ({**result, "result_id": content_id(result)}, None))
