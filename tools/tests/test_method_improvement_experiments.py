"""Scientific invariants: past-only inputs, matched controls, missing-target semantics."""
import sys
from pathlib import Path
import unittest

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from run_method_improvement_experiments import dynamics,evaluate,matched_shuffle,week_ci


class ExperimentInvariants(unittest.TestCase):
    def test_dynamic_features_never_read_after_cutoff(self):
        class Loader:
            def get(self,i):
                if i>20:raise AssertionError('Read future environment')
                return {'front_line':np.array([i/100]),'front_warm':np.array([i/50]),
                        'front_cold':np.array([.1]),'front_valid':np.array([1.])}
        z=dynamics(Loader(),20,np.array([0]))
        self.assertAlmostEqual(z[0,4],.01,places=6)
        self.assertAlmostEqual(z[0,5],.07,places=6)
        self.assertAlmostEqual(z[0,1],.17,places=6)

    def test_shuffling_preserves_nonfront_and_joint_missing_pattern(self):
        x=np.random.default_rng(1).normal(size=(100,36)).astype('f4')
        x[:,24]=.95;x[:,35]=.8;x[:20,25]=np.nan
        day=np.repeat([20,21],50);cell=np.full(100,32000)
        z,r=matched_shuffle(x,day,cell,42)
        self.assertTrue(np.array_equal(x[:,:25],z[:,:25],equal_nan=True))
        self.assertTrue(np.array_equal(np.isfinite(x),np.isfinite(z)))
        self.assertTrue(np.array_equal(x[:,35],z[:,35]))
        self.assertGreater(r['changed_rows'],0)
        # Every shuffled front vector came from the same date and mask stratum.
        for i in range(100):
            donor=(day==day[i])&np.all(np.isfinite(x[:,25:35])==np.isfinite(x[i,25:35]),axis=1)
            self.assertTrue(any(np.array_equal(a,z[i,25:35],equal_nan=True) for a in x[donor,25:35]))

    def test_unknown_target_is_excluded_but_real_zero_is_counted(self):
        m,d=evaluate({'m':np.array([1.,1000.,2.])},np.array([0.,np.nan,4.]),np.array([20,20,21]),np.array([0,1,0]))
        self.assertEqual(m['m']['n'],2)
        self.assertEqual(m['m']['mae'],1.5)
        self.assertEqual(d['m'][0]['n'],1)

    def test_bootstrap_uses_calendar_weeks_and_is_paired(self):
        # Jan 1 and Jan 3 are one calendar block despite the missing Jan 2.
        ci=week_ci(np.array([0,2,7]),np.array([1.,1.,4.]),np.array([1,1,2]))
        self.assertEqual(ci['n_iso_weeks'],2)
        self.assertEqual(ci['point'],1.5)
        self.assertEqual(ci,week_ci(np.array([0,2,7]),np.array([1.,1.,4.]),np.array([1,1,2])))


if __name__=='__main__':unittest.main()
