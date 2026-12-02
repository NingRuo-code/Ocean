"""Native H/E forecasts on a registered synthetic equal-area lattice."""

from datetime import date, timedelta
from math import isfinite

from .analysis_support import content_id
from .prediction_asof import select_inputs, timestamp
from .prediction_candidates import predict
from .prediction_intake import GEOMETRY, _circle, _union
from .prediction_issuance import baseline_values

GRID = {"crs": "WGS84-LAEA:124E,30N:metres", "width_m": 1000, "origin_m": [0, 0]}
LEADS = (1, 2, 3)
DAY = timedelta(days=1)
PROTOCOL = {
    "grid": GRID,
    "circle": GEOMETRY,
    "native_source": "authored-native-lattice/v1",
    "method": "B0",
    "inputs": "native activity from #180, latest qualified complete UTC day",
    "support": "pre-issued synthetic schedule; union of reception hours on clipped wet cell",
    "weights": "forecast effective km2.day; exclude missing prediction/support",
    "activity_unit": "h/(km2.day)",
    "area_time_unit": "km2.day",
    "hours_unit": "h",
}


def cell_id(index):
    if len(index) != 2 or any(type(i) is not int for i in index):
        raise ValueError("Native grid coordinates must be integers")
    return f"{index[0]},{index[1]}"


def _support(cell, lead, cutoff):
    # None is an unknown schedule. An explicitly empty interval list certifies zero.
    spans = cell["reception"][lead - 1]
    if timestamp(cell["support_available_at"]) > cutoff:
        return None, "schedule_unavailable_at_issue"
    if spans is None:
        return None, "unknown_reception_support"
    if any(
        len(pair) != 2 or not all(isfinite(t) for t in pair) or not (0 <= pair[0] < pair[1] <= 24)
        for pair in spans
    ):
        raise ValueError("Invalid reception interval within target UTC day")
    hours = sum(b - a for a, b in _union(spans))
    return hours, None


def native_support_id(key, target, wet_width, reception, version):
    return content_id(
        {
            "grid": GRID,
            "cell": key,
            "target": target,
            "circle": GEOMETRY,
            "wet_width_m": wet_width,
            "reception_union_utc_h": _union(reception) if reception is not None else None,
            "version": version,
        }
    )


def issue_native(cells, issue_date, comparators=None):
    """Issue each native forecast from its own history before any targets are supplied."""
    from shapely.geometry import box

    day = date.fromisoformat(issue_date)
    issue = f"{issue_date}T12:00:00Z"
    cutoff = timestamp(issue)
    if comparators:
        if (
            content_id({k: v for k, v in comparators.items() if k != "model_set_id"})
            != comparators["model_set_id"]
        ):
            raise ValueError("Native model set digest differs")
        if timestamp(comparators["selection_cutoff"]) > cutoff:
            raise ValueError("Native model validation extends beyond issue cutoff")
    crs_circle = _circle()
    details = []
    seen = set()
    for cell in cells:
        key = cell_id(cell["index"])
        if key in seen:
            raise ValueError("Duplicate native footprint")
        seen.add(key)
        if len(cell["reception"]) != len(LEADS) or not cell.get("support_version"):
            raise ValueError("Three versioned reception plans are required per native cell")
        west, south = [i * GRID["width_m"] for i in cell["index"]]
        unit = box(west, south, west + 1000, south + 1000)
        wet_width = cell["wet_width_m"]
        if not 0 <= wet_width <= 1000:
            raise ValueError("Wet strip must lie within the native footprint")
        ocean = box(west, south, west + wet_width, south + 1000) if wet_width else None
        inside = ocean.intersection(crs_circle).area / 1e6 if ocean is not None else 0
        asof = select_inputs(cell["history"], cell.get("environment", []), issue)
        estimate = baseline_values(asof)["B0"]
        item = {
            "cell_id": key,
            "index": list(cell["index"]),
            "source": PROTOCOL["native_source"],
            "bounds_m": list(unit.bounds),
            "wet_km2": wet_width / 1000,
            "circle_wet_km2": inside,
            "input_id": asof["selected_inputs_sha256"],
            "latest_activity_day": asof["latest_activity_date"],
            "support_available_at": cell["support_available_at"],
            "support_version": cell["support_version"],
            "leads": [],
        }
        for lead in LEADS:
            target = str(day + lead * DAY)
            reception, reason = _support(cell, lead, cutoff)
            exposure = inside * reception / 24 if reception is not None else None
            if exposure == 0:
                reason = "no_effective_area"
            elif reason is None and estimate is None:
                reason = "missing_activity_history"
            eligible = reason is None
            support_id = native_support_id(
                key,
                target,
                wet_width,
                cell["reception"][lead - 1] if reception is not None else None,
                cell["support_version"],
            )
            paired = {}
            if comparators:
                cards = comparators["lead_models"][str(lead)]["cards"]
                paired = {m: predict(card, asof) if eligible else None for m, card in cards.items()}
            item["leads"].append(
                {
                    "lead": lead,
                    "target_date": target,
                    "support_id": support_id,
                    "reception_hours": reception,
                    "area_time": exposure,
                    "intensity": estimate if eligible else None,
                    "hours": estimate * exposure if eligible else None,
                    "reason": reason,
                    "comparison_predictions": paired,
                }
            )
        details.append(item)
    totals = []
    for lead in LEADS:
        parts = [(c["cell_id"], c["leads"][lead - 1]) for c in details]
        used = [(key, row) for key, row in parts if row["hours"] is not None]
        e = sum(row["area_time"] for _, row in used)
        h = sum(row["hours"] for _, row in used) if used else None
        totals.append(
            {
                "lead": lead,
                "target_date": str(day + lead * DAY),
                "opportunities": len(parts),
                "contributing_cells": [key for key, _ in used],
                "excluded": {key: row["reason"] for key, row in parts if row["reason"]},
                "known_area_time": sum(
                    row["area_time"] for _, row in parts if row["area_time"] is not None
                ),
                "area_time": e,
                "hours": h,
                "intensity": h / e if e else None,
            }
        )
    result = {
        "protocol": PROTOCOL,
        "issued_at": issue,
        "input_cutoff": issue,
        "comparison_model_set_id": comparators["model_set_id"] if comparators else None,
        "cells": details,
        "leads": totals,
    }
    return {**result, "forecast_id": content_id(result)}
