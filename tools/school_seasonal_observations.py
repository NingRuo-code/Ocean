"""Export observed effort for the registered school development cells and historical dates."""
import argparse
import hashlib
import json
import os
import tempfile
from datetime import date, timedelta
from pathlib import Path


def encode(data):
    return json.dumps(data,sort_keys=True,separators=(",",":"),allow_nan=False).encode()


def export(lab, request):
    cells = set(request["cells"])
    if request["sample_sha256"] != "1673b2e6641573d91552d3a381081abf2f2e3cc6fff88ed83fd6166b44f3162a" or not cells or any(
            type(c) != int or not 0 <= c < 13824 for c in cells):
        raise ValueError("Unexpected development footprint")
    folder = lab/"outputs/regional-observed-effort-v1"
    index = json.loads((folder/"checked.json").read_bytes())
    source = {}
    for month in (8,9,10):
        path=lab/"outputs/training-intake-2023"/f"2023-{month:02}"/"checkpoint.json"
        source.update({d:r["gfw"]["sha256"] for d,r in json.loads(path.read_bytes()).items()})
    days = {}
    for i in range(58):
        day = str(date(2023,8,18)+timedelta(days=i))
        row = index[day]
        path = (folder/row["file"]).resolve()
        if not path.is_relative_to(folder.resolve()):
            raise ValueError("Unexpected product path")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != row["sha256"]:
            raise ValueError("Product hash mismatch on "+day)
        values = json.loads(raw)
        if (values["date"] != day or row["source_sha256"] != source[day] or values["source_sha256"] != source[day]
                or values["columns"] != ["cell","vessel_hours","fishing_hours"]):
            raise ValueError("Source date, identity or units differ on "+day)
        observed = [[c,h] for c,v,h in values["cells"] if c in cells and v>0]
        if any(h<0 for _,h in observed) or len({c for c,_ in observed}) != len(observed):
            raise ValueError("Invalid historical measurement")
        days[day] = {"original":source[day],"product":row["sha256"],"observed":observed}
    return {"request":request,"days":days}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("request",type=Path)
    p.add_argument("output",type=Path)
    p.add_argument("--lab",type=Path,default=Path.home()/"ocean-lab")
    args=p.parse_args()
    body=encode(export(args.lab,json.loads(args.request.read_bytes())))
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        file=Path(tmp)/"result.json"
        file.write_bytes(body)
        if args.output.exists():
            if args.output.read_bytes()!=body:
                raise ValueError("An earlier export differs")
        else:
            os.link(file,args.output)
    print(len(body),hashlib.sha256(body).hexdigest())
