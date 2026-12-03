"""Rank missing observations for the two 50 km recommendations in a private annual query edition."""
import argparse
from collections import Counter, defaultdict
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path


PRESETS = {"comparison": [119.125, 24.875], "main": [124, 30]}


def read(path):
    return json.loads(path.read_bytes())


def checked(path, sha):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha:
        raise ValueError(f"Receipt digest differs for {path.name}")
    return json.loads(raw)


def missing(day, cell, history, sst_valid, front_valid):
    if cell is None:
        return []
    expected = [str(date.fromisoformat(day) - timedelta(days=k)) for k in range(6, -1, -1)]
    if [d for d, _ in history] != expected:
        raise ValueError(f"Incomplete history response on {day} for {cell}")
    claims = [("effort", when, cell) for when, hours in history if hours is None]
    if not sst_valid:
        claims.append(("sst", day, cell))
    if not front_valid:
        claims.append(("front", day, cell))
    return claims


def rank(root):
    reports = root / "docs/reports/desktop-demo-2026-12-08"
    private = root / "outputs"
    school_pin = read(reports / "private-year-progress.json")["school_circles_sha256"]
    annual = checked(private / "private-year-20261202/school-year-private-circles.json", school_pin)["days"]
    quarter = {v["day"]: v for v in read(reports / "d2-local-api-92-r4.json")["days"]}
    audited = read(private / "ocean-continuation/date-priority/state.json")
    approved = set(read(reports / "public-query-dates-q76.json")["days"])
    calendar = [str(date(2024, 1, 1) + timedelta(days=k)) for k in range(366)]
    if sorted(annual) != calendar or len(quarter) != 92:
        raise ValueError("Incomplete annual evidence")
    rows = {}
    for day in calendar:
        entry = annual[day]
        circles = {}
        if day in quarter:
            if entry["status"] != "existing_private_R4":
                raise ValueError("Quarterly source differs on " + day)
            local = checked(private / "classroom-source-intake-20261202" / day / "report.json",
                            quarter[day]["audited_report_sha256"])["cases"]
            atlas = audited[day]["row"]
        for index, (name, center) in enumerate(PRESETS.items()):
            if day in quarter:
                result = local[name]
                cell = result["cell"]
                if result["center"] != center or cell != quarter[day]["cells"][name]:
                    raise ValueError("Quarterly query identity differs on " + day)
                incomplete_front = {int(c) for c in atlas[name + "_front_gap_ids"].split(",") if c}
                gaps = missing(day, cell, result.get("history") or [], result.get("nearest_sst_c") is not None,
                               cell not in incomplete_front)
                qualified = atlas[name + "_recommended_four_history"]
            else:
                circle = entry["circles"][index]
                if circle["center"] != center or circle["radius_km"] != 50:
                    raise ValueError("Annual query location differs on " + day)
                result = circle["recommendation"]
                cell = result["cell"] if result else None
                gaps = []
                if result:
                    history = [(v["day"], v["hours"]) for v in result["history"]]
                    if result["observed_hours"] != history[-1][1]:
                        raise ValueError("Target and history observations differ")
                    water = result["water_pixels"]
                    gaps = missing(day, cell, history, water > 0 and result["sst_valid_pixels"] == water
                                   and result["center_sst_c"] is not None, result["front_unknown_pixels"] == 0)
                qualified = circle["qualified"]
            if qualified != (cell is not None and not gaps):
                raise ValueError(f"Evidence differs from selected-cell qualification on {day} {name}")
            circles[name] = {"cell": cell, "missing": gaps}
        empty = [name for name, circle in circles.items() if circle["cell"] is None]
        needs = sorted({tuple(g) for v in circles.values() for g in v["missing"]})
        if (day in approved) != (not empty and not needs):
            raise ValueError("Open calendar changed since Q76 on " + day)
        rows[day] = dict(published=day in approved, empty=empty, missing=needs, circles=circles)
    waiting = {d: row for d, row in rows.items() if not row["published"]}
    near = {d: row["missing"][0] for d, row in waiting.items() if not row["empty"] and len(row["missing"]) == 1}
    sources = defaultdict(list)
    for day, item in near.items():
        sources[tuple(item)].append(day)
    counts = Counter(tuple(sorted({item[0] for item in r["missing"]})) for r in waiting.values() if not r["empty"])
    summary = dict(approved=len(approved), private_only=len(waiting), with_empty=sum(bool(r["empty"]) for r in waiting.values()),
                   missing_types_without_empty={"+".join(k): v for k,v in sorted(counts.items())},
                   one_missing_day_counts=dict(Counter(v[0] for v in near.values())),
                   distinct_items_for_one_missing_days=len(sources))
    targets = [dict(layer=k[0], source_day=k[1], cell=k[2], days=days)
               for k,days in sorted(sources.items(),key=lambda i:(-len(i[1]),i[0]))]
    return dict(scope="private Q76 selected-cell evidence", summary=summary, single_item_targets=targets, days=rows)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = cli.parse_args()
    result = rank(args.root)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n", encoding="utf8")
    print(json.dumps(result["summary"], indent=2))
