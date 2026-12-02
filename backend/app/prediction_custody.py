"""Operator-installed, metadata-only attestations for a blind fixed-circle evaluation.

The process trusts the operator directory and its read-only role credentials. Owners
cannot provide a path, a signer, an authorization, or target bytes to the API.
"""

import hashlib
import hmac
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, ValidationError

from .analysis_support import content_id, decode_controlled_json, read_regular_bytes
from .comparison_models import Identity
from .monthly_models import ClosedModel
from .prediction_asof import timestamp
from .prediction_baseline_admission import SourceTiming
from .prediction_issuance import BatchId, registrations, reject
from .prediction_readiness import inventory

Text = Annotated[str, Field(min_length=1, max_length=256)]
Texts = Annotated[list[Text], Field(min_length=1, max_length=128)]
Dates = Annotated[list[date], Field(min_length=1, max_length=92)]
Scope = Literal["isolated_provider_rehearsal", "authorized_independent"]
DAY = timedelta(days=1)


class BatchGrant(ClosedModel):
    batch_id: BatchId
    sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    title: Text
    authorization_ref: Text
    scope: Scope
    dates: Dates
    revises: BatchId | None = None


class Contact(ClosedModel):
    participant: Text
    viewed: Literal["none", "yes", "unknown"]
    selected: Literal["none", "yes", "unknown"]
    tuned: Literal["none", "yes", "unknown"]
    compared: Literal["none", "yes", "unknown"]


class SelectionReview(ClosedModel):
    comparison_id: Identity
    scope: Scope
    grouped_review_record: Identity
    result: Literal["approved"]
    sampling_unit: Text
    weighting: Text
    primary_endpoint: Text
    inference_limit: Text
    postprocessing: Text


class Evidence(ClosedModel):
    study: BatchId
    scope: Scope
    development_batch: Identity
    history: BatchGrant
    targets: Annotated[list[BatchGrant], Field(min_length=1, max_length=24)]
    issues: Annotated[list[date], Field(min_length=1, max_length=64)]
    support_id: Text
    support_definition_id: Identity
    history_timing_mode: Literal["archive", "verified_as_of"] = "archive"
    history_publication_evidence: list[SourceTiming] = Field(default_factory=list, max_length=128)
    events: Texts
    controls: Texts
    development_controls: Texts
    contacts: Annotated[list[Contact], Field(min_length=1, max_length=128)]
    contact_record: Identity
    isolation_record: Identity
    protocol_record: Identity
    custody_record: Identity
    spatial_basis: Text
    residual_dependence: Text
    earlier_register_resolution: Identity | None = None
    scope_limit: Text
    sealed: Literal[True]


def deny_ordinary_sealed_grant(spec):
    if not os.environ.get("OCEAN_FORMAL_AUTHORITY_DIR"):
        return
    try:
        plan = Evidence.model_validate(document(Authority().folder, "study.json"))
    except (OSError, ValueError, TypeError):
        raise reject(409, "Cannot verify custody metadata before ordinary import") from None
    if any(
        spec.batch_id == g.batch_id or spec.sha256 == g.sha256
        for g in [plan.history, *plan.targets]
    ):
        raise reject(409, "Sealed material cannot use the ordinary catalog")


def document(folder, filename):
    return decode_controlled_json(read_regular_bytes(folder / filename, 256_000), 256_000)


def role_mac(secret, role, signer, purpose, body, signed_at):
    value = content_id([role, signer, purpose, body, signed_at])
    return hmac.digest(bytes.fromhex(secret), value.encode("ascii"), "sha256").hex()


class Authority:
    def __init__(self, folder=None):
        location = folder or os.environ.get("OCEAN_FORMAL_AUTHORITY_DIR")
        if not location or not Path(location).is_absolute():
            raise reject(409, "Missing operator custody directory")
        self.folder = Path(location)

    def attestation(self, purpose, role, body):
        """Verify a local trusted principal's dated approval of exactly this payload."""
        try:
            trust = document(self.folder, "trust.json")
            rec = document(self.folder, purpose + ".json")
            signer = trust[role]["signer"]
            secret = trust[role]["key"]
            if set(trust) != {"group", "custodian", "reviewer"} or not signer.strip():
                raise ValueError
            if (
                len(bytes.fromhex(secret)) < 32
                or len({v["signer"] for v in trust.values()}) != len(trust)
                or len({bytes.fromhex(v["key"]) for v in trust.values()}) != len(trust)
            ):
                raise ValueError
            if (
                rec["signer"] != signer
                or rec["body"] != body
                or timestamp(rec["signed_at"]) > datetime.now(UTC)
            ):
                raise ValueError
            expected = role_mac(secret, role, signer, purpose, body, rec["signed_at"])
            if not hmac.compare_digest(expected, rec["signature"]):
                raise ValueError
            return {"id": content_id(rec), "signer": signer, "signed_at": rec["signed_at"]}
        except (OSError, ValueError, TypeError, KeyError):
            raise reject(409, "Missing or invalid " + purpose + " attestation") from None

    def selection_review(self, plan, study_id, comparison_id):
        try:
            decision = SelectionReview.model_validate(
                document(self.folder, "selection-review.json")
            )
            raw = read_regular_bytes(self.folder / "grouped-review.txt", 262144)
            if (
                decision.comparison_id != comparison_id
                or decision.scope != plan.scope
                or not raw.strip()
                or "sha256:" + hashlib.sha256(raw).hexdigest() != decision.grouped_review_record
            ):
                raise ValueError
        except (OSError, ValueError, TypeError):
            raise reject(
                409, "Missing or mismatched reviewed selection, grouped evidence or inference rule"
            ) from None
        body = decision.model_dump(mode="json")
        signed = self.attestation(
            "review",
            "reviewer",
            {
                "study_id": study_id,
                "comparison_id": comparison_id,
                "selection_review_id": content_id(body),
            },
        )
        return {"decision": body, "signature": signed}

    def admitted(self, dev, ordinary_registry, imports):
        try:
            plan = Evidence.model_validate(document(self.folder, "study.json"))
        except (OSError, ValueError, ValidationError, TypeError):
            raise reject(409, "Missing or invalid custody study metadata") from None
        payload = plan.model_dump(mode="json")
        study_id = content_id(payload)
        sigs = {k: self.attestation(k, k, {"study_id": study_id}) for k in ("group", "custodian")}
        if plan.scope == "authorized_independent" and any(
            s["signer"].startswith("ISOLATED TEST") for s in sigs.values()
        ):
            raise reject(409, "A fixture signer cannot attest an independent research study")
        for field in ("contact_record", "isolation_record", "protocol_record", "custody_record"):
            try:
                proof = read_regular_bytes(self.folder / (field + ".txt"), 262144)
            except (OSError, ValueError):
                raise reject(409, "Missing operator evidence: " + field) from None
            if not proof.strip() or "sha256:" + hashlib.sha256(proof).hexdigest() != getattr(
                plan, field
            ):
                raise reject(409, "Changed operator evidence: " + field)
        if any(
            getattr(row, key) != "none"
            for row in plan.contacts
            for key in ("viewed", "selected", "tuned", "compared")
        ):
            raise reject(409, "Exposure confirmed or uncertain in participant contact record")
        if len({r.participant for r in plan.contacts}) != len(plan.contacts):
            raise reject(409, "Duplicate participant contact record")
        if not dev:
            raise reject(409, "Run and approve the registered development baseline first")
        part = dev["data"]["partition"]
        if (
            dev["data"]["batch_sha256"] != plan.development_batch
            or part["support_id"] != plan.support_id
        ):
            raise reject(409, "Development batch or spatial support differs")
        issues = sorted(plan.issues)
        dates = {d + i * DAY for d in issues for i in (1, 2, 3)}
        windows = dev["data"]["windows"]
        start, end = issues[0] - 3 * DAY, issues[-1] + 3 * DAY
        for role in ("train", "validation"):
            other = windows[role]
            if (
                start <= date.fromisoformat(other["last_target"])
                and date.fromisoformat(other["first_input"]) <= end
            ):
                raise reject(409, "Independent input or target dates overlap " + role)
            if set(plan.events).intersection(other["events"]):
                raise reject(409, "Shared event overlaps " + role)
            if timestamp(part[role]["cutoff"]).date() >= start:
                raise reject(409, "Development label cutoff reaches independent input window")
        if set(plan.controls) & set(plan.development_controls):
            raise reject(409, "Shared control crosses development and independent roles")
        if not set(plan.events) <= set(part["source_binding"]["reserved_events"]):
            raise reject(
                409,
                "Independent event groups were not reserved in the authorized development partition",
            )
        if len(issues) != len(set(issues)):
            raise reject(409, "Repeated issuance membership")
        retained = inventory()["register"]["windows"]
        for window in retained:
            if (
                start <= date.fromisoformat(window["last_target"])
                and date.fromisoformat(window["first_input"]) <= end
            ):
                if plan.scope == "isolated_provider_rehearsal":
                    raise reject(409, "Test trial reaches a retained real candidate")
                try:
                    resolution = document(self.folder, "register-resolution.json")
                    if (
                        content_id(resolution) != plan.earlier_register_resolution
                        or resolution["prior_window"] != window
                        or resolution["study"] != plan.study
                        or resolution["contact_record"] != plan.contact_record
                        or resolution["resolution"] != "group_confirmed_unseen"
                    ):
                        raise ValueError
                except (ValueError, KeyError, OSError, TypeError):
                    raise reject(
                        409, "Missing group resolution of earlier candidate contact status"
                    ) from None
        entries = [plan.history, *plan.targets]
        keys = [e.batch_id for e in entries]
        expected_history = {d - DAY * i for d in issues for i in (1, 2, 3)}
        if len(set(keys)) != len(keys) or any(e.scope != plan.scope for e in entries):
            raise reject(409, "Duplicate batch or custody grant scope differs")
        if not set(plan.history.dates) <= expected_history or dates.intersection(
            plan.history.dates
        ):
            raise reject(409, "History grant contains target or unrelated dates")
        if any(not set(e.dates) <= dates for e in plan.targets):
            raise reject(409, "Target grant contains unregistered dates")
        if any(len(set(e.dates)) != len(e.dates) for e in entries):
            raise reject(409, "Duplicate dates in batch grant")
        originals = {}
        for grant in plan.targets:
            if grant.revises:
                if (
                    grant.revises not in originals
                    or not set(grant.dates) <= originals[grant.revises]
                ):
                    raise reject(409, "Revision does not follow a matching original grant")
            elif any(set(grant.dates) & seen for seen in originals.values()):
                raise reject(409, "Overlapping original target grants")
            else:
                originals[grant.batch_id] = set(grant.dates)
        public = registrations(ordinary_registry)
        if set(keys) & set(public) or {e.sha256 for e in entries} & {
            v.sha256 for v, _ in public.values()
        }:
            raise reject(409, "Private material is also registered in the ordinary catalog")
        for item in imports.catalog():
            saved = imports.read(item["id"])["result"]["batch"]
            if (
                saved["evidence_kind"] == "authorized_development"
                and saved["support_id"] == plan.support_id
                and any(date.fromisoformat(row["date"]) in dates for row in saved["rows"])
            ):
                raise reject(409, "Target was previously imported through ordinary development")
        return plan, {
            "study_id": study_id,
            "scope": plan.scope,
            "participants": [r.participant for r in plan.contacts],
            "signatures": sigs,
            "development_id": dev["id"],
            "partition_id": content_id(part),
            "input_start": str(start),
            "target_end": str(end),
            "blockers": [],
        }
