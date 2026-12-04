"""Serve retrospective front observations for one authorized day and one requested cell."""
import json
import math
from bisect import bisect_left
from datetime import date
from functools import lru_cache

from fastapi import APIRouter, HTTPException, Path, Response


def create_front_router(root, catalog, release):
    router = APIRouter()
    directory = root/"front-strength"
    index = json.loads((directory/"index.json").read_bytes())
    thermal = json.loads((root/"thermal-observations.json").read_bytes())
    xs, ys = index["longitude"], index["latitude"]

    @lru_cache(maxsize=4)
    def grid(day):
        data = (directory/(day+".bin")).read_bytes()
        if len(data) != len(xs)*len(ys):
            raise ValueError("Front intensity dimensions changed")
        return memoryview(data).cast("b")

    @router.get("/api/classroom/dates/{day}/cells/{cell}/front-observations")
    def observations(day: date, response: Response, cell: int = Path(ge=0,lt=13824)):
        iso = day.isoformat()
        if iso not in catalog["days"]:
            raise HTTPException(404,"所选日期尚未开放")
        x, y = 118 + (cell % 128)/4, 18 + (cell // 128)/4
        codes = grid(iso)
        pixels = [codes[j*len(xs)+i] for j in range(bisect_left(ys,y),bisect_left(ys,y+.25))
                  for i in range(bisect_left(xs,x),bisect_left(xs,x+.25))]
        values = [10**((c+100)/100)-1 for c in pixels if c!=-128]
        response.headers["Cache-Control"] = "no-store"
        return {"day":iso,"cell":cell,"release_id":release,"mode":"retrospective_only",
                "total_pixels":len(pixels),"valid_pixels":len(values),"unit":"degC/100 km",
                "mean":math.fsum(values)/len(values) if values else None,
                "source_sha256":index["days"][iso],"source":"Xing V1.0",
                "thermal":thermal.get(iso,{}).get(str(cell))}
    return router
