"""The map returns all approved recorded cells; never estimates or invented zeroes."""
import sys
import unittest
from pathlib import Path
from fastapi import FastAPI
from fastapi.testclient import TestClient
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'backend'))
from app.classroom_queries import create_router

class EffortMapTests(unittest.TestCase):
    def setUp(self):
        day='2024-07-28';name=f'frontend/prototype/data/effort/{day}.json'
        config={'files':{name:'registered'},'desktop_demo':{'catalog':{'stage':'scoped-public',
          'days':{day:{'products':{'effort':{'sha256':'registered'}}}}}}}
        def reader(day):
            return {'source_sha256':'source','cells':[
              {'lon':118.125,'lat':18.125,'hours':0},
              {'lon':149.875,'lat':44.875,'hours':12.5}],
              'estimated_cells':[{'cell':3,'hours':99}]}
        app=FastAPI();app.include_router(create_router(Path.cwd(),config,'test-release',reader))
        self.client=TestClient(app)

    def test_all_recorded_cells_and_real_zero_are_retained(self):
        r=self.client.get('/api/classroom/dates/2024-07-28/effort-map')
        self.assertEqual(r.status_code,200);data=r.json()
        self.assertEqual([c['hours'] for c in data['cells']],[0,12.5])
        self.assertEqual([c['cell'] for c in data['cells']],[0,13823])
        self.assertEqual(data['unit'],'fishing_hours')
        self.assertEqual(data['bbox'],[118,18,150,45])
        self.assertEqual(r.headers['cache-control'],'no-store')

    def test_unpublished_date_is_not_replaced_with_zero(self):
        self.assertEqual(self.client.get('/api/classroom/dates/2025-01-01/effort-map').status_code,404)

    def test_view_bounds_keep_real_zero_and_exclude_outside(self):
        r=self.client.get('/api/classroom/dates/2024-07-28/effort-map?bbox=118,18,120,20')
        self.assertEqual([c['cell'] for c in r.json()['cells']],[0])
        self.assertEqual(r.json()['cells'][0]['hours'],0)
        for invalid in ['118,18,nan,20','118,18,170,20','120,20,118,18','118,18,120']:
            self.assertEqual(self.client.get('/api/classroom/dates/2024-07-28/effort-map',params={'bbox':invalid}).status_code,422)

if __name__=='__main__':unittest.main()
