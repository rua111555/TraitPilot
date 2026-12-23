"""Small local checks. No model, external databases or pig cohort are required."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parent))
from interpret import intervals
from results import metrics
from study import load_mlma


def test_comparison_matches_coordinates_and_accounts_for_missing(tmp_path):
    p = np.geomspace(1.e-10,1.,125)
    ref = pd.DataFrame(dict(Chr=7, bp=np.arange(125)+1, paper_p=p))
    scan = ref.iloc[1:].rename(columns={"paper_p":"p"}).sample(frac=1,random_state=42)
    res = metrics(ref,scan,"ttn",tmp_path)
    assert res["paper_top100_matched"]==99 and res["top100_overlap"]==99
    assert res["missing_reference_hits"]==1 and res["shared_hits"]==res["study_hits"]
    assert res["exact_p"]==124 and res["p_at_paper_lead"] is None
    assert res["top100_pearson_logp"]==pytest.approx(1)
    assert not res["same_lead"] and res["max_abs_delta_logp"]==0.


def test_s7_split_interval_and_merged_cells():
    rows=[(),(),("TTN","7:97,539,348-97,652,785, 7:98,038,628-98,104,957","7:97,581,669"),
           (None,"12:4,202,790-5,127,960","12:4,830,919")]
    first,next_row=list(intervals(rows))
    assert first[2]==[(7,97539348,97652785),(7,98038628,98104957)]
    assert first[4]==97581669 and next_row[1]=="ttn"


def test_malformed_scan_is_rejected(tmp_path):
    path=tmp_path/"bad.mlma"
    for row in ("7 7:10 10 0.4","7 7:12 12 NA","7 7:12 12 1.01"):
        path.write_text("Chr SNP bp p\n7 7:10 10 0.2\n"+row+"\n")
        with pytest.raises(ValueError):
            load_mlma(path)
