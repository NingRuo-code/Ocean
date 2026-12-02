"""Check the offline B7 acceptance and the browser's date catalog before serving a verified release."""

import hashlib
import json
import re


def verify_classroom_catalog(manifest, browser):
    demo = manifest["desktop_demo"]
    catalog = demo["catalog"]
    receipt = demo["acceptance"]
    prefix = b"window.OceanClassroomDates="
    if not browser.startswith(prefix) or not browser.endswith(b";") or json.loads(browser[len(prefix):-1]) != catalog:
        raise ValueError("Verified browser and API date catalogs differ")
    stamp = json.dumps(receipt, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if (catalog["stage"] != "verified" or receipt["schema"] != "ocean-classroom-acceptance/v1"
            or catalog["acceptance_sha256"] != hashlib.sha256(stamp).hexdigest()
            or not re.fullmatch(r"[0-9a-f]{64}",receipt["candidate_sha256"])
            or not re.fullmatch(r"sha256:[0-9a-f]{64}",receipt["candidate_release_id"])
            or catalog["default_day"] not in catalog["days"] or receipt["days"].keys() != catalog["days"].keys()):
        raise ValueError("Missing or inconsistent verified date acceptance")
    for day, entry in catalog["days"].items():
        proof = receipt["days"][day]
        layers = entry["products"]
        if (set(layers) != {"front","sst","prediction","effort"} or proof["products"] != layers
                or set(proof["raw_sha256"]) != {"gfw","front","sst"}):
            raise ValueError(f"{day} lacks matching four-layer and original-source receipts")
        for value in (*proof["raw_sha256"].values(),proof["b7_sha256"],proof["cells_sha256"],
                      proof["mask_sha256"],proof["weights_sha256"],proof["forecast_audit_sha256"]):
            if not re.fullmatch(r"[0-9a-f]{64}",value):
                raise ValueError(f"{day} has an invalid evidence digest")
        if any(manifest["files"].get(v["file"]) != v["sha256"] for v in layers.values()):
            raise ValueError(f"{day} has an unbound day product")
