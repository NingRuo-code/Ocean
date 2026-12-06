"""Overview labels preserve native codes, missingness and longitude endpoints."""
import sys
import unittest
from pathlib import Path
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from build_global_front_overviews import overview, rle

class GlobalFrontOverviewTests(unittest.TestCase):
    def test_native_codes_missingness_and_date_line(self):
        codes=np.zeros((3600,7200),dtype='i1')
        codes[:20,:20]=-20;codes[20:40,20:40]=20
        codes[40:60,40:60]=-128;codes[0,7199]=-10
        result=overview(codes)
        self.assertEqual(result['cold_side_rle'],[[0,0,1]])
        self.assertEqual(result['warm_side_rle'],[[1,1,1]])
        self.assertEqual(result['front_band_rle'],[[0,359,1]])
        self.assertEqual(result['counts'],{'cold':400,'warm':400,'line':1})

    def test_equal_sides_are_not_given_an_arbitrary_side(self):
        codes=np.zeros((3600,7200),dtype='i1')
        codes[:10,:20]=-20;codes[10:20,:20]=20
        result=overview(codes)
        self.assertEqual(result['cold_side_rle'],[])
        self.assertEqual(result['warm_side_rle'],[])

    def test_disconnected_runs_preserve_cells(self):
        mask=np.array([[1,1,0,1],[0,1,1,0]],dtype=bool)
        decoded=np.zeros_like(mask)
        for row,start,length in rle(mask):decoded[row,start:start+length]=True
        np.testing.assert_array_equal(decoded,mask)

if __name__=='__main__':unittest.main()
