"""Fetch independently CRC-checked daily members using validated HTTP ZIP ranges."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import struct
import time
import zlib

import requests

URL='https://zenodo.org/api/records/20356239/files/front_intensity_2024.zip/content'
SIZE=2373281907


def read_range(start,end):
    for attempt in range(4):
        try:
            r=requests.get(URL,headers={'Range':f'bytes={start}-{end}'},timeout=(20,100))
            r.raise_for_status()
            if r.status_code!=206 or r.headers.get('Content-Range')!=f'bytes {start}-{end}/{SIZE}' or len(r.content)!=end-start+1:
                raise ValueError('Server did not return the requested byte range')
            return r.content
        except (requests.RequestException,ValueError):
            if attempt==3:raise
            time.sleep(2**attempt)


def directory():
    tail=read_range(SIZE-65536,SIZE-1)
    at=tail.rfind(b'PK\x05\x06')
    if at<0:raise ValueError('Missing ZIP end record')
    _,disk,cd_disk,n_disk,n,size,offset,comment=struct.unpack_from('<4s4H2IH',tail,at)
    if disk or cd_disk or n!=n_disk or n!=366:raise ValueError('Unexpected annual archive')
    raw=tail[offset-(SIZE-65536):offset-(SIZE-65536)+size] if offset>=SIZE-65536 else read_range(offset,offset+size-1)
    result={};pos=0
    while pos<len(raw):
        h=struct.unpack_from('<4s6H3I5H2I',raw,pos)
        if h[0]!=b'PK\x01\x02':raise ValueError('Invalid central record')
        name=raw[pos+46:pos+46+h[10]].decode('utf8')
        result[name]={'method':h[4],'crc32':h[7],'compressed':h[8],'bytes':h[9],'offset':h[16]}
        pos+=46+sum(h[10:13])
    if len(result)!=366:raise ValueError('Invalid member calendar')
    return result


def fetch_member(item,dest):
    name,info=item;target=dest/name
    if target.exists():
        raw=target.read_bytes()
        if len(raw)==info['bytes'] and zlib.crc32(raw)==info['crc32']:
            return name,hashlib.sha256(raw).hexdigest(),'cached'
        raise ValueError('Existing source member differs: '+name)
    # The range includes enough space for the complete local name and extra fields.
    header=read_range(info['offset'],info['offset']+29)
    h=struct.unpack('<4s5H3I2H',header)
    if h[0]!=b'PK\x03\x04' or h[3]!=info['method']:raise ValueError('Local ZIP header differs')
    start=info['offset']+30+h[-2]+h[-1]
    compressed=read_range(start,start+info['compressed']-1)
    raw=zlib.decompress(compressed,-15) if info['method']==8 else compressed
    if len(raw)!=info['bytes'] or zlib.crc32(raw)!=info['crc32']:raise ValueError('Member CRC failed')
    temporary=target.with_suffix('.tmp');temporary.write_bytes(raw);temporary.replace(target)
    return name,hashlib.sha256(raw).hexdigest(),'downloaded'


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('output',type=Path)
    p.add_argument('--workers',type=int,default=10);p.add_argument('--days',nargs='+');a=p.parse_args()
    a.output.mkdir(parents=True,exist_ok=True);index=directory()
    (a.output/'archive-directory.json').write_text(json.dumps({'url':URL,'size':SIZE,'members':index},indent=2),encoding='utf8')
    if a.days:index={n:v for n,v in index.items() if n[16:24] in {d.replace('-','') for d in a.days}}
    hashes={}
    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        jobs=[pool.submit(fetch_member,item,a.output) for item in sorted(index.items())]
        for f in as_completed(jobs):
            name,sha,status=f.result();hashes[name]=sha
            (a.output/'download-progress.json').write_text(json.dumps({'complete':len(hashes),'expected':len(index),'last':name,'sha256':hashes},indent=2),encoding='utf8')
            if len(hashes)%10==0 or len(hashes)==len(index):print(len(hashes),'/',len(index),name,status,flush=True)
    (a.output/'source-sha256.json').write_text(json.dumps(hashes,indent=2),encoding='utf8')


if __name__=='__main__':main()
