"""
tests/test_d118.py — UI Polish 묶음 A (D-118): 표시만 바꾸고 계산은 그대로인지

1. 시간 정의 (UI-06): 예상 소요시간 = actual (첫 대기 제외), 예상 도착 = arrive (첫 대기 포함),
   대기 포함 총 소요 = arrive − depart = actual + 첫 대기 (원값끼리, 이중 합산 없음), 자정 넘김 표기
2. 노선도 범례 (UI-04): 확장 끔 / 켬·3-B 없음(로컬) / 켬·공개 정책 비활성 / 일부 켬 / 전부 켬
3. 앱 화면: 경로 카드 KPI·보조 줄, 지도 KPI 두 묶음 (UI-12), 이벤트 탭 새 이름·예전 이름 (UI-14),
   메뉴 새 이름·예전 이름, 광역 비교 표 (UI-08)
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


# ---------------------------------------------------------------------- 1. 시간 정의
def test_clock_label_day_boundary():
    assert UT.clock_label(12 * 60 + 49, 12 * 60) == "12:49"
    assert UT.clock_label(1475, 1430) == "00:35 (다음 날)"          # 23:50 출발 → 다음 날 00:35
    assert UT.clock_label(1500, 1470) == "01:00"                    # 00:30 입력 = 운행일 24:30 → 같은 날 01:00
    assert UT.clock_label(1439.6, 1400) == "00:00 (다음 날)"         # 반올림 뒤 24:00
    assert UT.clock_label(700) == "11:40"


def test_time_summary_uses_raw_values():
    ev = {"depart_min": 720.0, "arrive_min": 769.4, "clock_wait_min": 4.2, "actual_time_min": 45.2,
          "perceived_time_min": 46.4}
    ts = UT.time_summary(ev)
    assert ts["total"] == pytest.approx(49.4) and ts["first_wait"] == 4.2 and ts["actual"] == 45.2
    assert ts["arrive"] == "12:49"
    line = UT.time_detail_line(ts)
    assert "첫 열차 예상 대기 약 4분" in line and "대기 포함 총 예상 소요 약 49분" in line and "혼잡 반영 환산시간 46분" in line
    # 첫 대기 0 (G1 끔) 이면 대기 항목을 쓰지 않는다
    ts0 = UT.time_summary(dict(ev, clock_wait_min=0.0, arrive_min=765.2))
    assert UT.time_detail_line(ts0) == "혼잡 반영 환산시간 46분"
    # 미리 계산한 예시 결과(v1)는 시계 값이 없다
    assert UT.time_summary({"actual_time_min": 10, "perceived_time_min": 11}) is None


@pytest.mark.skipif(not HAS_APP, reason="app_v26 데이터 없음")
def test_bridge_passes_first_wait_without_changing_cost():
    """attach_td 가 clock_wait_min 을 넘기고, arrive − depart = actual + clock_wait (이중 합산 없음)."""
    import station_routing as sr
    from yeoyuro_v2.app_bridge import retime_result
    from yeoyuro_v2.line9 import register_v1_directions
    from yeoyuro_v2.time_dependent import TimeDependentEvaluator, parse_hhmm, FIRST_WAIT_CLOCK
    data_root = ROOT / "data" / "app_v26"
    mod = sr.load_scorer_class(ROOT)
    register_v1_directions(mod)
    rs = mod.RouteScorer(data_root, "weekday", "12:00", "2026-10-14")
    disp = sr.load_display_master(data_root)
    res = sr.find_route_by_station(rs, disp, "신길", "석계", "calm")
    ev = TimeDependentEvaluator(rs, sr.load_headway(data_root), "step")
    out = retime_result(res, lambda b: ev, parse_hhmm("12:00"), "calm")
    for c in out["candidates"]:
        assert "clock_wait_min" in c
        assert c["arrive_min"] - c["depart_min"] == pytest.approx(
            ev.evaluate(c["path"], 720.0).actual_time_min + c["clock_wait_min"], abs=1e-9)
        if FIRST_WAIT_CLOCK:
            assert c["clock_wait_min"] > 0


# ---------------------------------------------------------------------- 2. 노선도 범례
def test_legend_ext_off_says_toggle_not_permission():
    """D-119b 시안: 끔 = 견본 줄 + 켜기 안내 + 확장 대상. 끈 이유가 '토글'임을 허락 문제와 섞지 않는다."""
    lg = UT.map_legend(False, frozenset(), {g: "local_missing" for g in UT.K3B_ORDER}, "local")
    assert lg["show"] and "'광역철도 노선 포함'을 켜면" in lg["hint"]
    assert lg["targets"] == "확장 대상: 코레일 1호선(서울 구간)"
    assert lg["excluded"] == ["경의중앙선 · 경춘선 · 수인분당선 · 공항철도 (이 환경에 시각표 자료 없음)"]
    full = UT.map_legend(False, frozenset(UT.K3B_ORDER), {}, "local")
    assert full["targets"].endswith("경의중앙선 · 경춘선 · 수인분당선 · 공항철도") and full["excluded"] == []


def test_legend_on_local_missing_and_public_policy():
    pub = UT.map_legend(True, frozenset(), {g: "policy" for g in UT.K3B_ORDER}, "public")
    assert pub["show"] and "이용 허락 확인 전 공개 보류" in pub["excluded"][0] and not pub["hint"]
    fail = UT.map_legend(True, frozenset(), {"GJ": "hash", "GC": "hash", "SB": "policy", "AR": "policy"}, "public")
    assert len(fail["excluded"]) == 2 and any("검증하지 못함" in t for t in fail["excluded"])
    assert not any("hash" in t or "policy" in t for t in fail["excluded"])   # 이유 코드는 화면에 내보내지 않음


def test_legend_partial_and_all():
    part = UT.map_legend(True, frozenset({"GJ", "GC"}), {"SB": "policy", "AR": "policy"}, "public")
    assert part["show"] and part["excluded"] == ["수인분당선 · 공항철도 (이용 허락 확인 전 공개 보류)"]
    full = UT.map_legend(True, frozenset(UT.K3B_ORDER), {}, "local")
    assert not full["show"]                                         # 회색 점선이 없으면 범례도 없음


# ---------------------------------------------------------------------- 3. 앱 화면
def _at():
    from streamlit.testing.v1 import AppTest
    return AppTest.from_file(str(H.APP), default_timeout=600)


@pytest.mark.skipif(not HAS_APP, reason="app_v26 데이터 없음")
def test_route_card_time_kpis_match_engine():
    case = ("신림", "강남", "2026-10-14", "08:15", "calm")
    at = H.search(case)
    assert not at.exception
    met = [(m.label, m.value) for m in at.metric][:5]
    assert [x[0] for x in met] == [UT.TERM_TIME, UT.TERM_ARRIVE, UT.TERM_MAX, UT.TERM_TRANSFER, UT.TERM_EXP100]
    caps = [c.value for c in at.caption]
    assert not any("첫 열차 예상 대기 약" in c for c in caps)          # D-119c: KPI 아래 보조 줄 없앰 (계산 기준 안으로)
    mdx = " ".join(m.value for m in at.markdown)
    assert "이번 결과: 예상 소요시간" in mdx and "첫 열차 예상 대기 약" in mdx and "대기 포함 총 예상 소요 약" in mdx
    assert any(c.startswith("- **예상 소요시간**") or UT.TIME_HELP in c for c in
               [m.value for m in at.markdown] + caps)
    assert any(e.label == "계산 기준 및 안내" for e in at.expander)              # D-119c 제목
    # 화면의 예상 도착 = 엔진 arrive_min (같은 계산 경로)
    import station_routing as sr
    from yeoyuro_v2.app_bridge import retime_result
    from yeoyuro_v2.line9 import register_v1_directions
    from yeoyuro_v2.time_dependent import TimeDependentEvaluator, parse_hhmm
    data_root = ROOT / "data" / "app_v26"
    mod = sr.load_scorer_class(ROOT)
    register_v1_directions(mod)
    rs = mod.RouteScorer(data_root, "weekday", "08:15", "2026-10-14")
    res = sr.find_route_by_station(rs, sr.load_display_master(data_root), "신림", "강남", "calm")
    ev = TimeDependentEvaluator(rs, sr.load_headway(data_root), "step")
    rec = retime_result(res, lambda b: ev, parse_hhmm("08:15"), "calm")["recommended"]
    assert met[0][1] == "%.0f분" % rec["actual_time_min"]
    assert met[1][1] == UT.clock_label(rec["arrive_min"], rec["depart_min"])
    # 노선도 범례 (끔 상태)
    assert any("검색 제외 노선" in m.value and "광역철도 노선 포함" in m.value for m in at.markdown)


@pytest.mark.skipif(not (ROOT / "data" / "marts" / "v2" / "mobility_atlas_mart.parquet").exists(),
                    reason="지도 mart 없음")
def test_atlas_two_denominator_groups():
    import pandas as pd
    from yeoyuro_v2.time_dependent import g1_name
    at = _at()
    at.session_state["nav_page"] = "혼잡 탐색"
    at.session_state["view_explore"] = "네트워크 지도"
    at.run()
    assert not at.exception
    mds = [m.value for m in at.markdown]
    ga = [m for m in mds if "① 전체 선택 표본 기준" in m]                 # D-119: 두 묶음 = HTML 카드·막대
    gb = [m for m in mds if "② 혼잡 이동 중" in m]
    assert ga and "1,860건" in ga[0]                                         # 오전 피크 = 620 × 3
    odm = pd.read_parquet(ROOT / "data" / "marts" / "v2" / g1_name("od_shiftability_mart.parquet"))
    sub = odm[odm.base_time.isin(("07:30", "08:00", "08:30"))]
    n_hot = int((sub.final_shiftability_type != "calm").sum())
    assert gb and format(n_hot, ",") in gb[0]
    calm = 100 * (sub.final_shiftability_type == "calm").mean()
    assert ">%.1f%%<" % calm in ga[0] and ">%.1f%%<" % (100 - calm) in ga[0]
    st_share = 100 * (sub.final_shiftability_type == "structural").sum() / n_hot
    assert "혼잡 회피 어려움</span><b>%.1f%%</b>" % st_share in gb[0]
    assert "여유 (Calm)" not in " ".join(mds) and "역 쌍 수" not in " ".join(r.options[0] for r in at.radio if r.options)


def test_event_and_menu_aliases():
    at = _at()
    at.session_state["nav_page"] = "이벤트 분석"
    at.session_state["view_event"] = "시나리오"                   # 예전 이름
    at.run()
    assert not at.exception
    assert at.session_state["view_event"] == "혼잡 변화 시뮬레이션"
    assert any("차내 혼잡도 관측값이 아닙니다" in w.value for w in at.warning)
    assert any(i.value.startswith("**핵심 결과**") and "전체 분석 표본" in i.value for i in at.info)
    labels = [m.label for m in at.metric]
    assert labels == ["전체 분석 표본", "이벤트 영향 구간 통과 표본", "통과 표본 중 대응 유형이 바뀐 비율",
                      "시뮬레이션에서 혼잡 회피 어려움"]
    at2 = _at()
    at2.session_state["nav_page"] = "프로젝트 & 검증"               # 예전 메뉴 이름
    at2.run()
    assert not at2.exception and at2.session_state["nav_page"] == "프로젝트 소개·검증"
    assert at2.title[0].value == "프로젝트 소개·검증"


@pytest.mark.skipif(not HAS_APP, reason="app_v26 데이터 없음")
def test_extension_compare_table():
    """UI-08: 광역 켬 + 1~9호선 결과가 있으면 비교 표. 값은 두 엔진 결과 그대로, -N분 기준은 1~9호선 최단 경로."""
    import streamlit as st
    st.cache_resource.clear()
    at = _at()
    at.session_state["nav_page"] = "경로 추천"
    at.session_state["view_route"] = "경로"
    at.run()
    at.toggle(key="ext_on").set_value(True)
    at.run()
    at.selectbox(key="sel_origin").set_value("신도림")
    at.selectbox(key="sel_dest").set_value("석계")
    at.date_input[0].set_value(dt.date(2026, 10, 14))
    at.time_input[0].set_value(dt.time(8, 0))
    at.run()
    [b for b in at.button if b.label == "추천 경로 찾기"][0].click()
    at.run()
    assert not at.exception, [e.value[:300] for e in at.exception]
    tabs = [d.value for d in at.dataframe if list(d.value.columns) == ["항목", "1~9호선 추천 경로", "광역철도 포함 경로"]]
    if not tabs:
        pytest.skip("이 조건에서 광역 확정 추천 없음")
    t = tabs[0].set_index("항목")
    met, ext = {}, {}
    for m in at.metric:                                          # D-121: 확장 칸은 이름+도움말로 가름 (첫 칸 이름이 같음)
        (ext if KA.is_ext_metric(m.label, m.proto.help) else met).setdefault(m.label, m.value)
    assert t.loc["예상 소요시간 (첫 대기 제외)", "1~9호선 추천 경로"] == met[UT.TERM_TIME]
    assert t.loc["예상 소요시간 (첫 대기 제외)", "광역철도 포함 경로"] == ext[KA.EXT_METRIC_LABELS[0]]
    assert t.loc["시각표 기준 도착 (개별 열차)", "광역철도 포함 경로"] == ext[KA.EXT_METRIC_LABELS[1]]
    assert KA.EXT_METRIC_LABELS[2] in ext
    caps = " ".join(c.value for c in at.caption)
    assert KA.COMPARE_NOTE in caps                                  # 상세 펼침 안 비교 표 설명은 유지
    st.cache_resource.clear()
