"""Time-ordered paired comparisons and portable numeric artifacts for the fixed circle."""

import hashlib
import math
from datetime import date
from pathlib import Path
from statistics import fmean, median

from . import prediction_development as models
from .analysis_support import content_id
from .prediction_issuance import baseline_values, reject

METHODS = ("B0", "B1", "ridge_base", "ridge_front", "tree_base", "tree_front")
FEATURES = ("latest_activity", "sst_at_activity_day", "activity_age_days", "front_at_activity_day")
PROTOCOL = "paired-fixed-circle-models/v1"
RULES = {
    "features": FEATURES,
    "alignment": "latest qualified activity UTC day; exactly one selected source per environmental feature",
    "missing": "training-column median for SST/front; missing activity prevents prediction; all-missing train column disqualifies",
    "ridge_alpha": models.PARAMS["ridge_alpha"],
    "trees": models.PARAMS["trees"],
    "depth": models.PARAMS["depth"],
    "seed": models.PARAMS["seed"],
    "loss": "squared_error",
    "learning_rate": 0.1,
    "early_stopping": None,
    "budget_per_arm": 1,
    "minimum_training_pairs": 4,
    "minimum_validation_pairs": 3,
    "selection": "lowest MAE on every labelled B0 opportunity; incomplete coverage ineligible",
    "tie_order": METHODS,
    "tie_tolerance": 1e-10,
    "negative_predictions": "retain raw output",
}


def implementation():
    return content_id(
        {
            name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
            for name in (
                "prediction_candidates.py",
                "prediction_model_evaluation.py",
                "prediction_development.py",
            )
        }
    )


def vector(asof):
    last = asof["latest_activity_date"]
    if last is None:
        return None

    def value(kind):
        selected = [
            r["value"]
            for r in asof["inputs"]
            if r["kind"] == kind and r["selected"] and r["observed_start"][:10] == last
        ]
        if len(selected) > 1:
            raise reject(422, "Multiple environmental sources require a frozen source choice")
        return selected[0] if selected else None

    return [
        asof["latest_activity"],
        value("sst"),
        (date.fromisoformat(asof["cutoff"][:10]) - date.fromisoformat(last)).days,
        value("front"),
    ]


def filled(row, card):
    return [
        v if v is not None else m
        for v, m in zip(row[: card["width"]], card["medians"], strict=True)
    ]


def predict(card, asof):
    if card["feature_id"] != content_id(RULES):
        raise reject(409, "Frozen feature contract differs")
    if card["method"] in METHODS[:2]:
        return baseline_values(asof)[card["method"]]
    x = vector(asof)
    if x is None:
        return None
    x = filled(x, card)
    state = card["state"]
    if state["kind"] == "ridge":
        return state["intercept"] + sum(
            (a - b) / s * c
            for a, b, s, c in zip(x, state["mean"], state["scale"], state["coef"], strict=True)
        )
    import numpy as np

    x = np.asarray(x, dtype=np.float32)
    total = state["initial"]
    for tree in state["trees"]:
        i = 0
        while tree["left"][i] != -1:
            i = (
                tree["left"][i]
                if float(x[tree["feature"][i]]) <= tree["threshold"][i]
                else tree["right"][i]
            )
        total += state["learning_rate"] * tree["value"][i]
    return total


def fit_arm(method, lead, train, feature_id):
    card = {"method": method, "lead": lead, "feature_id": feature_id}
    if method in METHODS[:2]:
        return card, None
    width = 4 if method.endswith("_front") else 3
    if len(train) < RULES["minimum_training_pairs"]:
        return None, "insufficient_qualified_training_pairs"
    columns = [[x[j] for _, x, _ in train if x[j] is not None] for j in range(width)]
    if not all(columns):
        return None, "training_feature_entirely_missing"
    card.update(width=width, medians=[median(col) for col in columns])
    x = [filled(row, card) for _, row, _ in train]
    y = [y for _, _, y in train]
    model = models.estimator(method.split("_")[0])
    try:
        model.fit(x, y)
    except (ValueError, FloatingPointError, OverflowError):
        return None, "estimator_rejected_training_values"
    card.update(models.model_card({method: (model, width)})[method])
    return card, model


def compare_lead(rows):
    ref = [r for r in rows if r["truth"] is not None and r["predictions"]["B0"] is not None]
    common = [r for r in ref if all(r["predictions"][k] is not None for k in METHODS)]

    def mae(items, key):
        return fmean(abs(r["predictions"][key] - r["truth"]) for r in items) if items else None

    metrics = {}
    for key in METHODS:
        paired = [r for r in rows if r["truth"] is not None and r["predictions"][key] is not None]
        misses = [r["issue"] for r in ref if r["predictions"][key] is None]
        eligible = len(ref) >= RULES["minimum_validation_pairs"] and not misses
        loss = mae(common, key)
        metrics[key] = {
            "individual_n": len(paired),
            "common_n": len(common),
            "mae_common": loss,
            "delta_b0": loss - mae(common, "B0") if common else None,
            "delta_b1": loss - mae(common, "B1") if common else None,
            "selection_mae": mae(ref, key) if eligible else None,
            "eligible": eligible,
            "missing_issues": misses,
        }
    choices = [k for k in METHODS if metrics[k]["eligible"]]
    best = min((metrics[k]["selection_mae"] for k in choices), default=None)
    winner = next(
        (k for k in choices if metrics[k]["selection_mae"] <= best + RULES["tie_tolerance"]), None
    )
    return {
        "metrics": metrics,
        "reference_issues": [r["issue"] for r in ref],
        "common_issues": [r["issue"] for r in common],
        "method": winner,
        "ineligible_methods": [k for k in METHODS if not metrics[k]["eligible"]],
        "rows": rows,
        "reason": None if winner else "insufficient common-reference coverage",
    }


def train_and_compare(dev, save_card):
    env = models.environment()
    if env["sklearn"] != models.VERSION:
        raise reject(409, "Candidate fitting requires the registered scikit-learn version")
    signature = content_id(RULES)
    comparison = []
    for i in range(3):
        train = []
        exclusions = []
        for row in (r for r in dev["rows"] if r["role"] == "train"):
            target = row["leads"][i]
            x = vector(row["inputs"])
            if x is None or target["truth"] is None:
                exclusions.append(
                    {
                        "issue": row["issue"],
                        "target": target["date"],
                        "reason": "missing_activity" if x is None else target["label_status"],
                    }
                )
            else:
                train.append((row["issue"], x, target["truth"]))
        cards = {}
        fits = {}
        manifest = {}
        failures = {}
        for method in METHODS:
            card, fit = fit_arm(method, i + 1, train, signature)
            if card is None:
                failures[method] = fit
                continue
            card.update(
                training_id=content_id(train), batch_sha256=dev["batch_sha256"], environment=env
            )
            manifest[method] = save_card(card)
            cards[method] = card
            fits[method] = fit
        rows = []
        for r in (r for r in dev["rows"] if r["role"] == "validation"):
            target = r["leads"][i]
            predictions = {}
            reasons = {}
            for method in METHODS:
                val = predict(cards[method], r["inputs"]) if method in cards else None
                predictions[method] = val
                if val is None or target["truth"] is None:
                    reasons[method] = failures.get(method) or (
                        "insufficient_asof_history" if val is None else target["label_status"]
                    )
                if val is not None and fits.get(method) is not None:
                    reference = float(
                        fits[method].predict([filled(vector(r["inputs"]), cards[method])])[0]
                    )
                    if not math.isclose(val, reference, abs_tol=1e-10, rel_tol=0):
                        raise reject(409, "Numeric artifact disagrees with fitted estimator")
            rows.append(
                {
                    "issue": r["issue"],
                    "target": target["date"],
                    "cutoff": r["inputs"]["cutoff"],
                    "truth": target["truth"],
                    "predictions": predictions,
                    "exclusions": reasons,
                }
            )
        result = compare_lead(rows)
        comparison.append(
            {
                **result,
                "lead": i + 1,
                "artifacts": manifest,
                "training_issues": [s for s, _, _ in train],
                "training_exclusions": exclusions,
                "failures": failures,
                "fit_count": len(train),
                "training_missing_by_feature": {
                    name: sum(x[j] is None for _, x, _ in train) for j, name in enumerate(FEATURES)
                },
                "zero_labels": sum(y == 0 for _, _, y in train),
                "negative_predictions": sum(
                    v is not None and v < 0 for row in rows for v in row["predictions"].values()
                ),
            }
        )
    return {
        "rules": RULES,
        "feature_id": signature,
        "implementation": implementation(),
        "environment": env,
        "leads": comparison,
    }
