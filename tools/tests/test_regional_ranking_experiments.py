"""Scientific data semantics and ranking utility invariants."""
import json
from pathlib import Path
import sys
import unittest
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from run_regional_ranking_experiments import relevance,score_groups,group_rows
from run_utility_ranking_experiments import utility_encoding
from report_fixed_history_front import draws


class RegionalRankingInvariants(unittest.TestCase):
    def test_ordinal_labels_ignore_scale_but_keep_ties_and_zero(self):
        y=np.array([0.,1.,1.,4.])
        self.assertTrue(np.array_equal(relevance(y),[0,1,1,4]))
        self.assertTrue(np.array_equal(relevance(y),relevance(y*100)))

    def test_utility_keeps_absolute_scale_and_equal_query_weights(self):
        y=np.array([0.,1.,4.,0.,100.,400.]);labels,gains,weights,cap=utility_encoding(y,np.array([3,3]))
        self.assertEqual(labels[0],0)
        self.assertLess(labels[2],labels[4])
        self.assertTrue((np.diff(gains)>0).all())
        self.assertEqual(weights[0],weights[2]);self.assertEqual(weights[3],weights[5])
        self.assertGreater(weights[3],weights[0])

    def test_unknown_selected_cell_is_not_replaced_by_known_runner_up(self):
        groups=[{'day':20,'area':0,'rows':np.array([0,1,2])}]
        rows=score_groups(groups,{'m':np.array([1.,3.,2.])},np.array([0.,np.nan,9.]),np.array([8,9,10]))
        self.assertFalse(rows[0]['paired']);self.assertFalse(rows[0]['methods']['m']['observed'])
        self.assertIsNone(rows[0]['methods']['m']['loss'])
        self.assertEqual(rows[0]['methods']['m']['selected_cell'],9)
        json.dumps(rows,allow_nan=False)

    def test_group_sampling_preserves_complete_queries(self):
        # East China center cell and adjacent longitude: both are in the same 500km circle.
        cell=np.tile(np.array([120*360+304,120*360+305]),10)
        day=np.repeat(np.arange(20,30),2);truth=np.tile([0.,10.],10)
        groups,flat,counts=group_rows(np.arange(20),day,cell,truth,True,150000,42)
        self.assertEqual(len(groups),8)
        self.assertTrue((counts==2).all())
        self.assertEqual(len(flat),16)
        for g in groups:self.assertTrue(np.array_equal(day[g['rows']],np.repeat(g['day'],2)))

    def test_constant_quarter_effect_has_constant_bootstrap(self):
        rows=[]
        for d in [91,92,99,106]:
            rows.append({'day':d,'paired':True,'methods':{'rank_coverage_history':{'loss':10.},'rank_extended':{'loss':7.}}})
        sample=draws(rows,np.random.default_rng(42))
        self.assertTrue(np.all(sample==3.))


if __name__=='__main__':unittest.main()
