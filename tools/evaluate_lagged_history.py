"""Compare prespecified, observation-only historical predictors on the private R4 archive."""
import argparse
import hashlib
import json
import math
import sys
import zipfile
from collections import Counter
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app.classroom_queries import center
from backend.app.monthly_plans import distance, eligible, wrapped_json
from tools.build_public_region import R4_SHA, checked

SAMPLE_SHA = "1673b2e6641573d91552d3a381081abf2f2e3cc6fff88ed83fd6166b44f3162a"
WEIGHTS = {"w321": (3, 2, 1), "w421": (4, 2, 1), "w211": (2, 1, 1)}
OFFICIAL = ("comparison", "main")
BASELINES = ("frozen", "recent", "equal")


def observed_cells(raw, day):
    if raw["date"] != day or raw["source"]["unit"] != "fishing_hours":
        raise ValueError(f"Wrong date or units in {day}")
    result = {}
    for p in raw["cells"]:
        x = (p["lon"] - 118.125) * 4
        y = (p["lat"] - 18.125) * 4
        if not (x.is_integer() and y.is_integer() and 0 <= x < 128 and 0 <= y < 108):
            raise ValueError(f"Unexpected coordinates in {day}")
        cell, hours = int(y * 128 + x), p["hours"]
        if cell in result or not math.isfinite(hours) or hours < 0:
            raise ValueError(f"Unexpected effort in {day}:{cell}")
        result[cell] = hours
    return result


def historical_scores(history, cell):
    available = [(i, values[cell]) for i, values in enumerate(history) if cell in values]
    if not available:
        return {}
    scores = {"recent": available[0][1], "equal": mean(value for _, value in available)}
    for name, weights in WEIGHTS.items():
        total = sum(weights[i] for i, _ in available)
        scores[name] = sum(weights[i] * value for i, value in available) / total
    return scores


def circle_result(neighbors, forecast, history, target, methods):
    distances = {cell: km for cell, km in neighbors.items() if cell in forecast}
    values = {}
    for cell in distances:
        scores = historical_scores(history, cell)
        if scores:
            values[cell] = {**scores, "frozen": forecast[cell]}
    measured = {cell: target[cell] for cell in values if cell in target}
    def best(scores):
        return min(scores, key=lambda c: (-scores[c], round(distances[c], 9), c), default=None)
    out = {"eligible": len(distances), "common": len(values), "measured": len(measured),
           "original_pick": best({cell: forecast[cell] for cell in distances}), "picks": {}}
    for method in methods:
        pick = best({cell: v[method] for cell, v in values.items()})
        if pick is not None:
            out["picks"][method] = {"cell": pick, "prediction": values[pick][method], "actual": target.get(pick)}
    if len(measured) < 2:
        out["status"] = "fewer_than_two_real_targets"
    elif any(pick["actual"] is None for pick in out["picks"].values()):
        out["status"] = "a_top_cell_lacks_observation"
    else:
        out["status"] = "paired"
        out["best_observed"] = max(measured.values())
    return out


def metrics(rows, methods):
    paired = [row for row in rows if row["status"] == "paired"]
    result = {"scheduled": len(rows), "paired": len(paired),
              "status_counts": dict(Counter(r["status"] for r in rows)),
              "frozen_pick_changed_on_common_set": sum(r["original_pick"] != r["picks"].get("frozen", {}).get("cell") for r in rows),
              "methods": {}}
    for method in methods:
        if paired:
            picks = [r["picks"][method] for r in paired]
            losses = [r["best_observed"] - p["actual"] for r, p in zip(paired, picks)]
            result["methods"][method] = {"mean_loss_hours": mean(losses),
                "top_hit_rate": sum(loss == 0 for loss in losses) / len(losses),
                "mean_absolute_error_hours": mean(abs(p["prediction"] - p["actual"]) for p in picks)}
    return result


def evaluate(archive_path, sample_path, output):
    with archive_path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != R4_SHA:
            raise ValueError("Use the frozen R4 archive")
    areas = json.loads(checked(sample_path.read_bytes(), SAMPLE_SHA))["areas"]
    neighbors = {}
    for name, area in areas.items():
        origin = (area["lon"], area["lat"])
        neighbors[name] = {i: km for i in range(13824) if (km := distance(origin, center(i))) <= 50 + 1e-9}

    with zipfile.ZipFile(archive_path) as archive:
        release = json.loads(archive.read("release.json"))
        catalog = release["desktop_demo"]["catalog"]["days"]
        def member(path, expected):
            if release["files"][path] != expected:
                raise ValueError("Catalog mismatch: " + path)
            return checked(archive.read(path), expected)

        @lru_cache(maxsize=12)
        def effort(day, digest):
            raw = json.loads(member(f"frontend/prototype/data/effort/{day}.json", digest))
            return observed_cells(raw, day), raw["source_sha256"]

        def inputs(day):
            entry = catalog[day]
            ref = entry["products"]["prediction"]
            raw = member(ref["file"], ref["sha256"])
            if entry["forecast"] == "monthly":
                record = wrapped_json(raw, f'(window.OceanRegionalDays ||= {{}})["{day}"]=')
                field = {p["id"]: p["hours"] for p in eligible(record, 0, 0, 21000)}
            else:
                path = f"frontend/prototype/data/september/B/days/{day}.json"
                record = json.loads(member(path, release["files"][path]))
                if record["field_file"] != "../fields/" + ref["sha256"] + ".json" or record["experiment"] != "B":
                    raise ValueError("Frozen September prediction mismatch")
                f = json.loads(raw)
                field = dict(zip(f["cells"], f["model"], strict=True))
            cutoff = datetime.fromisoformat(record["cutoff"])
            if record["day"] != day or cutoff.date() >= date.fromisoformat(day):
                raise ValueError("Invalid forecast clock")
            history = []
            days = [(date.fromisoformat(day) - timedelta(days=k)).isoformat() for k in (5, 6, 7)]
            if set(days) != set(entry["forecast_inputs"]) or set(days) != set(record["inputs"]):
                raise ValueError("Unexpected lagged effort dates")
            for when in days:
                source = entry["forecast_inputs"][when]
                obs, raw_sha = effort(when, source["product_sha256"])
                if raw_sha != source["source_sha256"] or raw_sha != record["inputs"][when] or date.fromisoformat(when) >= cutoff.date():
                    raise ValueError("Historical input identity or cutoff mismatch")
                history.append(obs)
            target = effort(day, entry["products"]["effort"]["sha256"])[0]
            return field, history, target, record["cutoff"]

        def period(days, group, methods):
            rows = []
            for day in days:
                field, history, target, cutoff = inputs(day)
                for area in group:
                    result = circle_result(neighbors[area], field, history, target, methods)
                    rows.append({"day": day, "area": area, "cutoff": cutoff, **result})
            return rows

        dates = sorted(catalog)
        if len(dates) != 92 or dates[0] != "2024-07-01" or dates[-1] != "2024-09-30":
            raise ValueError("Unexpected R4 calendar")
        train_methods = (*BASELINES, *WEIGHTS)
        train = period(dates[:31], OFFICIAL, train_methods)
        fit = metrics(train, train_methods)
        chosen = min(WEIGHTS, key=lambda m: fit["methods"][m]["mean_loss_hours"])
        methods = (*BASELINES, chosen)
        official = period(dates[31:], OFFICIAL, methods)
        study = period(dates[-30:], [a for a in areas if a not in OFFICIAL], methods)
    summary = {"scope": "historical development; unweighted per circle-day", "r4_sha256": R4_SHA,
               "study_sample_sha256": SAMPLE_SHA, "selected": chosen, "weights": WEIGHTS[chosen],
               "training_official": fit, "evaluation_official": metrics(official, methods),
               "evaluation_study": metrics(study, methods)}
    output.mkdir(parents=True, exist_ok=True)
    private = output / "circle-days.jsonl"
    with private.open("w", encoding="utf8", newline="\n") as stream:
        for row in train + official + study:
            stream.write(json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n")
    summary["circle_days_sha256"] = hashlib.sha256(private.read_bytes()).hexdigest()
    (output / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf8")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("samples", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(json.dumps(evaluate(args.archive, args.samples, args.output), indent=2))
