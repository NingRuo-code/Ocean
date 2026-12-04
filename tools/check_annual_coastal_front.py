"""Check the specific 3459 coastal gap against historical daily NOAA observations."""
import argparse
import json
from datetime import date, datetime, timezone
from pathlib import Path

import h5py
import numpy as np
import requests

from audit_classroom_acspo import quality, rollup
from fetch_classroom_acspo import FIELDS
from fetch_classroom_acspo_historical import ArchiveReader, source_attr
from freeze_classroom_july import immutable, json_bytes


def check(day, directory, provider):
    with requests.Session() as session:
        reader=ArchiveReader(day,directory/"blocks",session,provider)
        with h5py.File(reader,"r") as ds:
            if source_attr(ds["time"].attrs["units"])!="seconds since 1981-01-01 00:00:00":
                raise ValueError("Unexpected native time base")
            utc=int(ds["time"][0])+int(datetime(1981,1,1,tzinfo=timezone.utc).timestamp())
            if datetime.fromtimestamp(utc,timezone.utc).isoformat()!=day.isoformat()+"T12:00:00+00:00":
                raise ValueError("Different original date")
            xs,ys=ds["lon"][:],ds["lat"][:]
            ix=np.flatnonzero((xs>118.8)&(xs<118.9))
            iy=np.flatnonzero((ys>24.9)&(ys<25.0))
            if not (np.allclose(xs[ix],118.81+.02*np.arange(5),atol=.00003,rtol=0)
                    and np.allclose(ys[iy],24.99-.02*np.arange(5),atol=.00003,rtol=0)):
                raise ValueError("Source alignment differs")
            window=(0,slice(iy[0],iy[-1]+1),slice(ix[0],ix[-1]+1))
            q=ds["quality_level"][window][::-1]
            if (q[2:,2:]==5).any():
                fields={k:ds[k][window][::-1] for k in FIELDS}
                valid,_=quality(fields)
                values=rollup(valid,fields["sst_front_position"]==1)
                status,support,positive,contained=(int(a[1,1]) for a in values)
            else:
                status=support=positive=contained=0
            row=dict(day=day.isoformat(),cell=3459,lon=118.875,lat=24.975,
                     source=reader.url,etag=reader.etag,utc=utc,quality_levels=q[2:,2:].tolist(),
                     state=["unresolved","fully_valid_no_detection","contained_front_detected"][status],
                     qualified_units_of_25=support,positive_units=positive,contained_positive=contained)
    immutable(directory/(day.isoformat()+".json"),json_bytes(row))
    return row


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("output",type=Path)
    p.add_argument("days",type=date.fromisoformat,nargs="+")
    p.add_argument("--provider",choices=("ncei","star"),default="star")
    a=p.parse_args()
    a.output.mkdir(parents=True,exist_ok=True)
    for d in a.days:
        print(check(d,a.output,a.provider)["state"],d,flush=True)
