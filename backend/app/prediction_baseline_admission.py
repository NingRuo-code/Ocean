"""Interpret the pinned #144/#145/#181 register for August development use only."""

import hashlib
from datetime import date, timedelta
from typing import Annotated, Literal

from pydantic import Field, ValidationError

from .analysis_support import content_id, decode_controlled_json, read_regular_bytes
from .comparison_models import Identity
from .monthly_models import ClosedModel
from .prediction_asof import timestamp
from .prediction_issuance import BatchId, Registry, reject

Text = Annotated[str, Field(min_length=1, max_length=256)]
Issues = Annotated[list[date], Field(min_length=1, max_length=31)]
DAY = timedelta(days=1)


class DevelopmentRole(ClosedModel):
    issues: Issues
    events: Annotated[list[Text], Field(min_length=1)]
    cutoff: Text
    membership_evidence: Identity


class SourceTiming(ClosedModel):
    source: Text
    version: Text
    evidence: Identity


class Isolation(ClosedModel):
    batch_id: BatchId
    batch_sha256: Identity
    support_id: Text
    isolation_evidence: Identity
    contact_evidence: Identity
    initial_freeze: Identity
    reserved_events: list[Text]
    timing_mode: Literal["verified_as_of", "retrospective_development_replay"]
    source_timing: list[SourceTiming]


class DevelopmentRegister(ClosedModel):
    training_manifest: DevelopmentRole
    validation_manifest: DevelopmentRole
    event_and_spatial_isolation: Isolation
    run_scope: Literal["authorized_development", "isolated_provider_rehearsal"] = (
        "authorized_development"
    )


class PublishedInterval(ClosedModel):
    kind: Literal["activity", "sst", "front"]
    observed_start: Text
    observed_end: Text
    first_available_at: Text


class PublicationEvidence(ClosedModel):
    schema_version: Literal["ocean-reviewed-publication-evidence/v1"]
    source: Text
    version: Text
    publisher_reference: Text
    reviewed_by: Text
    observations: Annotated[list[PublishedInterval], Field(max_length=5500)]


def verify_publication_evidence(registry_path, register, batch):
    """Bind the operator's reviewed publisher evidence to each declared row time."""
    if not register.get("operator_register_sha256"):
        return  # The built-in register has already been pinned by the project inventory.
    binding = register["event_and_spatial_isolation"]
    if binding["timing_mode"] != "verified_as_of":
        return
    cited = {(s["source"], s["version"]): s["evidence"] for s in binding["source_timing"]}
    expected = {}
    for kind, rows in (("activity", batch["rows"]), (None, batch["environment"])):
        for row in rows:
            source_key = row["source"], row["version"]
            intervals = expected.setdefault(source_key, {})
            if row.get("available_at"):
                key = (
                    kind or row["kind"],
                    timestamp(row["observed_start"]),
                    timestamp(row["observed_end"]),
                )
                intervals[key] = timestamp(row["available_at"])
    for (source, version), declared in expected.items():
        try:
            digest = cited[source, version]
            path = registry_path.parent / ("timing-evidence-" + digest[7:] + ".json")
            raw = read_regular_bytes(path, 1_048_576)
            if "sha256:" + hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError("publisher evidence digest differs")
            card = PublicationEvidence.model_validate(decode_controlled_json(raw))
            if (card.source, card.version) != (source, version):
                raise ValueError("publisher evidence version differs")
            reviewed = {}
            for row in card.observations:
                key = row.kind, timestamp(row.observed_start), timestamp(row.observed_end)
                first = timestamp(row.first_available_at)
                if key in reviewed or not key[1] < key[2] <= first:
                    raise ValueError("invalid or repeated publisher interval")
                reviewed[key] = first
            if any(reviewed.get(key) != first for key, first in declared.items()):
                raise ValueError("first publication differs for a declared interval")
        except (OSError, KeyError, ValueError, TypeError):
            raise reject(
                409,
                f"Missing or inconsistent reviewed first-publication evidence: {source} / {version}",
            ) from None


def development_register(base, registry_path):
    """Accept only three development grants from a pinned local operator sidecar.

    The authoritative blinded dates, contacts, and candidate windows always come
    from the checked-in inventory. The client cannot provide or replace them.
    """
    if registry_path is None:
        return base
    try:
        operator = Registry.model_validate(
            decode_controlled_json(read_regular_bytes(registry_path, 65536))
        )
        if operator.development_register_sha256 is None:
            return base
        raw = read_regular_bytes(registry_path.parent / "development-register.json", 65536)
        if hashlib.sha256(raw).hexdigest() != operator.development_register_sha256:
            raise reject(409, "Development register bytes differ from the operator grant")
        approved = DevelopmentRegister.model_validate(decode_controlled_json(raw))
    except (OSError, TypeError, ValueError):
        raise reject(503, "Invalid pinned operator development register") from None
    return {
        **base,
        **approved.model_dump(mode="json"),
        "operator_register_sha256": "sha256:" + operator.development_register_sha256,
    }


def authorize(register, batch):
    """No client-supplied split or scope is accepted. This consumes the existing authority register."""
    try:
        binding = Isolation.model_validate(register.get("event_and_spatial_isolation"))
        roles = {
            key: DevelopmentRole.model_validate(register.get(key + "_manifest"))
            for key in ("training", "validation")
        }
    except ValidationError:
        raise reject(
            409, "Missing approved development memberships, evidence or initial freeze"
        ) from None
    if batch["evidence_kind"] != "authorized_development" or (
        batch["batch_id"],
        batch["batch_sha256"],
        batch["support_id"],
    ) != (binding.batch_id, binding.batch_sha256, binding.support_id):
        raise reject(409, "Registered development batch or same-support version differs")
    versions = {(batch["source"], batch["version"])} | {
        (r["source"], r["version"]) for r in batch["environment"]
    }
    cited = {(v.source, v.version) for v in binding.source_timing}
    if binding.timing_mode == "verified_as_of" and not versions <= cited:
        raise reject(409, "Missing reviewed first-publication evidence for a source version")
    reserved = [
        (date.fromisoformat(w["first_input"]), date.fromisoformat(w["last_target"]))
        for w in register["windows"]
    ]
    if not reserved:
        raise reject(409, "Missing retained-window metadata")
    events = set(binding.reserved_events)
    previous_end = None
    previous_cutoff = None
    protocol = {
        "geometry": batch["geometry"],
        "support_id": batch["support_id"],
        "register_sha256": content_id(register),
        "source_binding": binding.model_dump(mode="json"),
    }
    windows = {}
    for key, role in roles.items():
        name = "train" if key == "training" else key
        first = min(role.issues) - 3 * DAY
        last = max(role.issues) + 3 * DAY
        try:
            cutoff = timestamp(role.cutoff)
        except ValueError:
            raise reject(422, "Invalid development cutoff in register") from None
        if (
            len(set(role.issues)) != len(role.issues)
            or events.intersection(role.events)
            or first < date(2024, 8, 1)
            or last > date(2024, 8, 31)
            or any(first <= end and start <= last for start, end in reserved)
            or previous_end
            and first <= previous_end
            or previous_cutoff
            and previous_cutoff >= timestamp(str(first) + "T00:00:00Z")
        ):
            raise reject(422, "Unapproved, overlapping or shared development support")
        if cutoff < timestamp(str(first) + "T00:00:00Z"):
            raise reject(422, "Development cutoff precedes inputs")
        if any(
            last < start and cutoff >= timestamp(str(start) + "T00:00:00Z") for start, _ in reserved
        ):
            raise reject(422, "Development label cutoff reaches a reserved window")
        events.update(role.events)
        previous_end, previous_cutoff = last, cutoff
        protocol[name] = role.model_dump(mode="json")
        windows[name] = {
            "issues": [str(i) for i in role.issues],
            "first_input": str(first),
            "last_target": str(last),
            "events": sorted(role.events),
        }
    return protocol, windows, binding.timing_mode
