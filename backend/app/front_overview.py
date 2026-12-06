"""Read a single published display day from verified overview bundles."""
import json
from datetime import date
from functools import lru_cache
from fastapi import APIRouter, HTTPException, Response

def create_router(root, manifest, release_id):
    router=APIRouter(prefix='/api/front-overview')
    prefix='frontend/prototype/assets/front-overview/'
    names=sorted(n for n in manifest['files'] if n.startswith(prefix) and n.endswith('.js')
                 and len(n.split('/')[-1].split('-')[0])==4 and n.split('/')[-1][4:5]=='-')

    @lru_cache(maxsize=3)
    def load(iso):
        before=[n for n in names if n.split('/')[-1][:10]<=iso]
        if not before:raise HTTPException(404,'该日暂无锋面概览')
        marker='window.OceanGlobalFronts.receive('+json.dumps(iso)+','
        with (root/before[-1]).open(encoding='utf8') as stream:
            for line in stream:
                if line.startswith(marker):
                    data=json.loads(line[len(marker):].strip().removesuffix(');'))
                    if data.get('date')!=iso or data.get('grid',{}).get('nx')!=360:
                        raise ValueError('Front overview identity mismatch')
                    return json.dumps({**data,'release_id':release_id},ensure_ascii=False,separators=(',',':')).encode()
        raise HTTPException(404,'该日暂无锋面概览')

    @lru_cache(maxsize=3)
    def script(iso):
        return b'window.OceanGlobalFronts.receive('+json.dumps(iso).encode()+b','+load(iso)+b');'

    @router.get('/{day}.js')
    def front_overview_script(day:date):
        return Response(script(day.isoformat()),media_type='application/javascript',
                        headers={'Cache-Control':'public, max-age=300'})

    @router.get('/{day}')
    def front_overview(day:date,response:Response):
        # Cache the encoded response too: serializing thousands of run coordinates
        # through the generic response encoder on every hit defeats warm reuse.
        return Response(load(day.isoformat()),media_type='application/json',
                        headers={'Cache-Control':'public, max-age=300'})
    return router
