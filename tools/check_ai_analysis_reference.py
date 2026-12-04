"""Collect the AI interview's reference answers from a verified Ocean release directory."""

import argparse
import json
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient


CENTERS = {"comparison": (119.125, 24.875), "main": (124.0, 30.0)}


def query_month(client, release_id, lon, lat):
    counts = {"comparable": 0, "observed_above_forecast": 0, "missing_observation": 0, "no_candidate": 0}
    comparable = []
    sample = None
    for number in range(1, 31):
        day = date(2024, 9, number).isoformat()
        response = client.get(
            f"/api/classroom/dates/{day}/recommendation",
            params={"lon": lon, "lat": lat, "radius_km": 50},
        )
        response.raise_for_status()
        row = response.json()
        if (row["day"], row["release_id"], row["center"], row["radius_km"]) != (
            day, release_id, {"lon": lon, "lat": lat}, 50
        ):
            raise ValueError(f"Recommendation scope or release mismatch on {day}")
        pick = row["recommendation"]
        if row["status"] == "no_candidate" and pick is None:
            counts["no_candidate"] += 1
            continue
        if row["status"] != "ok" or pick is None:
            raise ValueError(f"Unexpected recommendation status on {day}")
        if row["observed_hours"] is None:
            counts["missing_observation"] += 1
            continue
        expected = Decimal(str(pick["hours"]))
        observed = Decimal(str(row["observed_hours"]))
        difference = observed - expected
        counts["comparable"] += 1
        counts["observed_above_forecast"] += int(difference > 0)
        comparable.append((day, difference))
        if number == 2:
            sample = {
                "cell": pick["cell"], "forecast_hours": str(expected), "observed_hours": str(observed),
                "difference_hours": str(round(difference, 2)), "observed_rank": row["observed_rank"],
                "rank_tied": row["observed_tie"], "observed_cells": row["observed_count"],
                "candidate_cells": row["eligible_count"],
            }
    largest = sorted(comparable, key=lambda pair: (-abs(pair[1]), pair[0]))[:3]
    return {
        "lon": lon, "lat": lat, "radius_km": 50, "days": 30, **counts, "september_02": sample,
        "largest_absolute_differences": [
            {"day": day, "observed_minus_forecast_hours": str(round(value, 2))} for day, value in largest
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release_dir", type=Path, help="An extracted, trusted Ocean public release")
    options = parser.parse_args()
    root = options.release_dir.resolve(strict=True)
    if not (root / "server.py").is_file() or not (root / "release.json").is_file():
        parser.error("Expected an extracted Ocean server and release.json")
    sys.path[:0] = [str(root), str(root / "backend")]
    import server  # The packaged server verifies its manifest and file hashes on startup.

    with TestClient(server.app) as client:
        identity = client.get("/api/release")
        identity.raise_for_status()
        version = identity.json()
        if version["profile"] != "public-ocean-v2":
            raise ValueError("Reference answers require the public release")
        release_id = version["release_id"]
        report = {
            "release_id": release_id, "month": "2024-09", "unit": "vessel_hours",
            "circles": {label: query_month(client, release_id, *center) for label, center in CENTERS.items()},
        }
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
