"""Paired-model study on the existing owner evaluation, issuance and score ledger."""

from datetime import date
from typing import Literal

from . import prediction_candidates as candidates
from . import prediction_evaluation as evaluation
from . import prediction_issuance as issuance
from .analysis_support import content_id
from .synthetic_run_store import RunStoreError

SUPPORT = "paired-model-circle20/v1"
TARGETS = ("target-model-later", "target-model-earlier", "target-model-revised")
PARTITION = {
    **evaluation.PARTITION,
    "support_id": SUPPORT,
    "evidence": "authored-CC0-paired-calendar/v1",
    "train": {
        "issues": [str(date(2024, 7, d)) for d in range(12, 32)],
        "events": ["model-train"],
        "cutoff": "2024-08-04T12:00:00Z",
    },
    "validation": {
        "issues": [str(date(2024, 8, d)) for d in range(10, 17)],
        "events": ["model-validation"],
        "cutoff": "2024-08-20T12:00:00Z",
    },
    "test": {"issues": ["2024-08-26", "2024-08-27", "2024-08-28"], "events": ["model-test"]},
}


class Action(evaluation.Action):
    target_batch: (
        Literal["target-model-later", "target-model-earlier", "target-model-revised"] | None
    ) = None


class ModelEvaluation(evaluation.Evaluation):
    development_key = "model-development"
    history_key = "model-history"
    targets = TARGETS
    partition = PARTITION
    method_version = candidates.PROTOCOL

    def compare(self, db, dev):
        def save_card(card):
            identity = content_id(card)
            self.store.save(db, "artifact:" + identity, card)
            return identity

        return candidates.train_and_compare(dev, save_card)

    def develop(self, db):
        # A repeated read must not refit. Recheck the registered development identity.
        batch = self.source(self.development_key)
        existing = self.store.get(db, "baseline")
        if existing:
            if batch["batch_sha256"] != existing["data"]["batch_sha256"]:
                raise issuance.reject(409, "Development batch changed")
            self.verify_protocol(existing["data"])
            return existing["data"]
        roles = evaluation.members(self.partition, SUPPORT)
        if (
            batch["support_id"] != SUPPORT
            or batch["geometry"] != self.partition["geometry"]
            or batch["evidence_kind"] != "synthetic_development"
        ):
            raise issuance.reject(409, "Model study support or scope differs")
        dev = evaluation.development_baselines(
            batch, self.partition, roles, "synthetic_development"
        )
        return {**dev, "comparison": self.compare(db, dev)}

    def compare_authorized(self, request, baseline_service):
        dev = baseline_service.authorized_development(request)
        key = "authorized-models:" + content_id(
            [
                dev["id"],
                candidates.implementation(),
                candidates.models.environment(),
                candidates.RULES,
            ]
        )
        with self.store.connection(write=True) as db:
            existing = self.store.get(db, key)
            if existing:
                return existing
            return self.store.save(
                db,
                key,
                {
                    "baseline_id": dev["id"],
                    "scope": dev["data"]["scope"],
                    "run_scope": dev["data"].get("run_scope", "authorized_development"),
                    "comparison": self.compare(db, dev["data"]),
                },
            )

    def verify_protocol(self, dev):
        super().verify_protocol(dev)
        comp = dev["comparison"]
        if (
            comp["feature_id"] != content_id(candidates.RULES)
            or comp["implementation"] != candidates.implementation()
            or comp["environment"] != candidates.models.environment()
        ):
            raise issuance.reject(409, "Frozen feature contract, version or environment differs")

    def select(self, dev):
        rows = dev["comparison"]["leads"]
        if any(r["method"] is None for r in rows):
            raise issuance.reject(
                409, "Insufficient complete time-validation pairs to select all three leads"
            )
        return [
            {
                "lead": r["lead"],
                "method": r["method"],
                "artifact_id": r["artifacts"][r["method"]],
                "members": r["reference_issues"],
                "validation_mae": r["metrics"][r["method"]]["selection_mae"],
            }
            for r in rows
        ]

    def model_reference(self, choices):
        return {
            "model_protocol": self.method_version,
            "artifact_ids": [c["artifact_id"] for c in choices],
            "feature_id": content_id(candidates.RULES),
        }

    def load_card(self, db, method, lead, identity):
        try:
            artifact = self.store.get(db, "artifact:" + identity)
        except RunStoreError:
            raise issuance.reject(409, "Model artifact digest differs") from None
        if not artifact:
            raise issuance.reject(409, "Missing frozen model artifact")
        card = artifact["data"]
        if artifact["id"] != identity or card["lead"] != lead or card["method"] != method:
            raise issuance.reject(409, "Model artifact digest or lead differs")
        if card["feature_id"] != content_id(candidates.RULES):
            raise issuance.reject(409, "Frozen feature contract differs")
        return card

    def forecast_values(self, db, choices, opts):
        return [
            candidates.predict(
                self.load_card(db, c["method"], c["lead"], c["artifact_id"]), opts["as_of"]
            )
            for c in choices
        ]

    def freeze_plan(self, db, baseline_record):
        plan = super().freeze_plan(db, baseline_record)
        comp = baseline_record["data"]["comparison"]
        for lead in comp["leads"]:
            for method, identity in lead["artifacts"].items():
                self.load_card(db, method, lead["lead"], identity)
        return {
            **plan,
            "scope": "synthetic_paired_model_freeze",
            "comparison_id": content_id(comp),
            "feature_id": comp["feature_id"],
            "model_environment": comp["environment"],
            "model_implementation": comp["implementation"],
            "candidate_artifacts": [r["artifacts"] for r in comp["leads"]],
            "selection": comp["rules"]["selection"],
            "rules": comp["rules"],
            "transform": "training medians; ridge training standardization",
            "seed": comp["rules"]["seed"],
            "fit": "one fixed fit per arm per lead",
        }

    def replay(self):
        with self.store.connection() as db:
            freeze = self.store.get(db, "freeze")
            group = self.store.get(db, "issuances")
            if not freeze or not group:
                raise issuance.reject(409, "No issued model experiment to replay")
            self.verify_protocol(self.store.get(db, "baseline")["data"])
            results = []
            for run in group["data"]["runs"]:
                record = self.issuances.read(run["id"])
                original = record["result"]["prediction"]
                opts = issuance.options(
                    self.imports,
                    self.registry,
                    issuance.IssuanceRequest(batch_id=self.history_key, issue_date=run["issue"]),
                )
                if (
                    opts["input_sha256"] != original["freeze"]["source_input_sha256"]
                    or original["freeze"]["freeze_id"] != freeze["id"]
                    or any(
                        original["freeze"].get(k) != v
                        for k, v in self.model_reference(freeze["data"]["choices"]).items()
                    )
                ):
                    raise issuance.reject(409, "Saved issuance and frozen source differ")
                values = self.forecast_values(db, freeze["data"]["choices"], opts)
                days = [
                    {
                        "lead_days": lead,
                        "target_date": str(
                            date.fromisoformat(run["issue"]) + lead * evaluation.DAY
                        ),
                        "intensity": v,
                    }
                    for lead, v in enumerate(values, 1)
                ]
                digest = content_id({**original, "as_of": opts["as_of"], "days": days})
                if digest != run["prediction_sha256"]:
                    raise issuance.reject(409, "Replayed model prediction differs from issuance")
                results.append({"id": run["id"], "prediction_sha256": digest, "days": days})
            return {"freeze_id": freeze["id"], "runs": results}

    def artifacts(self):
        with self.store.connection() as db:
            freeze = self.store.get(db, "freeze")
            if not freeze:
                raise issuance.reject(409, "Freeze the comparison before exporting artifacts")
            manifest = []
            for lead, entries in enumerate(freeze["data"]["candidate_artifacts"], 1):
                for method, digest in entries.items():
                    card = self.load_card(db, method, lead, digest)
                    manifest.append({"id": digest, "method": method, "lead": lead, "card": card})
            return {
                "freeze_id": freeze["id"],
                "choices": freeze["data"]["choices"],
                "artifacts": manifest,
            }
