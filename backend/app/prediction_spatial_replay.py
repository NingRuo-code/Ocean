"""Isolated local P18–P22 software replay; all hour, reception and split data are authored."""

from datetime import date

from .analysis_support import content_id
from .prediction_labels import activity_label
from .prediction_spatial import DAY, LEADS, PROTOCOL, cell_id, issue_native, native_support_id
from .prediction_spatial_models import frozen_comparators, native_environment
from .prediction_spatial_partitions import partition_check, score_partition

SPATIAL_ISSUE = "2031-08-06"
TEMPORAL_ISSUES = ("2031-12-30", "2032-04-09")
SUPPORT = "authored-reception-plan/v1"
FULL = [[0, 24]]
COAST = [[[0, 8], [4, 12]], FULL, [[0, 6]]]
SPATIAL = [
    # native index, wet-strip width in metres, UTC-hour plan by lead, historical native H/E
    ([0, 0], 1000, [FULL] * 3, 2),
    ([1, 0], 500, COAST, 6),
    ([2, 0], 1000, [[], [], []], 4),
    ([3, 0], 1000, [None] * 3, None),
    ([4, 0], 1000, [FULL] * 3, 0),
    ([19, 4], 1000, [FULL] * 3, None),
]
TEMPORAL = [([-8, 0], 1000, [FULL] * 3, 2), ([-7, 0], 1000, [FULL] * 3, 6)]
SPLIT_PROTOCOL = {
    "version": "authored-space-time-partitions/v1",
    "spatial_buffer_native_cells": 1,
    "event_voyage_disjoint": True,
    "temporal_rule": "no development overlap with issue history or target",
    "seasons": "UTC target date, DJF (year of January), MAM, JJA, SON",
    "metric": "unweighted eligible native cell x issue pair MAE per lead",
    "development_period": ["2031-06-01", "2031-07-31"],
    "fit": "regional conservation reference B0; frozen B0/ridge_base/ridge_front native comparators",
    "observations": "post-issue authored same-support H/E; positive E and H=0 qualifies",
}


def _cells(definition, issue):
    day = date.fromisoformat(issue)
    previous = str(day - DAY)
    out = []
    for index, wet_width, spans, intensity in definition:
        # Authored one km2.day or half km2.day of actual historical valid support.
        area_time = wet_width / 1000
        label = activity_label(
            intensity * area_time if intensity is not None else None,
            area_time,
            support_verified=True,
        )
        history = [
            {
                "source": "native-fixture-" + cell_id(index),
                "version": "v1",
                "date": previous,
                "observed_start": previous + "T00:00:00Z",
                "observed_end": issue + "T00:00:00Z",
                "available_at": issue + "T06:00:00Z",
                **label,
            }
        ]
        out.append(
            {
                "index": index,
                "wet_width_m": wet_width,
                "history": history,
                "environment": native_environment(index, day - DAY),
                "reception": spans,
                "support_available_at": previous + "T12:00:00Z",
                "support_version": SUPPORT,
            }
        )
    return out


def _holdout(definition, first, last, group):
    return {
        "cells": [row[0] for row in definition],
        "events": [group + "-event"],
        "voyages": [group + "-voyage"],
        "contact": "authored_sealed_fixture",
        "start": str(date.fromisoformat(first) - 3 * DAY),
        "end": str(date.fromisoformat(last) + 3 * DAY),
    }


def _test_observations(issue, definitions, measurements):
    """Construct late test observations independently from hand-specified H/E pairs."""
    day = date.fromisoformat(issue)
    result = []
    for index, wet_width, spans, _ in definitions:
        key = cell_id(index)
        for lead in LEADS:
            pair = measurements.get(key, {}).get(lead)
            if pair is None:
                continue
            target = day + lead * DAY
            result.append(
                {
                    "cell_id": key,
                    "target_date": str(target),
                    "hours": pair[0],
                    "area_time": pair[1],
                    "version": "authored-HE/v1",
                    "available_at": str(target + DAY) + "T06:00:00Z",
                    "support_id": native_support_id(
                        key, str(target), wet_width, spans[lead - 1], SUPPORT
                    ),
                }
            )
    return result


def spatial_replay():
    dev = {
        "cells": [r[0] for r in TEMPORAL],
        "events": ["dev-a"],
        "voyages": ["voyage-a"],
        "start": SPLIT_PROTOCOL["development_period"][0],
        "end": SPLIT_PROTOCOL["development_period"][1],
    }
    space = _holdout(SPATIAL, SPATIAL_ISSUE, SPATIAL_ISSUE, "space")
    periods = [_holdout(TEMPORAL, d, d, "period-" + d) for d in TEMPORAL_ISSUES]
    checks = [
        partition_check(dev, space, "spatial"),
        *[partition_check(dev, p, "temporal") for p in periods],
        partition_check(periods[0], periods[1], "temporal"),
    ]
    if not all(r["accepted"] for r in checks):
        raise ValueError("Registered test partition failed")
    counterexamples = {
        "neighbor": partition_check(dev, {**space, "cells": [[-6, 1]]}, "spatial"),
        "shared_event": partition_check(dev, {**space, "events": dev["events"]}, "spatial"),
        "overlap": partition_check(dev, {**periods[0], "start": dev["end"]}, "temporal"),
    }
    if any(r["accepted"] for r in counterexamples.values()):
        raise ValueError("Expected contaminated example to be rejected")
    registration = {
        "native": PROTOCOL,
        "rules": SPLIT_PROTOCOL,
        "development": dev,
        "spatial": space,
        "temporal": periods,
        "dates": [SPATIAL_ISSUE, *TEMPORAL_ISSUES],
    }
    comparators = frozen_comparators(dev)
    registration["model_set_id"] = comparators["model_set_id"]
    protocol_id = content_id(registration)
    native = issue_native(_cells(SPATIAL, SPATIAL_ISSUE), SPATIAL_ISSUE, comparators)
    temporal = [
        issue_native(_cells(TEMPORAL, issue), issue, comparators) for issue in TEMPORAL_ISSUES
    ]
    seal = content_id(
        {
            "protocol": protocol_id,
            "forecasts": [native["forecast_id"], *[f["forecast_id"] for f in temporal]],
        }
    )
    spatial_truth = _test_observations(
        SPATIAL_ISSUE,
        SPATIAL,
        {
            "0,0": {1: (3, 1), 2: (1, 1), 3: (2, 1)},
            "1,0": {1: (1, 0.25), 2: (None, 0.5), 3: (1, 0.125)},
            "4,0": {1: (0, 1), 2: (1, 1)},
        },
    )
    winter = _test_observations(
        TEMPORAL_ISSUES[0],
        TEMPORAL,
        {
            "-8,0": {1: (2, 1), 2: (3, 1), 3: (4, 1)},
            "-7,0": {1: (4, 1), 2: (0, 1), 3: (None, 1)},
        },
    )
    spring = _test_observations(
        TEMPORAL_ISSUES[1],
        TEMPORAL,
        {
            "-8,0": {1: (1, 1), 2: (None, 1), 3: (2, 1)},
            "-7,0": {1: (7, 1), 2: (7, 1), 3: (6, 1)},
        },
    )
    scored_at = "2032-04-15T12:00:00Z"
    scores = score_partition("spatial_holdout", [native], spatial_truth, scored_at)
    scores += score_partition("cross_year_season", temporal, winter + spring, scored_at)
    return {
        "scope": "synthetic_native_grid_only",
        "protocol_id": protocol_id,
        "registration": registration,
        "seal_id": seal,
        "native": native,
        "temporal_forecasts": temporal,
        "comparators": comparators,
        "partitions": {"checks": checks, "counterexamples": counterexamples, "scores": scores},
        "real": {
            "mae": [None, None, None],
            "status": "awaiting_native_H_E_and_independent_partitions",
        },
    }


def spatial_workbench(store, *, execute=False):
    stage = "synthetic-native-space-time/v1"
    with store.connection(write=execute) as db:
        record = store.get(db, stage)
        if record is None and execute:
            record = store.save(db, stage, spatial_replay())
    if record is None:
        return {"status": "not_run"}
    return {"status": "completed", "record_id": record["id"], **record["data"]}
