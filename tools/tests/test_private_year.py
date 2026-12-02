import hashlib
import io
import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from export_school_query_products import monthly_field
from school_numeric_months import MonthlyTables, encode, put
from school_period_circles import selected


def sha(data):
    return hashlib.sha256(data).hexdigest()


def test_numeric_month_reconstructs_exact_sparse_forecast_and_keeps_zero(tmp_path):
    day = "2024-01-01"
    index = "Ocean-regional-numbers-index.json"
    name = "Ocean-regional-numbers-2024-01.json"
    field = {"cell": np.array([3331,3460], dtype="<u2"), "hours": np.array([0,2.75], dtype="<f4"),
             "probability": np.array([0,0.5], dtype="<f4")}
    stream = io.BytesIO()
    np.savez_compressed(stream, **field)
    row = {"eligible_cells":2,"sources":{},"nominal_cutoff":"2023-12-31T12:00:00+00:00"}
    product = monthly_field(day,row,stream.getvalue())
    member = "annual-forecast/" + day + ".js"
    body = encode({"forecast":{day:{"cutoff":row["nominal_cutoff"],"inputs":{},"cells":[[3331,0,0],[3460,2.75,0.5]]}}})
    put(tmp_path,name,body)
    put(tmp_path,name,body)
    listing = encode({"schema":"ocean/numeric-months/v1","months":{"2024-01":{"file":name,"bytes":len(body),"sha256":sha(body)}},
                      "catalog":{"files":{member:sha(product)}}})
    put(tmp_path,index,listing)
    reader = MonthlyTables(tmp_path,sha(listing))
    assert reader.read(member) == product
    assert selected(field,(118.875,24.625),10)["recommendation"]["forecast_hours"] == 0
    assert selected(field,(145,40),10) == {"eligible_cells":0,"recommendation":None}
    with pytest.raises(ValueError,match="different version"):
        put(tmp_path,name,b"changed")
    (tmp_path/name).write_bytes(b"changed")
    with pytest.raises(ValueError,match="Monthly data changed"):
        MonthlyTables(tmp_path,sha(listing)).read(member)
