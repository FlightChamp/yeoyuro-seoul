"""
tests/test_d128.py — D-128 빠른 도착 우선 모드의 메인 추천 경로 (docs/v2/preregistration_d128.md)

판정 함수(fast_pick)는 순수 함수로, 앱 화면은 AppTest 로 확인한다.
"""
from __future__ import annotations

import datetime as dt
import html
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
APP = ROOT / "app" / "streamlit" / "yeoyuro_seoul_app.py"
DATA9 = ROOT / "data" / "app_v26"
need_app = pytest.mark.skipif(
    not (ROOT / "data" / "marts" / "v2" / "train_timetable" / "stop_times.parquet").exists()
    or not (DATA9 / "data" / "marts" / "route_edge_mart.parquet").exists(), reason="mart 없음")

from yeoyuro_v2 import korail_app as KA          # noqa: E402


@dataclass
class _Leg:
    line: str
    korail: bool = True


@dataclass
class _Best:
    korail: bool = True
    status: str = KA.CONNECT_OK
    recommendation_status: str = ""
    expected_total_min: float | None = 20.0
    legs: list = field(default_factory=lambda: [_Leg("SB"), _Leg("3", False)])

    @property
    def is_reference(self):
        return self.recommendation_status == KA.REFERENCE_TITLE


@dataclass
class _Plan:
    best: object = field(default_factory=_Best)
    status: str = "ok"


# ---------------------------------------------------------------- 판정 규칙 (R1~R4)
@pytest.mark.parametrize("kw,want", [
    (dict(), ("promoted", True)),
    (dict(mode="calm"), ("mode", False)),
    (dict(mode="min_transfer"), ("mode", False)),
    (dict(mode="balanced"), ("mode", False)),
    (dict(ext=False), ("ext_off", False)),
    (dict(fallback=True), ("fallback", False)),
    (dict(plan=None), ("no_plan", False)),
    (dict(plan=_Plan(status="no_benefit", best=_Best(korail=False))), ("not_korail", False)),
    (dict(plan=_Plan(best=_Best(recommendation_status=KA.REFERENCE_TITLE))), ("reference", False)),
    (dict(plan=_Plan(best=_Best(status=KA.CONNECT_UNKNOWN))), ("not_connected", False)),
    (dict(base=None), ("no_compare", False)),
    (dict(plan=_Plan(best=_Best(expected_total_min=None))), ("no_compare", False)),
    (dict(base=20.04), ("not_faster", False)),          # 3초 이내 = 동률 → 1~9호선 우선
    (dict(base=20.0), ("not_faster", False)),
    (dict(base=19.0), ("not_faster", False)),           # 광역이 느림
    (dict(base=20.06), ("promoted", True)),             # 최소 개선 조건 없음 (잡음만 거름)
    (dict(plan=_Plan(best=_Best(legs=[_Leg("AR")])), allow_ar=False), ("ar_excluded", False)),
    (dict(plan=_Plan(best=_Best(legs=[_Leg("AR")]))), ("promoted", True)),   # D-121: 공항철도도 확정 추천 후보
])
def test_fast_pick_rules(kw, want):
    pk = KA.fast_pick(kw.get("mode", "fast"), kw.get("ext", True), kw.get("plan", _Plan()), kw.get("base", 44.9),
                      fallback=kw.get("fallback", False), allow_ar=kw.get("allow_ar", True))
    assert (pk.reason, pk.promoted) == want


def test_constants():
    assert KA.FAST_PROMOTE_MODES == ("fast",) and KA.FAST_PROMOTE_EPS_MIN == 0.05 and KA.FAST_PROMOTE_AR is True
    src = (ROOT / "yeoyuro_v2" / "korail_app.py").read_text(encoding="utf-8")
    assert "saving_min" not in src.split("def fast_pick", 1)[1]                  # 첫 대기 제외 차이로 판정하지 않음
    for f in ("53_evaluate_korail_3b.py", "54_evaluate_candidates.py"):          # 연구 재현 도구는 그대로
        p = ROOT / "scripts" / "v2" / f
        if p.exists():
            assert "fast_pick" not in p.read_text(encoding="utf-8")


# ---------------------------------------------------------------- 실제 계산 (같은 평가기 비교)
@pytest.fixture(scope="module")
def planner():
    sys.path.insert(0, str(ROOT / "app" / "streamlit"))
    import station_routing as sr
    from yeoyuro_v2 import data_release as DR
    from yeoyuro_v2.line9 import register_v1_directions
    mod = sr.load_scorer_class(ROOT)
    register_v1_directions(mod)
    src = DR.resolve_k3b(ROOT)
    sd = KA.service_day(dt.date(2026, 11, 30), "12:30")
    master = pd.read_csv(DATA9 / "data" / "master" / "station_display_master.csv")
    P = KA.ExtensionPlanner(DATA9, mod, sr, master, sd.timetable_day_type, query_date="2026-11-30", repo_root=ROOT,
                            include_3b=src.groups, k3b_stop_times=src.stop_times, k3b_local=(src.mode == "local"),
                            ar_confirmed=KA.AR_CONFIRMED_APP)
    return P, sd


@need_app
def test_total_min_and_baseline_path(planner):
    P, sd = planner
    plan = P.plan("왕십리", "도곡", sd)
    b = plan.best
    assert plan.status == "ok" and b.korail and b.expected_total_min is not None
    assert b.expected_total_min >= b.expected_min                                 # 첫 대기 포함 ≥ 첫 대기 제외
    assert P.total_min(b.path, sd) == pytest.approx(b.expected_total_min)        # 같은 평가기·같은 시각
    assert plan.baseline_path and plan.baseline_path[0].split("_", 1)[1].startswith("왕십리")
    assert P.total_min(plan.baseline_path, sd) > b.expected_total_min
    assert P.total_min(["X_없는역", "Y_없는역"], sd) is None                          # 평가 불가 → None (승격 안 함)


# ---------------------------------------------------------------- 앱 화면
def _texts(at) -> str:
    return html.unescape(" ".join([c.value for c in at.caption] + [m.value for m in at.markdown]
                                  + [w.value for w in at.warning] + [i.value for i in at.info]))


def _search(o, d, mode, ext=True, hh=12, mm=30):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(APP), default_timeout=600)
    at.session_state["nav_page"] = "경로 추천"
    at.session_state["view_route"] = "경로"
    at.run()
    if not ext:
        at.toggle(key="ext_on").set_value(False)
        at.run()
    at.selectbox(key="sel_origin").set_value(o)
    at.selectbox(key="sel_dest").set_value(d)
    at.date_input[0].set_value(dt.date(2026, 11, 30))
    at.time_input[0].set_value(dt.time(hh, mm))
    at.selectbox(key="w_mode").set_value(mode)
    at.run()
    at.button(key="btn_search").click()
    at.run()
    assert not at.exception
    return at


def _cards(at):
    """광역 비교 영역의 (왼쪽, 오른쪽) 카드 HTML. 왼쪽 = '도착 기대'(1~9호선), 오른쪽 = '도착 예상'(광역)."""
    cards = [html.unescape(m.value) for m in at.markdown if "yc-card" in m.value and "yc-kicker" in m.value]
    left = [c for c in cards if "도착 기대" in c]
    right = [c for c in cards if "도착 예상" in c and "환승" in c]
    return (left[0] if left else ""), (right[0] if right else "")


def _metrics(at):
    return {m.label: m.value for m in at.metric}


@need_app
def test_app_fast_promoted_consistent():
    """왕십리→도곡 12:30 빠른 도착: 메인 = 수인분당선 경로 (KPI·요약·상세·비교 카드·진단 위치 일관)."""
    at = _search("왕십리", "도곡", "fast")
    pk = at.session_state["fast_pick"]
    assert pk is not None and pk.promoted and pk.gain_min > 0
    plan = at.session_state["ext_result"]
    t = _texts(at)
    mt = _metrics(at)
    assert mt["최대 예상 혼잡도"] == "미확인" and mt["혼잡도 100% 이상 노출"] == "미확인"
    assert mt["예상 소요시간"] == "%.0f분" % plan.best.expected_min
    assert mt["예상 도착"] == plan.best.expected_arrive
    assert "수인분당선" in t and KA.FAST_MAIN_LEAD not in t and KA.FAST_UNKNOWN_NOTE not in t   # D-130 ③⑤
    assert KA.FAST_MAIN_TITLE in t and KA.FAST_MAIN_BODY in t
    assert "시각표 기준 %s" % plan.best.train_arrive in t
    assert any(e.label == "1~9호선 기준 혼잡 진단 보기" for e in at.expander)
    left, right = _cards(at)
    assert "광역철도 포함 경로" in right and "현재 추천" in right                   # 메인에만 '현재 추천'
    assert "현재 추천" not in left and "빠른 도착 우선 추천" not in left             # 왼쪽 카드가 메인처럼 보이지 않음
    assert ("1~9호선 최단 경로" in left) or ("1~9호선 추천 경로" in left)
    assert "아래 출발 시간·다른 경로 비교는 1~9호선 추천 경로" in t
    assert "0%" not in " ".join(c.value for c in at.caption if "확인된 구간" in c.value)


@need_app
def test_app_fast_left_name_only_when_same_path():
    """왕십리→대치: 앱 1~9호선 추천 경로 ≠ 광역 엔진 1~9호선 기준 경로 → '1~9호선 추천 경로'."""
    at = _search("왕십리", "대치", "fast")
    plan = at.session_state["ext_result"]
    rec = at.session_state["route_result"]["recommended"]
    left, _ = _cards(at)
    assert at.session_state["fast_pick"].promoted
    same = list(plan.baseline_path or []) == list(rec["path"])
    assert ("1~9호선 최단 경로" in left) == same and ("1~9호선 추천 경로" in left) == (not same)


@need_app
def test_app_calm_and_ext_off_unchanged():
    """혼잡 회피 모드·토글 끔: 메인 = 1~9호선 (D-128 이전과 같은 KPI)."""
    at = _search("왕십리", "도곡", "calm")
    pk = at.session_state["fast_pick"]
    assert pk is None or not pk.promoted
    mt = _metrics(at)
    assert mt["최대 예상 혼잡도"] != "미확인"
    assert KA.FAST_MAIN_TITLE not in _texts(at)
    left, right = _cards(at)
    assert "혼잡 회피 우선 추천" in left and "현재 추천" in left and "현재 추천" not in right
    at2 = _search("왕십리", "도곡", "fast", ext=False)
    assert at2.session_state["fast_pick"] is None
    assert _metrics(at2)["최대 예상 혼잡도"] != "미확인"


@need_app
def test_app_fast_not_promoted_when_no_benefit():
    at = _search("노량진", "이수", "fast")
    pk = at.session_state["fast_pick"]
    assert pk is None or not pk.promoted
    assert _metrics(at)["최대 예상 혼잡도"] != "미확인"
