"""
tests/test_d119.py — UI Polish 묶음 B (D-119): 정보 위계·디자인, 계산은 그대로

1. 대표 예시 3개: 같은 날짜 규칙으로 엔진을 직접 돌려 버튼 이름(시간 조정 / 경로 변경 / 광역 비교)과 판정이 맞는지
2. 예시 날짜 규칙: 다음 평일, 공휴일·이벤트 영향 기간 제외
3. 앱: 예시 버튼 → 실제 검색 결과, 결론 카드가 KPI 위, 맞바꾸기, 사이드바, 예전 subview 이름
"""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "app" / "streamlit")]
import app_harness as H                    # noqa: E402
from yeoyuro_v2 import ui_text as UT       # noqa: E402

HAS_APP = (ROOT / "data" / "app_v26" / "data" / "marts" / "route_edge_mart.parquet").exists()


def test_example_date_rule():
    hol = {dt.date(2026, 12, 25)}
    f = lambda d: d in hol                                           # noqa: E731
    assert UT.example_date(dt.date(2026, 11, 27), f) == dt.date(2026, 11, 30)      # 금 → 다음 월
    assert UT.example_date(dt.date(2026, 12, 24), f) == dt.date(2026, 12, 28)      # 25일 공휴일 건너뜀
    assert UT.example_date(dt.date(2026, 11, 29), f, [("2026-11-30", "2026-12-01")]) == dt.date(2026, 12, 2)


def _example_day():
    import pandas as pd
    from yeoyuro_v2 import holidays as HD
    ev = pd.read_csv(ROOT / "data" / "master" / "event_calendar_master.csv", encoding="utf-8-sig")
    rng = [(str(a), str(b)) for a, b in zip(ev.impact_start_date, ev.impact_end_date)]
    from zoneinfo import ZoneInfo
    return UT.example_date(dt.datetime.now(ZoneInfo("Asia/Seoul")).date(), HD.is_holiday, rng)


@pytest.mark.skipif(not HAS_APP, reason="app_v26 데이터 없음")
@pytest.mark.parametrize("ex", [e for e in UT.EXAMPLES if e["expect"] in ("time", "route")], ids=lambda e: e["key"])
def test_examples_match_engine(ex):
    """버튼 이름이 약속한 기능이 오늘 기준 예시 날짜의 실제 엔진 결과와 맞는다."""
    day = _example_day().isoformat()
    eng = H.engine_snapshot((ex["o"], ex["d"], day, ex["hhmm"], ex["mode"]))
    cf = eng["counterfactual"]
    assert cf[ex["expect"]]["ok"], (ex["key"], day, cf["type"])


@pytest.mark.skipif(not HAS_APP, reason="app_v26 데이터 없음")
def test_example_ext_has_confirmed_plan():
    from yeoyuro_v2 import korail_app as KA
    import station_routing as sr
    from yeoyuro_v2.line9 import register_v1_directions
    ex = [e for e in UT.EXAMPLES if e["expect"] == "ext"][0]
    day = _example_day()
    mod = sr.load_scorer_class(ROOT)
    register_v1_directions(mod)
    sd = KA.service_day(day, ex["hhmm"])
    disp = sr.load_display_master(ROOT / "data" / "app_v26")
    p = KA.ExtensionPlanner(ROOT / "data" / "app_v26", mod, sr, disp, sd.timetable_day_type,
                            query_date=str(sd.date), repo_root=ROOT, include_3b=False)
    plan = p.plan(ex["o"], ex["d"], sd)
    assert plan.status == "ok" and plan.best is not None and plan.best.korail


def _at():
    from streamlit.testing.v1 import AppTest
    return AppTest.from_file(str(H.APP), default_timeout=600)


@pytest.mark.skipif(not HAS_APP, reason="app_v26 데이터 없음")
def test_example_button_runs_real_search_and_conclusion_first():
    at = _at()
    at.session_state["nav_page"] = "경로 추천"
    at.run()
    assert [b for b in at.button if b.key == "ex_time"]
    at.button(key="ex_time").click().run()
    assert not at.exception, [e.value[:300] for e in at.exception]
    assert at.session_state["origin_station_key"] == "신림" and at.session_state["destination_station_key"] == "강남"
    assert at.session_state["q_date"] == _example_day()
    mds = [m.value for m in at.markdown]
    i_verdict = next(i for i, m in enumerate(mds) if m.startswith("<div class='yc-verdict"))
    i_card = next(i for i, m in enumerate(mds) if m == "**혼잡 회피 모드 추천**")
    assert i_verdict < i_card                                         # 결론이 KPI 카드보다 위
    assert "출발 시간을 조정하면 혼잡 노출을 줄일 수 있어요" in mds[i_verdict]
    assert len([m for m in at.metric][:5]) == 5 and at.metric[0].label == UT.TERM_TIME
    assert not [s for s in at.success if "혼잡 노출이 적은" in s.value]       # 예전 중복 초록 안내 없음


def test_swap_sidebar_and_aliases():
    at = _at()
    at.session_state["nav_page"] = "경로 추천"
    at.session_state["origin_station_key"] = "신림"
    at.session_state["destination_station_key"] = "강남"
    at.run()
    at.button(key="btn_swap").click().run()
    assert not at.exception
    assert at.session_state["origin_station_key"] == "강남" and at.session_state["destination_station_key"] == "신림"
    assert at.selectbox(key="sel_origin").value == "강남"
    assert [b.label for b in at.sidebar.button] == ["경로 추천", "혼잡 탐색", "이벤트 분석", "프로젝트 소개·검증"]
    assert any(c.value == "덜 붐비는 길과 시간을 찾다" for c in at.sidebar.caption)
    at2 = _at()
    at2.session_state["nav_page"] = "경로 추천"
    at2.session_state["view_route"] = "시간 바꿔 보기"                    # 예전 subview 이름
    at2.run()
    assert not at2.exception and at2.session_state["view_route"] == "출발 시간 비교"
