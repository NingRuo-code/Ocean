"""Build the private, portable school intake kit for the 2023 training year."""
import argparse
import hashlib
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def build(output):
    names = ["tools/"+s+".py" for s in ("intake_training_effort","classroom_source_inventory",
             "fetch_august_archive_members","verify_august_archive_members","resume_classroom_intake",
             "school_training_month","school_training_queue")]
    names += ["docs/data/august-2024-archive-members.json",
              "docs/reports/ocean-central20-noaa-water-flags.json",
              "data/processed/intake-20261104/front-zip-central-directory.bin"]
    files = {n:(ROOT/n).read_bytes() for n in names}
    files["sha256.json"] = json.dumps({n:hashlib.sha256(v).hexdigest() for n,v in files.items()},
                                     sort_keys=True).encode()
    output.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(output,"w") as archive:
        for name, value in sorted(files.items()):
            archive.writestr(zipfile.ZipInfo(name),value,compress_type=zipfile.ZIP_DEFLATED)
    print(hashlib.sha256(output.read_bytes()).hexdigest(),output.stat().st_size)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("output",type=Path)
    build(p.parse_args().output)
