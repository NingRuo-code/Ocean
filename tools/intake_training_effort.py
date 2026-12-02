"""Inventory and load GFW v3 daily fleet effort for the 2023 historical training year."""
import argparse
import hashlib
import io
import json
import struct
import zipfile
from datetime import date, timedelta
from pathlib import Path

from classroom_source_inventory import member_lock
from fetch_august_archive_members import member_bytes, publish, read_range
from verify_august_archive_members import check_member


ARCHIVE = dict(record="14982712", archive="fleet-daily-csvs-100-v3-2023.zip",
               archive_bytes=3353682014, publisher_md5="61fd7e282e194814c0586aa90778fdab",
               central_directory_offset=3353649684)
DIRECTORY_DIGEST = "c7d8ec8852b16974daa9a95a43316e49c568ec69d6dec877045edaeaddf714d1"


def catalog(state):
    state.mkdir(parents=True, exist_ok=True)
    path = state/"gfw-2023-directory.bin"
    if not path.exists():
        url = "https://zenodo.org/records/14982712/files/"+ARCHIVE["archive"]+"?download=1"
        start = ARCHIVE["central_directory_offset"]
        data = read_range(url, ARCHIVE["archive_bytes"], start, start+32232)
        if hashlib.sha256(data).hexdigest() != DIRECTORY_DIGEST:
            raise ValueError("Publisher directory changed")
        publish(path, data)
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != DIRECTORY_DIGEST:
        raise ValueError("Stored directory changed")
    end = struct.pack("<4s4H2IH",b"PK\x05\x06",0,0,365,365,len(data),0,0)
    with zipfile.ZipFile(io.BytesIO(data+end)) as container:
        entries = {e.filename: e for e in container.infolist()}
    if len(entries) != 365:
        raise ValueError("Incomplete year")
    rows = {}
    for offset in range(365):
        day = str(date(2023,1,1)+timedelta(days=offset))
        name = f"fleet-daily-csvs-100-v3-{day}.csv"
        e = entries[name]
        rows[day] = dict(name=name,raw_bytes=e.file_size,compressed_bytes=e.compress_size,
                         crc32=f"{e.CRC:08x}",header_offset=e.header_offset)
    return rows


def run(raw, state, first, last, limit):
    raw.mkdir(parents=True,exist_ok=True)
    raw = raw.resolve()
    state.mkdir(parents=True,exist_ok=True)
    with member_lock(state/"intake.lock"):
        rows = catalog(state)
        metadata = dict(archive=ARCHIVE, directory_sha256=DIRECTORY_DIGEST, license="CC BY-NC 4.0",
                        product="GFW daily fleet v3, 0.01 degree, UTC, fishing_hours", days=rows)
        index = json.dumps(metadata,sort_keys=True,indent=2).encode()
        inventory = state/"inventory.json"
        if not inventory.exists():
            publish(inventory,index)
        elif inventory.read_bytes() != index:
            raise ValueError("Conflicting historical inventory")
        if limit == 0: return
        done = 0
        for day, item in rows.items():
            if not first <= day <= last: continue
            relative = Path("fishing-source/v3-zenodo-14982712") / item["name"]
            with member_lock(raw/".ocean-intake-locks"/f"gfw-{day}.lock"):
                status, digest = check_member(raw,relative,item["raw_bytes"],item["crc32"])
                if status == "missing":
                    blob = member_bytes("gfw",ARCHIVE,item,item["name"],whole_range=True)
                    if not blob.startswith(b"date,") or day.encode() not in blob[:800]:
                        raise ValueError("Source content differs from its named UTC date")
                    publish(raw/relative,blob)
                    status,digest=check_member(raw,relative,item["raw_bytes"],item["crc32"])
                    done += 1
                if status != "matched":
                    raise ValueError(f"{day}: {status}")
                value = json.dumps(dict(day=day,sha256=digest,crc32=item["crc32"],bytes=item["raw_bytes"],
                                        file=relative.as_posix()),sort_keys=True).encode()
                receipt = state/"verified"/(day+".json")
                if not receipt.exists(): publish(receipt,value)
                elif receipt.read_bytes()!=value: raise ValueError("Conflicting daily receipt")
                print(day,digest,flush=True)
                if done >= limit: break


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw",type=Path,required=True)
    parser.add_argument("--state",type=Path,required=True)
    parser.add_argument("--first",type=date.fromisoformat,default=date(2023,1,1))
    parser.add_argument("--last",type=date.fromisoformat,default=date(2023,12,31))
    parser.add_argument("--limit",type=int,default=1)
    opts=parser.parse_args()
    if not date(2023,1,1)<=opts.first<=opts.last<=date(2023,12,31) or opts.limit<0:
        parser.error("Expected a range within 2023 and a nonnegative new-member limit")
    run(opts.raw,opts.state,str(opts.first),str(opts.last),opts.limit)
