"""Check approved single-circle and single-cell results through the public HTTP surface."""
import argparse
import json
from datetime import date, datetime, timedelta, timezone
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen


ORDER = ["2024-09-02", "2024-09-03", "2024-08-31"]
CELLS = {"2024-09-02": [3331, 6168, 3462], "2024-09-03": [3332, 6040, 3332], "2024-08-31": [3460, 6041, 3334]}
CENTERS = [(119.125, 24.875), (124, 30), (119.375, 24.875)]


def check(base, count, expected):
    def read(path, code=200):
        try:
            with urlopen(base + path, timeout=15) as response:
                assert response.status == code, path
                return json.load(response)
        except HTTPError as exc:
            assert exc.code == code, (path, exc.code, code)
    assert read("/api/release")["release_id"] == expected
    assert read("/api/health")["data_version"] == expected
    catalog = read("/api/classroom/dates")
    assert catalog["days"] == sorted(ORDER[:count]) and catalog["release_id"] == expected
    evidence = {}
    for day in catalog["days"]:
        prefix = "/api/classroom/dates/" + day
        def circle(center, radius):
            q = urlencode(dict(lon=center[0], lat=center[1], radius_km=radius))
            return read(prefix + "/recommendation?" + q)
        cases = []
        for i, center in enumerate(CENTERS):
            query = circle(center, 50)
            point = query["recommendation"]
            assert query["release_id"] == expected and point["cell"] == CELLS[day][i]
            detail = read(prefix + "/cells/" + str(point["cell"]))
            assert detail["release_id"] == expected and detail["prediction"]["hours"] == point["hours"]
            assert detail["observed_hours"] == query["observed_hours"]
            assert [h["date"] for h in detail["history"]] == [(date.fromisoformat(day)-timedelta(days=n)).isoformat() for n in range(6,-1,-1)]
            if i < 2:
                assert all(h["status"] == "observed" for h in detail["history"])
                assert detail["environment"]["sst_valid_pixels"] > 0
            if day == ORDER[0] and i < 2:
                assert (round(point["hours"], 2), round(detail["observed_hours"], 2)) == [(677.80, 1032.02), (329.06, 305.53)][i]
            cases.append(dict(cell=point["cell"], forecast=point["hours"], observed=detail["observed_hours"],
                              real_history=sum(h["status"]=="observed" for h in detail["history"]), environment=detail["environment"]))
        evidence[day] = cases
    prefix = "/api/classroom/dates/2024-09-02"
    radii = [read(prefix + "/recommendation?lon=119.125&lat=24.875&radius_km="+str(r))["eligible_count"] for r in (10, 100)]
    assert radii == [1,31]
    assert read(prefix+"/cells/70")["observed_hours"] == 0
    missing = read(prefix+"/cells/0")
    assert missing["observed_hours"] is None and missing["estimated_hours"] is None
    estimate = read(prefix+"/cells/292")
    assert estimate["estimated_hours"] == .6423 and estimate["observed_hours"] is None
    for path in ("/region-products/catalog.json", "/data/september/B/days/2024-09-02.json",
                 "/data/regional/index.js", "/api/selection/archive", "/api/selection/plans",
                 "/api/classroom/dates/2024-09-01/cells/3331", "/data/effort/2024-09-02.json"):
        read(path, 404)
    read(prefix+"/recommendation?lon=119&lat=25&radius_km=1000", 422)
    assert read("/api/frontend/day/2024-08-22")["front"] is not None
    assert read("/api/query/demo-effort") is not None
    return dict(utc=datetime.now(timezone.utc).isoformat(), release_id=expected, days=evidence,
                eligible_at_10_100=radii, isolated=True, full_domain_release=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("count",type=int,choices=(1,2,3))
    parser.add_argument("release_id")
    args = parser.parse_args()
    print(json.dumps(check(args.base, args.count, args.release_id), ensure_ascii=False))
