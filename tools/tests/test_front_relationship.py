"""Scientific checks against independent geometry and encoding expectations."""
import sys
from pathlib import Path
import unittest
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from build_front_relationship_data import R,area,decode_strength,nearest_front,side
from analyze_front_relationships import demean,fit_adjusted,aggregate_ci,matched


class FrontRelationshipTests(unittest.TestCase):
    def test_periodic_spherical_nearest(self):
        # A native pixel on each side of the dateline is about 5.56km apart.
        lines=np.array([1800*7200,1800*7200+3600])
        query=np.array([1800*7200+7199,3500*7200+7100,1800*7200+3500])
        dist,nearest=nearest_front(lines,query)
        for i,q in enumerate(query):
            lon=-179.975+(q%7200)*.05;lat=-89.975+(q//7200)*.05
            lon2=-179.975+(lines%7200)*.05;lat2=-89.975+(lines//7200)*.05
            a=np.sin(np.deg2rad(lat-lat2)/2)**2+np.cos(np.deg2rad(lat))*np.cos(np.deg2rad(lat2))*np.sin(np.deg2rad(lon-lon2)/2)**2
            truth=2*R*np.arcsin(np.sqrt(a))
            self.assertEqual(nearest[i],lines[np.argmin(truth)])
            self.assertAlmostEqual(float(dist[i]),float(truth.min()),places=3)
        self.assertLess(dist[0],6)

    def test_sphere_area(self):
        ids=np.arange(3600)*7200
        self.assertAlmostEqual(float(area(ids).sum()*7200/(4*np.pi*R**2)),1.,places=10)

    def test_strength_decode_missing_and_units(self):
        actual=decode_strength(np.array([-128,-100,0,100],dtype='i2'))
        self.assertTrue(np.isnan(actual[0]));np.testing.assert_allclose(actual[1:],[0,9,99])

    def test_sides_do_not_mix_line_subcodes(self):
        np.testing.assert_array_equal(side(np.array([-20,20,-10,10,30,0])),[1,2,3,3,3,0])

    def test_fixed_effects_match_explicit_projection(self):
        rng=np.random.default_rng(12);g=np.repeat(np.arange(6),12);d=np.tile(np.arange(12),6)
        x=rng.normal(size=(len(g),3))+g[:,None]*2+d[:,None]*.4
        actual,_,_=demean(x,[g,d])
        nuisance=np.column_stack([(g[:,None]==np.arange(6)).astype(float),(d[:,None]==np.arange(12)).astype(float)])
        expected=x-nuisance@np.linalg.lstsq(nuisance,x,rcond=None)[0]
        np.testing.assert_allclose(actual,expected,atol=1e-7)

    def test_adjusted_model_recovers_injected_side_effect(self):
        rng=np.random.default_rng(42);n=84000;d=np.repeat(np.arange(84),1000)
        location=rng.integers(0,50,n);ids=(2200+location%10*20)*7200+(1000+location*80)
        warm=rng.integers(0,2,n);area=np.full(n,20.)
        linear=1+location*.01+np.sin(d)*.1+warm*.3+rng.normal(0,.03,n)
        a={'id':ids,'day':d,'distance':rng.uniform(2,45,n),'side':warm+1,'strength':np.full(n,1.5),
           'area':area,'effort':np.expm1(linear)*area/100,'hours':rng.uniform(10,30,n),
           'sst':rng.uniform(10,25,n),'history':np.zeros(n),'history_support':np.zeros(n)}
        result=fit_adjusted(a,'side',np.ones(n,dtype=bool))
        estimate=result['outcomes']['log1p_density']['coefficients']['warm_minus_cold']
        self.assertAlmostEqual(estimate['point'],.3,places=2)
        self.assertLess(estimate['ci95'][0],.3);self.assertGreater(estimate['ci95'][1],.3)

    def test_area_standardization_neutral_when_activity_tracks_area(self):
        rows=np.zeros((14,2,6));rows[:,:,0]=[2,6];rows[:,:,1]=[4,12]
        rows[:,:,2]=rows[:,:,4]=[1,3];rows[:,:,3]=rows[:,:,5]=1
        result=aggregate_ci(rows,np.arange(14),'distance')
        for b in result['bins']:self.assertAlmostEqual(b['area_concentration']['point'],1)

    def test_pair_requires_observed_cells_on_both_sides(self):
        result=matched(np.array([0,0,0]),np.array([0,0,0]),np.ones(3),np.ones(3),np.ones(3),np.zeros(3))
        self.assertEqual(result[0,0],0)


if __name__=='__main__':unittest.main()
