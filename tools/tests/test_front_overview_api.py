import json
import sys
import tempfile
import unittest
from pathlib import Path
from fastapi import FastAPI
from fastapi.testclient import TestClient
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'backend'))
from app.front_overview import create_router

class FrontOverviewTests(unittest.TestCase):
    def test_single_day_from_bundle_and_missing_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);name='frontend/prototype/assets/front-overview/2024-01-01-abc.js'
            path=root/name;path.parent.mkdir(parents=True)
            rows=[{'date':day,'grid':{'nx':360,'ny':180},'cold_side_rle':[[0,0,i+1]],'warm_side_rle':[],'front_band_rle':[]}
                  for i,day in enumerate(['2024-01-01','2024-01-02'])]
            path.write_text('\n'.join('window.OceanGlobalFronts.receive('+json.dumps(r['date'])+','+json.dumps(r)+');' for r in rows),encoding='utf8')
            app=FastAPI();app.include_router(create_router(root,{'files':{name:'verified-on-startup'}},'test'))
            client=TestClient(app)
            for row in rows:
                actual=client.get('/api/front-overview/'+row['date'])
                self.assertEqual(actual.status_code,200)
                result=actual.json();self.assertEqual(result.pop('release_id'),'test');self.assertEqual(result,row)
                script=client.get('/api/front-overview/'+row['date']+'.js')
                self.assertEqual(script.status_code,200)
                prefix='window.OceanGlobalFronts.receive('+json.dumps(row['date'])+','
                self.assertTrue(script.text.startswith(prefix))
                payload=json.loads(script.text[len(prefix):-2]);payload.pop('release_id')
                self.assertEqual(payload,row)
            self.assertEqual(client.get('/api/front-overview/2024-01-03').status_code,404)
            self.assertEqual(client.get('/api/front-overview/2023-12-31').status_code,404)

if __name__=='__main__':unittest.main()
