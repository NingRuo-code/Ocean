"""Read circle summaries from the original Xing V1 daily intensity codes."""
import json
import math
import statistics
from bisect import bisect_left, bisect_right
from functools import lru_cache

from app.config import settings
from app.monthly_plans import distance


def reader(directory):
    index = json.loads((directory / "index.json").read_bytes())
    xs, ys = index["longitude"], index["latitude"]
    width = len(xs)

    @lru_cache(maxsize=8)
    def codes(day):
        raw = (directory / (day + ".bin")).read_bytes()
        if len(raw) != width * len(ys):
            raise ValueError("Unexpected daily intensity dimensions")
        return memoryview(raw).cast("b")

    @lru_cache(maxsize=32)
    def circle(lon, lat, radius):
        # Conservative bounding box; the same great-circle test as the region query selects centers.
        dy = radius / 110
        dx = dy / math.cos(math.radians(abs(lat) + dy))
        offsets = []
        for j in range(bisect_left(ys, lat-dy), bisect_right(ys, lat+dy)):
            for i in range(bisect_left(xs, lon-dx), bisect_right(xs, lon+dx)):
                if distance((lon, lat), (xs[i], ys[j])) <= radius:
                    offsets.append(j * width + i)
        return offsets

    magnitudes = {i: 10 ** ((i+100)/100) - 1 for i in range(-100,128)}

    def query(day, area):
        if not settings.advice_front_display_enabled:
            return {"status": "restricted"}
        iso = day.isoformat()
        lon, lat = area["center"]
        radius = area["radius_km"]
        if not (118 <= lon < 150 and 18 <= lat < 45 and radius in (10,20,30,50,100)):
            return {"status": "outside_scope"}
        metadata = index["provenance"]
        if iso not in index["days"]:
            return {"status": "missing_day", **metadata}
        grid = codes(iso)
        offsets = circle(lon, lat, radius)
        valid = [magnitudes[grid[n]] for n in offsets if grid[n] != -128]
        stats = dict(member="front_intensity_" + day.strftime("%Y%m%d") + ".nc",
                     sha256=index["days"][iso], pixel_count=len(offsets), valid_pixel_count=len(valid),
                     missing_pixel_count=len(offsets)-len(valid),
                     mean=math.fsum(valid)/len(valid) if valid else None)
        if valid:
            valid.sort()
            position = (len(valid)-1)*0.9
            low = math.floor(position)
            high = math.ceil(position)
            stats.update(min=valid[0], max=valid[-1], median=statistics.median(valid),
                         p90=valid[low]+(valid[high]-valid[low])*(position-low),
                         std_population=math.sqrt(math.fsum((v-stats["mean"])**2 for v in valid)/len(valid)))
        return {"status": "available" if valid else "no_valid_pixels", **metadata,
                "source_sha256": index["days"][iso], "statistics": stats}

    return query
