"""Join sealed day audits to official circles, then consume changed thermal evidence."""

import argparse
import csv
import hashlib
import io
import json
from datetime import date, timedelta
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd
from audit_classroom_thermal_cells import ATLAS, TARGET
from classroom_source_inventory import sha_file
from ocean_continuation import ROOT, WORK, exclusive, timestamp, write_json
from process_classroom_ready import INTAKE
from regional_archive import atomic_write

DEST = WORK / "date-priority"
REPORT = ROOT / "docs/reports/desktop-demo-2026-12-08"
PILOT = "2024-09-02"
CIRCLES = ("comparison", "main")
LAYERS = ("sst", "effort", "prediction", "front")


def load(path):
    return json.loads(path.read_bytes())


def circle(df, center):
    x, y = center
    hav = (
        np.sin(np.radians(df.lat - y) / 2) ** 2
        + np.cos(np.radians(df.lat))
        * np.cos(np.radians(y))
        * np.sin(np.radians(df.lon - x) / 2) ** 2
    )
    return df[12742 * np.arcsin(np.sqrt(hav)) <= 50 + 1e-9]


def foundation(day, sealed, http, products, raster_signals):
    folder = ATLAS / day
    for file, key in [
        ("cells.csv", "cells_sha256"),
        ("summary.json", "summary_sha256"),
    ]:
        if sha_file(folder / file) != sealed[key]:
            raise ValueError(f"{day} {file} differs from sealed edition")
    report_path = INTAKE / day / "report.json"
    if sha_file(report_path) != http["audited_report_sha256"]:
        raise ValueError(f"{day} circle report differs from the real HTTP check")
    proof, summary = load(report_path), load(folder / "summary.json")
    df = pd.read_csv(folder / "cells.csv").set_index("cell")
    c, gaps = summary["counts"], sealed["unresolved"]
    pending = int(gaps["effort"])
    hints = raster_signals - sealed["additional"]
    if not 0 <= hints <= pending:
        raise ValueError(f"{day} unresolved positive raster count differs")
    row = {
        "date": day,
        "sst_domain": c["water_grids"],
        "sst_missing": gaps["sst"],
        "effort_domain": c["sea_cells"],
        "effort_missing": pending,
        "effort_measured": c["original_positive"] + c["original_zero"],
        "effort_estimated": sum(v for k, v in c.items() if k.startswith("estimated_")),
        "effort_coverage_unproven": pending,
        "effort_raster_unqualified_signal": hints,
        "effort_zero_duration_confirmed": 7 if day == PILOT else None,
        "effort_absent_no_other_signal_confirmed": 7853 if day == PILOT else None,
        "prediction_domain": c["forecast_eligible"],
        "prediction_missing": int((df.forecast_status == "eligible").sum())
        - c["forecast_eligible"],
        "prediction_rule_ineligible": c["forecast_rule_ineligible"],
        "front_domain": c["water_grids"],
        "front_original_missing": gaps["front"],
        "front_original_missing_pixels": c["front_missing_water_pixels"],
        "mask_disagreement": gaps["coastal_mask_disagreement"],
        "formal_b7": bool(summary["four_layers_accepted"]),
        "effort_route": "同船队 UTC 日、可去重的独立捕鱼船时或可证明零作业的覆盖资料",
        "effort_upper_bound": pending,
        "independent_effort_success_samples": 0,
        "h09_pending_access_upper_bound": 4 if day == PILOT else 0,
        "h09_action": "原档可读后查四格" if day == PILOT else "",
    }
    if row["prediction_missing"] or row["effort_measured"] + row[
        "effort_estimated"
    ] + pending != len(df):
        raise ValueError(f"{day} frozen domain differs")
    for layer in LAYERS:
        row[layer + "_version"] = products[layer]["sha256"]
    for name in CIRCLES:
        case = proof["cases"][name]
        part = circle(df, case["center"])
        water = part[part.noaa_water_pixels > 0]
        chosen = case["cell"]
        if (
            chosen != http["cells"][name]
            or chosen is not None
            and chosen not in part.index
        ):
            raise ValueError(f"{day} {name} different recommended grid")
        hist = case.get("history") or []
        expected = [
            (date.fromisoformat(day) - timedelta(days=k)).isoformat()
            for k in range(6, -1, -1)
        ]
        if hist and [d for d, _ in hist] != expected:
            raise ValueError(f"{day} non-consecutive history")
        p = name + "_"
        measures = {
            "scope": len(part),
            "sst_checked": int(
                (water.valid_sst_pixels == water.noaa_water_pixels).sum()
            ),
            "sst_missing": int(
                (water.valid_sst_pixels != water.noaa_water_pixels).sum()
            ),
            "effort_checked": int(
                (
                    part.observed_hours.notna() | part.display_estimated_hours.notna()
                ).sum()
            ),
            "effort_missing": int(
                (part.observed_hours.isna() & part.display_estimated_hours.isna()).sum()
            ),
            "effort_measured": int(part.observed_hours.notna().sum()),
            "prediction_checked": int((part.forecast_status == "eligible").sum()),
            "prediction_missing": 0,
            "prediction_rule_ineligible": int(
                (part.forecast_status == "rule_ineligible").sum()
            ),
            "front_domain": len(water),
            "cell": chosen,
            "history_measured": sum(h is not None for _, h in hist),
            "explain": chosen is not None
            and case["noaa_water_pixels"] > 0
            and case["sst_valid_pixels"] == case["noaa_water_pixels"]
            and part.at[chosen, "forecast_status"] == "eligible"
            and case.get("observed_vessel_hours") is not None
            and case.get("nearest_sst_c") is not None
            and case.get("forecast_vessel_hours") is not None,
            "front_original_gap_ids": list(
                map(int, water.index[water.original_front_missing_water_pixels > 0])
            ),
        }
        row.update({p + k: v for k, v in measures.items()})
    return row


def reconcile(base, thermal):
    row = base.copy()
    cells = (thermal or {}).get("cells", {})
    completed = {int(k) for k, v in cells.items() if v["remaining"] == 0}
    row["thermal_checked"] = thermal is not None
    row["front_completed_grids"] = len(completed)
    row["front_classified_pixels"] = sum(
        v["independent_detected"] + v["independent_valid_negative"]
        for v in cells.values()
    )
    row["front_remaining_pixels"] = (
        row["front_original_missing_pixels"] - row["front_classified_pixels"]
    )
    row["front_missing_after_thermal"] = row["front_original_missing"] - len(completed)
    row["ready_for_candidate_rebuild"] = not any(
        row[key]
        for key in (
            "front_missing_after_thermal",
            "effort_missing",
            "sst_missing",
            "prediction_missing",
            "mask_disagreement",
        )
    )
    row["thermal_one_pixel_grid_upper_bound"] = (
        sum(v["remaining"] == 1 for v in cells.values()) if thermal else None
    )
    row["thermal_success_grid_ids"] = ",".join(map(str, sorted(completed)))
    for name in CIRCLES:
        p = name + "_"
        gaps = set(row.pop(p + "front_original_gap_ids")) - completed
        row[p + "front_gap_ids"] = ",".join(map(str, sorted(gaps)))
        row[p + "front_missing"] = len(gaps)
        row[p + "front_checked"] = row[p + "front_domain"] - len(gaps)
        row[p + "recommended_four_history"] = bool(
            row[p + "explain"]
            and row[p + "history_measured"] == 7
            and row[p + "cell"] not in gaps
        )
        row[p + "whole_circle_four_history"] = row[
            p + "recommended_four_history"
        ] and all(
            row[p + k] == 0
            for k in (
                "sst_missing",
                "effort_missing",
                "front_missing",
                "prediction_missing",
            )
        )
    row["both_circles_complete"] = all(
        row[n + "_whole_circle_four_history"] for n in CIRCLES
    )
    row["both_recommended_complete"] = all(
        row[n + "_recommended_four_history"] for n in CIRCLES
    )
    return row


def summarize(rows):
    return {
        key: {
            "days": len(part),
            "formal_b7": sum(r["formal_b7"] for r in part),
            "both_circles_complete": sum(r["both_circles_complete"] for r in part),
            "both_recommended_complete": sum(
                r["both_recommended_complete"] for r in part
            ),
            "one_or_more_effort_gaps": sum(r["effort_missing"] > 0 for r in part),
            "effort_gap_grid_days": sum(r["effort_missing"] for r in part),
            "thermal_days": sum(r["thermal_checked"] for r in part),
            "new_native_pixels": sum(r["front_classified_pixels"] for r in part),
            "new_complete_grids": sum(r["front_completed_grids"] for r in part),
            "ranked_closest": [
                (r["date"], r["effort_missing"], r["front_missing_after_thermal"])
                for r in sorted(
                    part,
                    key=lambda r: (
                        r["effort_missing"] + r["front_missing_after_thermal"],
                        r["date"],
                    ),
                )[:5]
            ],
            "recommended_only_dates": [
                r["date"] for r in part if r["both_recommended_complete"]
            ],
        }
        for key, part in [
            ("pilot", [r for r in rows if r["date"] == PILOT]),
            ("62", [r for r in rows if r["date"] >= "2024-07-31"]),
            ("92", rows),
        ]
    }


def write_readable(dest, rows):
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    headings = ["日期"]
    columns = ["水温", "作业量", "预测", "锋线"]
    for title in columns:
        headings.extend([title + "适用格", title + "仍缺格", title + "版本SHA256"])
    for area in ("对照", "主圈"):
        headings.extend([area + title + "已核/缺格" for title in columns])
        headings.extend(
            [
                area + "推荐格",
                area + "推荐有预测与事后实测",
                area + "同格七日实测天数",
                area + "锋线缺格号",
            ]
        )
    headings.extend(
        [
            "作业量覆盖未证实格",
            "同源栅格有信号但未准估算格",
            "已准估算格",
            "全域掩膜分歧格",
            "极轨已核",
            "原缺锋线中已分类像元",
            "独立热锋新增完整格",
            "已补格号",
            "尚差一像元格数",
            "葵花待原档最多可补格",
            "正式验收最可能补源",
            "作业量补源理论上限格",
            "独立同口径作业量成功样本",
            "全域B7",
            "两圈全格及七日完整",
            "仅两推荐格及七日完整",
            "正式发布",
            "校外验证",
        ]
    )
    writer.writerow(headings)
    for row in rows:
        cells = [row["date"]]
        for layer in LAYERS:
            field = (
                "front_missing_after_thermal"
                if layer == "front"
                else layer + "_missing"
            )
            cells.extend([row[layer + "_domain"], row[field], row[layer + "_version"]])
        for name in CIRCLES:
            for layer in LAYERS:
                cells.append(
                    f"{row[name + '_' + layer + '_checked']}/{row[name + '_' + layer + '_missing']}"
                )
            cells.extend(
                row[name + "_" + k]
                for k in ["cell", "explain", "history_measured", "front_gap_ids"]
            )
        cells.extend(
            row[k]
            for k in [
                "effort_coverage_unproven",
                "effort_raster_unqualified_signal",
                "effort_estimated",
                "mask_disagreement",
                "thermal_checked",
                "front_classified_pixels",
                "front_completed_grids",
                "thermal_success_grid_ids",
                "thermal_one_pixel_grid_upper_bound",
                "h09_pending_access_upper_bound",
                "effort_route",
                "effort_upper_bound",
                "independent_effort_success_samples",
                "formal_b7",
                "both_circles_complete",
                "both_recommended_complete",
                "formally_published",
                "external_verified",
            ]
        )
        writer.writerow(
            ["是" if v is True else "否" if v is False else v for v in cells]
        )
    atomic_write(dest / "92天补数优先级.csv", out.getvalue().encode("utf-8-sig"))


def refresh(dest=DEST, days=None, thermal_index=None):
    edition = load(WORK / "period-raster-r4.json")
    http = load(REPORT / "d2-local-api-92-r4.json")
    queries = {r["day"]: r for r in http["days"]}
    census = load(INTAKE / "arcgis-effort-census/queue.json")["days"]
    pilot_raster = load(REPORT / "arcgis-effort-0902.json")[
        "with_positive_activity_by_existing_status"
    ]["unresolved"]
    thermal_index = (
        load(TARGET / "manifest.json")["dates"]
        if thermal_index is None
        else thermal_index
    )
    auth_path = INTAKE / "acspo-h09/authorized-source.json"
    auth = sha_file(auth_path) if auth_path.is_file() else "awaiting-readable-archive"
    project = load(WORK / "project.json")
    cache_path = dest / "state.json"
    cache = load(cache_path) if cache_path.exists() else {}
    events = []
    rules = sha_file(Path(__file__))
    with ZipFile(ROOT / edition["archive"]) as z:
        manifest = z.read("release.json")
    if "sha256:" + hashlib.sha256(manifest).hexdigest() != http["release_id"]:
        raise ValueError("Circle HTTP check and layer catalog differ")
    catalog = json.loads(manifest)["desktop_demo"]["catalog"]["days"]
    for day in sorted(days or edition["dates"]):
        sealed = edition["dates"][day]
        products = catalog[day]["products"]
        signal = (
            pilot_raster if day == PILOT else census[day]["positives"]["unresolved"]
        )
        t = thermal_index.get(day)
        if t and t["r4_cells_sha256"] != sealed["cells_sha256"]:
            raise ValueError(f"{day} thermal evidence belongs to another edition")
        basekey = [
            rules,
            sealed["cells_sha256"],
            sealed["summary_sha256"],
            queries[day]["audited_report_sha256"],
            signal,
            [products[k]["sha256"] for k in LAYERS],
        ]
        thermalkey = t["sha256"] if t else None
        control = [
            auth if day == PILOT else None,
            day in project["released"],
            day in project["external_verified"],
            day in project["four_layers_accepted"],
        ]
        old = cache.get(day, {})
        if old.get("key") == [basekey, thermalkey, control]:
            continue
        base = old.get("base")
        if not base or old["key"][0] != basekey:
            base = foundation(day, sealed, queries[day], products, signal)
        if t:
            path = TARGET / (day + ".json")
            if sha_file(path) != thermalkey:
                raise ValueError(f"{day} thermal detail hash mismatch")
            evidence = load(path)
        else:
            evidence = None
        row = reconcile(base, evidence)
        row.update(
            formally_published=control[1],
            external_verified=control[2],
            four_layers_signed=control[3],
        )
        before = old.get("row", {})
        affected = [
            k
            for k in LAYERS
            if not before
            or any(
                before.get(f) != v
                for f, v in row.items()
                if f.startswith(k + "_") or ("_" + k + "_") in f
            )
        ]
        if (
            old
            and (thermalkey != old["key"][1] or control[0] != old["key"][2][0])
            and "front" not in affected
        ):
            affected.append("front")
        events.append(
            {
                "day": day,
                "kind": "incremental" if old else "import_existing",
                "layers": affected,
                "new_valid_pixels": row["front_classified_pixels"]
                - before.get("front_classified_pixels", 0),
                "new_whole_grids": row["front_completed_grids"]
                - before.get("front_completed_grids", 0),
                "day_b7_passed": bool(row["formal_b7"] and not before.get("formal_b7")),
                "day_four_layers_signed": bool(
                    control[3] and not before.get("four_layers_signed")
                ),
                "published": row["formally_published"]
                and not before.get("formally_published"),
                "source_action": "check authorized H09 originals"
                if day == PILOT and auth != "awaiting-readable-archive"
                else None,
                "d1_action": "rebuild candidate and run formal gates"
                if row["ready_for_candidate_rebuild"]
                else "held by sealed B7 refusal",
                "key": [sealed["cells_sha256"], thermalkey, control],
            }
        )
        cache[day] = {"key": [basekey, thermalkey, control], "base": base, "row": row}
    rows = [v["row"] for _, v in sorted(cache.items())]
    if events or not (dest / "dates.csv").exists():
        buffer = io.StringIO(newline="")
        writer = csv.DictWriter(buffer, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
        atomic_write(dest / "dates.csv", buffer.getvalue().encode("utf-8-sig"))
        write_readable(dest, rows)
        write_json(dest / "summary.json", summarize(rows))
        checkpoint = hashlib.sha256(
            json.dumps(
                {d: r["key"] for d, r in sorted(cache.items())}, sort_keys=True
            ).encode()
        ).hexdigest()
        log = dest / "changes" / (checkpoint + ".json")
        if not log.exists():
            write_json(log, {"at": timestamp(), "events": events})
        write_json(dest / "latest-changes.json", load(log))
        write_json(cache_path, cache)
    return events


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEST)
    args = parser.parse_args()
    with exclusive(args.output / "writer.lock") as acquired:
        if acquired:
            print("Changed dates:", len(refresh(args.output)))
