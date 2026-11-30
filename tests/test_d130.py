"""D-130: 광역철도 포함 결과 화면 문구 10건 정리 (사용자 확정 문구). 엔진·추천·숫자는 바꾸지 않는다."""
from __future__ import annotations

import ast
import html
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
APP = ROOT / "app" / "streamlit" / "yeoyuro_seoul_app.py"
SRC = APP.read_text(encoding="utf-8")

from yeoyuro_v2 import korail_app as KA          # noqa: E402
from test_d128 import _search, _texts, need_app   # noqa: E402


def _cf_text():
    """앱의 CF_TEXT 사전 (진단 유형 문구)을 AST 로 꺼낸다 (앱 전체를 실행하지 않음)."""
    for node in ast.parse(SRC).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "CF_TEXT" for t in node.targets):
            return ast.literal_eval(node.value)
    for node in ast.parse(SRC).body:                    # 이름이 다르면 'invalid' 키를 가진 사전을 찾는다
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
            try:
                d = ast.literal_eval(node.value)
            except ValueError:
                continue
            if isinstance(d, dict) and isinstance(d.get("invalid"), str) and "05:30" in d["invalid"]:
                return d
    raise AssertionError("invalid 문구 사전 없음")


# ---------------------------------------------------------------- 문구 (소스·상수)
def test_new_constants():
    assert KA.OFF_CLEARED == "광역철도 미포함 시 이용할 수 없는 역입니다. 출발역 또는 도착역을 다시 선택해 주세요."     # ⑥
    assert KA.NONE_FOUND == "선택한 시각에는 이용 가능한 광역철도 포함 경로를 찾지 못했습니다."                         # ⑧


def test_source_texts():
    assert "아래 출발 시간·다른 경로 비교는 1~9호선 추천 경로 기준입니다." in SRC                                       # ①
    assert "1~9호선 추천 경로(%s) 기준입니다" not in SRC
    assert "미확인 구간은 혼잡도 평가에 포함하지 않습니다." in SRC and "미확인 구간(%s)" not in SRC                    # ④
    assert "st.caption(_KA.FAST_UNKNOWN_NOTE)" not in SRC                                                            # ⑤
    assert ("자정 이후의 출발 시각은 전날 운행일의 시각표와 혼잡도 데이터를 기준으로 계산합니다. " in SRC
            and "실제 막차 이용 및 환승 가능 여부는 별도로 확인해 주세요." in SRC
            and "자정 뒤 입력은 전날 운행일의 시각표·혼잡 통계로 계산합니다" not in SRC)                              # ⑦
    assert "(주요 사유: %s)" in SRC and "주된 사유" not in SRC                                                      # ⑧
    assert "_KA.EXCLUDED_PREFIX" not in SRC                                                                         # ⑨
    assert "st.caption(_KA.BASIS_TIMETABLE)" not in SRC                                                             # ②


def test_invalid_text():
    assert _cf_text()["invalid"] == ("출발·도착 시각이 혼잡도 분석 가능 시간대(05:30~다음 날 01:00)를 벗어나 "
                                     "혼잡 회피 여부를 판정할 수 없습니다.")                                         # ⑩


def test_kept_elsewhere():
    """지운 것은 '화면 본문' 줄뿐: 계산 기준 펼침·도움말(?)·평가 도구용 상수는 남는다."""
    assert KA.BASIS_TIMETABLE in KA.basis_markdown()
    assert "help=_KA.FAST_UNKNOWN_NOTE" in SRC and "help=_KA.BASIS_TIMETABLE" in SRC
    assert KA.EXCLUDED_PREFIX and KA.FAST_MAIN_LEAD


# ---------------------------------------------------------------- 실제 화면 (왕십리 → 도곡 빠른 도착, 광역 승격)
@need_app
def test_app_promoted_screen():
    at = _search("왕십리", "도곡", "fast")
    plan = at.session_state["ext_result"]
    b = plan.best
    t = _texts(at)
    caps = [html.unescape(c.value) for c in at.caption]
    line = "왕십리 → 도곡 · 수인분당선 · 환승 %d회 · 예상 %d분" % (b.transfers, round(b.expected_min))
    assert line in caps                                                                                             # ③
    assert KA.FAST_MAIN_LEAD not in t and KA.FAST_UNKNOWN_NOTE not in t                                             # ③⑤
    assert "아래 출발 시간·다른 경로 비교는 1~9호선 추천 경로 기준입니다." in caps                                     # ①
    assert "혼잡도 자료가 제공되는 구간만 표시합니다. 미확인 구간은 혼잡도 평가에 포함하지 않습니다." in caps          # ④
    assert KA.BASIS_TIMETABLE not in " ".join(caps)          # ② 화면 본문 줄에서는 빠짐 (접힌 '계산 기준' 펼침에는 남음)
    assert KA.EXCLUDED_PREFIX not in t                                                                              # ⑨
    mt = {m.label: m.value for m in at.metric}
    assert mt["최대 예상 혼잡도"] == "미확인" and mt["혼잡도 100% 이상 노출"] == "미확인"                              # 숫자·상태 불변
    assert "시각표 기준 %s" % b.train_arrive in t


@need_app
def test_app_late_night_caption():
    at = _search("서울역", "시청", "calm", ext=False, hh=0, mm=30)
    t = _texts(at)
    assert "자정 이후의 출발 시각은 전날 운행일의 시각표와 혼잡도 데이터를 기준으로 계산합니다." in t                 # ⑦
    assert "실제 막차 이용 및 환승 가능 여부는 별도로 확인해 주세요." in t


# ---------------------------------------------------------------- ⑪ 목록 밖 역 값 (사용자 PC IndexError 보고)
@need_app
@pytest.mark.parametrize("bad, korail_only", [("가좌", True), ("없는역", False)])
def test_stale_station_cleared(bad, korail_only):
    """광역 끔인데 위젯·canonical 에 광역 전용역(또는 목록에 없는 값)이 남아 있어도 화면이 멈추지 않고 비운다."""
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(APP), default_timeout=600)
    at.session_state["nav_page"] = "경로 추천"
    at.session_state["view_route"] = "경로"
    at.session_state["ext_on"] = False
    at.session_state["origin_station_key"] = bad
    at.session_state["sel_origin"] = bad
    at.session_state["destination_station_key"] = "서울역"
    at.session_state["sel_dest"] = "서울역"
    at.run()
    assert not at.exception
    assert at.session_state["origin_station_key"] is None and at.session_state["sel_origin"] is None
    assert at.session_state["destination_station_key"] == "서울역"
    warned = any(KA.OFF_CLEARED in w.value for w in at.warning)
    assert warned == korail_only
