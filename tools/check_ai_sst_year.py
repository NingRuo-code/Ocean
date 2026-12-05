"""Compare daily answers from the local review API with fixed cells in the packaged map layers."""
import argparse
import json
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import urlopen


def verify(root, base):
    if urlsplit(base).hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Use the local AI review server")
    with urlopen(base + "/api/release", timeout=10) as response:
        release = json.load(response)["release_id"]
    samples = [
        ("chart-sst", 123.125, 27.875, 142, 117, "regional"),
        ("chart-sst-global", -150.0, -20.0, 30, 70, "global"),
    ]
    day = date(2024, 1, 1)
    days = 0
    while day.year == 2024:
        for folder, lon, lat, x, y, layer in samples:
            raw = json.loads((root / "frontend/prototype/data" / folder / f"{day}.json").read_bytes())
            bins = [v for row, start, count, v in raw["runs"] if row == y and start <= x < start + count]
            assert raw["date"] == str(day) and len(bins) <= 1, (day, folder)
            expected = bins[0] * raw["bin_c"] if bins else None
            params = urlencode({"lon": lon, "lat": lat})
            with urlopen(f"{base}/api/ai/sst/{day}?{params}", timeout=10) as response:
                row = json.load(response)
            assert (row["release_id"], row["day"], row["layer"], row["temperature_c"]) == (
                release, str(day), layer, expected), (day, layer, row)
            assert row["status"] == ("available" if bins else "missing"), (day, layer)
        days += 1
        day += timedelta(days=1)
    return dict(release_id=release, dates=days, regional_point_checks=days, global_point_checks=days)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("release_dir", type=Path)
    cli.add_argument("base")
    args = cli.parse_args()
    print(json.dumps(verify(args.release_dir, args.base.rstrip("/")), indent=2))
