"""Fit and freeze the optional native no-front/front comparison on authored development cells."""

from datetime import date
from statistics import fmean

from .analysis_support import content_id
from .prediction_asof import select_inputs
from .prediction_candidates import RULES, fit_arm, predict, vector
from .prediction_development import VERSION, calendar, environment
from .prediction_labels import activity_label
from .prediction_spatial import DAY, LEADS, cell_id

METHODS = ("B0", "ridge_base", "ridge_front")
TRAIN = ("2031-06-05", "2031-06-18")
VALIDATION = ("2031-07-10", "2031-07-14")
FIT_CUTOFF = "2031-07-01T12:00:00Z"
SELECTION_CUTOFF = "2031-07-31T12:00:00Z"


def _values(index, day):
    k = day.toordinal() + index[0] * 3 + index[1]
    return (k % 7, 16 + (k % 11) / 5, (k % 5) / 4)


def _clocks(index, observed):
    day_after = str(observed + DAY)
    return {
        "date": str(observed),
        "source": "authored-cell-" + cell_id(index),
        "version": "v1",
        "observed_start": str(observed) + "T00:00:00Z",
        "observed_end": day_after + "T00:00:00Z",
        "available_at": day_after + "T06:00:00Z",
    }


def native_environment(index, observed):
    _, sst, front = _values(index, observed)
    clocks = _clocks(index, observed)
    # Avoid manufacturing features when a front publication lags the issue cutoff.
    front_release = (
        str(observed + 2 * DAY) + "T06:00:00Z" if observed.day % 3 == 0 else clocks["available_at"]
    )
    return [
        {**clocks, "kind": "sst", "value": sst},
        {**clocks, "kind": "front", "value": front, "available_at": front_release},
    ]


def _rows(index, dates, lead, cutoff):
    result = []
    for issue in calendar(*map(date.fromisoformat, dates)):
        target = issue + lead * DAY
        y, _, _ = _values(index, target)
        target_clock = _clocks(index, target)
        if target_clock["available_at"] > cutoff:
            raise ValueError("Development target unavailable at native fit or validation cutoff")
        activity = []
        env = []
        for observed in calendar(issue - 3 * DAY, issue - DAY):
            h, _, _ = _values(index, observed)
            activity.append(
                {**_clocks(index, observed), **activity_label(h, 1, support_verified=True)}
            )
            env.extend(native_environment(index, observed))
        asof = select_inputs(activity, env, str(issue) + "T12:00:00Z")
        result.append(
            {
                "cell_id": cell_id(index),
                "issue": str(issue),
                "target": str(target),
                "target_available_at": target_clock["available_at"],
                "label_version": "authored-dev/v1",
                "asof": asof,
                "truth": y,
            }
        )
    return result


def frozen_comparators(dev):
    if environment()["sklearn"] != VERSION:
        raise ValueError("Native paired replay requires registered scikit-learn " + VERSION)
    signature = content_id(RULES)
    by_lead = {}
    for lead in LEADS:
        train = [r for index in dev["cells"] for r in _rows(index, TRAIN, lead, FIT_CUTOFF)]
        valid = [
            r for index in dev["cells"] for r in _rows(index, VALIDATION, lead, SELECTION_CUTOFF)
        ]
        cards = {}
        for method in METHODS:
            card, _ = fit_arm(
                method,
                lead,
                [(r["issue"], vector(r["asof"]), r["truth"]) for r in train],
                signature,
            )
            if card is None:
                raise ValueError("Missing native model support for " + method)
            cards[method] = card
        rows = [
            {
                "cell_id": r["cell_id"],
                "issue": r["issue"],
                "target": r["target"],
                "truth": r["truth"],
                "predictions": {method: predict(card, r["asof"]) for method, card in cards.items()},
            }
            for r in valid
        ]
        scores = {m: fmean(abs(r["predictions"][m] - r["truth"]) for r in rows) for m in METHODS}
        by_lead[str(lead)] = {
            "train_n": len(train),
            "training_data_id": content_id(train),
            "validation_n": len(rows),
            "validation_data_id": content_id(valid),
            "validation_pairs": rows,
            "mae": scores,
            "validation_winner": next(
                m for m in METHODS if scores[m] <= min(scores.values()) + 1e-10
            ),
            "cards": cards,
        }
    value = {
        "registered_methods": list(METHODS),
        "features_id": signature,
        "training_issues": list(TRAIN),
        "validation_issues": list(VALIDATION),
        "fit_cutoff": FIT_CUTOFF,
        "selection_cutoff": SELECTION_CUTOFF,
        "training_cells": dev["cells"],
        "lead_models": by_lead,
        "selection_rule": "lowest common validation MAE, ties within 1e-10 in registered order",
        "sklearn": VERSION,
    }
    return {**value, "model_set_id": content_id(value)}
