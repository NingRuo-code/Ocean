"""Per-day evidence and possible August development placements, without opening holdouts."""

from collections import Counter, defaultdict
from datetime import date, timedelta

from . import prediction_issuance as issuance
from .prediction_asof import select_inputs
from .prediction_evaluation import real_conditions
from .prediction_readiness import read_verified

DAY = timedelta(days=1)
ARCHIVE_GAPS = [
    "strict_utc_circle_hours_on_active_support",
    "effective_water_area_time_on_same_support",
    "first_publication_evidence_for_2024_input",
]


def minimum_request():
    return {
        "status": "proposed_dates_require_research_group_approval",
        "first_issue": "2024-08-04T12:00:00Z",
        "history_window": ["2024-08-01", "2024-08-02", "2024-08-03"],
        "minimum_history_example": {"B0": ["2024-08-03"], "B1": ["2024-08-02", "2024-08-03"]},
        "earliest_target": "2024-08-05",
        "last_three_lead_target": "2024-08-07",
        "first_b0_pair_per_role_example": {
            "training_issue": "2024-08-04", "training_target": "2024-08-05",
            "training_cutoff": "2024-08-06T12:00:00Z",
            "validation_issue": "2024-08-11", "validation_target": "2024-08-12",
            "validation_cutoff": "2024-08-13T12:00:00Z",
            "sufficient_observation_days": ["2024-08-03", "2024-08-05", "2024-08-10", "2024-08-12"],
        },
        "all_three_pairs_per_role_example": {
            "training_issue": "2024-08-04", "training_cutoff": "2024-08-08T12:00:00Z",
            "validation_issue": "2024-08-12", "validation_cutoff": "2024-08-16T12:00:00Z",
            "validation_targets": ["2024-08-13", "2024-08-14", "2024-08-15"],
        },
    }


def placement_rows(batch, signed_windows=None):
    """Distinguish issue-time computability from signed, label-available scoring pairs."""
    labels = {r["date"]: r for r in batch["rows"]} if batch else {}
    result = []
    for number in range(4, 29):
        issue = date(2024, 8, number)
        issue_day = issue.isoformat()
        clock = select_inputs(list(labels.values()), batch["environment"] if batch else [], issue_day + "T12:00:00Z")
        values = issuance.baseline_values(clock)
        by_day = defaultdict(list)
        for item in clock["inputs"]:
            if item["kind"] == "activity" and not item["selected"]:
                by_day[item["observed_start"][:10]].append(item["reason"])
        history_gaps = {
            d: sorted(set(by_day[d])) if by_day[d] else ["no_qualified_daily_observation"]
            for d in clock["missing_activity_days"]
        }
        for lead in (1, 2, 3):
            target = (issue + lead * DAY).isoformat()
            row = labels.get(target)
            grant = signed_windows.get((issue_day, lead)) if signed_windows else None
            gaps = []
            if not batch:
                gaps.extend(ARCHIVE_GAPS)
            if not grant:
                gaps.append("unapproved_partition_or_batch_binding")
            if row is None:
                gaps.append("target_daily_label")
            elif row["intensity"] is None:
                gaps.append(row["reason"])
            if row and not row.get("available_at"):
                gaps.append("target_availability_unknown")
            if grant:
                gaps.extend(grant[1]["reasons"])
            result.append({
                "batch_id": batch["batch_id"] if batch else None,
                "issue_date": issue_day, "lead": lead, "target_date": target,
                "input_cutoff": clock["cutoff"],
                "partition": grant[0] if grant else None,
                "partition_cutoff": grant[1]["partition_cutoff"] if grant else None,
                "target_available_at": row.get("available_at") if row else None,
                "missing_history_dates": list(history_gaps),
                "history_exclusions": history_gaps,
                "missing_fields": list(dict.fromkeys(gaps)),
                "b0_history": values["B0"] is not None, "b1_history": values["B1"] is not None,
                "b0_paired": bool(grant and not any(r != "B1_insufficient_asof_history" for r in grant[1]["reasons"])),
                "b1_paired": bool(grant and not grant[1]["reasons"]),
            })
    return result


def august_audit(imports, registry, checked=(), *, conditions=None):
    admitted = {}
    for spec, _ in issuance.registrations(registry).values():
        if spec.scope != "authorized_august_2024_development":
            continue
        issuance.registered(registry, spec.batch_id)
        body = issuance.import_body(spec)
        record = imports.find(body["intent_id"], issuance.content_id(body))
        if record:
            admitted[spec.batch_id] = record["result"]["batch"]
    audit = conditions if conditions is not None else real_conditions(imports, registry)
    tests = audit["run_scope"] == "isolated_provider_rehearsal"
    signed = {
        (row["issue"], lead["lead"]): (role, row)
        for role, leads in audit["lead_windows"].items()
        for lead in leads for row in lead["rows"]
    }
    windows = []
    attempts = {receipt["batch_id"]: receipt for receipt in checked}
    for key, batch in admitted.items():
        windows.extend(placement_rows(batch, signed if batch["batch_sha256"] == audit["admitted_batch_sha256"] else {}))
        attempts[key] = batch["admission_receipt"]
    if not admitted:
        windows = placement_rows(None)
    by_day = defaultdict(list)
    for batch in admitted.values():
        for row in batch["rows"]:
            by_day[row["date"]].append({
                "batch_id": batch["batch_id"], "source": row["source"], "version": row["version"],
                "status": row["status"], "reason": row["reason"], "available_at": row["available_at"],
            })
    archive = read_verified("ocean-central20-august-record-footprint.json")
    days = []
    for row in archive["days"]:
        evidence = by_day[row["date"]]
        qualified = [x for x in evidence if x["status"] in ("valid", "valid_zero")]
        missing = [] if qualified else list(ARCHIVE_GAPS)
        if qualified and not any(x["available_at"] for x in qualified):
            missing = ["first_available_at"]
        blockers = [x["reason"] for x in evidence if x["status"] not in ("valid", "valid_zero")]
        rejected = [item for receipt in attempts.values() if receipt["status"] == "blocked"
                    for item in receipt["issues"] if item["date"] == row["date"]]
        if qualified:
            status = "qualified"
        elif rejected or any(x["status"] == "no_effective_area" for x in evidence):
            status = "excluded"
        elif evidence:
            status = "missing"
        else:
            status = "partial_evidence"
        days.append({"date": row["date"], "status": status,
                     "archived_hours": row["reported_hours"], "archive_sha256": row["source_sha256"],
                     "missing_fields": list(dict.fromkeys(missing + blockers)),
                     "provider_rows": evidence, "rejected_batch_issues": rejected})
    return {
        "schema_version": "ocean-august-window-audit/v1",
        "mode": "isolated_provider_rehearsal" if tests else "august_development_readiness",
        "geometry": archive["geometry"],
        "summary": {
            "qualified_days": audit["qualified_days"], "archived_days": len(days),
            "daily_status_counts": dict(Counter(r["status"] for r in days)),
            "historical_windows": audit["historical_windows"], "admitted_batch_count": len(admitted),
            "approved_pairs_by_lead": {
                str(lead): {m: sum(r[m + "_paired"] for r in windows if r["lead"] == lead) for m in ("b0", "b1")}
                for lead in (1, 2, 3)
            },
            "blockers": audit["blockers"], "timing_mode": audit["timing_scope"],
            "baseline_ready": not audit["blockers"], "baseline_execution_checked": conditions is not None,
            "real_baseline_run": audit["real_baseline_run"] if not tests else None,
            "real_independent_mae": [None, None, None],
        },
        "batch_receipts": list(attempts.values()), "partitions": {
            "train": audit["training_manifest"], "validation": audit["validation_manifest"],
            "binding": audit["admitted_batch_sha256"], "source_versions": audit["source_versions"],
        },
        "days": days, "windows": windows, "minimum_request": minimum_request(),
    }
