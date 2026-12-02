import csv
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audit_classroom_thermal_cells import NEGATIVE, POSITIVE, checked_pixels


def table(path, rows):
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "lon",
                "lat",
                "model_cell",
                "xing_code",
                "acspo_state",
                "qualified_001deg_units_out_of_25",
                "positive_001deg_units",
                "fully_contained_positive_002deg_pixels",
            ]
        )
        writer.writerows(rows)
    return path


def test_partial_negative_and_boundary_positive_remain_unresolved(tmp_path):
    rows = [
        (118.025, 18.025, 0, -128, NEGATIVE, 25, 0, 0),
        (118.075, 18.025, 0, -128, POSITIVE, 4, 4, 1),
        (118.125, 18.025, 0, -128, "unresolved", 24, 0, 0),
        (118.175, 18.025, 0, -128, "unresolved", 25, 1, 0),
    ]
    states = {NEGATIVE: 1, POSITIVE: 1, "unresolved": 2}
    assert (
        checked_pixels(
            {"gap_all": {"states": states, "pixels": 4}},
            table(tmp_path / "gaps.csv", rows),
        )[0]
        == states
    )


def test_duplicate_cannot_replace_another_missing_pixel(tmp_path):
    row = (118.025, 18.025, 0, -128, NEGATIVE, 25, 0, 0)
    with pytest.raises(ValueError, match="coordinate"):
        checked_pixels(
            {"gap_all": {"states": {NEGATIVE: 2}, "pixels": 2}},
            table(tmp_path / "gaps.csv", [row, row]),
        )
