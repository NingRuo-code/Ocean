"""Reconcile the R1 August and September B archives with the original GFW daily CSVs."""

import argparse
import base64
import csv
import hashlib
import io
import json
import math
import struct
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from check_september_raw_cells import within_circle


ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "docs/reports"
DAYS = [(date(2024, 8, 1) + timedelta(days=i)).isoformat() for i in range(61)]
OFFICIAL = {"main", "comparison"}
SAMPLES = {f"{group}{i:02}" for group in ("high", "mid", "low") for i in range(1, 13)}


def check(condition, context):
    if not condition:
        raise ValueError(context)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def totals(path, day, cells, digest):
    """Keep exact decimal sums and positive-presence support at the archived grid."""
    values = {cell: [Decimal(0), Decimal(0)] for cell in cells}
    with path.open("rb") as source:
        check(hashlib.file_digest(source, "sha256").hexdigest() == digest, path)
        source.seek(0)
        reader = csv.reader(io.TextIOWrapper(source, encoding="utf8", newline=""))
        fields = next(reader)
        di, xi, yi, hi, fi = [fields.index(k) for k in
                              ("date", "cell_ll_lon", "cell_ll_lat", "hours", "fishing_hours")]
        for row in reader:
            check(row[di] == day, path)
            lon, lat = float(row[xi]), float(row[yi])
            if 118 <= lon < 150 and 18 <= lat < 45:
                x = (round(lon * 100) - 11800) // 25
                y = (round(lat * 100) - 1800) // 25
                tally = values.get(128 * y + x)
                if tally is not None:
                    tally[0] += Decimal(row[hi])
                    tally[1] += Decimal(row[fi])
    return {cell: (float(hours), float(fishing)) for cell, (hours, fishing) in values.items() if hours > 0}


def compare(value, expected, context):
    if expected in ("", None):
        check(value is None, context)
    else:
        check(value is not None and math.isclose(value, float(expected), abs_tol=1e-6, rel_tol=0), context)


def august_field(archive, revision):
    content = (archive / revision).read_bytes()
    check(sha(content) == revision[-67:-3], revision)
    field = json.loads(content.split(b"]=", 1)[1].strip().rstrip(b";"))
    mask = base64.b64decode(field["valid"], validate=True)
    hours = struct.iter_unpack("<f", base64.b64decode(field["hours"], validate=True))
    return {cell: value for cell, (valid, (value,)) in enumerate(zip(mask, hours, strict=True)) if valid}


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def pairing_status(eligible, observed, first, baseline):
    if not eligible:
        return "no_candidate"
    if len(eligible) == 1:
        return "single_candidate"
    if first is None or baseline is None:
        return "missing_prediction"
    if len(observed) < 2:
        return "insufficient_observations"
    if first not in observed or baseline not in observed:
        return "unobserved_choice"
    return "paired"


def audit(data, raw):
    august = data / "monthly"
    september = data / "september/B"
    aug_rows = read_csv(august / "monthly.csv")
    aug_baselines = {(r["day"], r["area"]): r for r in aug_rows if r["method"] == "baseline"}
    daily = defaultdict(list)
    for r in aug_rows:
        if r["method"] == "candidate":
            daily[r["day"]].append(r)
    for r in read_csv(september / "monthly.csv"):
        daily[r["day"]].append(r)
    pins = json.loads((REPORTS / "monthly-selection/activity-pins.json").read_bytes())
    sep_sources = json.loads((REPORTS / "september-selection/sources.json").read_bytes())
    pins.update({Path(m["path"]).name: m["sha256"] for m in sep_sources["members"]})
    seal_bytes = (september / "site-seal.json").read_bytes()
    seal = json.loads(seal_bytes)
    check(sha(seal_bytes) == "40c98d21347612c272b130a3122d88e2013d9b6f4118c6df132c7e213c048f8a", "September B revision")
    check(sha((september / "monthly.csv").read_bytes()) == seal["monthly.csv"], "monthly.csv")
    check(sorted(daily) == DAYS, "planned dates")
    results, demo, hashes = [], [], {}
    for day in DAYS:
        aug = day.startswith("2024-08")
        areas = OFFICIAL if aug else OFFICIAL | SAMPLES
        rows = sorted(daily[day], key=lambda r: r["area"])
        check(len(rows) == len(areas) and {r["area"] for r in rows} == areas, day)
        filename = f"fleet-daily-csvs-100-v3-{day}.csv"
        hashes[day] = pins[filename]
        if aug:
            revision = rows[0]["revision"]
            field = august_field(august, revision)
            obs_path, = (august / "observations").glob(day + "-*.json")
            content = obs_path.read_bytes()
            check(sha(content) == obs_path.stem[-64:], obs_path)
            obs = json.loads(content)
            check(obs["source_sha256"] == hashes[day] and obs["day"] == day, obs_path)
        else:
            field_hash = rows[0]["field_sha"]
            content = (september / "fields" / (field_hash + ".json")).read_bytes()
            check(sha(content) == field_hash == seal[f"fields/{field_hash}.json"], day)
            packed = json.loads(content)
            field = dict(zip(packed["cells"], packed["model"], strict=True))
            revision = sha(seal_bytes)
        groups = {r["area"]: [cell for cell in field if within_circle(cell, float(r["lon"]), float(r["lat"]))]
                  for r in rows}
        observations = totals(raw / filename, day, set().union(*groups.values()), hashes[day])
        for row in rows:
            area = row["area"]
            context = (day, area)
            eligible = groups[area]
            observed = {k: observations[k][1] for k in eligible if k in observations}
            check(len(eligible) == int(row["eligible"]), context)
            if aug:
                baseline = aug_baselines[context]
                reported = {k: obs["observed"][str(k)] for k in eligible if str(k) in obs["observed"]}
                first = int(row["cell"]) if row["cell"] else None
                base_cell = int(baseline["cell"]) if baseline["cell"] else None
                predicted, actual, loss = row["expected_hours"], row["actual"], row["loss"]
                check(row["revision"] == revision and row["observed_sha256"] == hashes[day], context)
                check(len(observed) == int(row["observable"]), context)
                compare(observed.get(base_cell), baseline["actual"], context)
            else:
                reported = dict(zip(json.loads(row["observed_cells"]), json.loads(row["observed_hours"]), strict=True))
                picks = json.loads(row["model_picks"])
                base_picks = json.loads(row["baseline_picks"])
                first = picks[0]["cell"] if picks else None
                base_cell = base_picks[0]["cell"] if base_picks else None
                predicted = picks[0]["hours"] if picks else None
                actual, loss = row["model_actual"], row["model_loss"]
                check(set(eligible) == set(json.loads(row["valid_cells"])), context)
                check(row["field_sha"] == field_hash and row["target_sha"] == hashes[day], context)
                compare(observed.get(base_cell), row["baseline_actual"], context)
            check(observed.keys() == reported.keys(), context)
            for cell, hours in observed.items():
                compare(hours, reported[cell], (*context, cell))
            if first is not None:
                check(first in eligible and max(field[k] for k in eligible) == field[first], context)
            compare(field.get(first), predicted, context)
            compare(observed.get(first), actual, context)
            best = max(observed.values(), default=None)
            compare(best, row["best"], context)
            status = pairing_status(eligible, observed, first, base_cell)
            check(status == row["status"], context)
            compare(best - observed[first] if status == "paired" else None, loss, context)
            base_loss = baseline["loss"] if aug else row["baseline_loss"]
            compare(best - observed[base_cell] if status == "paired" else None, base_loss, context)
            results.append(dict(day=day, archive="august-R7" if aug else "september-B",
                                scope="official" if area in OFFICIAL else "research", area=area,
                                center_lon=row["lon"], center_lat=row["lat"], radius_km=50,
                                cutoff=row["cutoff"], revision=revision, raw_sha256=hashes[day],
                                eligible_cells=len(eligible), observed_cells=len(observed),
                                verified_cell_ids=json.dumps(sorted(observed), separators=(",", ":")),
                                recommendation="available" if first is not None else "no_candidate",
                                recommended_cell=first, expected_fishing_hours=field.get(first),
                                vessel_presence_hours=observations[first][0] if first in observed else None,
                                observed_fishing_hours=observed.get(first), baseline_cell=base_cell,
                                best_observed_fishing_hours=best, pair_status=status,
                                model_loss_fishing_hours=loss, unit="vessel-hours"))
            if day == "2024-09-02" and area in OFFICIAL:
                for cell in sorted(eligible):
                    demo.append(dict(area=area, cell=cell, lon=118.125 + cell % 128 * .25,
                                     lat=18.125 + cell // 128 * .25, is_recommended=cell == first,
                                     expected_fishing_hours=field[cell], vessel_presence_hours=observations[cell][0],
                                     observed_fishing_hours=observed[cell]))
    return results, demo, hashes


def summarize(rows):
    return dict(planned=len(rows), recommended=sum(r["recommended_cell"] is not None for r in rows),
                observed_recommendations=sum(r["observed_fishing_hours"] is not None for r in rows),
                eligible_cell_visits=sum(r["eligible_cells"] for r in rows),
                observed_cell_visits=sum(r["observed_cells"] for r in rows),
                pairing=dict(sorted(Counter(r["pair_status"] for r in rows).items())))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT / "outputs/desktop-focus/extracted/frontend/prototype/data")
    parser.add_argument("--raw", type=Path, default=ROOT / "data/raw/fishing-source/v3-zenodo-14982712")
    parser.add_argument("--out", type=Path, default=REPORTS / "desktop-demo-2026-12-08")
    args = parser.parse_args()
    rows, demo, hashes = audit(args.data, args.raw)
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=rows[0], lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    encoded = buf.getvalue().encode("utf-8")
    summary = dict(source="GFW apparent fishing effort v3.0.0, Zenodo 14982712, released 2025-03-11",
                   source_resolution_deg=.01, spatial_resolution_deg=.25, unit="vessel-hours",
                   support="Each eligible cell is observed only with positive target-day vessel presence. Measured zero fishing hours is retained; empty CSV fields denote unavailable or inapplicable values.",
                   pairing="At least two eligible and two observed cells, with both method selections observed. A single eligible cell can have a valid recommendation and observed activity.",
                   limitations="Historical archive simulation. Fishing hours describe AIS apparent effort. Catch and profitability are unverified. Legacy seven-day catch advice and map recommendations have different outcomes; no comparable before/after count of resolved legacy unknowns.",
                   raw_sha256_by_day=hashes, effort_csv_sha256=sha(encoded),
                   official=summarize([r for r in rows if r["scope"] == "official"]),
                   research=summarize([r for r in rows if r["scope"] == "research"]),
                   demo_day="2024-09-02", demo_cells=demo)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "effort-audit.csv").write_bytes(encoded)
    (args.out / "effort-summary.json").write_bytes((json.dumps(summary, ensure_ascii=False, indent=2) + "\n").encode())
    print(json.dumps({k: summary[k] for k in ("official", "research", "effort_csv_sha256")}))


if __name__ == "__main__":
    main()
