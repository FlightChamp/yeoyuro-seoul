"""
tests/test_d115.py — D-115 결과 불변 속도 개선 (사전 등록 5절)

- 새 Yen(fast_yen) = v1 `_yen`: 실제 그래프(1~9호선 + 3-A 코레일 서울 구간), 고정 시드 무작위 묶음
- 이어 받기(K=5 → 10 → 20) = 처음부터 돈 결과
- 광역 켬 계산기의 질의 결과(후보 경로·순서·기대 소요)가 v1 `_yen` 으로 돌린 것과 같음
- 3-B 자료가 있으면 3-B 켬 그래프에서도 같은 검사 (없으면 건너뜀)
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DATA9 = ROOT / "data" / "app_v26"
K3B = ROOT / "data" / "marts" / "v2" / "korail_3b" / "stop_times.parquet"
pytestmark = pytest.mark.skipif(
    not (ROOT / "data" / "marts" / "v2" / "train_timetable" / "stop_times.parquet").exists()
    or not (DATA9 / "data" / "marts" / "route_edge_mart.parquet").exists(), reason="mart 없음")

from yeoyuro_v2 import korail_engine as KE        # noqa: E402
from yeoyuro_v2 import time_dependent as td       # noqa: E402
from yeoyuro_v2.fast_yen import FastYen, yen      # noqa: E402


def _mods():
    sys.path[:0] = [str(ROOT / "app" / "streamlit")]
    import station_routing as sr
    from yeoyuro_v2.line9 import register_v1_directions
    mod = sr.load_scorer_class(ROOT)
    register_v1_directions(mod)
    return mod, sr


@pytest.fixture(scope="module")
def on3a():
    mod, sr = _mods()
    return KE.KorailTDRouter(DATA9, mod, sr, sr.load_display_master(DATA9), "weekday", include_korail=True), sr


def _same_on(scorer, n=40, seed=1150):
    nodes = sorted(scorer.nodes)
    rng = random.Random(seed)
    for _ in range(n):
        a, b = rng.choice(nodes), rng.choice(nodes)
        w = rng.choice(["time", "cost"])
        want20 = scorer._yen(a, b, K=20, weight=w)
        assert yen(scorer.adj, scorer.nodes, a, b, 20, w) == want20, (a, b, w)
        st = FastYen(scorer.adj, scorer.nodes, a, b, w)
        assert st.take(5) == want20[:5] and st.take(10) == want20[:10] and st.take(20) == want20, (a, b, w)
        assert st.take(5) == want20[:5]                       # 줄여 받아도 앞부분


def test_same_as_v1_yen_3a(on3a):
    r, _ = on3a
    sc = r.scorer(td.bin_index_of(480))
    _same_on(sc)
    _same_on(sc._korail_base, n=20, seed=1151)


def test_missing_nodes_and_same_node(on3a):
    r, _ = on3a
    sc = r.scorer(td.bin_index_of(480))
    n0 = sorted(sc.nodes)[0]
    assert yen(sc.adj, sc.nodes, "없는노드", n0, 5, "time") == sc._yen("없는노드", n0, K=5, weight="time") == []
    assert yen(sc.adj, sc.nodes, n0, n0, 5, "time") == sc._yen(n0, n0, K=5, weight="time")


def _query_fingerprint(r, ods, minute=480):
    out = []
    for o, d in ods:
        out.append([(tuple(x.path), round(x.actual_time_min, 6)) for x in r.evaluate_od(o, d, minute)])
    return out


def _with_v1_yen(r, fn):
    """같은 계산기에서 D-115 경로 대신 v1 `_yen` 으로 돌린 결과 (비교용)."""
    old_new = KE.KorailTDRouter._yen_new

    class _V1:
        def __init__(self, sc, v_o, v_d, w):
            self.sc, self.a, self.b, self.w = sc, v_o, v_d, w
            self.adj, self.nodes = sc.adj, sc.nodes

        def take(self, K):
            saved = self.sc.adj, self.sc.nodes
            self.sc.adj, self.sc.nodes = self.adj, self.nodes
            try:
                return self.sc._yen(self.a, self.b, K=K, weight=self.w)
            finally:
                self.sc.adj, self.sc.nodes = saved

    def v1_new(self, scorer, mode, v_o, v_d, weight):
        st = _V1(scorer, v_o, v_d, weight)
        c = getattr(self, "_yen_cache", None)
        if c is not None:
            c[(id(scorer), mode, weight)] = st
        return st
    KE.KorailTDRouter._yen_new = v1_new
    try:
        return fn()
    finally:
        KE.KorailTDRouter._yen_new = old_new


def test_router_results_unchanged_3a(on3a):
    r, _ = on3a
    ods = [("서울역", "구로"), ("신도림", "석계"), ("용산", "청량리"), ("가산디지털단지", "회기"), ("구일", "종로3가")]
    fast = _query_fingerprint(r, ods)
    slow = _with_v1_yen(r, lambda: _query_fingerprint(r, ods))
    assert fast == slow


@pytest.mark.skipif(not K3B.exists(), reason="3-B 상세 정차표 없음 (로컬 PC 전용)")
def test_same_as_v1_yen_3b():
    import pandas as pd
    mod, sr = _mods()
    r = KE.KorailTDRouter(DATA9, mod, sr, sr.load_display_master(DATA9), "weekday", include_korail=True,
                          include_3b=True, k3b_stop_times=pd.read_parquet(K3B))
    sc = r.scorer(td.bin_index_of(480))
    _same_on(sc, n=30, seed=1152)
    ods = [("공덕", "양원"), ("왕십리", "야탑"), ("홍대입구", "서울역"), ("상봉", "도곡")]
    assert _query_fingerprint(r, ods) == _with_v1_yen(r, lambda: _query_fingerprint(r, ods))
