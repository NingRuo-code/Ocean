"""Evaluate fixed 30/90-day candidates using verified historical observations."""
import argparse
import hashlib
import json
import math
import sys
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import mean

sys.path.insert(0, str(Path(__file__).resolve().parent))
from classroom_source_inventory import annual_members, locations
from evaluate_lagged_history import BASELINES, OFFICIAL, R4_SHA, SAMPLE_SHA, center, checked, distance, metrics, observed_cells
from school_effort_history import produce
from verify_august_archive_members import check_member, load_catalog

METHODS = (*BASELINES, "mean30", "mean90")
SEASONAL_PROTOCOL_SHA = "312d7413161295bfd7dd03e3e1010a6b8fcaeb87a2b1e6ca91ce2b7c67d59b3e"
SEASONAL_EXPORT_SHA = "740675234d9c7ddd00fced326f06c3851fbcbc9d96ae3b2fba91beaa3f3935f0"
TRAINING_AUDIT_SHA = "29d29e8de5274dd9452db8cc709ed0f8b4ea19286d8bf1261b7ea8156575f7f7"


def window_scores(day, cell, effort):
    end = day - timedelta(days=5)
    window = [effort[end - timedelta(days=i)].get(cell) for i in range(90)]
    early = [n for n in window[:3] if n is not None]
    if not early:
        return {}, {}
    scores = {"recent": early[0], "equal": mean(early)}
    support = {}
    for days in (30, 90):
        real = [n for n in window[:days] if n is not None]
        support["mean" + str(days)] = len(real)
        scores["mean" + str(days)] = mean(real) if len(real) >= days // 5 else early[0]
    return scores, support


def load_calendar(seasonal, training, cells):
    data = json.loads(checked(seasonal.read_bytes(), SEASONAL_EXPORT_SHA))
    audit = json.loads(checked(training.read_bytes(), TRAINING_AUDIT_SHA))
    expected = {str(date(2023, 8, 18) + timedelta(days=k)) for k in range(58)}
    if (set(data["days"]) != expected or data["request"]["cells"] != sorted(cells)
            or data["request"]["sample_sha256"] != SAMPLE_SHA
            or data["request"]["protocol_sha256"] != SEASONAL_PROTOCOL_SHA
            or audit["verified_originals"] != 1095 or audit["verified_regional_files"] != 730):
        raise ValueError("Unmatched training calendar, development protocol or footprint")
    result = {}
    for day, row in data["days"].items():
        reference = audit["days"][day]
        observed = dict(row["observed"])
        if (row["original"] != reference["sources"]["gfw"] or row["product"] != reference["observed_effort"]
                or not observed.keys() <= cells or len(observed) != len(row["observed"])
                or any(not math.isfinite(hours) or hours < 0 for hours in observed.values())):
            raise ValueError("Unverified school inputs on " + day)
        result[date.fromisoformat(day)] = observed
    return result


def prior_year_score(day, cell, history, fallback):
    center = day.replace(year=day.year - 1)
    window = (history[center + timedelta(days=k)].get(cell) for k in range(-14, 15))
    values = [hours for hours in window if hours is not None]
    return (mean(values) if len(values) >= 6 else fallback), len(values)


def evaluate(archive_path, samples_path, raw, output, sst_audit=None, early_cache=None, seasonal=None, training=None):
    with archive_path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != R4_SHA:
            raise ValueError("Unexpected archive")
    areas = json.loads(checked(samples_path.read_bytes(), SAMPLE_SHA))["areas"]
    circles = {}
    for name, area in areas.items():
        origin = area["lon"], area["lat"]
        circles[name] = {i: km for i in range(13824) if (km := distance(origin, center(i))) <= 50 + 1e-9}
    cells = set().union(*circles.values())
    methods = METHODS
    if (seasonal is None) != (training is None) or (seasonal is not None and sst_audit is not None):
        raise ValueError("Use the seasonal export and its original audit together as a separate comparison")
    if seasonal is not None:
        history = load_calendar(seasonal, training, cells)
        methods = ("frozen", "mean30", "prior_year")
    if sst_audit is not None:
        from research_cutoff_sst import read_catalog, thermal_score
        sea_temperature, sst_sources = read_catalog(raw, sst_audit, cells, output / "original-receipts")
        methods = ("frozen", "mean30", "sst_analog")
    registered = annual_members("gfw", load_catalog()["sources"]["gfw"])
    effort, pins = {}, {}
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    with zipfile.ZipFile(archive_path) as archive:
        release = json.loads(archive.read("release.json"))
        catalog = release["desktop_demo"]["catalog"]["days"]
        members = release["files"]
        for offset in range((date(2024, 9, 30) - date(2024, 5, 30)).days + 1):
            day = date(2024, 5, 30) + timedelta(days=offset)
            iso = str(day)
            name = f"frontend/prototype/data/effort/{iso}.json"
            if name in members:
                observed = json.loads(checked(archive.read(name), members[name]))
                values = observed_cells(observed, iso)
                pins[iso] = observed["source_sha256"]
            else:
                relative = locations(iso)["gfw"]
                ref = registered[relative.name]
                status, digest = check_member(raw.resolve(), relative, ref.file_size, f"{ref.CRC:08x}")
                if status != "matched":
                    raise ValueError(f"Early source {iso}: {status}")
                part = early_cache if early_cache is not None else output / "earlier"
                previous = part / f"checked-{iso}.json"
                cached = json.loads(previous.read_bytes()) if previous.exists() else None
                record, _ = produce((raw / relative).parent, part, iso, digest, cached)
                if cached != record:
                    previous.write_text(json.dumps(record), encoding="utf8")
                values = {c: e for c, _, e in json.loads((part / record["file"]).read_bytes())["cells"]}
                pins[iso] = digest
            effort[day] = {c: v for c, v in values.items() if c in cells}
        for index in range(30):
            day = date(2024, 9, 1) + timedelta(days=index)
            iso = str(day)
            entry = catalog[iso]
            ref = entry["products"]["prediction"]
            if entry["forecast"] != "september" or ref["sha256"] != members[ref["file"]]:
                raise ValueError("Unmatched September field")
            index_path = f"frontend/prototype/data/september/B/days/{iso}.json"
            record = json.loads(checked(archive.read(index_path), members[index_path]))
            if record["field_file"] != "../fields/" + ref["sha256"] + ".json" or record["experiment"] != "B":
                raise ValueError("Wrong September record")
            expected = {str(day - timedelta(days=k)): pins[str(day - timedelta(days=k))] for k in (5, 6, 7)}
            if record["day"] != iso or record["inputs"] != expected or record["cutoff"][:10] != str(day - timedelta(days=1)):
                raise ValueError("Wrong run date, cutoff or lag inputs")
            cutoff = datetime.fromisoformat(record["cutoff"])
            f = json.loads(checked(archive.read(ref["file"]), ref["sha256"]))
            field = dict(zip(f["cells"], f["model"], strict=True))
            scores, support = {}, {}
            for cell in cells.intersection(field):
                computed, counts = window_scores(day, cell, effort)
                if computed:
                    if sst_audit is not None:
                        computed["sst_analog"], counts["sst_analog"] = thermal_score(
                            day, cutoff, cell, effort, sea_temperature, computed["mean30"])
                    if seasonal is not None:
                        computed["prior_year"], counts["prior_year"] = prior_year_score(day, cell, history, computed["mean30"])
                    scores[cell] = {**computed, "frozen": field[cell]}
                    support[cell] = counts
            for area, neighborhood in circles.items():
                eligible = neighborhood.keys() & scores.keys()
                actual = {c: effort[day][c] for c in eligible if c in effort[day]}
                def best(candidates, values):
                    return min(candidates, key=lambda c: (-values(c), round(neighborhood[c], 9), c), default=None)
                picks = {}
                for method in methods:
                    cell = best(eligible, lambda c: scores[c][method])
                    if cell is not None:
                        picks[method] = dict(cell=cell, prediction=scores[cell][method], actual=actual.get(cell))
                        if method in support[cell]:
                            picks[method]["real_days"] = support[cell][method]
                status = "paired"
                if len(actual) < 2:
                    status = "fewer_than_two_real_targets"
                elif any(p["actual"] is None for p in picks.values()):
                    status = "a_top_cell_lacks_observation"
                rows.append(dict(day=iso, area=area, cutoff=record["cutoff"], common=len(eligible), picks=picks,
                                 original_pick=best(neighborhood.keys() & field.keys(), field.get),
                                 best_observed=max(actual.values(), default=None), status=status))
    info = {"r4_sha256": R4_SHA, "sample_sha256": SAMPLE_SHA, "historical_source_days": len(pins)}
    for name, group in (("official", [r for r in rows if r["area"] in OFFICIAL]),
                        ("study", [r for r in rows if r["area"] not in OFFICIAL])):
        info[name] = metrics(group, methods)
        thresholds = {"mean30": 6, "mean90": 18, "sst_analog": 6, "prior_year": 6}
        for method in methods:
            if method not in thresholds:
                continue
            info[name]["methods"][method]["paired_using_window"] = sum(
                r["picks"][method]["real_days"] >= thresholds[method] for r in group if r["status"] == "paired")
    files = {"circle-days": rows, "source-pins": pins}
    if seasonal is not None:
        info["prior_year"] = {"source_days":len(history),"study_cells":len(cells),
                              "export_sha256":hashlib.sha256(seasonal.read_bytes()).hexdigest(),
                              "training_audit_sha256":hashlib.sha256(training.read_bytes()).hexdigest()}
    if sst_audit is not None:
        files["sst-cutoffs"] = sst_sources
    for name, value in files.items():
        blob = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        (output / (name + ".json")).write_bytes(blob)
        info[name + "_sha256"] = hashlib.sha256(blob).hexdigest()
    (output / "summary.json").write_text(json.dumps(info, indent=2) + "\n", encoding="utf8")
    print(json.dumps(info, indent=2))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("archive", "samples", "raw", "output"):
        p.add_argument(arg, type=Path)
    p.add_argument("--sst-audit", type=Path, help="Use verified original water temperatures for the cutoff SST comparison")
    p.add_argument("--early-cache", type=Path, help="Reuse verified pre-R4 effort products")
    p.add_argument("--seasonal",type=Path,help="School's 2023 observation export for the fixed research circles")
    p.add_argument("--training-audit",type=Path,help="Independent school original and product digests")
    opts = p.parse_args()
    evaluate(opts.archive, opts.samples, opts.raw, opts.output, opts.sst_audit, opts.early_cache, opts.seasonal, opts.training_audit)
