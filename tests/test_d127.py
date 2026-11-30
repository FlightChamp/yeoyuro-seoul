"""
tests/test_d127.py — D-127 배포 후 화면 수정 묶음 (화면만: 엔진·연구 결과·추천 정책 불변)

① 검색 상태에 따른 결과 영역 (일반 역·광역철도 전용역 같은 원칙) · 검색 전 안내 문구 통일
② 조건 변경 안내 카드 (제목·설명), 예전 결과 숨김, 광역 토글도 검색 조건, 전용역 조건 변경 때 '계산 실패' 경고가 뜨지 않음
③ 제목 링크(쇠사슬) 클릭 시 화면 잘림: 사이드바 min-height 를 첫 번째 div 로 한정 (+ 링크 아이콘 숨김)
④ 노선 선택 라디오(역별 혼잡도·역 정보)에 노선 색 원형 아이콘 (ASCII key, 그 위젯 안 CSS)
⑤ 역별 혼잡도 카드·표·노선 선택지 = 그래프와 같은 예상 혼잡도(중앙값) 기준, 9호선 포함, 관측 최고치는 보조 줄
"""
from __future__ import annotations

import datetime as dt
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
APP = ROOT / "app" / "streamlit" / "yeoyuro_seoul_app.py"
DATA9 = ROOT / "data" / "app_v26"
LOOKUP = DATA9 / "data" / "marts" / "congestion_edge_lookup.parquet"
PROFILE = ROOT / "data" / "marts" / "congestion_station_profile.csv"
need_app = pytest.mark.skipif(
    not (ROOT / "data" / "marts" / "v2" / "train_timetable" / "stop_times.parquet").exists()
    or not (DATA9 / "data" / "marts" / "route_edge_mart.parquet").exists(), reason="mart 없음")
need_cong = pytest.mark.skipif(not LOOKUP.exists() or not PROFILE.exists(), reason="혼잡 mart 없음")

SRC = APP.read_text(encoding="utf-8")


_NAMES = {"PRIMARY", "LINE_COLORS", "line_label", "line_sort_key", "PRE_SEARCH_NOTE", "STALE_TITLE", "STALE_BODY",
          "CONG_PEAK_THRESHOLD", "CONG_BIN0_MIN", "CONG_BIN_W", "CONG_AM", "CONG_PM", "OBS_MAX_LABEL",
          "line_icon_text", "line_radio_css", "station_cong_series", "cong_summary", "observed_max",
          "station_lines", "cong_top_table"}


class _NS:
    pass


def _app_module():
    """앱 파일에서 D-127 순수 함수·상수만 꺼내 실행한다 (앱 전체를 import 하면 main() 이 화면을 그린다).
    cong_top_table 의 load_mart 는 실제 lookup 파일을 읽는 대역, st.cache_data 는 그대로 통과."""
    import ast
    tree = ast.parse(SRC)
    body = []
    for n in tree.body:
        if isinstance(n, ast.FunctionDef) and n.name in _NAMES:
            n.decorator_list = []
            body.append(n)
        elif isinstance(n, (ast.Assign, ast.AnnAssign)):
            tg = n.targets if isinstance(n, ast.Assign) else [n.target]
            names = {e.id for t in tg for e in ([t] if isinstance(t, ast.Name) else getattr(t, "elts", []))
                     if isinstance(e, ast.Name)}
            if names and names <= _NAMES:
                body.append(n)
    ns = {"pd": pd, "np": np, "load_mart": lambda name, *a, **k: pd.read_parquet(LOOKUP)}
    exec(compile(ast.Module(body=body, type_ignores=[]), str(APP), "exec"), ns)
    m = _NS()
    m.__dict__.update(ns)
    return m


# ---------------------------------------------------------------- ③ CSS (소스 확인 + 브라우저 확인은 D-127 기록)
def test_sidebar_css_first_child_only():
    assert 'section[data-testid="stSidebar"] > div:first-child {{ background: {PRIMARY}; min-height: 100vh; }}' in SRC
    assert 'section[data-testid="stSidebar"] > div {{ background' not in SRC      # 손잡이까지 100vh 가 되던 규칙
    assert '[data-testid="stHeaderActionElements"] {{ display: none !important; }}' in SRC


# ---------------------------------------------------------------- ①② 문구·서명
def test_texts_and_signature():
    m = _app_module()
    assert m.PRE_SEARCH_NOTE == "'추천 경로 찾기'를 누르면 검색 결과가 표시됩니다."
    assert m.STALE_TITLE == "검색 조건이 변경되었습니다"
    assert m.STALE_BODY == "변경된 조건으로 경로를 확인하려면 '추천 경로 찾기'를 눌러 주세요."
    assert "[경로 검색]" not in SRC                                   # 실제 버튼 이름과 다른 옛 문구
    assert "STALE_NOTE" not in SRC
    assert 'bool(s.get("ext_on")))' in SRC                           # 광역 토글도 검색 조건


def _route_at():
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(APP), default_timeout=600)
    at.session_state["nav_page"] = "경로 추천"
    at.session_state["view_route"] = "경로"
    at.run()
    return at


def _texts(at) -> str:
    import html
    return html.unescape(" ".join([c.value for c in at.caption] + [m.value for m in at.markdown]
                    + [w.value for w in at.warning] + [i.value for i in at.info]))


def _set(at, o, d, hh=12, mm=30):
    at.selectbox(key="sel_origin").set_value(o)
    at.selectbox(key="sel_dest").set_value(d)
    at.date_input[0].set_value(dt.date(2026, 11, 30))
    at.time_input[0].set_value(dt.time(hh, mm))
    at.run()


def _search(at):
    at.button(key="btn_search").click()
    at.run()


@need_app
def test_normal_station_before_after_and_stale():
    """일반 역: 검색 전 = 안내 한 줄만 (광역 결과 제목 없음) → 검색 후 = 결과, 안내 사라짐 → 조건 변경 = 안내 카드만."""
    m = _app_module()
    from yeoyuro_v2 import korail_app as KA
    at = _route_at()
    assert at.toggle(key="ext_on").value is True
    _set(at, "왕십리", "대치")
    t = _texts(at)
    assert not at.exception
    assert m.PRE_SEARCH_NOTE in t
    assert KA.CARD_TITLE not in t and "광역철도 포함 경로와 비교" not in t
    _search(at)
    t = _texts(at)
    assert not at.exception
    assert m.PRE_SEARCH_NOTE not in t
    assert at.session_state["route_result"] is not None
    assert "광역철도 포함 경로와 비교" in t                                    # 검색 후 광역 비교 영역
    at.time_input[0].set_value(dt.time(13, 0))                                  # 조건 변경
    at.run()
    t = _texts(at)
    assert m.STALE_TITLE in t and m.STALE_BODY in t
    assert "광역철도 포함 경로와 비교" not in t and "추천 결과" not in [s.value for s in at.subheader]
    _search(at)
    at.toggle(key="ext_on").set_value(False)                                    # 토글도 조건 변경
    at.run()
    assert m.STALE_TITLE in _texts(at)


@need_app
def test_korail_only_station_states():
    """광역철도 전용역(코레일 1호선 용산): 검색 전 = 안내 카드 + 안내 한 줄 (결과 제목 없음) → 검색 후 = 결과 영역
    → 조건 변경 = 조건 변경 카드 ('계산하지 못했습니다' 실패 경고가 아님)."""
    m = _app_module()
    from yeoyuro_v2 import korail_app as KA
    at = _route_at()
    _set(at, "용산", "서울역")
    t = _texts(at)
    assert not at.exception
    assert KA.NOT_IN_BASE in t and m.PRE_SEARCH_NOTE in t
    assert KA.CARD_TITLE not in t
    _search(at)
    t = _texts(at)
    assert not at.exception
    assert KA.NOT_IN_BASE in t and KA.CARD_TITLE in t and m.PRE_SEARCH_NOTE not in t
    at.time_input[0].set_value(dt.time(13, 0))
    at.run()
    t = _texts(at)
    assert KA.NOT_IN_BASE in t and m.STALE_TITLE in t
    assert "계산하지 못했습니다" not in t and KA.CARD_TITLE not in t


@need_app
def test_korail_only_classification_uses_enabled_lines():
    """전용역 판정 = 실제로 켜진 노선의 역 중 1~9호선 기본 목록에 없는 역. 도곡(3호선)은 전용역이 아님."""
    from yeoyuro_v2 import korail_app as KA
    disp = pd.read_csv(DATA9 / "data" / "master" / "station_display_master.csv")
    on = frozenset({"GJ", "GC", "SB", "AR"})
    for n in ("도곡", "대치", "선릉", "왕십리", "서울역", "마곡나루", "청량리", "공덕"):
        assert not KA.is_korail_only(n, disp, on), n
    assert KA.is_korail_only("용산", disp, on) and KA.is_korail_only("용산", disp, frozenset())   # 코레일 1호선 구간
    if KA.k3b_ready(ROOT):
        assert KA.is_korail_only("구룡", disp, on) and KA.is_korail_only("한티", disp, on)
        assert not KA.is_korail_only("구룡", disp, on - {"SB"})            # 수인분당선이 꺼지면 고를 수 없는 역


# ---------------------------------------------------------------- ⑤ 역별 혼잡도 = 그래프 기준
def test_cong_summary_rules():
    m = _app_module()
    labels = {i: "L%d" % i for i in range(10)}
    s = pd.Series([10.0, np.nan, 90.0, 90.0, 85.0, 20.0], index=[0, 1, 2, 3, 4, 5])
    r = m.cong_summary(s, labels)
    assert r["max"] == 90.0 and r["peak_bin"] == "L2"                  # 동률이면 이른 시간대
    assert r["mean"] == pytest.approx(np.mean([10, 90, 90, 85, 20]))   # 값이 없는 칸(운행 안 함)은 빼고
    assert r["dur_min"] == 3 * 30                                       # 80% 이상 칸 × 30분
    assert m.cong_summary(pd.Series([np.nan, np.nan]), labels) == {}


@need_cong
def test_hansung_card_equals_graph_peak():
    """사용자 발견 사례: 한성대입구 4호선 하행 평일 — 카드 최대 = 그래프 최고점 139.0% (08:30~09:00), 관측 최고 184.5% 는 보조."""
    m = _app_module()
    lookup, prof = pd.read_parquet(LOOKUP), pd.read_csv(PROFILE)
    piv, tb = m.station_cong_series(lookup, "한성대입구", "weekday", "4")
    r = m.cong_summary(piv["down"], tb)
    assert r["max"] == pytest.approx(float(piv["down"].max())) == pytest.approx(139.0)
    assert r["peak_bin"] == "08:30~09:00"
    assert m.observed_max(prof, "한성대입구", "weekday", "4", "down") == pytest.approx(184.5)


@need_cong
def test_line9_included_and_time_order():
    """9호선(일반·급행)도 선택지에 들어오고, 자정 뒤 시간대 이름이 섞여도 그래프·요약은 시간 순서."""
    m = _app_module()
    lookup = pd.read_parquet(LOOKUP)
    assert m.station_lines(lookup, "고속터미널", "weekday") == ["3", "7", "9L", "9X"]
    assert m.station_lines(lookup, "가양", "weekday") == ["9L", "9X"]
    assert m.station_lines(lookup, "서울역", "weekday") == ["1", "4"]
    piv, tb = m.station_cong_series(lookup, "가양", "weekday", "9L")
    assert list(piv.index) == sorted(piv.index)
    assert [tb[i] for i in piv.index][-1] in ("00:30~01:00", "24:30~25:00")    # 마지막 = 자정 뒤 (앞으로 오지 않음)
    assert m.observed_max(pd.read_csv(PROFILE), "가양", "weekday", "9L", "down") is None   # 9호선 관측 최고치 자료 없음


@need_cong
def test_top_table_ranks_by_expected_max():
    m = _app_module()
    top = m.cong_top_table("weekday")
    lookup = pd.read_parquet(LOOKUP)
    lk = lookup[lookup.day_type == "weekday"]
    g = lk.groupby(["station_name", "line_id", "direction", "time_bin_index"])["congestion_median"].mean()
    assert top["max"].max() == pytest.approx(g.max())
    assert set(top["line_id"]) >= {"9L", "9X"}


# ---------------------------------------------------------------- ④ 노선 아이콘
def test_line_radio_css_scoped_and_dynamic():
    m = _app_module()
    css = m.line_radio_css("cong_line_abc123", ["3", "7", "9L", "9X"])
    assert css.count(".st-key-cong_line_abc123 ") >= 9                     # 모든 규칙이 그 위젯 안으로 한정
    assert re.findall(r"content:'(\w)'; background:(#[0-9A-Fa-f]{6})", css) == [
        ("3", m.LINE_COLORS["3"]), ("7", m.LINE_COLORS["7"]), ("9", m.LINE_COLORS["9L"]), ("9", m.LINE_COLORS["9X"])]
    assert "input[value='3']" in css and "> :nth-child(4)" in css         # 실제 선택지 순서대로 (고정 순서 가정 없음)
    css2 = m.line_radio_css("k", ["4", "1"])
    assert re.findall(r"content:'(\w)'", css2) == ["4", "1"]
    assert "padding:1px 8px" in css and "border-radius:10px" in css and "font-size:0.78rem" in css   # 경로 추천 .badge 와 같은 모양
    assert m.line_label("9L") == "9호선 일반" and m.line_label("9X") == "9호선 급행"


@need_app
@need_cong
def test_station_page_radio_keys_and_9x_selection():
    """역별 혼잡도: 노선 라디오 key 는 ASCII·역마다 다름. 고속터미널에서 9호선 급행을 고르면 카드가 9호선 급행으로."""
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(APP), default_timeout=600)
    at.session_state["nav_page"] = "혼잡 탐색"
    at.run()
    assert not at.exception
    sb = [s for s in at.selectbox if s.label == "역"][0]
    sb.set_value("고속터미널")
    at.run()
    radios = [r for r in at.radio if r.label == "노선"]
    assert len(radios) == 1
    r = radios[0]
    assert re.fullmatch(r"cong_line_[0-9a-f]{10}", r.key)
    assert list(r.options) == ["3호선", "7호선", "9호선 일반", "9호선 급행"]
    r.set_value("9X")
    at.run()
    assert not at.exception
    mds = " ".join(x.value for x in at.markdown)
    assert "9호선 급행 · " in mds and "최대 예상 혼잡도" in mds
    key_g = r.key
    [s for s in at.selectbox if s.label == "역"][0].set_value("서울역")
    at.run()
    r2 = [r for r in at.radio if r.label == "노선"][0]
    assert r2.key != key_g and list(r2.options) == ["1호선", "4호선"] and r2.value == "1"   # 다른 역으로 선택이 넘어가지 않음
