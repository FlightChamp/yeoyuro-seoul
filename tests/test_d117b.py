"""
tests/test_d117b.py — D-117b (G1 채택): 커밋된 `_g1` 결과 mart 가 판정 보고서(d117_compare)의 값과 같은지,
앱이 G1 켬일 때 `_g1` mart 를 읽는지.
"""
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from yeoyuro_v2 import headline as HL                      # noqa: E402

MV2 = ROOT / "data" / "marts" / "v2"
CMP = ROOT / "reports" / "v2" / "d117_compare.json"
G1 = {k: MV2 / f"{k}_g1.parquet" for k in ("od_shiftability_mart", "mobility_atlas_mart", "event_scenario_mart",
                                            "line9_shiftability_mart")}
pytestmark = pytest.mark.skipif(not CMP.exists() or not all(p.exists() for p in G1.values()),
                                reason="G1 결과 없음")


def _cmp():
    return json.loads(CMP.read_text(encoding="utf-8"))


def _norm(x):
    return json.loads(json.dumps(x, default=str))


def test_v23_g1_matches_report():
    C = _cmp()
    assert C["K3"]["pass"] is True
    assert _norm(HL.v23_summary(pd.read_parquet(G1["od_shiftability_mart"]))) == C["R1"]["new"]


def test_v26_g1_matches_report():
    assert _norm(HL.v26_summary(pd.read_parquet(G1["line9_shiftability_mart"]))) == _cmp()["R2"]["new"]


def test_old_marts_kept():
    """G1 수정 전 mart 는 지우지 않는다 (사전 등록 4절)."""
    for k in G1:
        assert (MV2 / f"{k}.parquet").exists()
    C = _cmp()
    assert _norm(HL.v23_summary(pd.read_parquet(MV2 / "od_shiftability_mart.parquet"))) == C["R1"]["old"]


def test_app_reads_g1_marts():
    src = (ROOT / "app" / "streamlit" / "yeoyuro_seoul_app.py").read_text(encoding="utf-8")
    assert 'G1_MARTS = ("od_shiftability_mart", "mobility_atlas_mart", "event_scenario_mart", "line9_shiftability_mart")' in src
    assert 'name = name + "_g1"' in src


def test_v23_g1_headline_constants():
    """README·v2_results 의 ★ 수치 (G1 수정 뒤, D-117c)."""
    s = HL.v23_summary(pd.read_parquet(G1["od_shiftability_mart"]))
    assert (s["n_units"], s["n_od"], s["n_hot"], s["n_structural"]) == (3720, 620, 1683, 47)
    assert s["shares"] == {"time_shiftable": 74.0, "dual": 22.6, "structural": 2.8, "route_shiftable": 0.6}
    assert s["time_alternative"] == 96.6


def test_v26_g1_headline_constants():
    s = HL.v26_summary(pd.read_parquet(G1["line9_shiftability_mart"]))
    assert s["A"]["shares"] == {"time_shiftable": 69.2, "dual": 19.9, "structural": 8.1, "route_shiftable": 2.8}
    assert s["B"]["shares"] == {"time_shiftable": 71.8, "dual": 21.2, "structural": 5.0, "route_shiftable": 2.0}
    assert s["A"]["n_od"] == 300 and s["B"]["n_od"] == 300
