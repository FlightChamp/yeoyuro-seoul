"""
tests/test_d117.py — D-117 (G1) 정확성 검사 K1 (사전 등록 4절)

- 끔: 지금과 같음 — clock_wait 0, 결과 그대로 (D-117b 부터 기본은 켬)
- 켬: 첫 구간 시작 = 출발 + 첫 대기, actual = 도착 − 출발 − 첫 대기, 구성 합 = actual, trace 끝 = 도착
- 고정 정책(시각과 무관한 계산)에서는 켬·끔의 actual·체감이 같고 도착만 첫 대기만큼 늦다 → 비용에 첫 대기 없음 (R4)
- include_initial_wait=True 는 켬·끔 같음
- 광역 확장 평가기(3-A): 코레일 첫 구간 대기 E 만큼 시각 진행, 1~9호선 첫 구간은 배차 대기
- g1_name / g1_tag
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from yeoyuro_v2 import load_v1                                    # noqa: E402
from yeoyuro_v2 import time_dependent as td                       # noqa: E402

EPS = 1e-6
CASES = [("노원", "양천구청", "17:40"), ("사당", "교대", "08:10"), ("응암", "고속터미널", "08:00"),
         ("김포공항", "종합운동장", "07:50")]


@pytest.fixture(scope="module")
def ctx():
    if not (ROOT / "data" / "marts" / "congestion_edge_lookup.parquet").exists():
        pytest.skip("runtime mart 없음")
    mod, sr, disp = load_v1(ROOT)
    return mod, sr, disp, sr.load_headway(ROOT)


def _ev(ctx, dep, policy="step", clock=False, include=False):
    mod, sr, disp, hw = ctx
    rs = mod.RouteScorer(ROOT, "weekday", dep)
    ev = td.TimeDependentEvaluator(rs, hw, policy, include_initial_wait=include)
    ev.first_wait_clock = clock
    return rs, ev


def _path(ctx, rs, o, d):
    mod, sr, disp, hw = ctx
    res = sr.find_route_by_station(rs, disp, o, d, "fast")
    if not res.get("ok"):
        pytest.skip(f"{o}→{d} 경로 없음")
    return res["fastest"]["path"]


def test_default_on_and_names():
    """D-117b: 기본 켬 (환경 변수 YEOYURO_FIRST_WAIT_CLOCK=0 이면 끔). D-117a 때는 기본 끔이었다."""
    import os
    want = os.environ.get("YEOYURO_FIRST_WAIT_CLOCK", "1") == "1"
    assert td.FIRST_WAIT_CLOCK is want
    old = td.FIRST_WAIT_CLOCK
    try:
        td.FIRST_WAIT_CLOCK = False
        assert td.g1_name("od_shiftability_mart.parquet") == "od_shiftability_mart.parquet"
        assert td.g1_tag() == ""
        td.FIRST_WAIT_CLOCK = True
        assert td.g1_name("od_shiftability_mart.parquet") == "od_shiftability_mart_g1.parquet"
        assert td.g1_name("od_shiftability_evidence.pkl.gz") == "od_shiftability_evidence_g1.pkl.gz"
        assert td.g1_name("robustness_report.md") == "robustness_report_g1.md"
        assert td.g1_name("app_baseline.json") == "app_baseline_g1.json"
        assert td.g1_name("x") == "x_g1"
        assert td.g1_tag() == "_g1"
    finally:
        td.FIRST_WAIT_CLOCK = old


@pytest.mark.parametrize("o,d,dep", CASES)
def test_clock_on_step(ctx, o, d, dep):
    rs, off = _ev(ctx, dep)
    path = _path(ctx, rs, o, d)
    _, on = _ev(ctx, dep, clock=True)
    t0 = td.parse_hhmm(dep)
    a = off.evaluate(path, t0, keep_trace=True)
    b = on.evaluate(path, t0, keep_trace=True)
    assert a.clock_wait_min == 0.0
    w = b.clock_wait_min
    first = next((u, v) for u, v in zip(path, path[1:]) if (u, v) in on.edge_meta)
    m = on.edge_meta[first]
    assert w == pytest.approx(on._wait(m["line"], m["from_station"], m["direction"], t0)) and w > 0
    assert b.trace[0].t_start == pytest.approx(t0 + w)                       # 시각 진행
    assert a.trace[0].t_start == pytest.approx(t0)                           # 끔은 그대로
    assert b.actual_time_min == pytest.approx(b.arrive_min - t0 - w)          # 비용 제외 (R4)
    total = b.in_vehicle_min + b.transfer_walk_min + b.transfer_wait_min + b.initial_wait_min
    assert total == pytest.approx(b.actual_time_min)
    assert b.trace[-1].t_end == pytest.approx(b.arrive_min)
    assert a.arrive_min == pytest.approx(t0 + a.actual_time_min)


@pytest.mark.parametrize("o,d,dep", CASES[:3])
def test_clock_fixed_policy_costs_unchanged(ctx, o, d, dep):
    rs, off = _ev(ctx, dep, policy="fixed")
    path = _path(ctx, rs, o, d)
    _, on = _ev(ctx, dep, policy="fixed", clock=True)
    t0 = td.parse_hhmm(dep)
    a, b = off.evaluate(path, t0), on.evaluate(path, t0)
    assert b.clock_wait_min > 0
    assert b.actual_time_min == pytest.approx(a.actual_time_min)
    assert b.perceived_time_min == pytest.approx(a.perceived_time_min)
    assert b.exposure == pytest.approx(a.exposure)
    assert b.arrive_min == pytest.approx(a.arrive_min + b.clock_wait_min)


@pytest.mark.parametrize("o,d,dep", CASES[:2])
def test_include_initial_wait_same(ctx, o, d, dep):
    rs, off = _ev(ctx, dep, include=True)
    path = _path(ctx, rs, o, d)
    _, on = _ev(ctx, dep, clock=True, include=True)
    t0 = td.parse_hhmm(dep)
    a, b = off.evaluate(path, t0), on.evaluate(path, t0)
    assert b.clock_wait_min == 0.0 and a.initial_wait_min > 0
    assert (a.actual_time_min, a.perceived_time_min, a.arrive_min) == (b.actual_time_min, b.perceived_time_min,
                                                                       b.arrive_min)


@pytest.mark.parametrize("o,d,dep", CASES[:2])
def test_router_follows_module_default(ctx, o, d, dep):
    """새로 만든 평가기는 모듈 값(FIRST_WAIT_CLOCK)을 따른다 — 켬·끔 각각 (D-117b: 기본 켬)."""
    rs, _ = _ev(ctx, dep)
    path = _path(ctx, rs, o, d)
    mod, sr, disp, hw = ctx
    t0 = td.parse_hhmm(dep)
    old = td.FIRST_WAIT_CLOCK
    try:
        for flag in (False, True):
            td.FIRST_WAIT_CLOCK = flag
            ev = td.TimeDependentEvaluator(rs, hw, "step")
            _, ref = _ev(ctx, dep, clock=flag)
            x, y = ev.evaluate(path, t0), ref.evaluate(path, t0)
            assert ev.first_wait_clock is flag
            assert (x.actual_time_min, x.perceived_time_min, x.arrive_min, x.exposure, x.clock_wait_min) == \
                (y.actual_time_min, y.perceived_time_min, y.arrive_min, y.exposure, y.clock_wait_min)
    finally:
        td.FIRST_WAIT_CLOCK = old


# --------------------------------------------------------------------- 광역 확장 평가기 (3-A)
DATA9 = ROOT / "data" / "app_v26"


@pytest.fixture(scope="module")
def kr():
    if not (ROOT / "data" / "marts" / "v2" / "train_timetable" / "stop_times.parquet").exists() \
            or not (DATA9 / "data" / "marts" / "route_edge_mart.parquet").exists():
        pytest.skip("mart 없음")
    from yeoyuro_v2 import korail_engine as KE
    sys.path[:0] = [str(ROOT / "app" / "streamlit")]
    import station_routing as sr
    from yeoyuro_v2.line9 import register_v1_directions
    mod = sr.load_scorer_class(ROOT)
    register_v1_directions(mod)
    return KE.KorailTDRouter(DATA9, mod, sr, sr.load_display_master(DATA9), "weekday", include_korail=True)


@pytest.mark.parametrize("o,d,hm", [("구로", "서울역", "08:00"), ("신도림", "석계", "18:00"), ("용산", "청량리", "07:40")])
def test_korail_clock(kr, o, d, hm):
    t0 = td.parse_hhmm(hm)
    res = kr.evaluate_od(o, d, t0)
    assert res
    ev = kr.evaluator(td.bin_index_of(t0))
    path = res[0].path
    old = ev.first_wait_clock
    try:
        ev.first_wait_clock = False
        a = ev.evaluate(path, t0, keep_trace=True)
        ev.first_wait_clock = True
        b = ev.evaluate(path, t0, keep_trace=True)
    finally:
        ev.first_wait_clock = old
    assert a.clock_wait_min == 0.0
    assert b.korail                                                           # 코레일 구간을 지나는 경로
    assert b.clock_wait_min > 0 and b.clock_wait_min == pytest.approx(b.korail_waits[0].E)   # 첫 구간 코레일 E
    assert b.actual_time_min == pytest.approx(b.arrive_min - t0 - b.clock_wait_min)
    assert b.trace[0].t_start == pytest.approx(t0 + b.clock_wait_min)
    assert b.trace[-1].t_end == pytest.approx(b.arrive_min)
    assert a.trace[0].t_start == pytest.approx(t0)
