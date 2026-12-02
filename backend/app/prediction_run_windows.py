"""Inspect signed development memberships without fitting or reading holdout labels."""

from collections import Counter
from datetime import date, timedelta

from .prediction_asof import select_inputs, timestamp
from .prediction_issuance import baseline_values

DAY = timedelta(days=1)


def declared_versions(batches, binding):
    versions = {}
    evidence = {
        (r["source"], r["version"]): r["evidence"] for r in (binding or {}).get("source_timing", [])
    }
    for batch in batches:
        for kind, records in (("activity", batch["rows"]), (None, batch["environment"])):
            for row in records:
                key = (kind or row["kind"], row["source"], row["version"])
                if key not in versions:
                    versions[key] = {
                        "kind": key[0],
                        "source": key[1],
                        "version": key[2],
                        "declared": 0,
                        "availability_unknown": 0,
                        "first_publication_evidence": evidence.get(key[1:]),
                    }
                field = "declared" if row.get("available_at") else "availability_unknown"
                versions[key][field] += 1
    return [versions[key] for key in sorted(versions)]


def window_counts(batch=None, protocol=None):
    output, clocks = {}, []
    labels = {r["date"]: r for r in batch["rows"]} if batch else {}
    for role in ("train", "validation"):
        leads = [
            {
                "lead": lead,
                "opportunities": 0,
                "b0_windows": 0,
                "b1_windows": 0,
                "excluded": {},
                "rows": [],
            }
            for lead in (1, 2, 3)
        ]
        output[role] = leads
        if protocol is None:
            continue
        cutoff = timestamp(protocol[role]["cutoff"])
        for issue in protocol[role]["issues"]:
            clock = select_inputs(batch["rows"], batch["environment"], issue + "T12:00:00Z")
            values = baseline_values(clock)
            clocks.append(
                {
                    "role": role,
                    "issue": issue,
                    "cutoff": clock["cutoff"],
                    "selected_inputs_sha256": clock["selected_inputs_sha256"],
                    "missing_activity_days": clock["missing_activity_days"],
                    "inputs": [
                        {k: v for k, v in r.items() if k not in ("value", "release_lag_seconds")}
                        for r in clock["inputs"]
                    ],
                }
            )
            for summary in leads:
                target = str(date.fromisoformat(issue) + summary["lead"] * DAY)
                row = labels.get(target)
                reasons = []
                if not row:
                    reasons.append("target_day_missing")
                elif not row["available_at"]:
                    reasons.append("target_availability_unknown")
                elif timestamp(row["available_at"]) > cutoff:
                    reasons.append("target_after_partition_cutoff")
                elif row["intensity"] is None:
                    reasons.append(row["reason"])
                label_ok = not reasons
                for name, value in values.items():
                    if value is None:
                        reasons.append(name + "_insufficient_asof_history")
                    elif label_ok:
                        summary[name.lower() + "_windows"] += 1
                summary["opportunities"] += 1
                summary["rows"].append(
                    {
                        "issue": issue,
                        "target_date": target,
                        "input_cutoff": clock["cutoff"],
                        "target_available_at": row["available_at"] if row else None,
                        "partition_cutoff": protocol[role]["cutoff"],
                        "reasons": reasons,
                    }
                )
        for summary in leads:
            summary["excluded"] = dict(
                Counter(reason for row in summary["rows"] for reason in row["reasons"])
            )
    return output, clocks
