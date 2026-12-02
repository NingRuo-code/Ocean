"""Exercise boundary-only positives, partial cloud cover, and metadata-driven quality gates."""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audit_classroom_acspo import quality, rollup


def test_presence_needs_wholly_contained_native_cell_and_negatives_need_full_support():
    valid = np.ones((5, 5), bool)
    line = np.zeros((5, 5), bool)
    line[0, 2] = True  # This source pixel crosses the 0.05-degree vertical edge.
    valid[3, 4] = False
    state, qualified, positive, inside = rollup(valid, line)
    assert state.tolist() == [[0, 0], [1, 0]]
    assert positive.sum() == 4 and not inside.any() and qualified[1, 1] == 21
    line[0, 0] = True
    assert rollup(valid, line)[0][0, 0] == 2


def test_zero_front_requires_cloud_water_quality_and_actual_time_in_target_day():
    n = 6
    data = {
        "sst_front_position": np.zeros(n, dtype="i1"),
        "quality_level": np.full(n, 5),
        "sst_count": np.full(n, 1),
        "l3s_flags": np.ones(n, dtype="i2"),
        "l2p_flags": np.zeros(n, dtype="i2"),
        "sst_dtime": np.zeros(n),
        "measurement_dtime": np.zeros(n),
    }
    data["quality_level"][1] = 0
    data["l2p_flags"][2] = 2
    data["l3s_flags"][3] = 0
    data["measurement_dtime"][4] = 43200
    data["sst_count"][5] = 0
    actual, nominal = quality(data)
    assert actual.tolist() == [True, False, False, False, False, False]
    assert nominal[4]
