"""
tests/test_d119.py — UI Polish 묶음 B (D-119 → D-119a·D-119b): 정보 위계·디자인, 계산은 그대로

1. 결과: 결론 카드가 KPI 위, 예전 중복 초록 안내·검색 조건 줄 없음, 대표 예시 없음 (D-119b: 실제 이용자 화면)
2. 맞바꾸기·사이드바·예전 subview 이름
3. 광역 카드 (D-119b): 환승은 KPI, 노선 블록 → 열차번호 블록이 펼침 밖, 기준 문구는 '계산 기준' 펼침 안
4. 프로젝트 페이지 (D-119b): 연구 성과와 광역 확장 섹션 분리, 공개 범위는 정책 파일에서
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
from yeoyuro_v2 import korail_app as KA    # noqa: E402

HAS_APP = (ROOT / "data" / "app_v26" / "data" / "marts" / "route_edge_mart.parquet").exists()


def _at():
    from streamlit.testing.v1 import AppTest
    return AppTest.from_file(str(H.APP), default_timeout=600)


@pytest.mark.skipif(not HAS_APP, reason="app_v26 데이터 없음")
def test_conclusion_first_no_examples_no_condition_line():
    at = H.search(("신림", "강남", "2026-10-14", "08:15", "calm"))
    assert not at.exception, [e.value[:300] for e in at.exception]
    mds = [m.value for m in at.markdown]
    i_verdict = next(i for i, m in enumerate(mds) if m.startswith("<div class='yc-verdict"))
    i_card = next(i for i, m in enumerate(mds) if m == "**혼잡 회피 모드 추천**")
    assert i_verdict < i_card                                         # 결론이 KPI 카드보다 위
    v = mds[i_verdict]
    assert "출발 시간을 바꾸면 혼잡을 줄일 수 있어요" in v and "추천 출발 시각" in v and "진단 유형: 시간으로 피할 수 있는 혼잡" in v
    assert "판정 기준 ⓘ" in v and "-0분" not in v and "+0" not in v
    assert at.metric[0].label == UT.TERM_TIME
    assert not [s for s in at.success if "혼잡 노출이 적은" in s.value]       # 예전 중복 초록 안내 없음
    assert not any("처음 이용하시나요" in m for m in mds)                    # D-119b: 대표 예시 없음
    assert not [b for b in at.button if str(b.key).startswith("ex_")]
    assert not any(c.value.startswith("ⓘ 과거 패턴 기반") for c in at.main.caption)   # D-119b: 결과 위 줄 없음
    i_prof = next(i for i, m in enumerate(mds) if m == "#### 구간별 예상 혼잡도")
    i_alt = next(i for i, m in enumerate(mds) if m == "#### 출발 시간과 다른 경로")
    assert i_prof < i_alt                                             # D-119a 순서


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
    assert at.toggle(key="ext_on").label == "광역철도 노선 포함"
    at2 = _at()
    at2.session_state["nav_page"] = "경로 추천"
    at2.session_state["view_route"] = "시간 바꿔 보기"                    # 예전 subview 이름
    at2.run()
    assert not at2.exception and at2.session_state["view_route"] == "출발 시간 비교"


def test_basis_markdown_structure():
    from types import SimpleNamespace as NS
    md = KA.basis_markdown(NS(legs=[NS(line="5"), NS(line="GJ")], timetable_valid_from={"GJ": "2026-09-01"}))
    for h in ("**예상 소요시간**", "**시각표 기준 도착**", "**혼잡도 안내**", "**시각표 및 데이터 기준**"):
        assert h in md
    assert "- 1\\~9호선·코레일 1호선: 2026.09.01 기준" in md and "- 경의중앙선: 2026.09.01 기준" in md
    assert md.rstrip().endswith(KA.BASIS_STATIC)
    assert "**시각표 및 데이터 기준**  \n" + KA.BASIS_STATIC in KA.basis_markdown(None)


@pytest.mark.skipif(not HAS_APP, reason="app_v26 데이터 없음")
def test_ext_card_layout_ko_only():
    """코레일 전용 역: 환승 KPI 4번째, ✅ 줄·첫 대기 안내 캡션 없음, 열차번호가 펼침 밖, 기준은 펼침 안."""
    import streamlit as st
    st.cache_resource.clear()
    at = _at()
    at.session_state["nav_page"] = "경로 추천"
    at.run()
    at.toggle(key="ext_on").set_value(True)
    at.run()
    at.selectbox(key="sel_origin").set_value("가산디지털단지")
    at.selectbox(key="sel_dest").set_value("월계")
    at.date_input[0].set_value(dt.date(2026, 11, 24))
    at.time_input[0].set_value(dt.time(8, 0))
    at.run()
    at.button(key="btn_search").click().run()
    assert not at.exception, [e.value[:300] for e in at.exception]
    assert [m.label for m in at.metric][:4] == list(KA.EXT_METRIC_LABELS)
    mds = [m.value for m in at.markdown]
    caps = [c.value for c in at.caption]
    assert not any(m.startswith("**✅") for m in mds)
    i_legs = next(i for i, m in enumerate(mds) if "yc-ext-best" in m)
    i_rides = next(i for i, m in enumerate(mds) if "yc-rides" in m)
    assert "예상 소요시간에는 넣지 않음" not in mds[i_rides]             # D-119c: 첫 대기 줄 없앰
    assert i_legs < i_rides
    assert not any(c.startswith("시각표 확인 도착은 첫 열차까지 기다림") for c in caps)
    assert not any(c.startswith(KA.TT_DATES_PREFIX) for c in caps) and KA.BASIS_STATIC not in caps
    basis = [m for m in mds if m.startswith("**예상 소요시간**")]
    assert basis and "**시각표 및 데이터 기준**" in basis[0]
    assert not [e for e in at.expander if e.label.startswith("시각표 확인")]
    assert not any(c.startswith("운행일 기준") for c in caps)               # D-119c: 심야가 아니면 숨김
    st.cache_resource.clear()


def test_project_page_sections():
    at = _at()
    at.session_state["nav_page"] = "프로젝트 소개·검증"
    at.run()
    assert not at.exception, [e.value[:300] for e in at.exception]
    mds = " ".join(m.value for m in at.markdown)
    i_res = mds.index("핵심 연구 성과")
    i_ext = mds.index("광역철도 확장 (시범)")
    i_eng = mds.index("공통 엔지니어링 검증")
    assert i_res < i_ext < i_eng
    assert "2.364초 → 1.672초" in mds and "약 29% 단축" in mds and "D-116b" in mds
    assert "87.5%" in mds and "혼잡도 기반 회피 연구 통계에 포함하지 않습니다" in mds
    assert "코레일 1호선 (서울 구간)" in mds and "공개 앱 이용 가능" in mds
    from yeoyuro_v2 import data_release as DR
    pub, _ = DR.policy_groups(DR.load_policy(ROOT / "config" / "data_release.toml"))
    n_hold = sum(1 for g in ("GJ", "GC", "SB", "AR") if g not in pub)
    assert mds.count(">공개 보류<") == n_hold                         # 공개 범위는 정책 파일 그대로
    assert "시간축 정확성 (G1)" in mds and "두 엔진 모두" in mds
