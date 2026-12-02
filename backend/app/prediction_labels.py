"""Daily activity labels on fixed activity support, independent of future environmental layers."""

import math


def activity_label(hours, area_time, *, support_verified):
    if not support_verified:
        return {"status": "unknown_support", "intensity": None}
    if not all(math.isfinite(v) and v >= 0 for v in (hours, area_time) if v is not None):
        raise ValueError("Invalid supported activity or area-time")
    if area_time == 0:
        return {"status": "no_effective_area", "intensity": None}
    if area_time is None or hours is None:
        return {"status": "missing_observation", "intensity": None}
    return {"status": "valid_zero" if hours == 0 else "valid", "intensity": hours / area_time}
