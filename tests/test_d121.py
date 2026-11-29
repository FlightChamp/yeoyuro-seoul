"""
tests/test_d121.py — D-121 (사용자 요청 5건)

1) 역별·노선별 혼잡 그래프 세로축 0~200% (자료가 넘으면 늘림), 색 띠도 축 끝까지만
2) KPI 도움말 사용자 문구·이름 ('예상 소요시간'·'시각표 기준 도착'), p90 노출은 엔진 값 그대로·결측이면 문장 뺌
3) 1~9호선 범위 밖 안내를 제목·설명 분리형 카드로
4) 혼잡 탐색 머리말 한 줄
5) 앱에서 공항철도 경로도 확정 추천 (D-105 2절 개정). 연구 재현 기본값(ar_confirmed=False)은 그대로
"""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "app" / "streamlit"), str(ROOT / "tests")]
from yeoyuro_v2 import korail_app as KA        # noqa: E402
from yeoyuro_v2 import ui_text as UT           # noqa: E402

APP = ROOT / "app" / "streamlit" / "yeoyuro_seoul_app.py"
DATA9 = ROOT / "data" / "app_v26"
HAS_APP = (DATA9 / "data" / "marts" / "route_edge_mart.parquet").exists()
need_app = pytest.mark.skipif(not HAS_APP, reason="앱 자료 없음")
need_3b = pytest.mark.skipif(not (HAS_APP and KA.k3b_ready(ROOT)), reason="3-B 정차표 없음")


# ---------------------------------------------------------------------- 2) 문구
def test_user_texts_exact():
    assert UT.TIME_HELP == ("첫 열차 대기시간을 제외한 예상 이동시간입니다. 환승 이동 및 대기시간은 포함되며, "
                            "예상 도착 시각에는 첫 열차 대기시간도 반영됩니다.")
    assert UT.ARRIVE_HELP == ("출발 시각에 첫 열차 예상 대기시간과 예상 소요시간을 더한 시각입니다. 과거 배차 및 운행 패턴을 "
                              "기반으로 계산하며, 실시간 운행 상황은 반영하지 않습니다.")
    assert KA.BASIS_EXPECTED == ("첫 열차 대기시간을 제외한 예상 이동시간입니다. 환승 이동 및 대기시간을 포함하며, 환승 대기는 "
                                 "해당 시간대의 30분 단위 평균값을 적용합니다. 1~9호선 추천 경로와 동일한 기준으로 계산합니다.")
    assert KA.BASIS_TIMETABLE == ("선택한 출발 시각 이후 이용 가능한 열차를 계획 운행 시각표에 따라 연결한 도착 시각입니다. "
                                  "첫 열차 대기시간을 포함하며, 예상 도착 시각과 다를 수 있습니다.")
    assert KA.NO_BASE_HELP == "선택한 역이 1~9호선 기본 검색 범위에 속하지 않아 소요시간을 비교할 수 없습니다."
    assert KA.EXT_METRIC_LABELS[:2] == ("예상 소요시간", "시각표 기준 도착")
    assert (KA.NOT_IN_BASE_TITLE, KA.NOT_IN_BASE) == ("광역철도 이용이 필요한 경로입니다",
                                                      "1~9호선만으로는 이동할 수 없어 광역철도를 포함한 경로를 안내합니다.")


@pytest.mark.parametrize("p90, tail", [
    (7.6, "혼잡도가 높은 경우에는 약 8분으로 예상됩니다."), (0, "약 0분으로 예상됩니다."), (23.2, "약 23분으로 예상됩니다."),
    (None, "중앙값을 기준으로 계산합니다."), (float("nan"), "중앙값을 기준으로 계산합니다."), ("x", "계산합니다."),
    (-1, "계산합니다."),
])
def test_exp100_help_dynamic_and_missing(p90, tail):
    h = UT.exp100_help(p90)
    assert h.startswith("전체 열차 탑승시간 중 예상 혼잡도가 100% 이상인 구간을 지나는 시간입니다.") and h.endswith(tail)
    assert "%%" not in h


def test_is_ext_metric():
    assert KA.is_ext_metric("예상 소요시간", KA.BASIS_EXPECTED)
    assert not KA.is_ext_metric("예상 소요시간", UT.TIME_HELP)               # 1~9호선 카드 칸
    assert KA.is_ext_metric("시각표 기준 도착") and KA.is_ext_metric("광역 포함 예상 소요시간")   # 예전 이름
    assert not KA.is_ext_metric("예상 도착", UT.ARRIVE_HELP)


# ---------------------------------------------------------------------- 1) 그래프 축
def test_axis_max():
    src = APP.read_text(encoding="utf-8")
    assert "CONG_AXIS_MAX = 180" in src and "(130, top," in src      # D-122: 180%, 역·노선별 띠는 축 끝까지만


# ---------------------------------------------------------------------- 5) 공항철도 확정 추천
@pytest.fixture(scope="module")
def planners():
    import station_routing as sr
    from yeoyuro_v2.line9 import register_v1_directions
    mod = sr.load_scorer_class(ROOT)
    register_v1_directions(mod)
    disp = pd.read_csv(DATA9 / "data" / "master" / "station_display_master.csv")
    mk = lambda arc: KA.ExtensionPlanner(DATA9, mod, sr, disp, "weekday", query_date="2026-12-01", repo_root=ROOT,
                                         include_3b=True, ar_confirmed=arc)
    return mk(False), mk(True)


@need_3b
@pytest.mark.parametrize("o, d, hm", [("마곡나루", "서울역", "10:00"), ("김포공항", "서울역", "08:00")])
def test_ar_confirmed_in_app_mode_only(planners, o, d, hm):
    old, new = planners
    sd = KA.service_day("2026-12-01", hm)
    a, b = old.plan(o, d, sd), new.plan(o, d, sd)
    assert a.reference is not None and "AR" in [lg.line for lg in a.reference.legs]          # D-105 원래 규칙 그대로
    assert a.best is None or "AR" not in [lg.line for lg in a.best.legs]
    assert b.reference is None and b.status == "ok" and [lg.line for lg in b.best.legs] == ["AR"]
    assert not b.best.is_reference and b.best.status == KA.CONNECT_OK and b.best.train_arrive
    assert b.best.expected_min == pytest.approx(a.reference.expected_min)                     # 계산 값은 같음 (고르기만 바뀜)
    assert b.baseline_min == pytest.approx(a.baseline_min)


def test_app_passes_ar_confirmed():
    src = APP.read_text(encoding="utf-8")
    assert "ar_confirmed=_KA.AR_CONFIRMED_APP" in src and KA.AR_CONFIRMED_APP is True
    for f in ("53_evaluate_korail_3b.py", "54_evaluate_candidates.py"):                     # 연구 재현은 원래 규칙
        assert "ar_confirmed" not in (ROOT / "scripts" / "v2" / f).read_text(encoding="utf-8")


# ---------------------------------------------------------------------- 앱
def _at():
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(APP), default_timeout=900)
    at.session_state["nav_page"] = "경로 추천"
    at.session_state["view_route"] = "경로"
    return at


@need_3b
def test_app_ar_route_and_kpi_help():
    at = _at()
    at.run()
    assert at.toggle(key="ext_on").value is True
    at.selectbox(key="sel_origin").set_value("마곡나루")
    at.selectbox(key="sel_dest").set_value("서울역")
    at.date_input[0].set_value(dt.date(2026, 12, 1))
    at.time_input[0].set_value(dt.time(10, 0))
    at.run()
    [b for b in at.button if b.label == "추천 경로 찾기"][0].click()
    at.run()
    assert not at.exception, [e.value[:300] for e in at.exception]
    mds = " ".join(m.value for m in at.markdown)
    assert "yc-ext-best" in mds and KA.REFERENCE_TITLE not in mds
    helps = {(m.label, m.proto.help) for m in at.metric}
    assert ("예상 소요시간", UT.TIME_HELP) in helps and ("예상 도착", UT.ARRIVE_HELP) in helps
    assert ("예상 소요시간", KA.BASIS_EXPECTED) in helps and ("시각표 기준 도착", KA.BASIS_TIMETABLE) in helps
    e = [h for lab, h in helps if lab == UT.TERM_EXP100]
    assert e and e[0].startswith(UT.EXP100_HELP_BASE)
    assert "공항철도: 2025.12.29 기준" + KA.AR_REVISION_NOTE in mds


@need_app
def test_congestion_page_caption_and_axis():
    at = _at()
    at.session_state["nav_page"] = "혼잡 탐색"
    at.session_state["view_explore"] = "역·노선별"
    at.run()
    assert not at.exception
    caps = [c.value for c in at.caption]
    assert "역·노선별 시간대별 예상 혼잡도와 전체 철도망의 혼잡 회피 가능성을 확인할 수 있습니다." in caps
    assert not any("시간대에 따라 예상 혼잡도가 어떻게 변하는지" in c or "혼잡을 피할 수 있는 곳" in c for c in caps)
    specs = [p.proto.spec.replace(" ", "") for p in at.get("plotly_chart")]
    assert specs and all('"range":[0,' in s for s in specs)
    assert all('"y1":400' not in s for s in specs)
