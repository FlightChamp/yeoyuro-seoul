"""
yeoyuro_seoul_app.py — 여유로 서울 쾌적 경로 추천
==========================================

실행
----
    streamlit run app/streamlit/yeoyuro_seoul_app.py -- --root .

설계 원칙
---------
1. 사용자 입력과 지도 클릭은 **역 단위(station-level)** 다. "1호선 서울역"이 아니라 "서울역".
2. 내부 그래프와 혼잡도 계산은 호선별 station_uid 단위를 유지한다.
   환승역에서 어떤 노선을 처음 탈지는 알고리즘이 후보로 비교하며,
   **최초 승차 노선 선택은 환승으로 계산하지 않는다.**
3. 마트 로딩은 @st.cache_data, 그래프/스코어러 객체는 @st.cache_resource.
4. 계산 실패 시 v1 값 또는 precomputed demo 로 fallback 하되, 결과에 계산 출처(provenance)를 붙이고
   화면에 대체 결과임을 알리며 로그(yeoyuro.route)에 남긴다 (D-075). 에러 창은 띄우지 않는다.
5. 혼잡도는 실시간이 아니라 **과거 패턴 기반 기대 혼잡 위험도**임을 상시 명시한다.
6. 환승 호차/문은 원본에 있는 조합만 표시한다(추정 금지).
7. 대안이 없으면 억지 추천하지 않고 no_meaningful_alternative 정책을 표시한다.
"""

from __future__ import annotations

import os
import re
import sys
from datetime import date, datetime, time as dtime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import streamlit as st


# --------------------------------------------------------------------------
# 경로
# --------------------------------------------------------------------------
def resolve_root() -> Path:
    for i, a in enumerate(sys.argv):
        if a == "--root" and i + 1 < len(sys.argv):
            return Path(sys.argv[i + 1]).resolve()
    here = Path(__file__).resolve()
    for p in [here.parent, *here.parents]:
        if (p / "data" / "marts").exists():
            return p
    return Path(".").resolve()


ROOT = resolve_root()
MARTS = ROOT / "data" / "marts"
MASTER = ROOT / "data" / "master"
REPORTS = ROOT / "reports"
# v2.6: 앱 전용 1~9호선 데이터 폴더 (scripts/v2/30_build_app_data.py 가 생성).
# 있으면 앱은 여기를 먼저 읽고, 없는 파일만 기존 data/ 에서 읽는다. 분석 스크립트용 data/ 는 그대로 둔다.
APP_DATA = ROOT / "data" / "app_v26"
DATA_ROOT = APP_DATA if (APP_DATA / "data" / "marts" / "route_edge_mart.parquet").exists() else ROOT
MAP_WORKBOOK = ROOT / "data" / "master" / "yeoyuro_seoul_vector_map_coordinate_workbook.xlsx"
for extra in (ROOT, ROOT / "scripts", ROOT / "app" / "streamlit"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import module_guard as _MG  # noqa: E402 — D-113: push 뒤 옛 판 모듈이 남는 일 방지 (바뀐 저장소 모듈 다시 불러오기)
_MG.refresh(ROOT, _MG.streamlit_clear)

from yeoyuro_v2 import provenance as _PV  # noqa: E402 — 계산 출처 기록 (D-075)
from yeoyuro_v2 import korail_app as _KA  # noqa: E402 — 광역철도 확장 토글 (D-101, 기본 끔)
from yeoyuro_v2 import data_release as _DR  # noqa: E402 — 3-B 정차표 실행 모드·공개 정책 (D-112)
from yeoyuro_v2 import ui_text as _UT  # noqa: E402 — 화면 문구·표시값 (D-118, 계산 값은 읽기만)
from yeoyuro_v2.service_day import service_clock as _service_clock  # noqa: E402 — 심야 운행일 (D-103)

st.set_page_config(page_title="여유로 서울", page_icon="🚇", layout="wide",
                   initial_sidebar_state="auto")      # D-119: 좁은 화면(모바일)에서는 접힌 채 시작

# 브랜드 색
PRIMARY = "#0E2439"     # 브랜드 네이비 (D-119, 이전 #002D56)
SECONDARY = "#9B7E52"   # 골드 — 선택 상태·강조 (D-119, 이전 #8D7150)
BASE_BG = "#F7F9FC"
LIGHT = "#F3F4F6"
TEXT = "#172033"
MUTED = "#526174"       # 보조 문구 — 흐린 회색 대신 명도 대비를 확보한 값
BORDER = "#E2E8F0"
OK = "#2E7D5B"          # 여유·긍정
WARNC = "#A86B12"       # 주의·미확인
BAD = "#B94A48"         # 높은 혼잡
DANGER = "#C62828"
WARN = "#EF6C00"

LINE_COLORS = {
    "1": "#0052A4", "2": "#009D3E", "3": "#EF7C1C", "4": "#00A5DE",
    "5": "#996CAC", "6": "#CD7C2F", "7": "#747F00", "8": "#E6186C",
    "9": "#BDB092", "9L": "#BDB092", "9X": "#A08A4E",   # v2.6 9호선 (급행은 조금 진하게)
    # 3B-3 광역철도 확장: 노선도 작업 엑셀 Lines 시트의 색 (경춘선은 노선도에 따로 그리지 않음 — 배지만)
    "GJ": "#77C4A3", "SB": "#F5A200", "AR": "#0090D2", "GC": "#0C8E72",
}
PLANNED_LINE = "#B0B7C3"     # 확장 끔(또는 자료 없음)일 때 확장 구간: 회색 점선


def line_label(x) -> str:
    """노선 표시 이름. 내부 id 9L/9X 를 사용자에게 그대로 보이지 않는다."""
    return {"9L": "9호선 일반", "9X": "9호선 급행", "GJ": "경의중앙선", "SB": "수인분당선", "AR": "공항철도",
            "GC": "경춘선"}.get(str(x), "%s호선" % x)


def line_sort_key(x):
    """노선 정렬 (1~9, 9 일반 → 9 급행). int() 로 정렬하면 9L/9X 에서 오류가 난다."""
    x = str(x)
    return (int(x[0]) if x[:1].isdigit() else 99, x)

DISCLAIMER = ("표시된 혼잡도는 실시간 측정값이 아닌 **과거 패턴 기반 예상 혼잡도(기대값)**입니다. "
              "혼잡도는 정원 대비 승차 인원 비율이며, 100%는 1~8호선 열차 1칸 160명(좌석 54 + 입석 106), 9호선 1칸 약 154명 기준입니다.")

MODE_LABEL = {"calm": "혼잡 회피", "fast": "빠른 도착",
              "min_transfer": "환승 최소", "balanced": "균형"}
# D-119: 입력 화면 표시 이름 (내부 모드 값·MODE_LABEL 은 그대로)
MODE_WIDGET_LABEL = "추천 기준"
MODE_OPTION_LABEL = {"calm": "혼잡 회피 우선", "fast": "빠른 도착 우선", "min_transfer": "환승 최소", "balanced": "균형"}
SEARCH_LABEL = "추천 경로 찾기"

DIRECTION_KO = {"up": "상행", "down": "하행", "inner": "내선", "outer": "외선"}
DAY_TYPE_KO = {"weekday": "평일", "saturday": "토요일", "sunday": "일요일"}

# ---------------------------------------------------------------------------
# 노선별 혼잡 단면용 서비스 계통 정의.
#   화면 표시명과 내부 조회 키(line_id / branch / direction)를 분리한다.
#   역 순서는 station_code 로 정렬하면 안 된다.
#   성수지선이 성수(211) -> 용답(244) -> 신답(245) -> 용두(250) -> 신설동(246) 처럼
#   번호 순서와 운행 순서가 다르기 때문이다. 그래프를 걸어서 순서를 만든다.
#   directions: (표시명, 내부 direction 코드, 시작역, 끝역)
# ---------------------------------------------------------------------------
SERVICE_PATTERNS = [
    {"label": "1호선", "line": "1", "scope": "main",
     "directions": [("서울역 방면", "down", "청량리", "서울역"),
                    ("청량리 방면", "up", "서울역", "청량리")]},
    {"label": "2호선 본선", "line": "2", "scope": "line2_main",
     "directions": [("내선순환", "inner", "시청", "충정로"),
                    ("외선순환", "outer", "시청", "을지로입구")]},
    {"label": "2호선 성수지선", "line": "2", "scope": "seongsu",
     "directions": [("신설동 방면", "outer", "성수", "신설동"),
                    ("성수 방면", "inner", "신설동", "성수")]},
    {"label": "2호선 신정지선", "line": "2", "scope": "sinjeong",
     "directions": [("까치산 방면", "inner", "신도림", "까치산"),
                    ("신도림 방면", "outer", "까치산", "신도림")]},
    {"label": "3호선", "line": "3", "scope": "main",
     "directions": [("오금 방면", "down", "지축", "오금"),
                    ("지축 방면", "up", "오금", "지축")]},
    {"label": "4호선", "line": "4", "scope": "main",
     "directions": [("남태령 방면", "down", "불암산", "남태령"),
                    ("불암산 방면", "up", "남태령", "불암산")]},
    {"label": "5호선 방화–하남검단산", "line": "5", "scope": "hanam",
     "directions": [("하남검단산 방면", "down", "방화", "하남검단산"),
                    ("방화 방면", "up", "하남검단산", "방화")]},
    {"label": "5호선 방화–마천", "line": "5", "scope": "macheon",
     "directions": [("마천 방면", "down", "방화", "마천"),
                    ("방화 방면", "up", "마천", "방화")]},
    {"label": "6호선", "line": "6", "scope": "main",
     "directions": [("응암순환 → 신내 방면", "down", "응암", "신내"),
                    ("신내 → 응암 방면", "up", "신내", "응암")]},
    {"label": "7호선", "line": "7", "scope": "main",
     "directions": [("온수 방면", "down", "장암", "온수"),
                    ("장암 방면", "up", "온수", "장암")]},
    {"label": "8호선", "line": "8", "scope": "main",
     "directions": [("모란 방면", "down", "암사역사공원", "모란"),
                    ("암사역사공원 방면", "up", "모란", "암사역사공원")]},
]

# 2호선 지선 전용 역 (본선 순서에 섞이면 안 된다)
SEONGSU_ONLY = {"용답", "신답", "용두", "신설동"}
SINJEONG_ONLY = {"도림천", "양천구청", "신정네거리", "까치산"}
# 5호선 강동 이후 분기
HANAM_ONLY = {"길동", "굽은다리", "명일", "고덕", "상일동", "강일", "미사",
              "하남풍산", "하남시청", "하남검단산"}
MACHEON_ONLY = {"둔촌동", "올림픽공원", "방이", "오금", "개롱", "거여", "마천"}

# 내부 노드명을 사용자 표시명으로 (내부 표기를 그대로 노출하지 않는다)
DISPLAY_STATION_NAME = {"응암S": "응암(순환 시작)"}

# ---------------------------------------------------------------------------
# 전역 스타일 (D-119 디자인 시스템). 네이비·골드 브랜드는 유지하고 가독성·정보 위계를 높인다.
#   Primary #0E2439 (브랜드·주요 버튼) · Accent #9B7E52 (선택 상태·강조) · Background #F7F9FC
#   Text #172033 · Secondary #526174 (설명·보조 — 흐린 회색 대신 명도 대비 확보) · Border #E2E8F0
#   상태: 여유·긍정 #2E7D5B · 주의·미확인 #A86B12 · 높은 혼잡 #B94A48
# 노선색은 노선 구분에만 쓰고, 혼잡 위험은 상태 색으로만 표현한다.
# ---------------------------------------------------------------------------
st.markdown(f"""
<style>
  .stApp {{ background: {BASE_BG}; color: {TEXT}; }}
  [data-testid="stAppViewContainer"], [data-testid="stMain"] {{ background: {BASE_BG}; }}
  [data-testid="stHeader"] {{ background: transparent; }}
  h1 {{ color: {TEXT}; font-size: 2rem !important; font-weight: 800 !important; letter-spacing: -0.02em; }}
  h2, h3 {{ color: {TEXT}; letter-spacing: -0.01em; }}
  h3 {{ font-size: 1.3rem !important; }}
  h4 {{ color: {TEXT}; font-size: 1.08rem !important; }}
  p, li {{ color: {TEXT}; }}
  [data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p,
  .stCaption, small {{ color: {MUTED} !important; font-size: 0.86rem; line-height: 1.55; opacity: 1 !important; }}
  .badge {{ display:inline-block; padding:1px 8px; margin-right:4px;
           border-radius:10px; color:#fff; font-size:0.78rem; font-weight:600; }}

  /* ---------- 카드 (테두리 컨테이너) ---------- */
  [data-testid="stVerticalBlockBorderWrapper"]:has(> div > [data-testid="stVerticalBlock"]) {{
      background: #FFFFFF; border-color: {BORDER} !important; border-radius: 12px;
  }}
  [data-testid="stExpander"] details {{ background: #FFFFFF; border-color: {BORDER} !important; border-radius: 10px; }}
  [data-testid="stExpander"] summary p {{ font-weight: 600; color: {TEXT}; }}

  /* ---------- KPI (st.metric) ---------- */
  [data-testid="stMetricLabel"] p {{ color: {MUTED} !important; font-size: 0.84rem !important; font-weight: 600; }}
  [data-testid="stMetricValue"] {{ color: {TEXT}; font-size: 1.85rem !important; font-weight: 750; line-height: 1.25; }}
  [data-testid="stMetricDelta"] {{ font-size: 0.82rem !important; }}

  /* ---------- 표 ---------- */
  [data-testid="stTable"] table {{ font-size: 0.88rem; }}
  [data-testid="stTable"] th {{ color: {MUTED} !important; font-weight: 600; background: {BASE_BG}; }}
  [data-testid="stTable"] td {{ font-variant-numeric: tabular-nums; }}

  /* ---------- 공통 카드 HTML (yc-*) ---------- */
  .yc-card {{ background:#FFFFFF; border:1px solid {BORDER}; border-radius:12px; padding:14px 16px; margin:4px 0 10px; }}
  .yc-kicker {{ color:{MUTED}; font-size:0.8rem; font-weight:600; margin-bottom:2px; }}
  .yc-title {{ color:{TEXT}; font-size:1.05rem; font-weight:750; }}
  .yc-sub {{ color:{MUTED}; font-size:0.84rem; margin-top:2px; }}
  .yc-big {{ color:{TEXT}; font-size:1.7rem; font-weight:800; line-height:1.2; margin-top:6px; }}
  .yc-row {{ display:flex; justify-content:space-between; gap:8px; font-size:0.88rem; color:{TEXT}; padding:3px 0; }}
  .yc-row span:first-child {{ color:{MUTED}; }}
  .yc-hr {{ border-top:1px solid {BORDER}; margin:10px 0 8px; }}
  .yc-note {{ display:flex; gap:10px; align-items:flex-start; background:#EEF3F9; border:1px solid #D5DFEB;
              border-radius:10px; padding:12px 16px; margin:4px 0 12px; }}
  .yc-note-i {{ color:{PRIMARY}; line-height:1.4; }}
  .yc-note-t {{ color:{TEXT}; font-size:1.02rem; font-weight:500; line-height:1.4; }}
  .yc-note-b {{ color:{MUTED}; font-size:0.88rem; margin-top:4px; line-height:1.5; }}
  .yc-verdict {{ border-radius:12px; padding:14px 16px; margin:6px 0 12px; border:1px solid; }}
  .yc-verdict .h {{ font-weight:800; font-size:1.05rem; }}
  .yc-verdict .b {{ margin-top:4px; font-size:0.92rem; color:{TEXT}; }}
  .yc-verdict .n {{ margin-top:4px; font-size:0.82rem; color:{MUTED}; }}
  .yc-ok   {{ background:#EEF7F2; border-color:#BFDCCB; }} .yc-ok .h   {{ color:{OK}; }}
  .yc-info {{ background:#EEF3F9; border-color:#C9D6E6; }} .yc-info .h {{ color:{PRIMARY}; }}
  .yc-warn {{ background:#FBF5EA; border-color:#E8D3AE; }} .yc-warn .h {{ color:{WARNC}; }}
  .yc-tag {{ display:inline-block; font-size:0.75rem; font-weight:700; border-radius:6px; padding:1px 7px; white-space:nowrap; }}
  .yc-tag-unk {{ background:#FBF0DC; color:{WARNC}; }}
  .yc-bar {{ height:10px; border-radius:6px; background:#EEF1F5; overflow:hidden; display:flex; }}
  .yc-bar > div {{ height:100%; }}
  .yc-cond {{ color:{MUTED}; font-size:0.85rem; }}
  /* D-119c: 진단 카드·대안 비교 카드 */
  .yc-verdict .h {{ display:flex; align-items:center; gap:8px; }}
  .yc-verdict .yc-hr {{ border-top-color: rgba(23,32,51,0.10); }}
  .yc-grid2 {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(240px, 1fr)); gap:14px 28px; }}
  .yc-k {{ color:{MUTED}; font-size:0.84rem; margin-bottom:4px; }}
  .yc-v {{ color:{TEXT}; font-size:1.55rem; font-weight:800; line-height:1.25; font-variant-numeric:tabular-nums; }}
  .yc-v-from {{ color:{MUTED}; }}
  .yc-v-arrow {{ color:{MUTED}; font-size:1rem; font-weight:400; }}
  .yc-v-sub {{ color:{MUTED}; font-size:0.84rem; margin-top:4px; }}
  .yc-v-route {{ font-size:1.05rem; color:{TEXT}; line-height:1.9; }}
  .yc-foot {{ display:flex; justify-content:space-between; gap:10px; border-top:1px solid rgba(23,32,51,0.10);
             margin-top:12px; padding-top:8px; color:{MUTED}; font-size:0.82rem; }}
  .yc-help {{ cursor:help; white-space:nowrap; }}
  .yc-cf-grid {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(210px, 1fr)); gap:12px; align-items:stretch; }}
  .yc-cf-grid .yc-cf {{ margin:0; height:100%; }}
  .yc-cf .yc-v {{ font-size:1.45rem; }}

  /* ---------- 사이드바: 네이비 + 선택 메뉴만 골드 ---------- */
  section[data-testid="stSidebar"] {{ background: {PRIMARY}; border-right: 1.5px solid {SECONDARY}; }}
  /* D-127: 첫 번째 div(내용)에만. '> div' 전체에 주면 사이드바 폭 조절 손잡이까지 100vh 가 되어
     앱 화면(stAppViewContainer, 스크롤 숨김) 아래에 화면 한 장 높이의 숨은 공간이 생기고,
     제목 링크를 누르면 브라우저가 그 공간으로 밀어 화면이 잘린 채 고정됐다. */
  section[data-testid="stSidebar"] > div:first-child {{ background: {PRIMARY}; min-height: 100vh; }}
  /* D-127: 서비스 화면에서는 제목 옆 링크(쇠사슬) 아이콘을 쓰지 않는다 (버그 자체는 위 규칙으로 해결) */
  [data-testid="stHeaderActionElements"] {{ display: none !important; }}
  section[data-testid="stSidebar"] * {{ color: #E6EBF2 !important; }}
  section[data-testid="stSidebar"] h1 {{
      color: #FFFFFF !important; font-size: 1.45rem !important; margin-bottom: 0;
      border-bottom: none; padding-bottom: 0.1rem;
  }}
  section[data-testid="stSidebar"] [data-testid="stCaptionContainer"] p {{
      color: #B8C3D1 !important; font-size: 0.84rem; line-height: 1.55; word-break: keep-all;
  }}
  section[data-testid="stSidebar"] hr {{ border-color: rgba(255,255,255,0.14); }}
  section[data-testid="stSidebar"] .stButton button {{
      background-color: transparent !important; border: 1px solid transparent !important;
      color: #D7DFEA !important; font-weight: 600; justify-content: flex-start; text-align: left;
      padding: 0.55rem 0.8rem; margin-bottom: 2px; border-radius: 9px; box-shadow: none !important;
  }}
  section[data-testid="stSidebar"] .stButton button p {{ font-size: 0.95rem; }}
  section[data-testid="stSidebar"] .stButton button > div {{ justify-content: flex-start; width: 100%; }}
  section[data-testid="stSidebar"] .stButton button:hover {{
      background-color: rgba(255,255,255,0.08) !important; border-color: transparent !important;
  }}
  section[data-testid="stSidebar"] .stButton button[kind="primary"],
  section[data-testid="stSidebar"] .stButton button[data-testid="stBaseButton-primary"] {{
      background-color: {SECONDARY} !important; border-color: {SECONDARY} !important;
  }}
  section[data-testid="stSidebar"] .stButton button[kind="primary"] *,
  section[data-testid="stSidebar"] .stButton button[data-testid="stBaseButton-primary"] * {{ color: #FFFFFF !important; }}
  .yc-side-ver {{ display:inline-block; font-size:0.7rem; padding:1px 6px; border-radius:6px;
                 border:1px solid rgba(255,255,255,0.3); margin-left:6px; vertical-align:middle; }}

  /* 사이드바 접기/펼치기 버튼: 배경 없이 흰 아이콘만 */
  section[data-testid="stSidebar"] [data-testid="stSidebarCollapseButton"] button,
  section[data-testid="stSidebar"] [data-testid="stSidebarHeader"] button,
  [data-testid="stSidebarCollapseButton"] button,
  [data-testid="stSidebarCollapsedControl"] button,
  [data-testid="collapsedControl"] button,
  [data-testid="stExpandSidebarButton"] button {{
      background: none !important; background-color: transparent !important;
      border: none !important; box-shadow: none !important;
  }}

  /* 선택한 역의 [출발역/도착역으로 설정] 버튼 */
  div[class*="st-key-btn_set_"] button {{
      background-color: {SECONDARY} !important; border: 1px solid {SECONDARY} !important; font-weight: 700;
  }}
  div[class*="st-key-btn_set_"] button p {{ color: #FFFFFF !important; }}

  /* ---------- 본문 버튼 ---------- */
  .stButton > button[kind="primary"], .stButton > button[data-testid="stBaseButton-primary"] {{
      background-color: {PRIMARY}; border-color: {PRIMARY}; font-weight: 700;
  }}
  .stButton > button[kind="primary"]:hover {{ background-color: #1B3A57; border-color: #1B3A57; }}
  .stButton > button[kind="primary"] p, .stButton > button[data-testid="stBaseButton-primary"] p,
  .stButton > button[kind="primary"] span {{ color: #FFFFFF !important; }}
  .stButton > button[kind="secondary"], .stButton > button[data-testid="stBaseButton-secondary"] {{
      border-color: {BORDER}; color: {TEXT}; background: #FFFFFF;
  }}
  div.st-key-btn_swap button {{ border: none !important; background: transparent !important; padding: 0 6px;
                                min-height: 0; color: {MUTED}; }}

  /* ---------- 탭·세그먼트 강조를 골드로 ---------- */
  button[data-baseweb="tab"] {{ color: {MUTED}; }}
  .stTabs [data-baseweb="tab-highlight"], [data-baseweb="tab-highlight"] {{ background-color: {SECONDARY} !important; }}
  .stTabs [data-baseweb="tab-border"] {{ background-color: {BORDER}; }}
  .stTabs button[role="tab"][aria-selected="true"], .stTabs button[role="tab"][aria-selected="true"] p {{
      color: {SECONDARY} !important; font-weight: 700;
  }}
</style>
""", unsafe_allow_html=True)



EVENT_TYPE_KO = {
    "fireworks": "불꽃축제", "cherry_blossom": "봄꽃축제",
    "new_year_bell": "제야의 종", "halloween_proxy": "할로윈 상권",
    "essay": "대학 논술", "transfer_exam": "대학 편입",
}
EVENT_NAME_FIX = {
    "Halloween commercial crowd period": "할로윈 상권 혼잡",
    " essay": " 논술", " transfer_exam": " 편입",
}


def ko_event_name(v) -> str:
    """이벤트명을 한글화하고 **연도를 맨 앞으로** 옮긴다.

    '서울세계불꽃축제 2022' / '동국대 2023 논술' 처럼 연도 위치가 제각각이면
    표에서 읽기 어렵다. '2022 서울세계불꽃축제' / '2023 동국대 논술' 로 통일한다.
    """
    t = str(v)
    for a, b in EVENT_NAME_FIX.items():
        t = t.replace(a, b)
    m = re.search(r"(?<!\d)(19|20)\d{2}(?!\d)", t)
    if m:
        year = m.group(0)
        rest = (t[:m.start()] + t[m.end():]).strip()
        rest = re.sub(r"\s{2,}", " ", rest)
        if rest:
            t = "%s %s" % (year, rest)
    return t


def round1(df: pd.DataFrame) -> pd.DataFrame:
    """표에 보여줄 실수 값을 **소수 첫째 자리 문자열**로 확정한다.

    st.table / st.dataframe 은 float 컬럼을 기본 4자리로 렌더링한다(1.5 -> 1.5000).
    round(1) 만으로는 표시가 바뀌지 않으므로 문자열로 포맷해야 한다.
    정수형 컬럼과 문자열이 섞인 컬럼은 건드리지 않는다.
    """
    out = df.copy()
    for c in out.columns:
        col = out[c]
        if pd.api.types.is_bool_dtype(col) or pd.api.types.is_integer_dtype(col):
            continue
        num = pd.to_numeric(col, errors="coerce")
        if num.notna().sum() == 0:
            continue
        if num.isna().sum() > col.isna().sum():      # 문자열이 섞인 컬럼
            continue
        if (num.dropna() % 1 == 0).all():
            out[c] = num.map(lambda v: "-" if pd.isna(v) else "{:,.0f}".format(v))
        else:
            out[c] = num.map(lambda v: "-" if pd.isna(v) else "{:,.1f}".format(v))
    return out


# --------------------------------------------------------------------------
# 로더
# --------------------------------------------------------------------------
G1_MARTS = ("od_shiftability_mart", "mobility_atlas_mart", "event_scenario_mart", "line9_shiftability_mart")


@st.cache_data(show_spinner=False)
def load_mart(name: str, sub: str = "data/marts", stamp: float = 0.0):
    """앱 데이터 폴더(1~9호선)를 먼저, 없으면 기존 data/ 를 읽는다.
    stamp: 캐시 구분용 파일 시각. (이름이 '_' 로 시작하면 Streamlit 이 캐시 구분에 쓰지 않으므로 밑줄 없이 둔다)
    D-117b: G1 켬(기본)이면 v2 결과 mart 는 `_g1` 판을 읽는다 (G1 수정 전 판은 끔일 때)."""
    if sub == "data/marts/v2" and name in G1_MARTS:
        from yeoyuro_v2.time_dependent import FIRST_WAIT_CLOCK
        if FIRST_WAIT_CLOCK:
            name = name + "_g1"
    for base in dict.fromkeys((DATA_ROOT / sub, ROOT / sub)):
        for ext in (".parquet", ".csv.gz", ".csv"):
            p = base / (name + ext)
            if p.exists():
                try:
                    return pd.read_parquet(p) if ext == ".parquet" else pd.read_csv(p)
                except Exception:
                    continue
    return None


def ensure_map_fresh() -> float:
    """기본 좌표 엑셀이 앱 노선도보다 새로우면 노선도를 다시 가져온다. 반환: 노선도 파일 시각(캐시 키)."""
    target = DATA_ROOT / "data" / "master" / "map_visual_nodes.csv"
    if DATA_ROOT == ROOT or not MAP_WORKBOOK.exists():
        return target.stat().st_mtime if target.exists() else 0.0
    if not target.exists() or MAP_WORKBOOK.stat().st_mtime > target.stat().st_mtime:
        import importlib.util
        spec = importlib.util.spec_from_file_location("app_build30", ROOT / "scripts" / "v2" / "30_build_app_data.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with st.spinner("엑셀 좌표가 바뀌어 노선도를 다시 가져오는 중…"):
            ok, msg = mod.import_map(DATA_ROOT, MAP_WORKBOOK)
        if not ok:
            st.error("노선도 가져오기 실패: " + msg)
        else:
            st.toast("엑셀 좌표를 노선도에 반영했습니다")
    return target.stat().st_mtime if target.exists() else 0.0


def load_display_master():
    """캐시 함수 밖에서 엑셀 변경을 먼저 확인한다 (캐시 함수 안에서 화면 요소를 만들면 Streamlit 오류)."""
    return _load_display_master_cached(ensure_map_fresh())


@st.cache_data(show_spinner=False)
def _load_display_master_cached(stamp: float):
    return load_mart("station_display_master", "data/master", stamp)


@st.cache_data(show_spinner=False)
def load_map_bundle(stamp: float = 0.0):
    """벡터 노선도 좌표 묶음. source of truth 는 좌표 워크북(5120x2880)이다. stamp = 노선도 파일 시각 (캐시 구분)."""
    b = {n: load_mart(n, "data/master", stamp) for n in
         ("map_visual_nodes", "map_line_segments", "map_transfer_links",
          "map_click_areas", "map_labels")}
    return b if b["map_visual_nodes"] is not None else None


@st.cache_data(show_spinner=False)
def precomputed_tags():
    return sorted({p.stem.replace("route_evaluation_mart_", "")
                   for p in MARTS.glob("route_evaluation_mart_*")} - {""})


@st.cache_resource(show_spinner=False)
def get_scorer(day_type: str, depart: str, query_date):
    import station_routing as sr
    mod = sr.load_scorer_class(ROOT)
    from yeoyuro_v2.line9 import register_v1_directions
    register_v1_directions(mod)                      # 9L/9X 방향 등록 (1~8호선 영향 없음)
    return mod.RouteScorer(DATA_ROOT, day_type, depart, query_date)


def sr_module():
    import station_routing as sr
    return sr


# --------------------------------------------------------------------------
# v2.1 시간 진행형 평가 (yeoyuro_v2). 실패하면 None -> v1 값 그대로 표시한다.
# --------------------------------------------------------------------------
@st.cache_resource(show_spinner=False)
def get_td_evaluator(day_type: str, depart: str, query_date):
    try:
        from yeoyuro_v2.time_dependent import TimeDependentEvaluator
        scorer = get_scorer(day_type, depart, query_date)
        return TimeDependentEvaluator(scorer, sr_module().load_headway(DATA_ROOT), "step")
    except Exception:
        _PV.LOGGER.warning("v2 evaluator unavailable: %s %s %s", day_type, depart, query_date, exc_info=True)
        return None


def _svc():
    """지금 입력(달력 날짜·시각) → 운행일 (D-103). 04:30 이후 입력은 날짜·시각 그대로."""
    return _service_clock(st.session_state["q_date"], st.session_state["q_time"])


def _query_args():
    """엔진에 넘기는 (요일 유형, 시각, 조회 날짜) — 운행일 기준 (D-103 R3). 심야면 전날 요일·'24:30'·전날 날짜."""
    c = _svc()
    return c.day_type, c.hhmm, str(c.service_date)


def _force_degrade() -> str:
    """점검용 강제 대체: 환경변수 YEOYURO_FORCE_DEGRADE = v1 | precomputed (평소에는 빈 값)."""
    return os.environ.get("YEOYURO_FORCE_DEGRADE", "").strip().lower()


# D-127: 조건 변경 안내 = 제목·설명 분리형 카드 (예전 결과는 숨김). 검색 전 안내도 실제 버튼 이름으로 통일
STALE_TITLE = "검색 조건이 변경되었습니다"
STALE_BODY = "변경된 조건으로 경로를 확인하려면 '추천 경로 찾기'를 눌러 주세요."
PRE_SEARCH_NOTE = "'추천 경로 찾기'를 누르면 검색 결과가 표시됩니다."


def retime_with_v2(result, context: str = ""):
    """find_route_by_station 결과를 구간 진입 시각 기준으로 다시 판정한다.

    실패하면 v1 값을 그대로 쓰되, result["provenance"] 에 대체 사유를 남긴다 (D-075).
    """
    try:
        from yeoyuro_v2.app_bridge import retime_result
        from yeoyuro_v2.time_dependent import parse_hhmm
    except Exception as e:                                   # noqa: BLE001
        return _PV.attach(result, _PV.Provenance(_PV.Source.V1, "import_error", type(e).__name__),
                          context=context, exc=e)
    day_type, hhmm, qd = _query_args()
    return _PV.retime_with_provenance(
        result, lambda: get_td_evaluator(day_type, hhmm, qd), retime_result,
        depart_min=parse_hhmm(hhmm), mode=st.session_state["q_mode"], context=context,
        force_degrade=_force_degrade() == "v1")


# Streamlit selectbox 는 옵션 텍스트를 평문으로만 렌더링한다(HTML/CSS 미적용).
# 그래서 리스트 안에서는 색을 쓸 수 없고, 유니코드 문자로만 노선을 구분한다.
# 컬러가 꼭 필요하면 아래 플래그를 True 로 바꿔 이모지 방식을 쓸 수 있다.
# 다만 4호선(하늘)이 1호선(남색)과 구분되지 않고, 7호선(올리브)·8호선(분홍)의
# 색 대응이 나빠 숫자 방식보다 읽기 어려울 수 있다. 직접 보고 선택할 것.
USE_EMOJI_LINE_MARKS = False

CIRCLED = {"1": "①", "2": "②", "3": "③", "4": "④",
           "5": "⑤", "6": "⑥", "7": "⑦", "8": "⑧", "9": "⑨"}

# 실제 노선색에 가장 가까운 컬러 이모지 (근사값)
EMOJI_MARK = {"1": "🔵", "2": "🟢", "3": "🟠", "4": "🔹",
              "5": "🟣", "6": "🟤", "7": "🟡", "8": "🔴", "9": "🟨"}


def short_label(station_key: str, lines: str) -> str:
    """선택 리스트용 라벨. '③⑧ 가락시장' 형태. '역'은 생략하되 서울역은 예외."""
    table = EMOJI_MARK if USE_EMOJI_LINE_MARKS else CIRCLED
    marks = "".join(table.get(l.strip(), "") for l in str(lines).split(","))
    name = station_key if station_key == "서울역" else (station_key.rstrip("역") or station_key)
    return ("%s %s" % (marks, name)).strip()


def line_badges(lines: str) -> str:
    out = []
    for ln in str(lines).split(","):
        ln = ln.strip()
        if ln:
            out.append('<span class="badge" style="background:%s">%s</span>'
                       % (LINE_COLORS.get(ln, PRIMARY), {"GJ": "경의중앙", "SB": "수인분당", "AR": "공항",
                                                         "GC": "경춘"}.get(ln, ln)))
    return "".join(out)


# --------------------------------------------------------------------------
# 상태
# --------------------------------------------------------------------------
KST = ZoneInfo("Asia/Seoul")


def _now_defaults():
    """초기 접속·새로고침 시 날짜/시각을 현재 시각으로 맞춘다(30분 단위 내림).

    배포 컨테이너의 TZ 는 UTC 다. 고정하지 않으면 서울 기준 접속 시각과
    기본값이 9시간 어긋난다.
    """
    now = datetime.now(KST)
    return now.date(), dtime(now.hour, 0 if now.minute < 30 else 30)


_D_DATE, _D_TIME = _now_defaults()
DEFAULTS = {
    "selected_station_key": None,
    "origin_station_key": None,
    "destination_station_key": None,
    "menu": None,
    "q_date": _D_DATE,
    "q_time": _D_TIME,
    "q_mode": "calm",
    # 광역철도 확장 (D-101): 결과는 기존 경로 결과와 따로 보관한다.
    # D-119c 항목 11 → D-120 보정: 기본 켬. D-119c 는 page_route 의 setdefault 로 켰지만, 여기 DEFAULTS 가 먼저 False 를
    # 넣어 실제로는 꺼진 채였다 (D-120 테스트에서 발견). 테스트 도구(app_harness·49)는 끔에서 시작한다.
    "ext_on": True,
    "ext_result": None,
    "fast_pick": None,          # D-128: 빠른 도착 모드 메인 표시 경로 판정 (검색할 때 계산)
    "ext_service": None,
    "ext_query": None,
    "ext_flash": None,
}
for k, v in DEFAULTS.items():
    st.session_state.setdefault(k, v)

# --------------------------------------------------------------------------
# 정보 구조 (v2 IA 리팩토링, D-057)
#   사이드바 1차 메뉴 4개 + 각 메뉴 안의 subview.
#   subview 는 st.tabs 가 아니라 session_state + st.segmented_control 로 제어한다
#   (st.tabs 는 모든 탭을 매번 실행하고, 코드에서 특정 탭으로 전환할 수 없다).
# --------------------------------------------------------------------------
NAV = {"경로 추천": ["경로", "출발 시간 비교"],
       "혼잡 탐색": ["역·노선별", "네트워크 지도"],
       "이벤트 분석": ["혼잡 변화 시뮬레이션", "실제 승하차 데이터"],
       "프로젝트 소개·검증": []}
PAGES = list(NAV)
VIEW_KEY = {"경로 추천": "view_route", "혼잡 탐색": "view_explore", "이벤트 분석": "view_event"}
# 예전 메뉴 이름(북마크·테스트·이전 세션) → (페이지, subview)
LEGACY_MENU = {"쾌적 경로 찾기": ("경로 추천", "경로"),
               "시간 분산": ("경로 추천", "출발 시간 비교"),
               "혼잡 분산 지도": ("혼잡 탐색", "네트워크 지도"),
               "시간대별 혼잡 조회": ("혼잡 탐색", "역·노선별"),
               "이벤트 시나리오": ("이벤트 분석", "혼잡 변화 시뮬레이션"),
               "이벤트 혼잡 경보": ("이벤트 분석", "실제 승하차 데이터"),
               "빠른 환승 안내": ("경로 추천", "경로"),        # 독립 메뉴 제거 → 경로 결과의 환승 구간에 포함
               "프로젝트 소개 및 검증 리포트": ("프로젝트 소개·검증", None),
               "프로젝트 & 검증": ("프로젝트 소개·검증", None),
               "노선도 편집": ("노선도 편집", None)}
MENUS = PAGES                     # 하위 호환 (예전 코드가 MENUS 를 참조)
# D-118: 이름을 바꾼 메뉴·subview — 예전 이름(세션·북마크·테스트)으로 들어와도 새 이름으로 연다
PAGE_ALIAS = {"프로젝트 & 검증": "프로젝트 소개·검증"}
VIEW_ALIAS = {"시나리오": "혼잡 변화 시뮬레이션", "과거 데이터": "실제 승하차 데이터", "시간 바꿔 보기": "출발 시간 비교"}

RESULT_NOTE = "ⓘ 과거 패턴 기반 기대값 · 실시간 정보 아님"
SIDEBAR_TAGLINE = "덜 붐비는 길과 시간을 찾다"
SIDEBAR_NOTE = "과거 데이터 기반 예상 정보  \n실시간 혼잡도 정보가 아닙니다."     # D-119: 의미 단위 두 줄
NAV_ICON = {"경로 추천": ":material/route:", "혼잡 탐색": ":material/query_stats:",
            "이벤트 분석": ":material/event:", "프로젝트 소개·검증": ":material/verified:",
            "노선도 편집": ":material/edit:"}
STRUCTURAL_LABEL = "혼잡 회피 어려움"
STRUCTURAL_HELP = ("정해진 경로·시간 대안 범위에서 개선안이 발견되지 않은 이동 "
                   "(탐색 조건 안에서 찾지 못했다는 뜻이며, 이동이 불가능하다는 뜻은 아님)")

# 공유 입력: canonical(일반 key, source of truth) ↔ widget key.
#   widget → canonical : 각 위젯의 on_change
#   canonical → widget : 페이지/subview 이동 시점(_sync_widgets_from_canonical)과,
#                        위젯 state 가 없을 때의 setdefault 시드
#   매 렌더마다 위젯 값을 덮어쓰지 않는다 (사용자가 막 바꾼 값을 지우지 않기 위해).
WIDGET_CANON = {"sel_origin": "origin_station_key", "sel_dest": "destination_station_key",
                "w_date": "q_date", "w_time": "q_time", "w_mode": "q_mode",
                "ts_origin": "origin_station_key", "ts_dest": "destination_station_key",
                "ts_date": "q_date", "ts_time": "q_time"}


def _w2c(widget_key: str):
    """on_change: 위젯 값 → canonical."""
    st.session_state[WIDGET_CANON[widget_key]] = st.session_state.get(widget_key)


def _sync_widgets_from_canonical():
    """이동 시점에만 canonical → 위젯. 콜백 안에서 부르므로 위젯 생성 전이다."""
    for w, c in WIDGET_CANON.items():
        v = st.session_state.get(c)
        if w in ("ts_origin", "ts_dest") and ext_on() and v in _korail_only_names():
            v = None                               # 시간 비교 화면은 1~9호선 역만 (D-101 B)
        if v is None and w in ("ts_origin", "ts_dest", "w_date", "w_time", "w_mode", "ts_date", "ts_time"):
            st.session_state.pop(w, None)          # 다음 렌더에서 기본값으로 시드
        else:
            st.session_state[w] = v


def _seed(widget_key: str, default=None):
    """위젯 state 가 없을 때만 canonical 값으로 채운다."""
    if widget_key not in st.session_state:
        v = st.session_state.get(WIDGET_CANON[widget_key])
        if widget_key in ("ts_origin", "ts_dest") and ext_on() and v in _korail_only_names():
            v = None                               # 시간 비교 화면은 1~9호선 역만 (D-101 B)
        st.session_state[widget_key] = default if v is None else v


# --------------------------------------------------------------------------
# 광역철도 확장 (D-101, 사전 등록 9절) — 기본 끔. 끄면 아래 함수들은 화면에 아무 영향이 없다.
# --------------------------------------------------------------------------
def _secrets() -> dict:
    """Streamlit Secrets (공개 모드에서만 읽음). 없거나 읽지 못하면 빈 값 — 내용은 어디에도 출력하지 않는다."""
    try:
        return st.secrets.to_dict()
    except Exception:                                    # noqa: BLE001 — Secrets 파일 없음 등
        return {}


@st.cache_resource(show_spinner=False)
def _k3b_source():
    """D-112: 로컬 개발 모드 = 로컬 정차표 그대로, 공개 모드 = 정책(config/data_release.toml)을 통과한 노선만.
    D-123: 정차표가 이 저장소에 커밋돼 있으면 공개 모드도 그 파일을 쓰되, 정책을 통과한 노선 행만 (fail-closed 유지)."""
    if _DR.resolve_mode(ROOT) == "local":
        return _DR.resolve_k3b(ROOT, environ={_DR.ENV_MODE: "local"})
    return _DR.resolve_k3b(ROOT, secrets=_secrets(), environ={_DR.ENV_MODE: "public"})


PREVIEW_NOTE = ("검토용 미리보기 · 광역철도 노선 일부는 이용 허락 확인 전이라 "
                "비공개 검토 배포에서만 켜져 있습니다.")                  # D-120


def _preview_groups() -> frozenset:
    """D-120: '미리보기'로 켜진 3-B 노선 (공개 모드 + Secrets [release] preview 일 때만). 실패하면 빈 집합."""
    try:
        return frozenset(getattr(_k3b_source(), "preview", frozenset()))
    except Exception:                                    # noqa: BLE001
        return frozenset()


def k3b_on() -> frozenset:
    """켜진 3-B 노선 집합 (비어 있으면 같은 토글로 3-A 만 켠다, D-106). D-112a: 노선별."""
    return _k3b_source().groups


def _korail_only_names() -> set:
    """1~9호선 앱 목록에 없는 확장 역 이름 (켰을 때만 고를 수 있음). 3-B 자료가 있으면 3-B 전용 역 포함."""
    d = load_mart("station_display_master", "data/master")
    return set() if d is None else set(_KA.korail_only_stations(d, k3b_on()))


def ext_on() -> bool:
    return bool(st.session_state.get("ext_on"))


def _on_ext_toggle():
    """토글이 바뀌면 확장 결과를 지운다. 끌 때 코레일 전용 역을 골라 두었으면 비우고 안내한다 (B4)."""
    st.session_state["ext_result"] = None
    st.session_state["ext_query"] = None
    if not st.session_state.get("ext_on"):
        only = _korail_only_names()
        cleared = False
        for c, w in (("origin_station_key", "sel_origin"), ("destination_station_key", "sel_dest")):
            if st.session_state.get(c) in only:
                st.session_state[c] = None
                st.session_state[w] = None
                cleared = True
        if st.session_state.get("selected_station_key") in only:
            st.session_state["selected_station_key"] = None
        if cleared:
            st.session_state["route_result"] = None
            st.session_state["ext_flash"] = _KA.OFF_CLEARED


@st.cache_data(show_spinner=False)
def _ext_display(disp: pd.DataFrame, include_3b: bool = False) -> pd.DataFrame:
    return _KA.extended_display(disp, include_3b)


@st.cache_resource(show_spinner=False, max_entries=2)
def get_ext_planner(day_type: str, query_date: str, include_3b: bool = False):
    """요일·날짜별 확장 경로 계산기 (만드는 데 수 초, 메모리 약 0.5GB → 최대 2개만 보관)."""
    import station_routing as sr
    from yeoyuro_v2.line9 import register_v1_directions
    mod = sr.load_scorer_class(ROOT)
    register_v1_directions(mod)
    src = _k3b_source()
    return _KA.ExtensionPlanner(DATA_ROOT, mod, sr, load_mart("station_display_master", "data/master"),
                                day_type, query_date=query_date, repo_root=ROOT, include_3b=include_3b,
                                k3b_stop_times=src.stop_times, k3b_local=(src.mode == "local"),
                                ar_confirmed=_KA.AR_CONFIRMED_APP)                         # D-121


@st.cache_data(show_spinner=False)
def _ext_overlay(stamp: float):
    return _KA.map_overlay(MAP_WORKBOOK)


def ext_bundle(bundle: dict, stamp: float, on: bool = True, with_3b: bool = False) -> dict:
    """노선도 확장 구간 (D-106 통합 토글).

    끔: 3-A·3-B 확장 구간 모두 회색 점선 (클릭 안 됨, 경로 계산 안 함).
    켬: 3-A 는 1호선 색 실선 + 새 역 클릭, 3-B 는 자료가 있으면 노선 색 실선 + 새 역 클릭, 없으면 회색 점선.
    """
    if bundle is None or not MAP_WORKBOOK.exists():
        return bundle
    ov = _ext_overlay(stamp)
    b = dict(bundle)
    if not on:
        b["planned_b_segs"] = pd.concat([ov["a_segs"], ov["b_segs"]], ignore_index=True)
        b["planned_b_nodes"] = pd.concat([ov["a_nodes"], ov["b_nodes"]], ignore_index=True)
        return b
    vn = ov["a_nodes"].copy()
    b["map_visual_nodes"] = pd.concat([bundle["map_visual_nodes"], vn], ignore_index=True)
    seg = ov["a_segs"].copy()
    seg["line_id"], seg["color"] = "1", LINE_COLORS["1"]
    b["map_line_segments"] = pd.concat([bundle["map_line_segments"], seg], ignore_index=True)
    if bundle.get("map_transfer_links") is not None and len(ov["a_links"]):
        tl = ov["a_links"].copy()
        tl["connector_visible"] = True
        b["map_transfer_links"] = pd.concat([bundle["map_transfer_links"], tl], ignore_index=True)
    ca = bundle["map_click_areas"].copy()
    common = set(_KA.common_stations(load_mart("station_display_master", "data/master")))
    ca.loc[ca.station_key.isin(common), "available_lines"] = ca.loc[ca.station_key.isin(common), "available_lines"].map(
        lambda v: _KA._sorted_lines(str(v).split(",") + ["1"]))
    b["map_click_areas"] = pd.concat([ca, ov["a_click"][[c for c in ca.columns if c in ov["a_click"].columns]]],
                                     ignore_index=True)
    lb = bundle["map_labels"]
    b["map_labels"] = pd.concat([lb, ov["a_labels"][[c for c in lb.columns if c in ov["a_labels"].columns]]],
                                ignore_index=True)
    G = _KA.norm_groups(with_3b)
    if not G:
        b["planned_b_segs"], b["planned_b_nodes"] = ov["b_segs"], ov["b_nodes"]
        return b
    if G != _KA.ALL_3B:                                   # D-112a: 켜진 노선만 실선, 나머지 3-B 는 회색 점선
        return _ext_bundle_partial(b, ov, G)
    # 3-B 실선 (노선 색) + 노드 + 환승 연결 + 새 역 클릭·역명
    b["map_visual_nodes"] = pd.concat([b["map_visual_nodes"], ov["b_nodes"]], ignore_index=True)
    sg = ov["b_segs"].copy()
    sg["color"] = sg.line_id.map(lambda x: LINE_COLORS.get(str(x), PLANNED_LINE))
    b["map_line_segments"] = pd.concat([b["map_line_segments"], sg], ignore_index=True)
    if b.get("map_transfer_links") is not None and len(ov.get("b_links", [])):
        tl = ov["b_links"].copy()
        tl["connector_visible"] = True
        b["map_transfer_links"] = pd.concat([b["map_transfer_links"], tl], ignore_index=True)
    k3 = _KA.extended_display(load_mart("station_display_master", "data/master"), True).set_index("station_key")
    ca = b["map_click_areas"].copy()
    hit = ca.station_key.isin(k3.index)
    ca.loc[hit, "available_lines"] = ca.loc[hit, "station_key"].map(lambda k: k3.at[k, "available_lines"])
    bc = ov["b_click"][[c for c in ca.columns if c in ov["b_click"].columns]].copy()
    if "available_lines" in bc.columns:
        bc["available_lines"] = bc.station_key.map(lambda k: k3.at[k, "available_lines"] if k in k3.index else "")
    b["map_click_areas"] = pd.concat([ca, bc], ignore_index=True)
    b["map_labels"] = pd.concat([b["map_labels"], ov["b_labels"][[c for c in lb.columns if c in ov["b_labels"].columns]]],
                                ignore_index=True)
    b["planned_b_segs"], b["planned_b_nodes"] = None, None
    return b


def _ext_bundle_partial(b: dict, ov: dict, G: frozenset) -> dict:
    """3-B 일부 노선만 켜졌을 때 (D-112 5절). 노선도는 GJ·SB·AR 만 그린다 (경춘선은 GJ 선 위 — 배지만)."""
    draw = {g for g in ("GJ", "SB", "AR") if g in G}
    seg_on = ov["b_segs"].line_id.astype(str).isin(draw)
    node_on = pd.Series([x in draw for x in ov.get("b_nodes_line", [])], index=ov["b_nodes"].index, dtype=bool)
    link_on = pd.Series([x in draw for x in ov.get("b_links_line", [])], index=ov["b_links"].index, dtype=bool)
    b["map_visual_nodes"] = pd.concat([b["map_visual_nodes"], ov["b_nodes"][node_on]], ignore_index=True)
    sg = ov["b_segs"][seg_on].copy()
    sg["color"] = sg.line_id.map(lambda x: LINE_COLORS.get(str(x), PLANNED_LINE))
    b["map_line_segments"] = pd.concat([b["map_line_segments"], sg], ignore_index=True)
    if b.get("map_transfer_links") is not None and len(ov.get("b_links", [])):
        tl = ov["b_links"][link_on].copy()
        tl["connector_visible"] = True
        b["map_transfer_links"] = pd.concat([b["map_transfer_links"], tl], ignore_index=True)
    k3 = _KA.extended_display(load_mart("station_display_master", "data/master"), G).set_index("station_key")
    on_st = set(_KA._k3b_stations(G))
    ca = b["map_click_areas"].copy()
    hit = ca.station_key.isin(k3.index)
    ca.loc[hit, "available_lines"] = ca.loc[hit, "station_key"].map(lambda k: k3.at[k, "available_lines"])
    bc = ov["b_click"][ov["b_click"].station_key.isin(on_st)][[c for c in ca.columns if c in ov["b_click"].columns]].copy()
    if "available_lines" in bc.columns:
        bc["available_lines"] = bc.station_key.map(lambda k: k3.at[k, "available_lines"] if k in k3.index else "")
    b["map_click_areas"] = pd.concat([ca, bc], ignore_index=True)
    lb = b["map_labels"]
    bl = ov["b_labels"][ov["b_labels"].station_key.isin(on_st)]
    b["map_labels"] = pd.concat([lb, bl[[c for c in lb.columns if c in bl.columns]]], ignore_index=True)
    b["planned_b_segs"] = ov["b_segs"][~seg_on].reset_index(drop=True)
    b["planned_b_nodes"] = ov["b_nodes"][~node_on].reset_index(drop=True)
    return b


def _ext_current():
    """지금 입력·토글로 계산된 확장 결과만 돌려준다 (조건이 바뀌었으면 None)."""
    if not ext_on():
        return None
    if st.session_state.get("ext_query") != _query_sig():
        return None
    return st.session_state.get("ext_result")


def _fast_current():
    """D-128: 지금 입력으로 계산된 '광역철도 포함 경로가 메인' 판정만 (아니면 None). 메인 표시 경로는 이 하나로 정한다."""
    pk = st.session_state.get("fast_pick")
    if pk is None or not pk.promoted or _ext_current() is None:
        return None
    if st.session_state.get("route_query") != _query_sig():
        return None
    return pk


def _route_lines_text(ev) -> str:
    """1~9호선 경로 dict → '5호선 → 6호선'."""
    out = []
    for sg in ev.get("segments") or []:
        if sg.get("kind") == "ride" and sg["line"] not in out:
            out.append(sg["line"])
    return " → ".join(line_label(x) for x in out) or "-"


def render_ext_compare(base_ev, b, mode_label: str):
    """D-118 (UI-08): 1~9호선 추천 경로 vs 광역철도 포함 경로 핵심 비교. 값은 두 엔진 결과 그대로 (빼서 만든 값 없음).

    예상 소요시간·예상 도착(기대값)은 두 경로가 같은 정의. 시각표 기준 도착은 광역 경로만 (계획 시각표의 개별 열차).
    """
    ts = _UT.time_summary(base_ev)
    unknown = any(lg.korail for lg in b.legs)
    known = [lg.max_congestion for lg in b.legs if not lg.korail and lg.max_congestion is not None]
    ext_cong = ("혼잡도 미확인 구간 포함" + (" (확인된 구간 최대 %.0f%%)" % max(known) if known else "")
                if unknown else ("최대 %.0f%%" % max(known) if known else "-"))
    rows = [
        ["추천 기준", "%s 모드 추천" % mode_label, "소요시간 (계획 시각표로 열차 연결 확인)"],
        [_UT.TERM_TIME + " (첫 대기 제외)", "%.0f분" % base_ev["actual_time_min"], "%.0f분" % b.expected_min],
        [_UT.TERM_ARRIVE + " (기대값)", ts["arrive"] if ts else "-", b.expected_arrive or "-"],
        ["시각표 기준 도착 (개별 열차)", "- (기대값으로만 계산)", b.train_arrive or "-"],
        ["이용 노선", _route_lines_text(base_ev), " → ".join(dict.fromkeys(line_label(lg.line) for lg in b.legs))],
        ["환승", "%d회" % base_ev["transfer_count"], "%d회" % b.transfers],
        ["혼잡도", "최대 %.0f%%" % (base_ev["max_congestion"] or 0), ext_cong],
    ]
    st.markdown("**1~9호선 추천 경로와 비교**")
    st.dataframe(pd.DataFrame(rows, columns=["항목", "1~9호선 추천 경로", "광역철도 포함 경로"]),
                 hide_index=True, width="stretch")
    st.caption(_KA.COMPARE_NOTE + " " + _UT.EXPECTED_VS_TIMETABLE)


def render_extension(plan, searched: bool, base_ev=None):
    """확장 카드 (A3~A7, C2~C5). 기존 결과 카드 아래에 따로 그린다. base_ev = 1~9호선 추천 경로 (있으면 비교 표, D-118)."""
    if plan is None and not searched:                    # D-127: 검색 전에는 결과 영역(제목 포함)을 그리지 않는다
        return
    st.markdown("#### 🚆 " + _KA.CARD_TITLE)
    if plan is None:
        st.warning("광역철도 포함 경로를 계산하지 못했습니다. 잠시 뒤 다시 검색해 주세요.")
        return
    with st.container(border=True):
        if plan.service.late_night:                      # D-119c: 평소엔 숨김, 자정 뒤 입력(전날 운행일)일 때만
            st.caption(plan.service.label)
        if plan.service.holiday:                         # D-104 P3
            st.caption(_KA.HOLIDAY_EXT)
        if not plan.service.holiday_supported:           # D-104 P6
            st.caption(_KA.OUT_OF_RANGE)
        b = plan.best
        if getattr(plan, "status_3b", "off") == "unavailable":
            st.caption(_KA.K3B_MISSING)
        shown = [x for x in (b, getattr(plan, "reference", None)) if x is not None]
        if plan.service.day_type == "saturday" and any(x.lines_3b for x in shown):
            st.caption(_KA.SATURDAY_3B)
        if plan.status == "reference":                   # 확정 추천 없음, 공항철도 참고 경로만
            st.info("확정 추천 경로는 없고, 아래 참고 경로만 있습니다.")
        elif plan.status == "none":
            why = plan.main_reason
            st.warning(_KA.NONE_FOUND + (" (주요 사유: %s)" % why if why else ""))     # D-130 ⑧
        elif plan.status == "no_benefit":
            st.info(_KA.NO_BENEFIT if getattr(plan, "reference", None) is None else _KA.NO_BENEFIT_WITH_REF)
        else:
            if base_ev is not None:                      # D-118 (UI-08): 기본 추천과 나란히 비교
                render_ext_compare(base_ev, b, MODE_LABEL.get(st.session_state.get("q_mode"), "선택한"))
            L_EXP, L_TT, L_BASE, L_TR = _KA.EXT_METRIC_LABELS
            c1, c2, c3, c4 = st.columns(4)
            c1.metric(L_EXP, "%.0f분" % b.expected_min, help=_KA.BASIS_EXPECTED)    # D-121: 이름 '예상 소요시간'
            c2.metric(L_TT, b.train_arrive or "-", help=_KA.BASIS_TIMETABLE)
            if plan.baseline_min is not None:
                c3.metric(L_BASE, "%.0f분" % plan.baseline_min,
                          delta="%+.0f분" % (b.expected_min - plan.baseline_min), delta_color="inverse",
                          help=_KA.BASELINE_HELP)
            else:
                c3.metric(L_BASE, "해당 없음", help=_KA.NO_BASE_HELP)
            c4.metric(L_TR, "%d회" % b.transfers)
            # D-119b: '✅ 계획 시각표로 전체 연결 확인' 줄 대신 환승은 위 KPI 로, 노선 → 열차번호 순서로 바로 보인다.
            #         확정 추천 블록 표시(yc-ext-best)는 53 B13 검사가 이 블록을 찾는 데 쓴다.
            legs = []
            for lg in b.legs:
                tag = ("<span class='yc-tag yc-tag-unk'>%s</span>" % _KA.BADGE_UNKNOWN) if lg.korail else (
                    "<span style='color:%s;font-size:0.85rem'>최대 혼잡 %.0f%%</span>" % (MUTED, lg.max_congestion)
                    if lg.max_congestion is not None else "")
                legs.append("%s <b>%s → %s</b> %s" % (line_badges(lg.line), lg.board, lg.alight, tag))
            st.markdown("<div class='yc-ext-best' style='line-height:2'>%s</div>" % "<br>".join(legs),
                        unsafe_allow_html=True)
            rides = []
            for i, r in enumerate(b.rides):
                if i:
                    rides.append("<span style='color:%s'>↳ 갈아타기 · 기다림 %.1f분</span>" % (MUTED, r.wait_min))
                rides.append("<code>%s</code> %s %s → %s %s" % (r.train, r.board, r.dep, r.alight, r.arr))
            st.markdown("<div class='yc-card yc-rides' style='line-height:1.9'>%s</div>" % "<br>".join(rides),
                        unsafe_allow_html=True)
        ref = getattr(plan, "reference", None)
        if ref is not None:                              # 공항철도: 연결은 계산했지만 확정 추천 아님 (D-105 2절·B13)
            st.markdown("**📎 %s** · 예상 소요시간 %.0f분 · 환승 %d회" % (_KA.REFERENCE_TITLE, ref.expected_min, ref.transfers))
            st.caption(_KA.AR_REFERENCE)
            for lg in ref.legs:
                st.markdown("%s **%s → %s** <span style='background:#FFF4CC;border-radius:4px;padding:1px 6px;"
                            "font-size:0.8rem'>%s</span>" % (line_badges(lg.line), lg.board, lg.alight,
                                                              _KA.BADGE_UNKNOWN if lg.korail else ""),
                            unsafe_allow_html=True)
            with st.expander("시각표 기준 열차 (참고)"):
                for i, r in enumerate(ref.rides):
                    if i:
                        st.caption("↳ 갈아타기 · 기다림 %.1f분" % r.wait_min)
                    st.markdown("`%s` %s %s → %s %s" % (r.train, r.board, r.dep, r.alight, r.arr))
                if _KA.timetable_dates(ref):                                # D-109 C2
                    st.caption(_KA.timetable_dates(ref))
        # D-130 ⑨: '계획 시각표상 탈 수 없어 확정 추천에서 뺀 경로: …' 줄은 화면에서 뺀다 (집계는 plan.excluded_train 에 그대로, 평가 도구용)
        # D-119b: 기준 문구·혼잡도 안내·노선별 시각표 기준일·실시간 미반영을 '계산 기준' 펼침 하나로 (사용자 확정 구성)
        with st.expander(_KA.CALC_BASIS_TITLE):                          # D-109 C5
            st.markdown(_KA.basis_markdown(b if b is not None else ref))


def render_map_legend():
    """D-119b (사용자 시안): 선 견본 한 줄 + ⓘ 안내 + 확장 대상. 회색 점선이 없으면 그리지 않는다.
    켜진 노선·끈 이유는 실제 상태(k3b_on·_k3b_source)에서 읽고, 이유 코드는 화면에 내보내지 않는다 (UI-04)."""
    src = _k3b_source()
    lg = _UT.map_legend(ext_on(), k3b_on(), getattr(src, "reasons", {}), getattr(src, "mode", "local"),
                        toggle_label=_KA.TOGGLE_LABEL)
    if not lg["show"]:
        return
    solid = ("<svg width='22' height='8'><line x1='1' y1='4' x2='21' y2='4' stroke='%s' stroke-width='3'/></svg>"
             % PRIMARY)
    dot = ("<svg width='22' height='8'><line x1='1' y1='4' x2='21' y2='4' stroke='%s' stroke-width='3' "
           "stroke-dasharray='2 4' stroke-linecap='round'/></svg>" % PLANNED_LINE)
    rows = ["<div style='display:flex;gap:18px;align-items:center;color:%s;font-size:0.9rem'>"
            "<span>%s %s</span><span>%s %s</span></div>" % (TEXT, solid, _UT.LEGEND_SOLID, dot, _UT.LEGEND_DOTTED)]
    sub = "color:%s;font-size:0.84rem;margin-top:8px" % MUTED
    if lg["hint"]:
        rows.append("<div style='%s'>ⓘ %s</div>" % (sub, lg["hint"]))
    if lg["excluded"]:
        rows.append("<div style='%s'>%s%s</div>" % (sub, "검색 제외: " if ext_on() else "켜도 검색하지 않는 노선: ",
                                                   " / ".join(lg["excluded"])))
    st.markdown("<div style='padding:4px 2px'>%s</div>" % "".join(rows), unsafe_allow_html=True)


def _go(page: str, view: str | None = None):
    """사이드바·CTA·링크 버튼 공통 이동 (on_click 콜백)."""
    page = PAGE_ALIAS.get(page, page)
    st.session_state["nav_page"] = page
    if view and page in VIEW_KEY:
        st.session_state[VIEW_KEY[page]] = VIEW_ALIAS.get(view, view)
    _sync_widgets_from_canonical()


def _query_sig():
    """경로 결과가 어떤 입력으로 계산됐는지 구분하는 서명. 하나라도 바뀌면 결과는 stale."""
    s = st.session_state
    t = s.get("q_time")
    return (s.get("origin_station_key"), s.get("destination_station_key"), str(s.get("q_date")),
            None if t is None else "%02d:%02d" % (t.hour, t.minute), s.get("q_mode"),
            bool(s.get("ext_on")))                 # D-127: 광역 토글도 검색 조건 (켜고 끄면 결과가 달라짐)


def _search_state() -> str:
    """D-127: 지금 입력 기준 검색 상태. 'before' = 아직 검색 안 함, 'stale' = 예전 조건의 결과, 'fresh'.
    route_query 는 [추천 경로 찾기] 를 누를 때 (일반 역·광역철도 전용역 모두) 그때의 서명으로 남는다."""
    q = st.session_state.get("route_query")
    if q is None:
        return "before"
    return "fresh" if q == _query_sig() else "stale"


# --------------------------------------------------------------------------
# 노선도
# --------------------------------------------------------------------------
CANVAS_W, CANVAS_H = 5120, 2880

# 역명은 yeoyuro_v2.map_labels 가 캔버스 좌표 단위 SVG 한 장으로 그린다 (D-067).
# 글자 크기·간격: map_labels.LABEL_FONT_UNITS / LABEL_DY_NORMAL / LABEL_DY_MAJOR.
# 역명이 확대 배율만큼 커지므로 확대 수단을 열어 둔다: 마우스 휠 확대, 오른쪽 위 +/− · 원래대로 버튼, 더블클릭 = 전체 보기.
MAP_ZOOM_CONFIG = {"scrollZoom": True, "displayModeBar": True, "displaylogo": False,
                   "modeBarButtonsToRemove": ["select2d", "lasso2d", "toImage", "autoScale2d", "zoom2d"]}
# 노선도 표시 범위의 기본값 (데이터가 없을 때만 사용). 실제 범위는 map_bounds() 가
# 역 점·역명 좌표에서 계산한다 → 좌표를 옮겨도 잘리지 않는다 (v2.6: 9호선 개화 x=640 이 잘리던 문제).
X0, X1, Y0, Y1 = 700, 4450, 150, 2750
MAP_PAD = dict(left=110, right=110, top=90, bottom=130)   # 역명 글자·마커 반지름 여유 (역명은 점 아래)


def map_bounds(bundle: dict) -> tuple[float, float, float, float]:
    """역 점과 역명 위치를 모두 담는 표시 범위 (x0, x1, y0, y1)."""
    xs, ys = [], []
    for name, xc, yc in (("map_visual_nodes", "x_px", "y_px"), ("map_labels", "label_x_px", "label_y_px")):
        df = bundle.get(name)
        if df is not None and len(df) and xc in df and yc in df:
            xs += pd.to_numeric(df[xc], errors="coerce").dropna().tolist()
            ys += pd.to_numeric(df[yc], errors="coerce").dropna().tolist()
    if not xs:
        return X0, X1, Y0, Y1
    return (min(xs) - MAP_PAD["left"], max(xs) + MAP_PAD["right"],
            min(ys) - MAP_PAD["top"], max(ys) + MAP_PAD["bottom"])
# 참고: Plotly 에는 '최대 확대 배율' 을 막는 속성이 없다(minallowed/maxallowed 는
# 바깥 범위만 제한한다). 확대 깊이 제한은 JS 커스텀 컴포넌트가 필요하다.


def path_to_visual_nodes(path, vn: pd.DataFrame):
    """station_uid path -> station_key -> visual_node_id -> 좌표."""
    have = set(vn["visual_node_id"])
    pos = {r.visual_node_id: (r.x_px, r.y_px) for r in vn.itertuples()}
    bykey = {}
    for r in vn.itertuples():
        bykey.setdefault(r.station_key, []).append(r.visual_node_id)
    xs, ys = [], []
    for node in path:
        line = node.split("_", 1)[0]
        line = "9" if line in ("9L", "9X") else line          # 9호선 일반/급행은 노선도에서 한 줄
        key = node.split("_", 1)[1].split("@")[0]
        vid = "%s_L%s" % (key, line)
        if vid not in have:
            cand = bykey.get(key)
            if not cand:
                continue
            vid = cand[0]
        x, y = pos[vid]
        if xs and xs[-1] == x and ys[-1] == y:
            continue
        xs.append(x)
        ys.append(y)
    return xs, ys


def draw_map(bundle: dict, highlight_path=None, show_endpoints: bool = True):
    """벡터 노선도. 레이어 순서:
    노선 → 환승 connector → 역 marker → 역명 label → 경로 highlight → 출도착 halo → 클릭영역
    """
    import plotly.graph_objects as go
    vn = bundle["map_visual_nodes"]
    seg = bundle["map_line_segments"]
    tl = bundle["map_transfer_links"]
    ca = bundle["map_click_areas"]
    lb = bundle["map_labels"]
    fig = go.Figure()

    # 1. 노선
    if seg is not None:
        for (line, _), g in seg.groupby(["line_id", "color"]):
            xs, ys = [], []
            for r in g.itertuples():
                xs += [r.x0, r.x1, None]
                ys += [r.y0, r.y1, None]
            fig.add_trace(go.Scatter(x=xs, y=ys, mode="lines", hoverinfo="skip",
                                     line=dict(color=LINE_COLORS.get(str(line), "#888"),
                                               width=6),
                                     showlegend=False))

    # 1-b. 확장 구간 회색 점선 (D-106: 끔이면 3-A·3-B 모두, 켬이면 자료가 없는 3-B 만), 클릭 안 됨
    pb = bundle.get("planned_b_segs")
    if pb is not None and len(pb):
        xs, ys = [], []
        for r in pb.itertuples():
            xs += [r.x0, r.x1, None]
            ys += [r.y0, r.y1, None]
        fig.add_trace(go.Scatter(x=xs, y=ys, mode="lines", hoverinfo="skip",
                                 line=dict(color=PLANNED_LINE, width=4, dash="dot"), showlegend=False))
        pn = bundle.get("planned_b_nodes")
        if pn is not None and len(pn):
            fig.add_trace(go.Scatter(x=pn["x_px"], y=pn["y_px"], mode="markers",
                                     marker=dict(size=6, color="#E5E7EB", line=dict(width=1, color="#9CA3AF")),
                                     text=pn["station_key"],
                                     hovertemplate="%{text} · 광역철도 확장 구간 (토글을 켜면 경로 계산)<extra></extra>",
                                     showlegend=False))

    # 2. 환승 connector
    if tl is not None and "x0" in tl.columns:
        xs, ys = [], []
        for r in tl.itertuples():
            if pd.isna(r.x0) or not bool(r.connector_visible):
                continue
            xs += [r.x0, r.x1, None]
            ys += [r.y0, r.y1, None]
        if xs:
            fig.add_trace(go.Scatter(x=xs, y=ys, mode="lines", hoverinfo="skip",
                                     line=dict(color="#9CA3AF", width=2.5),
                                     showlegend=False))

    # 3. 역 marker
    tr = vn[vn["is_transfer_station"] == True]
    nm = vn[vn["is_transfer_station"] != True]
    fig.add_trace(go.Scatter(x=nm["x_px"], y=nm["y_px"], mode="markers",
                             marker=dict(size=7, color="white",
                                         line=dict(width=1.3, color="#4B5563")),
                             hoverinfo="skip", showlegend=False))
    fig.add_trace(go.Scatter(x=tr["x_px"], y=tr["y_px"], mode="markers",
                             marker=dict(size=13, color="white",
                                         line=dict(width=2.4, color="#111827")),
                             hoverinfo="skip", showlegend=False))

    # 4. 역명 label — 캔버스 좌표에 묶인 SVG 이미지 (D-067)
    #    Plotly text 는 화면 픽셀 고정이라 확대해도 커지지 않는다. 이미지로 얹으면 확대 배율만큼 글자도 커져
    #    지도 앱처럼 전체 보기에서는 작게, 확대하면 읽기 좋게 보인다. layer="above" 라 노선·경로 띠 위에 그려진다.
    if lb is not None and len(lb):
        fig.add_layout_image(**_map_labels.layout_image(lb, CANVAS_W, CANVAS_H))

    # 5. 추천 경로 highlight
    if highlight_path:
        xs, ys = path_to_visual_nodes(highlight_path, vn)
        if xs:
            fig.add_trace(go.Scatter(x=xs, y=ys, mode="lines", hoverinfo="skip",
                                     line=dict(color=PRIMARY, width=14),
                                     opacity=0.38, showlegend=False))

    # 6. 출발/도착 halo
    if ca is not None and show_endpoints:
        for key, color in ((st.session_state["origin_station_key"], "#1B7F3B"),
                           (st.session_state["destination_station_key"], DANGER)):
            if not key:
                continue
            row = ca[ca["station_key"] == key]
            if row.empty:
                continue
            fig.add_trace(go.Scatter(
                x=row["click_x_px"], y=row["click_y_px"], mode="markers",
                marker=dict(size=30, color="rgba(0,0,0,0)",
                            line=dict(width=4, color=color)),
                hoverinfo="skip", showlegend=False))

    # 7. 투명 클릭 영역 (가장 위). 역 중심을 정확히 누르지 않아도 선택된다.
    if ca is not None:
        # 워크북 click_radius_px 를 화면 크기로 환산 (일반 24 / 환승 48 / 복합 56)
        csize = np.clip(pd.to_numeric(ca["click_radius_px"], errors="coerce")
                        .fillna(24) * 0.55, 16, 34)
        fig.add_trace(go.Scatter(
            x=ca["click_x_px"], y=ca["click_y_px"], mode="markers",
            marker=dict(size=csize, color="rgba(0,0,0,0)",
                        line=dict(width=0, color="rgba(0,0,0,0)")),
            customdata=ca[["station_key", "display_name", "available_lines"]].values,
            hovertemplate="<b>%{customdata[1]}</b><br>%{customdata[2]}호선<extra></extra>",
            showlegend=False))

    bx0, bx1, by0, by1 = map_bounds(bundle)
    fig.update_layout(
        height=820, margin=dict(l=2, r=2, t=2, b=2),
        plot_bgcolor="#FFFFFF", paper_bgcolor="#FFFFFF",
        # minallowed / maxallowed 로 팬·줌 범위를 초기 화면 밖으로 나가지 못하게 묶는다.
        # (plotly.js 2.24+ 지원. 구버전에서는 무시되며 동작에는 지장 없다)
        # minallowed/maxallowed 로 초기 화면 밖으로 나가지 못하게 묶는다.
        xaxis=dict(visible=False, range=[bx0, bx1], fixedrange=False,
                   minallowed=bx0, maxallowed=bx1),
        yaxis=dict(visible=False, range=[by1, by0],   # 이미지 좌표계: y 아래로 증가
                   minallowed=by0, maxallowed=by1,
                   scaleanchor="x", scaleratio=1),
        clickmode="event+select", dragmode="pan")
    return fig


from html import escape as _esc

from yeoyuro_v2 import map_labels as _map_labels


def _set_endpoint(kind: str, key: str):
    """지도에서 고른 역을 출발/도착으로 지정한다.

    selectbox 위젯 state 는 위젯 생성 뒤에는 수정할 수 없으므로 on_click 콜백에서 바꾼다.
    """
    if kind == "origin":
        st.session_state["origin_station_key"] = key
        st.session_state["sel_origin"] = key
    else:
        st.session_state["destination_station_key"] = key
        st.session_state["sel_dest"] = key
    st.session_state["selected_station_key"] = None


def _swap_endpoints():
    """출발·도착 맞바꾸기 (on_click 콜백 — 위젯 생성 전이라 위젯 값도 바꿀 수 있다)."""
    o, d = st.session_state.get("origin_station_key"), st.session_state.get("destination_station_key")
    st.session_state["origin_station_key"], st.session_state["destination_station_key"] = d, o
    st.session_state["sel_origin"], st.session_state["sel_dest"] = d, o


def _reset_all():
    for k in ("origin_station_key", "destination_station_key",
              "selected_station_key", "route_result", "route_fallback", "route_query", "ts_handoff"):
        st.session_state[k] = None
    for k in ("sel_origin", "sel_dest"):
        st.session_state[k] = None


CONG_AXIS_MAX = 180                                       # D-121 → D-122: 혼잡도 그래프 세로축 기본 0~180%


def note_card(title: str, body: str) -> str:
    """D-121: 제목·설명 분리형 안내 (연한 파랑 바탕, 정보 아이콘). 글자는 HTML 이스케이프."""
    import html as _h
    return ("<div class='yc-note'><span class='yc-note-i'>%s</span><div><div class='yc-note-t'>%s</div>"
            "<div class='yc-note-b'>%s</div></div></div>" % (_icon("info"), _h.escape(title), _h.escape(body)))


def _cong_axis_max(vmax, head: float = 1.08) -> float:
    """세로축 위 끝: 기본 180%. 자료가 180% 를 넘으면 잘리지 않게 그 값까지 늘린다 (10% 단위)."""
    try:
        v = float(vmax)
    except (TypeError, ValueError):
        return CONG_AXIS_MAX
    if v != v:
        return CONG_AXIS_MAX
    return float(max(CONG_AXIS_MAX, int(np.ceil(v * head / 10.0)) * 10))


def _cong_bands(fig, top: float = CONG_AXIS_MAX):
    """D-119c: 경로 추천 구간 그래프와 같은 옅은 색 띠 (80% 미만 초록 · 80~130% 주황 · 130% 이상 빨강). 데이터는 그대로.
    D-121: 띠는 세로축 위 끝(top, 기본 180%)까지만 — 예전 400% 띠가 축을 400% 까지 늘리던 문제."""
    for y0, y1, col in ((0, 80, "rgba(46,125,91,0.06)"), (80, 130, "rgba(168,107,18,0.07)"),
                        (130, top, "rgba(185,74,72,0.07)")):
        fig.add_hrect(y0=y0, y1=y1, fillcolor=col, line_width=0, layer="below")


def congestion_line_chart(piv: pd.DataFrame, height: int = 300):
    """시간대별 혼잡도 라인차트.

    st.line_chart(Vega-Lite)는 휠 스크롤로 축이 무한히 밀린다.
    fixedrange 를 건 Plotly 로 대체해 이동/확대를 막는다.
    """
    import plotly.graph_objects as go
    fig = go.Figure()
    palette = [PRIMARY, SECONDARY, "#2E7D32", "#B23A48"]
    for i, c in enumerate(piv.columns):
        fig.add_trace(go.Scatter(x=list(piv.index), y=piv[c], mode="lines",
                                 name=str(c), line=dict(width=2.4,
                                                        color=palette[i % len(palette)])))
    top = _cong_axis_max(np.nanmax(piv.to_numpy(dtype=float)) if piv.size else None)
    _cong_bands(fig, top)
    fig.update_layout(
        height=height, margin=dict(l=8, r=8, t=8, b=8),
        plot_bgcolor="#FFFFFF", paper_bgcolor="#FFFFFF",
        legend=dict(orientation="h", yanchor="bottom", y=1.0, x=0),
        xaxis=dict(fixedrange=True, tickangle=-45, gridcolor="#EEF0F2"),
        yaxis=dict(fixedrange=True, title="예상 혼잡도(%)", gridcolor="#EEF0F2",
                   range=[0, top]),
        dragmode=False)
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False,
                                                  "scrollZoom": False})


def congestion_tone(v):
    """혼잡 위험 색. 노선색과 섞이지 않게 주황/빨강 계열로만 제한한다."""
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "#6B7280", ""
    if v >= 130:
        return DANGER, "⚠️ "
    if v >= 100:
        return WARN, "⚠️ "
    return "#6B7280", ""


@st.cache_data(show_spinner=False)
def transfer_tip(station: str, from_line: str, to_line: str,
                 prev_station: str | None = None, next_station: str | None = None):
    """환승 동선상 유리한 호차/문.

    같은 환승역이라도 **진행 방향에 따라 위치가 정반대**다.
    예) 잠실 8→2 : 몽촌토성 방면 하차 6-4 / 석촌 방면 하차 1-1

    그래서 소요시간만 보고 고르면 안 되고, 실제 경로의 앞뒤 역으로 방면을 좁힌다.
      arrive_toward  : 타고 온 열차가 향하는 방면 = 직전 역이 **아닌** 쪽
      depart_toward  : 갈아탄 열차가 향하는 방면 = 다음 역과 일치하는 쪽
    원본에 없는 조합은 추정하지 않는다.
    """
    tip = load_mart("transfer_tip_mart")
    if tip is None:
        return None
    sub = tip[(tip["station_name"] == station)
              & (tip["from_line"].astype(str) == str(from_line))
              & (tip["to_line"].astype(str) == str(to_line))]
    if sub.empty:
        return None

    matched = sub
    if next_station:
        m = matched[matched["depart_toward"].astype(str).str.contains(
            next_station, regex=False, na=False)]
        if not m.empty:
            matched = m
    if prev_station:
        m = matched[~matched["arrive_toward"].astype(str).str.contains(
            prev_station, regex=False, na=False)]
        if not m.empty:
            matched = m

    exact = bool(next_station or prev_station) and len(matched) < len(sub)
    r = matched.sort_values("transfer_time_min").iloc[0]

    def _pos(car, door):
        if pd.isna(car) or pd.isna(door):
            return None
        def _n(v):
            try:
                return str(int(float(v)))
            except (TypeError, ValueError):
                return str(v).strip()
        # 원본에 '모든 호차'/'모든 문' 으로 적힌 조합이 있다(예: 성수 본선-성수지선).
        # 접미사를 그대로 붙이면 '모든 호차호차' 가 되므로 원문을 그대로 쓴다.
        c, d = _n(car), _n(door)
        c = c if c.startswith("모든") else "%s호차" % c
        d = d if d.startswith("모든") else "%s번 문" % d
        return "%s %s" % (c, d)

    return {"alight": _pos(r["alight_car"], r["alight_door"]),
            "board": _pos(r["board_car"], r["board_door"]),
            "arrive_toward": str(r["arrive_toward"]),
            "depart_toward": str(r["depart_toward"]),
            "direction_matched": exact}


TIMELINE_CSS = """
<style>
.mc-tl { margin: 2px 0 6px 0; }
.mc-seg { border-left: 6px solid var(--mc-line); background: #FAFBFC;
          border-radius: 0 10px 10px 0; padding: 10px 14px; margin: 6px 0;
          border-top: 1px solid #E5E7EB; border-right: 1px solid #E5E7EB;
          border-bottom: 1px solid #E5E7EB; }
.mc-badge { display:inline-block; background: var(--mc-line); color:#fff;
            font-size:0.78rem; font-weight:700; padding:2px 9px;
            border-radius:11px; margin-right:8px; }
.mc-dir { color:#4B5563; font-size:0.82rem; }
.mc-od { font-size:1.02rem; font-weight:700; color:#111827; margin-top:5px; }
.mc-meta { color:#4B5563; font-size:0.84rem; margin-top:4px; }
.mc-tf { background:#FFFFFF; border:1px dashed #9CA3AF; border-radius:10px;
         padding:9px 14px; margin:6px 0 6px 22px; }
.mc-tf-h { font-weight:700; color:#002D56; font-size:0.94rem; }
.mc-tf-b { color:#4B5563; font-size:0.84rem; margin-top:3px; }
.mc-note { color:#6B7280; font-size:0.76rem; margin-top:4px; }
@media (prefers-color-scheme: dark) {
  .mc-seg { background:#1B1F24; border-color:#374151; }
  .mc-od { color:#F3F4F6; } .mc-meta, .mc-dir, .mc-tf-b { color:#C7CBD1; }
  .mc-tf { background:#15181C; } .mc-tf-h { color:#9EC5F0; }
}
</style>
"""


def _tip_pos(car, door):
    """호차-문 을 '2-1' 형태로 합친다 (환승 상세 표)."""
    if pd.isna(car) or pd.isna(door):
        return "-"

    def _n(v):
        try:
            return str(int(float(v)))
        except (TypeError, ValueError):
            return str(v).strip()
    c, d = _n(car), _n(door)
    if c.startswith("모든") or d.startswith("모든"):
        return "%s %s" % (c, d)
    return "%s-%s" % (c, d)


def transfer_detail(stn: str, fl: str, tl: str):
    """환승 구간 '자세히 보기' 내용 (예전 '빠른 환승 안내' 화면의 표 + 환승 소요·인원).

    metric 카드를 쓰지 않는다: 경로 결과 화면의 KPI 수를 늘리지 않기 위해서다.
    """
    tip = load_mart("transfer_tip_mart")
    sub3 = None if tip is None else tip[(tip["station_name"] == stn)
                                        & (tip["from_line"].astype(str) == str(fl))
                                        & (tip["to_line"].astype(str) == str(tl))]
    if sub3 is None or sub3.empty:
        st.caption("이 환승 조합은 원본 자료에 빠른 환승 위치가 없어 안내하지 않습니다.")
    else:
        view = pd.DataFrame({
            "타고 온 방면": sub3["arrive_toward"].values,
            "하차 위치": [_tip_pos(a, b) for a, b in zip(sub3["alight_car"], sub3["alight_door"])],
            "갈아탈 방면": sub3["depart_toward"].values,
            "승차 위치": [_tip_pos(a, b) for a, b in zip(sub3["board_car"], sub3["board_door"])],
            "환승 소요(분)": np.round(pd.to_numeric(sub3["transfer_time_min"], errors="coerce"), 1).values,
        })
        st.table(round1(view).reset_index(drop=True))
        st.caption("승하차 위치는 호차-문 입니다 (2-1 = 2번째 칸 1번 문). "
                   "객차별 혼잡도 자료가 없어 환승 동선상 유리한 칸만 안내합니다.")
    te = load_mart("transfer_edge_mart")
    if te is not None:
        row = te[(te["station_name"] == stn) & (te["from_line"].astype(str) == str(fl))
                 & (te["to_line"].astype(str) == str(tl))]
        if not row.empty:
            r = row.iloc[0]
            parts = ["환승 소요시간 %.1f분" % r["transfer_time_min"]]
            if pd.notna(r.get("weekday_volume")):
                parts.append("평일 환승인원 %s명" % f'{int(r["weekday_volume"]):,}')
            parts.append("환승 페널티 %.1f분" % r["transfer_penalty_min"])
            st.markdown("  ·  ".join(parts))
            st.caption("환승 페널티 = 도보 소요시간 + 환승인원 기반 가산(5만 명당 1분, 최대 3분)")


def car_hints(ev) -> dict:
    """여유 칸 안내(시범, 공모전 P0-2). 평일 + 패턴 파일이 있을 때만. 경로 계산에는 관여하지 않는다."""
    try:
        if _query_args()[0] != "weekday":
            return {}
        f = DATA_ROOT / "data" / "marts" / "car_pattern_sample.parquet"
        if not f.exists():
            return {}
        pat = load_mart("car_pattern_sample", stamp=f.stat().st_mtime)
        if pat is None:
            return {}
        from yeoyuro_v2.car_pattern import route_hints
        dep = ev.get("depart_min")
        if dep is None:
            t = st.session_state["q_time"]
            dep = t.hour * 60 + t.minute
        return route_hints(pat, ev.get("segments") or [], float(dep))
    except Exception:
        return {}


CAR_HINT_NOTE = "서울교통공사 칸별 혼잡도 샘플(4호선, 2026년 6월 평일)의 과거 패턴 · 시범 기능 · 실시간 아님"


def render_timeline(segs, hints: dict | None = None):
    """노선형 타임라인 카드. 사용자에게 내부 id 를 노출하지 않는다.

    환승 구간마다 빠른 환승 위치·예상 환승 시간을 바로 보여주고, [자세히 보기] 에 방면별 표를 둔다
    (D-057: '빠른 환승 안내' 독립 메뉴를 경로 결과 안으로 옮김).
    """
    html = [TIMELINE_CSS, '<div class="mc-tl">']

    def flush():
        if html:
            st.markdown("".join(html) + "</div>", unsafe_allow_html=True)
            html.clear()
            html.append('<div class="mc-tl">')

    for i, sg in enumerate(segs):
        if sg["kind"] == "ride":
            color = LINE_COLORS.get(str(sg["line"]), PRIMARY)
            # 방면은 경로상 다음 역 기준. 1정거장 구간은 생략한다.
            dirlab = sg.get("direction_label") or ""
            ctone, cicon = congestion_tone(sg.get("max_congestion"))
            # 구버전 segment 나 precomputed fallback 에는 일부 키가 없을 수 있다.
            mins, cong = sg.get("minutes"), sg.get("max_congestion")
            meta = "🚉 %d개 역 이동" % sg.get("n_stops", 0)
            if mins is not None:
                meta += " · ⏱️ 약 %d분" % round(mins)
            if cong is not None:
                meta += (' · <span style="color:%s">%s최대 예상 혼잡도 %.0f%%</span>'
                         % (ctone, cicon, cong))
            hint = (hints or {}).get(i)
            hint_html = ""
            if hint:
                hint_html = ('<div class="mc-meta">🚃 여유 칸(시범): <b>%s번째 칸</b> — 평소 이 시간 열차 평균보다 '
                             '약 %.0f%%p 덜 붐빔</div><div class="mc-note">%s</div>'
                             % ("·".join(str(c) for c in hint["cars"]), hint["gain"], _esc(CAR_HINT_NOTE)))
                if hint.get("all_crowded"):
                    hint_html += ('<div class="mc-note">이 칸도 평소 정원 100%% 이상입니다 · '
                                  '출발 시각을 바꾸는 대안을 함께 확인해 보세요</div>')
            html.append(
                '<div class="mc-seg" style="--mc-line:%s">'
                '<span class="mc-badge">%s</span>'
                '<span class="mc-dir">%s</span>'
                '<div class="mc-od">%s → %s</div>'
                '<div class="mc-meta">%s</div>%s'
                '</div>'
                % (color, _esc(line_label(sg["line"])), _esc(dirlab),
                   _esc(sg["from"]), _esc(sg["to"]), meta, hint_html))
        else:
            # 진행 방향을 좁히기 위해 직전/다음 역을 넘긴다.
            prev_st = next_st = None
            if i > 0 and segs[i - 1].get("kind") == "ride":
                st_list = segs[i - 1].get("stations") or []
                prev_st = st_list[-2] if len(st_list) >= 2 else None
            if i + 1 < len(segs) and segs[i + 1].get("kind") == "ride":
                st_list = segs[i + 1].get("stations") or []
                next_st = st_list[1] if len(st_list) >= 2 else None
            tip = transfer_tip(sg["at"], sg["from_line"], sg["to_line"], prev_st, next_st)
            tmin, wmin = sg.get("minutes"), sg.get("wait_min")
            # 1줄: 빠른 하차/승차 위치 (없으면 '미제공')
            if tip and (tip["alight"] or tip["board"]):
                rows = []
                if tip["alight"]:
                    rows.append("빠른 하차 %s" % _esc(tip["alight"]))
                if tip["board"]:
                    rows.append("승차 %s" % _esc(tip["board"]))
                pos = " · ".join(rows)
                # 원본에 자기 역명이 방면으로 적힌 이상값이 있다(강동 5→5).
                # 해당 방면 문구만 생략하고 호차/문 안내는 그대로 유지한다.
                from station_routing import transfer_basis_text
                note = (transfer_basis_text(sg["at"], tip["arrive_toward"],
                                            tip["depart_toward"])
                        if tip.get("direction_matched") else "")
            else:
                pos, note = "빠른 환승 위치 정보 미제공", ""
            # 2줄: 예상 환승 시간 (도보 + 대기)
            if tmin is not None or wmin:
                walk = max(1, round(tmin)) if tmin is not None else 0
                wait = max(1, round(wmin)) if wmin else 0
                det = []
                if tmin is not None:
                    det.append("도보 약 %d분" % walk)
                if wmin:
                    det.append("대기 약 %d분" % wait)
                eta = "예상 환승 약 %d분 (%s)" % (walk + wait, " · ".join(det))
            else:
                eta = ""
            html.append(
                '<div class="mc-tf"><div class="mc-tf-h">↓ %s · %s → %s</div>'
                '<div class="mc-tf-b">🚶 %s%s</div>%s</div>'
                % (_esc(sg["at"]), _esc(line_label(sg["from_line"])), _esc(line_label(sg["to_line"])),
                   pos, (" · " + eta) if eta else "",
                   ('<div class="mc-note">%s</div>' % _esc(note)) if note else ""))
            flush()
            with st.expander("자세히 보기 · %s 환승" % sg["at"]):
                transfer_detail(sg["at"], str(sg["from_line"]), str(sg["to_line"]))
    st.markdown("".join(html) + "</div>", unsafe_allow_html=True)


def time_breakdown(ev):
    """예상 소요시간을 승차·중간정차·환승도보·환승대기로 분해한다.

    합계는 항상 actual_time_min 과 같아야 한다.
    최초 승차 전 대기시간은 어느 항목에도 들어가지 않는다.
    """
    wait = ev.get("transfer_wait_min") or 0
    walk = sum(sg.get("minutes") or 0 for sg in ev.get("segments") or []
               if sg.get("kind") == "transfer")
    dwell = ev.get("dwell_time_min") or 0
    # running = (승차+정차+도보) - 정차 - 도보. 구버전 결과에도 안전하다.
    run = (ev.get("ride_time_min") or 0) - dwell - walk
    return run, dwell, walk, wait


def route_summary_line(ev, o, d_):
    lines = []
    for sg in ev["segments"]:
        if sg["kind"] == "ride" and sg["line"] not in lines:
            lines.append(sg["line"])
    run, dwell, walk, wait = time_breakdown(ev)
    tail = (" (승차 %d분 + 환승·대기 %d분)"
            % (round(run + dwell), round(walk + wait))
            ) if (wait or walk) else ""
    return "%s → %s · %s · 환승 %d회 · 예상 %d분%s · 최대 예상 혼잡도 %.0f%%" % (
        o, d_, " + ".join(line_label(x) for x in lines),
        ev.get("transfer_count", 0), round(ev.get("actual_time_min") or 0), tail,
        ev.get("max_congestion") or 0)


# D-119a: 사용자 확정 문구. 9호선 1칸 약 154명 = 6칸 922명 (yeoyuro_v2/line9.py CAPACITY_9_PER_CAR, docs/v2/line9.md)
CONG_PROFILE_NOTE = ("혼잡도 100% = 정원만큼 탄 상태 (1\\~8호선은 열차 1칸 160명 기준, 9호선은 열차 1칸 약 154명 기준)  \n"
                     "혼잡도는 각 구간에 실제로 도착하는 시각의 과거 패턴으로 계산했으며 실시간 정보가 아닙니다.")
CONG_REF_LINES = ((80.0, "체감 가중 시작 80%", "#9CA3AF"),
                  (100.0, "정원 100%", "#E8A33D"),
                  (130.0, "혼잡 주의 130%", "#D9534F"))

PROFILE_COLORS = {"current": "#1F4E79", "recommended": "#2E7D5B"}


def _current_scorer():
    """경로 검색에 쓴 것과 같은 인자로 scorer 를 얻는다.

    get_scorer 는 @st.cache_resource 라 같은 인자면 이미 만들어진 객체를 준다.
    여기서 새로 계산하는 것은 없다.
    """
    day_type, hhmm, qd = _query_args()                 # 운행일 기준 (D-103)
    return get_scorer(day_type, hhmm, qd)


def build_route_congestion_profile(scorer, path, time_bin=None, edge_congestion=None):
    """경로를 승차 구간(segment)별로 나눠 예상 혼잡도 계열을 만든다.

    혼잡도는 역이 아니라 **구간**의 값이다. 재차율(X→Y)은 X 와 Y 사이 열차의
    혼잡도이므로, 역에 값을 붙이려면 규칙이 필요하다.

        구간의 중간역   그 역을 떠나는 엣지의 값
        구간의 마지막역 그 역에 도착하는 엣지의 값

    이렇게 하면 두 가지가 해결된다.
      - 도착역까지 선이 이어진다(마지막 역도 값을 갖는다)
      - 환승역에서 두 호선의 값이 각각 표시된다
        (예: 4호선 사당 = 이수→사당 구간, 2호선 사당 = 사당→방배 구간)

    직결 분기 통과(5호선 강동)는 환승이 아니므로 구간을 끊지 않는다.

    time_bin 을 주면 그 시간대로 조회한다. 경로가 같으므로 x축이 그대로 맞는다.
    이벤트 배수는 time_alternative() 와 같은 방식으로 적용해, 화면 문구의
    최대값과 그래프 최대값이 어긋나지 않게 한다.

    반환: [{"line_id", "stations": [...], "values": [...]}, ...]
    """
    sr = sr_module()
    ride_idx = {(r.from_node, r.to_node): (str(r.line_id), r.direction)
                for r in scorer.ride.itertuples()}

    tb = time_bin or scorer.time_bin
    lk = scorer.lookup[(scorer.lookup["day_type"] == scorer.day_type)
                       & (scorer.lookup["time_bin"] == tb)]
    key = lk.set_index(["station_uid", "direction"])["congestion_median"].to_dict()

    eff = {}
    if getattr(scorer, "event_effect_by_hour", None):
        eff = scorer.event_effect_by_hour.get(int(str(tb)[:2]), {}) or {}

    def cong(u, v):
        if edge_congestion is not None:
            c = edge_congestion.get((u, v))
            return None if c is None or pd.isna(c) else float(c)
        _, direction = ride_idx.get((u, v), ("", None))
        c = key.get((u, direction))
        if c is None or pd.isna(c):
            return None
        return float(c) * float(eff.get(sr.station_of(u), {}).get("mult", 1.0))

    segments, cur = [], None
    for i, (u, v) in enumerate(zip(path, path[1:])):
        e = next((x for x in scorer.adj.get(u, []) if x["to"] == v), None)
        if e is None:
            continue
        if e["kind"] != "ride":
            # 직결 분기 통과는 같은 열차이므로 구간을 끊지 않는다.
            if e["kind"] == "transfer" and not sr._is_through_pass(scorer, path, i, u, v):
                cur = None
            continue
        line_id = ride_idx.get((u, v), ("", None))[0]
        c = cong(u, v)
        if cur is None:
            cur = {"line_id": line_id, "stations": [], "values": []}
            segments.append(cur)
            cur["stations"].append(sr.station_of(u))
            cur["values"].append(c)
        else:
            # 직전 역은 '떠나는 구간' 값으로 갱신한다.
            cur["values"][-1] = c
        cur["stations"].append(sr.station_of(v))
        cur["values"].append(c)      # 마지막 역은 '도착하는 구간' 값

    return [s for s in segments if len(s["stations"]) >= 2]


def render_route_congestion_profile(ev, time_alt=None, key=None, segs=None):
    """추천 경로의 예상 혼잡도 흐름을 하나의 그래프로 그린다.
    segs: 미리 만든 구간 계열 (D-128 광역 포함 메인 경로 — 혼잡도가 있는 1~9호선 구간만)."""
    import plotly.graph_objects as go

    try:
        scorer = _current_scorer()
        cur_segs = segs if segs is not None else build_route_congestion_profile(
            scorer, ev["path"], edge_congestion=ev.get("edge_congestion"))
    except Exception:
        return
    if not cur_segs:
        return

    names = []
    for sg in cur_segs:
        for s in sg["stations"]:
            if not names or names[-1] != s:
                names.append(s)

    fig = go.Figure()

    def add_series(segs, label, color, dash, width, marker):
        first = True
        for sg in segs:
            fig.add_trace(go.Scatter(
                x=sg["stations"], y=sg["values"], mode="lines+markers",
                name=label, legendgroup=label, showlegend=first,
                line=dict(color=color, width=width, dash=dash),
                marker=dict(size=marker),
                customdata=[[sg["line_id"], label]] * len(sg["stations"]),
                hovertemplate=("역: %{x}<br>호선: %{customdata[0]}호선"
                               "<br>예상 혼잡도: %{y:.0f}%"
                               "<br>시간: %{customdata[1]}<extra></extra>")))
            first = False

    # 추천 시간대 곡선. 경로가 같을 때만 겹친다.
    alt_label = None
    if time_alt and time_alt.get("best_time_bin"):
        try:
            if time_alt.get("td") and ev.get("edge_congestion") is not None:
                day_type, hhmm, qd = _query_args()
                tde = get_td_evaluator(day_type, hhmm, qd)
                r = tde.evaluate(ev["path"], time_alt["best_depart_min"], keep_trace=True)
                alt_segs = build_route_congestion_profile(
                    scorer, ev["path"],
                    edge_congestion={(t.u, t.v): t.congestion for t in r.trace if t.kind == "ride"})
            else:
                alt_segs = build_route_congestion_profile(
                    scorer, ev["path"], time_bin=time_alt["best_time_bin"])
        except Exception:
            alt_segs = []
        same = (len(alt_segs) == len(cur_segs)
                and all(a["stations"] == b["stations"]
                        for a, b in zip(alt_segs, cur_segs)))
        if same:
            alt_label = "추천 출발 %s" % (time_alt.get("best_depart")
                                          or str(time_alt["best_time_bin"])[:5])
            add_series(alt_segs, alt_label, PROFILE_COLORS["recommended"],
                       "dot", 2, 5)

    cur_label = "현재 출발 %s" % (scorer.depart if ev.get("edge_congestion") is not None
                                  else str(scorer.time_bin)[:5])
    add_series(cur_segs, cur_label, PROFILE_COLORS["current"], None, 2.4, 6)

    # D-119: 기준선 사이를 옅은 색 띠로 (80% 미만 여유 · 80~130% 주의 · 130% 이상 높은 혼잡). 데이터는 그대로.
    for y0, y1, col in ((0, 80, "rgba(46,125,91,0.06)"), (80, 130, "rgba(168,107,18,0.07)"),
                        (130, 400, "rgba(185,74,72,0.07)")):
        fig.add_hrect(y0=y0, y1=y1, fillcolor=col, line_width=0, layer="below")
    for val, label, color in CONG_REF_LINES:
        fig.add_hline(y=val, line=dict(color=color, width=1, dash="dot"),
                      annotation_text=label, annotation_position="top left",
                      annotation_font=dict(size=10, color=color))

    # 환승 지점 수직 점선. segments 에서 뽑으므로 강동 직결 분기처럼
    # 환승으로 세지 않는 통과 지점은 자동으로 빠진다.
    for sg in ev.get("segments") or []:
        if sg.get("kind") != "transfer" or sg.get("at") not in names:
            continue
        fig.add_vline(x=names.index(sg["at"]),
                      line=dict(color="#8D7150", width=1, dash="dash"),
                      annotation_text="환승 %s→%s" % (line_label(sg.get("from_line", "")),
                                                   line_label(sg.get("to_line", ""))),
                      annotation_position="top",
                      annotation_font=dict(size=10, color="#8D7150"))

    fig.update_layout(
        height=380, margin=dict(l=10, r=10, t=46, b=10),
        plot_bgcolor="#FFFFFF", paper_bgcolor="#FFFFFF", dragmode=False,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
        showlegend=bool(alt_label),
        xaxis=dict(fixedrange=True, tickangle=-45, automargin=True,
                   tickfont=dict(size=10), gridcolor="#F3F4F6",
                   categoryorder="array", categoryarray=names),
        yaxis=dict(fixedrange=True, title="예상 혼잡도(%)", ticksuffix="%",
                   range=[0, max(140, (max((y for t in fig.data for y in (t.y or []) if y is not None), default=0)) + 10)],
                   gridcolor="#EEF0F2"))
    st.plotly_chart(fig, width="stretch", key=key,
                    config={"displayModeBar": False, "scrollZoom": False})



def route_card(title, ev, o, d_, note=None, tone="normal",
               show_profile=False, time_alt=None, profile_key=None):
    """경로 카드. 시간 정의는 yeoyuro_v2/ui_text.py 머리말 (D-118, UI-06 사용자 결정).

    핵심 KPI: 예상 소요시간(첫 대기 제외, 추천 비용과 같은 값) · 예상 도착(첫 대기 포함 시계) · 최대 예상 혼잡도 · 환승 ·
    혼잡도 100% 이상 노출. 첫 열차 예상 대기·대기 포함 총 소요·혼잡 반영 환산시간은 아래 보조 줄과 '계산 기준'에.
    """
    ts = _UT.time_summary(ev)
    with st.container(border=True):
        st.markdown("**%s**" % title)
        st.caption(route_summary_line(ev, o, d_))
        c = st.columns(5)
        c[0].metric(_UT.TERM_TIME, "%.0f분" % ev["actual_time_min"], help=_UT.TIME_HELP)
        if ts is not None:
            c[1].metric(_UT.TERM_ARRIVE, ts["arrive"], help=_UT.ARRIVE_HELP)
        else:                                            # 미리 계산한 예시 결과(v1): 시계 도착 값이 없다
            c[1].metric(_UT.TERM_PERCEIVED, "%.0f분" % ev["perceived_time_min"], help=_UT.PERCEIVED_HELP)
        c[2].metric(_UT.TERM_MAX, "%.0f%%" % (ev["max_congestion"] or 0))
        c[3].metric(_UT.TERM_TRANSFER, "%d회" % ev["transfer_count"])
        if ev.get("exposure_100_min") is not None:
            c[4].metric(_UT.TERM_EXP100, "%.0f분" % ev["exposure_100_min"],
                        help=_UT.exp100_help(ev.get("exposure_100_min_p90")))
        else:
            c[4].metric("혼잡 주의 구간", "%d개" % ev.get("p95_exposure_count", 0))
        if ts is not None:
            st.caption(_UT.time_detail_line(ts), help=_UT.TIME_HELP + " " + _UT.PERCEIVED_HELP)

        render_timeline(ev["segments"], car_hints(ev))
        if ev.get("td_policy"):
            st.caption("혼잡도는 각 구간에 **실제로 도착하는 시각**의 과거 패턴으로 계산했습니다 "
                       "(출발 %s → 예상 도착 %s). 실시간 정보가 아닙니다."
                       % (_svc().input_hhmm, ts["arrive"] if ts else "-"))
        if ev.get("event_risk_min"):
            st.caption("이벤트 영향으로 혼잡 반영 환산시간 +%.1f분 가산" % ev["event_risk_min"])
        if show_profile:
            st.markdown("**📊 구간별 예상 혼잡도**")
            render_route_congestion_profile(ev, time_alt, key=profile_key)
        if note:
            (st.success if tone == "good" else st.caption)(note)


ALT_RULE_TEXT = ("추가 대안 경로 추천 기준: 같은 시각 최단 경로보다 예상 소요시간 +15분 이내, 최대 예상 혼잡도 15%p 이상 감소, "
                 "혼잡 반영 환산시간 +5분 이내인 후보 경로.")


def render_calc_basis(ts, c=None):
    """결과 하단 '계산 기준 및 안내' (D-119c 구조화). 기존 정보는 지우지 않고 6개 소제목으로."""
    with st.expander("계산 기준 및 안내"):
        t = ["**예상 소요시간 및 도착 시각**  \n" + _UT.TIME_HELP]
        if ts is not None:
            t[0] += ("  \n이번 결과: %s %s분 + %s 약 %s분 → %s 약 %s분 (%s 도착). 첫 열차 예상 대기는 그 시각 30분 구간의 "
                     "평균 배차로 계산한 기대값이며, 도착 시각에는 넣고 경로 추천(순위) 계산에서는 뺍니다."
                     % (_UT.TERM_TIME, _UT.fmt_num(ts["actual"]), _UT.TERM_FIRST_WAIT, _UT.fmt_num(ts["first_wait"]),
                        _UT.TERM_TOTAL, _UT.fmt_num(ts["total"]), ts["arrive"]))
        t.append("**%s**  \n%s" % (_UT.TERM_PERCEIVED, _UT.PERCEIVED_HELP))
        t.append("**경로·출발 시간 대안 판정 기준**  \n" + cf_criteria_text((c or {}).get("threshold_set_id", "T1"))
                 + " %s = %s." % (STRUCTURAL_LABEL, STRUCTURAL_HELP))
        t.append("**추가 대안 경로 추천 기준**  \n" + ALT_RULE_TEXT)
        t.append("**혼잡도 데이터 출처 및 산정 기준**  \n1\\~8호선 = 서울교통공사 지하철혼잡도정보(공공데이터포털, 분기 단위 "
                 "자료)의 과거 패턴, 9호선 = 2024\\~2026년 9호선 역별 시간별 혼잡도 자료의 중앙값. 정원 대비 승차 인원 비율"
                 "(100% = 1\\~8호선 열차 1칸 160명, 9호선 1칸 약 154명)이며 실시간 측정값이 아닙니다.")
        t.append("**요일·공휴일 처리 및 서비스 한계**  \n평일·토요일·일요일 유형별 통계를 씁니다. 공휴일은 공휴일 관측값이 아니라 "
                 "요일 기준 통계를 씁니다. 실시간 혼잡도·실시간 지연·운행 변경은 반영하지 않습니다.")
        st.markdown("\n\n".join(t))


def page_route():
    disp = load_display_master()
    bundle = load_map_bundle(ensure_map_fresh())
    if disp is None:
        st.warning("`station_display_master.csv` 가 없습니다. "
                   "`12_build_display_masters.py` 를 먼저 실행하세요.")
        return

    # 광역철도 확장 (D-101): 켬일 때만 역 목록·노선도에 코레일 1호선을 더한다. 끔이면 disp·bundle 그대로.
    base_disp = disp
    if ext_on():
        disp = _ext_display(base_disp, k3b_on())
        bundle = ext_bundle(bundle, ensure_map_fresh(), on=True, with_3b=k3b_on())
    else:                                                # D-106: 끔이면 확장 구간을 회색 점선으로만
        bundle = ext_bundle(bundle, ensure_map_fresh(), on=False)

    # 좌측 입력 카드는 좁게, 노선도 카드는 넓게 (D-119: 두 영역을 카드로 나눠 위계를 분명히).
    left, right = st.columns([0.78, 2.35], gap="small")    # D-119a: 이전 폭으로 복구 (사용자 요청)

    # ---------- 왼쪽 패널 ----------
    with left:
        with st.container(border=True):
            st.markdown("#### 어디로 가시나요?")
            keys = sorted(disp["station_key"].tolist())   # 가나다순
            labels = {r.station_key: short_label(r.station_key, r.available_lines)
                      for r in disp.itertuples()}

            # key 를 쓰는 위젯에 index 를 함께 주면 Streamlit 이 경고를 낸다.
            #   "created with a default value but also had its value set via Session State"
            # 값은 session_state 로만 관리하고 index 는 주지 않는다.
            #   canonical(origin_station_key 등) 이 source of truth. 위젯 state 가 없을 때만 시드하고,
            #   위젯 → canonical 은 on_change 로만 옮긴다 (D-057).
            for w in ("sel_origin", "sel_dest", "w_date", "w_time", "w_mode"):
                _seed(w)
            # D-130 ⑪: 고른 역이 지금 역 목록(keys)에 없으면 비운다. 목록 밖 값이 남으면 Streamlit 버전에 따라
            #   selectbox 가 그 값을 그대로 돌려주고 아래 노선 표시에서 IndexError 가 났다 (사용자 PC 보고, 2026-12-01).
            _valid = set(keys)
            for _c, _w in (("origin_station_key", "sel_origin"), ("destination_station_key", "sel_dest")):
                _v = st.session_state.get(_w)
                if _v is not None and _v not in _valid:
                    if _v in _korail_only_names():
                        st.session_state["ext_flash"] = _KA.OFF_CLEARED
                    st.session_state[_w] = None
                if st.session_state.get(_c) is not None and st.session_state.get(_c) not in _valid:
                    st.session_state[_c] = None

            o = st.selectbox("출발역", keys,
                             format_func=lambda k: labels.get(k, k),
                             placeholder="출발역 이름을 입력하세요", key="sel_origin",
                             on_change=_w2c, args=("sel_origin",))
            st.button("⇅ 출발·도착 바꾸기", key="btn_swap", on_click=_swap_endpoints)

            d_ = st.selectbox("도착역", keys,
                              format_func=lambda k: labels.get(k, k),
                              placeholder="도착역 이름을 입력하세요", key="sel_dest",
                              on_change=_w2c, args=("sel_dest",))

            # 노선 색은 selectbox 안에서 표현할 수 없으므로, 선택 결과를 한 줄로 요약해 보여준다.
            if o or d_:
                def _one(key, tag):
                    if not key:
                        return ""
                    row = disp.loc[disp.station_key == key, "available_lines"]
                    if row.empty:                                # D-130 ⑪: 목록 밖 역이면 줄을 생략 (오류 대신)
                        return ""
                    lines = row.iloc[0]
                    return "<span style='color:#6B7280;font-size:0.8rem'>%s</span> %s <b>%s</b>" % (
                        tag, line_badges(lines), key)
                parts = [x for x in (_one(o, "출발"), _one(d_, "도착")) if x]
                st.markdown(
                    "<div style='margin:-6px 0 10px 0'>" + " &nbsp;→&nbsp; ".join(parts) + "</div>",
                    unsafe_allow_html=True)

            c1, c2 = st.columns(2)
            c1.date_input("이용 날짜", key="w_date", on_change=_w2c, args=("w_date",))
            c2.time_input("출발 시각", key="w_time", on_change=_w2c, args=("w_time",))   # D-122: 도움말 뺌
            st.selectbox(MODE_WIDGET_LABEL, list(MODE_LABEL), format_func=lambda x: MODE_OPTION_LABEL[x],
                         key="w_mode", on_change=_w2c, args=("w_mode",))

            st.toggle(_KA.TOGGLE_LABEL, key="ext_on", help=_KA.TOGGLE_HELP if k3b_on() else _KA.TOGGLE_HELP_3A_ONLY,
                      on_change=_on_ext_toggle)
            if ext_on() and not k3b_on():
                st.caption(_KA.K3B_MISSING)
            elif ext_on() and k3b_on() != _KA.ALL_3B:          # D-112a: 일부 노선만 켜짐
                st.caption(_KA.K3B_PARTIAL + " · ".join(_KA.K3B_LINE_NAMES[g] for g in ("GJ", "GC", "SB", "AR")
                                                         if g in k3b_on()))
            if st.session_state.get("ext_flash"):
                st.warning(st.session_state["ext_flash"])
                st.session_state["ext_flash"] = None

            do_search = st.button(SEARCH_LABEL, width="stretch", type="primary", key="btn_search")
            st.button("초기화", width="stretch", on_click=_reset_all)

        sel = st.session_state.get("selected_station_key")
        if sel:
            row = disp[disp.station_key == sel]
            if not row.empty:
                r = row.iloc[0]
                with st.container(border=True):
                    st.markdown(
                        "<div style='font-weight:700;margin-bottom:6px'>"
                        "선택한 역 · %s <span style='margin-left:4px'>%s</span></div>"
                        % (r["display_name"], line_badges(r["available_lines"])),
                        unsafe_allow_html=True)
                    b1, b2 = st.columns(2)
                    # selectbox 위젯 state(sel_origin/sel_dest)까지 같이 갱신해야
                    # 위쪽 입력창이 지도 선택과 동기화된다.
                    b1.button("출발역으로 설정", width="stretch",
                              key="btn_set_origin",
                              on_click=_set_endpoint, args=("origin", sel))
                    b2.button("도착역으로 설정", width="stretch",
                              key="btn_set_dest",
                              on_click=_set_endpoint, args=("dest", sel))
                    with st.expander("역 혼잡 정보"):
                        show_station_info(sel)

    # 출발/도착이 바뀌면 이전 결과와 노선도 하이라이트를 즉시 지운다.
    # 지도를 그리기 **전에** 실행해야 이전 경로가 한 번 더 그려지지 않는다.
    if (st.session_state.get("last_od")
            != (st.session_state["origin_station_key"],
                st.session_state["destination_station_key"])):
        st.session_state["last_od"] = (st.session_state["origin_station_key"],
                                       st.session_state["destination_station_key"])
        st.session_state["route_result"] = None
        st.session_state["route_fallback"] = None

    # ---------- 경로 계산 ----------
    #  지도를 그리기 **전에** 계산해야 [추천 경로 찾기] 한 번으로 하이라이트가 뜬다.
    #  계산 뒤에 그리면 그 실행에서는 이전 결과(또는 없음)로 그려져 두 번 눌러야 한다.
    o = st.session_state["origin_station_key"]
    d_ = st.session_state["destination_station_key"]
    ready = bool(o and d_ and o != d_)
    # 코레일 전용 역이 출발·도착이면 기존 1~9호선 계산은 하지 않는다 (A5)
    ko_only = ext_on() and (_KA.is_korail_only(o, base_disp, k3b_on()) or _KA.is_korail_only(d_, base_disp, k3b_on()))

    if ready and do_search and ko_only:
        st.session_state["route_result"] = None
        st.session_state["route_fallback"] = False
        st.session_state["route_query"] = _query_sig()
        st.session_state["ts_handoff"] = None

    if ready and do_search and not ko_only:
        day_type, hhmm, svc_date = _query_args()          # 운행일 기준 (D-103 R3)
        sr = sr_module()
        result, fallback = None, False
        ctx = "od=%s->%s %s %s %s mode=%s" % (o, d_, st.session_state["q_date"], hhmm, day_type,
                                              st.session_state["q_mode"])
        why, err = None, None
        with st.spinner("과거 혼잡도 패턴을 분석하여 최적의 대안 경로를 탐색 중입니다..."):
            try:
                if _force_degrade() == "precomputed":
                    raise RuntimeError("YEOYURO_FORCE_DEGRADE=precomputed")
                rs = get_scorer(day_type, hhmm, svc_date)
                result = sr.find_route_by_station(rs, load_display_master(), o, d_,
                                                  st.session_state["q_mode"])
                if not result.get("ok"):
                    result, why = None, "search_not_ok"
                else:
                    result = retime_with_v2(result, ctx)
            except Exception as e:                           # noqa: BLE001
                result, err = None, e
                why = "forced" if _force_degrade() == "precomputed" else "search_error"
            if result is None:
                result = fallback_route(o, d_)
                fallback = bool(result)
                if fallback:
                    _PV.attach(result, _PV.Provenance(_PV.Source.PRECOMPUTED, why,
                                                      type(err).__name__ if err and why != "forced" else None),
                               context=ctx, exc=err if why != "forced" else None)
                else:
                    _PV.LOGGER.warning("route search failed without fallback: reason=%s %s", why, ctx,
                                       exc_info=(type(err), err, err.__traceback__) if err else None)
        st.session_state["route_result"] = result
        st.session_state["route_fallback"] = fallback
        st.session_state["route_query"] = _query_sig()
        st.session_state["ts_handoff"] = None          # 새 검색이면 예전 시간 비교 인계는 무효
        st.session_state["fast_pick"] = None           # D-128: 아래 광역 계산 뒤에 다시 판정

    if ready and do_search and ext_on():
        hhmm = "%02d:%02d" % (st.session_state["q_time"].hour, st.session_state["q_time"].minute)
        sd = _KA.service_day(st.session_state["q_date"], hhmm)
        plan = None
        with st.spinner("광역철도 포함 경로를 열차 시각표로 확인하는 중입니다..."):
            try:
                plan = get_ext_planner(sd.timetable_day_type, str(sd.date), k3b_on()).plan(o, d_, sd)   # 시각표 요일(D-104)·조회 날짜 운행일(D-103)
            except Exception:                                # noqa: BLE001
                _PV.LOGGER.warning("extension plan failed: %s->%s %s", o, d_, sd, exc_info=True)
        st.session_state["ext_result"] = plan
        st.session_state["ext_query"] = _query_sig()
        st.session_state["ext_service"] = sd
        # D-128: 빠른 도착 모드 — 1~9호선 추천 경로를 광역 경로와 **같은 평가기·같은 시각**으로 다시 평가해
        #   첫 열차 대기 포함 기대 도착으로 비교한다 (saving_min 은 첫 대기 제외라 쓰지 않음). 실패하면 승격 안 함.
        res_ = st.session_state.get("route_result")
        pick = None
        if not ko_only and res_ and res_.get("ok") and plan is not None:
            base_total = None
            if st.session_state["q_mode"] in _KA.FAST_PROMOTE_MODES and plan.status == "ok":
                try:
                    base_total = get_ext_planner(sd.timetable_day_type, str(sd.date), k3b_on()).total_min(
                        res_["recommended"]["path"], sd)
                except Exception:                            # noqa: BLE001
                    base_total = None
            pick = _KA.fast_pick(st.session_state["q_mode"], ext_on(), plan, base_total,
                                 fallback=bool(st.session_state.get("route_fallback")))
        st.session_state["fast_pick"] = pick

    # 결과가 지금 입력(출발·도착·날짜·시각·모드)으로 계산된 것인지. 다르면 결과·CTA·하이라이트를 숨긴다.
    sstate = _search_state()                             # D-127: before / stale / fresh
    stale = sstate == "stale"

    # ---------- 오른쪽 노선도 ----------
    with right, st.container(border=True):
        st.markdown("#### 지하철 노선도")
        if bundle is None:
            st.info("노선도 좌표가 없습니다. `14_import_map_workbook.py` 를 먼저 실행하세요.")
        else:
            path = None
            res = st.session_state.get("route_result")
            if res and res.get("ok") and not stale:
                path = res["recommended"]["path"]
                if _fast_current() is not None:             # D-128: 메인 표시 경로 = 광역철도 포함 경로
                    path = _ext_current().best.path
            elif ko_only:
                xp = _ext_current()
                if xp is not None and xp.best is not None:
                    path = xp.best.path
                elif xp is not None and xp.reference is not None:
                    path = xp.reference.path
            ev = st.plotly_chart(draw_map(bundle, path), width="stretch",
                                 on_select="rerun", key="subway_map",
                                 selection_mode="points", config=MAP_ZOOM_CONFIG)
            try:
                pts = ev.selection["points"] if ev and ev.selection else []
                if pts:
                    cd = pts[0].get("customdata")
                    if cd:
                        st.session_state["selected_station_key"] = cd[0]
            except Exception:
                pass
            render_map_legend()

    # ---------- 결과 ----------
    if not ready:
        if o and d_ and o == d_:
            st.info("출발역과 도착역이 같습니다. 다른 역을 선택해 주세요.")
        return

    if ko_only:                                          # 코레일 전용 역: 확장 카드만 (A5)
        st.markdown(note_card(_KA.NOT_IN_BASE_TITLE, _KA.NOT_IN_BASE), unsafe_allow_html=True)   # D-121 제목·설명 분리형
    # D-127: 검색 상태에 따른 결과 영역 — 일반 역·광역철도 전용역 같은 원칙
    if sstate == "before":
        st.caption(PRE_SEARCH_NOTE)
        return
    if sstate == "stale":                                # 예전 조건의 결과는 보이지 않는다 (실패 경고로 보이지도 않게)
        st.markdown(note_card(STALE_TITLE, STALE_BODY), unsafe_allow_html=True)
        return
    if ko_only:
        render_extension(_ext_current(), searched=True)
        return
    result = st.session_state.get("route_result")
    if result is None:
        st.info("현재 조건에서는 프로젝트 범위 내 경로를 찾지 못했습니다. "
                "다른 구간이나 시각을 선택해 주세요.")
        if ext_on():
            render_extension(_ext_current(), searched=True)
        return
    if _svc().late_night:                                # 심야 입력일 때만 (D-103 R7)
        st.caption("%s — 자정 이후의 출발 시각은 전날 운행일의 시각표와 혼잡도 데이터를 기준으로 계산합니다. "   # D-130 ⑦
                   "실제 막차 이용 및 환승 가능 여부는 별도로 확인해 주세요." % _svc().label)
    if _svc().holiday:                                   # 공휴일 운행일일 때만 (D-104 P4)
        st.caption(_KA.HOLIDAY_BASE)
    if not _svc().holiday_supported:                     # 공휴일 날짜표 범위 밖 (D-104 P6)
        st.caption(_KA.OUT_OF_RANGE)
    _render_route_result(result, bool(st.session_state.get("route_fallback")), o, d_,
                         plan=_ext_current() if ext_on() else None,
                         ext_searched=st.session_state.get("ext_query") is not None)


SHIFT_REASON_KO = {
    "insufficient_reduction": "혼잡 노출이 충분히 줄지 않음",
    "time_increase": "소요시간이 5분 넘게 늘어남",
    "route_changed": "그 시각에는 다른 경로가 최속",
    "out_of_window": "운행 시간대 밖",
}


def _shift_label(m):
    m = int(m)
    return "%d분 %s" % (abs(m), "일찍" if m < 0 else "늦게")


def render_time_shift_advice(ts):
    """v2.2 Time Shift 결과 안내. 경로 대안이 없을 때 쓴다."""
    if ts["type"] == "calm":
        st.success("현재 경로는 이미 혼잡 노출이 적은 이동입니다 "
                   "(100%% 이상 구간 %.0f분, 최대 예상 혼잡도 %.0f%%). 경로나 시간을 바꿀 필요가 크지 않습니다."
                   % (ts["base_exposure_100_min"], ts["base_max_congestion"]))
        return
    if ts["type"] == "not_time_shiftable":
        st.warning("최단 경로 외에 **유의미한 쾌적 대안 경로가 없고**, 출발을 ±60분 안에서 옮겨도 "
                   "혼잡 노출이 의미 있게 줄지 않습니다 (%s). "
                   "경로·시간 조정만으로는 피하기 어려운 이동일 수 있습니다."
                   % SHIFT_REASON_KO.get(ts["binding_constraint"], ts["binding_constraint"]))
        return
    top = ts["top"]
    b = top[0]
    st.warning("최단 경로 외에 **유의미한 쾌적 대안 경로가 없습니다.** 대신 출발 시간을 조정해 보세요.")
    parts = []
    if b["exposure_100_drop_min"] >= 0.5:
        parts.append("혼잡도 100%% 이상 구간 **%.0f분 → %.0f분**"
                     % (ts["base_exposure_100_min"], b["exposure_100_min"]))
    parts.append("최대 예상 혼잡도 **%.0f%% → %.0f%%**" % (ts["base_max_congestion"], b["max_congestion"]))
    dt = b["actual_delta_min"]
    dt_txt = "소요시간 변화 거의 없음" if abs(dt) < 0.5 else "소요시간 %+.0f분" % dt
    st.info("**%s(%s 출발)** 하면 같은 경로에서 %s · %s."
            % (_shift_label(b["shift_min"]), b["depart"], ", ".join(parts), dt_txt))
    if len(top) > 1:
        st.caption("다른 출발 시각 후보")
        st.dataframe(pd.DataFrame([{
            "출발": x["depart"], "조정": _shift_label(x["shift_min"]),
            "100% 이상 노출(분)": x["exposure_100_min"], "최대 예상 혼잡도(%)": x["max_congestion"],
            "소요시간 변화(분)": x["actual_delta_min"],
            "경로": "동일" if x["same_route"] else "유사 경로"} for x in top]),
            hide_index=True, width="stretch")


# --------------------------------------------------------------------------
# v2 Counterfactual card — "지금 / 경로 변경 / 시간 조정 / 둘 다"
#   판정은 v2.3 사전 등록 기준(T1)과 같은 classify() 를 쓴다 (yeoyuro_v2/counterfactual.py).
#   기준은 시간 진행형 최속 경로라, 위 '추천 경로'(모드에 따라 다를 수 있음)와 다를 수 있다.
# --------------------------------------------------------------------------
@st.cache_resource(show_spinner=False)
def get_td_router(day_type: str, query_date):
    import station_routing as sr
    from yeoyuro_v2.time_dependent import TDRouter
    mod = sr.load_scorer_class(ROOT)
    from yeoyuro_v2.line9 import register_v1_directions
    register_v1_directions(mod)
    return TDRouter(DATA_ROOT, mod, sr, load_display_master(), day_type, policy="step", k=5, multi_bin=True,
                    query_date=query_date)


@st.cache_data(show_spinner=False, max_entries=200)
def counterfactual_card_data(o: str, d: str, day_type: str, hhmm: str, query_date: str, stamp: float):
    """캐시 가능한 dict 로 돌려준다. stamp = 노선도·데이터 갱신 시각 (캐시 구분)."""
    from dataclasses import asdict
    from yeoyuro_v2.counterfactual import counterfactual
    from yeoyuro_v2.time_dependent import parse_hhmm
    c = counterfactual(get_td_router(day_type, query_date), o, d, parse_hhmm(hhmm))
    if c is None:
        return None
    for k in ("now", "route", "time", "joint"):
        c[k] = asdict(c[k])
    return c


CF_TYPE_LABEL = {"structural": STRUCTURAL_LABEL}     # 화면 표시명만 바꾼다. 내부 타입명은 그대로.
CF_TONE = {"calm": "success", "route_shiftable": "info", "time_shiftable": "info",
           "dual": "info", "structural": "warning", "invalid": "warning"}
CF_ADVICE = {
    "calm": "지금 출발해도 예상 혼잡도 100% 이상 구간이 거의 없습니다. 경로나 시간을 바꿀 필요가 크지 않습니다.",
    "route_shiftable": "**다른 경로**로 가면 혼잡 노출이 의미 있게 줄어듭니다. 출발 시각을 바꾸는 것보다 효과적입니다.",
    "time_shiftable": "같은 경로라도 **출발 시각을 조금 옮기면** 혼잡 노출이 의미 있게 줄어듭니다.",
    "dual": "경로를 바꾸거나 시각을 옮기거나, **둘 중 어느 쪽으로도** 혼잡 노출을 줄일 수 있습니다.",
    # D-057: 사용자 화면에서는 '구조적' 대신 '회피 어려움'. 탐색 범위 안에서 못 찾은 것이지 증명이 아니다.
    "structural": "현재 탐색한 경로·시간 대안 범위에서는 뚜렷한 개선안을 찾지 못했습니다.",
    "invalid": "출발·도착 시각이 혼잡도 분석 가능 시간대(05:30~다음 날 01:00)를 벗어나 혼잡 회피 여부를 판정할 수 없습니다.",   # D-130 ⑩
}


def _path_lines(path: list) -> str:
    """노드 경로 → '7호선 상봉→건대입구 · 2호선 건대입구→잠실' 같은 구간 요약."""
    segs = []
    for n in path:
        line, rest = n.split("_", 1)
        st_ = rest.split("@")[0]
        if not segs or segs[-1][0] != line:
            segs.append([line, st_, st_])
        else:
            segs[-1][2] = st_
    return " · ".join("%s %s→%s" % (line_label(l), a, b) for l, a, b in segs if a != b) or "—"


def render_time_cta(c):
    """v2 Time Shift 판정(T1, Counterfactual 의 '시간 조정')이 성공했을 때만 보이는 CTA.

    임의의 혼잡도 임계값이 아니라 c["time"]["ok"] 를 그대로 쓴다.
    """
    if not c or not c.get("time") or not c["time"]["ok"]:
        return False
    b, t = c["now"], c["time"]
    drop = (b["exp100"] or 0) - (t["exp100"] or 0)
    if drop >= 0.5:
        effect = "혼잡도 100%% 이상 노출이 %.0f분 줄어듭니다 (%.0f분 → %.0f분)" % (drop, b["exp100"], t["exp100"])
    else:
        effect = "최대 예상 혼잡도가 %.0f%% → %.0f%% 로 낮아집니다" % (b["max_cong"], t["max_cong"])
    with st.container(border=True):
        st.markdown("⏰ **%s(%s) 출발하면** %s." % (_shift_label(t["shift_min"]), t["depart"], effect))
        handoff = {"sig": st.session_state.get("route_query"), "path": list(b["path"]),
                   "shift_min": int(t["shift_min"])}
        st.button("시간 비교 보기 →", key="cta_time", type="primary", on_click=_cta_go, args=(handoff,))
    return True


def _cta_go(handoff: dict):
    st.session_state["ts_handoff"] = handoff
    _go("경로 추천", "출발 시간 비교")


def _hm_min(x: str | None) -> float | None:
    try:
        h, m = str(x).split(":")[:2]
        return int(h) * 60 + int(m)
    except Exception:                                    # noqa: BLE001
        return None


def ext_segments(b) -> list:
    """D-128: 광역 포함 경로(CandidateView) → render_timeline 이 읽는 segment 목록. 값은 엔진·검증 결과 그대로.
    정거장 = 경로 노드의 노선별 연속 구간, 구간 시간 = 시각표 열차 승차~하차(구간 수가 같을 때만), 환승 대기 = 다음 열차 대기."""
    runs = []
    for n in b.path:
        ln, nm = n.split("_", 1)[0], n.split("_", 1)[1].split("@")[0]
        ln = "GJ" if ln == "GJC" else ln
        if runs and runs[-1]["line"] == ln:
            if runs[-1]["stations"][-1] != nm:
                runs[-1]["stations"].append(nm)
        else:
            runs.append({"line": ln, "stations": [nm]})
    legs, rides = list(b.legs), list(b.rides)
    use_runs = len(runs) == len(legs)
    segs = []
    for i, lg in enumerate(legs):
        if i:
            segs.append({"kind": "transfer", "at": lg.board, "from_line": legs[i - 1].line, "to_line": lg.line,
                         "minutes": None,
                         "wait_min": rides[i].wait_min if len(rides) == len(legs) else None})
        sts = runs[i]["stations"] if use_runs else [lg.board, lg.alight]
        mins = None
        if len(rides) == len(legs):
            a, d = _hm_min(rides[i].dep), _hm_min(rides[i].arr)
            if a is not None and d is not None:
                mins = (d - a) % (24 * 60)
        segs.append({"kind": "ride", "line": lg.line, "from": lg.board, "to": lg.alight,
                     "n_stops": max(len(sts) - 1, 1), "minutes": mins, "max_congestion": lg.max_congestion,
                     "stations": sts, "direction_label": ""})
    return segs


def ext_profile_segs(b, sd) -> list:
    """D-128: 광역 포함 메인 경로의 구간별 예상 혼잡도 = 혼잡도 자료가 있는 1~9호선 구간만.
    같은 평가기(plan 과 같은 시각)로 경로를 다시 평가한 구간 값을 쓰고, 광역 구간은 0% 로 그리거나 잇지 않는다."""
    from yeoyuro_v2 import time_dependent as _td
    P = get_ext_planner(sd.timetable_day_type, str(sd.date), k3b_on())
    m = float(sd.minute)
    tr = P.on.evaluator(_td.bin_index_of(m)).evaluate(list(b.path), m, keep_trace=True).trace
    ec = {(t.u, t.v): t.congestion for t in tr if t.kind == "ride"}
    scorer = _current_scorer()
    nodes = set(scorer.ride["from_node"]) | set(scorer.ride["to_node"])
    out, cur = [], []
    for n in list(b.path) + [None]:
        if n is not None and n in nodes:
            cur.append(n)
            continue
        if len(cur) >= 2:
            try:
                out += build_route_congestion_profile(scorer, cur, edge_congestion=ec)
            except Exception:                            # noqa: BLE001
                pass
        cur = []
    return out


def ext_kpi_card(title: str, b, o, d_):
    """D-128: 광역철도 포함 경로가 메인일 때의 핵심 KPI. 예상 소요시간(첫 대기 제외)·예상 도착(첫 대기 포함 기대값)·
    시각표 기준 도착을 구분하고, 전체 경로 혼잡도는 '미확인' (확인된 구간 최대는 보조)."""
    lines = " + ".join(dict.fromkeys(line_label(lg.line) for lg in b.legs))
    known = [lg.max_congestion for lg in b.legs if not lg.korail and lg.max_congestion is not None]
    with st.container(border=True):
        st.markdown("**%s**" % title)
        st.caption("%s → %s · %s · 환승 %d회 · 예상 %d분"               # D-130 ③: 안내 꼬리 문구 제거
                   % (o, d_, lines, b.transfers, round(b.expected_min)))
        c = st.columns(5)
        c[0].metric(_UT.TERM_TIME, "%.0f분" % b.expected_min, help=_UT.TIME_HELP)
        c[1].metric(_UT.TERM_ARRIVE, b.expected_arrive or "-", help=_UT.ARRIVE_HELP)
        if b.train_arrive:
            c[1].caption("시각표 기준 %s" % b.train_arrive, help=_KA.BASIS_TIMETABLE)
        c[2].metric(_UT.TERM_MAX, "미확인", help=_KA.FAST_UNKNOWN_NOTE)
        if known:
            c[2].caption("확인된 구간 최대 %.0f%%" % max(known))
        c[3].metric(_UT.TERM_TRANSFER, "%d회" % b.transfers)
        c[4].metric(_UT.TERM_EXP100, "미확인", help=_KA.FAST_UNKNOWN_NOTE)   # D-130 ⑤: 아래 설명 줄 제거 (도움말 ?에는 남음)


def _render_route_result(result, fallback, o, d_, plan=None, ext_searched=False):
    """경로 결과 (D-119 정보 순서): ① 검색 조건 + 혼잡 진단 결론 ② 핵심 KPI ③ 광역철도 비교(켰을 때)
    ④ 상세 이동 경로 ⑤ 출발 시간 대안·다른 경로 ⑥ 구간별 예상 혼잡도 ⑦ 계산 기준과 데이터 한계.
    표시만 바꾼다 — 경로·판정·숫자는 엔진 결과 그대로."""

    # 계산 출처 안내 (D-075·D-076): v2 가 아닌 결과는 반드시 알린다.
    #   경고 박스 = 사용자용 쉬운 문구, 바로 아래 ⓘ 툴팁 = 계산 방식·사유 코드(시연·디버깅용)
    prov = result.get("provenance")
    notice = _PV.notice_ko(prov)
    if notice:
        st.warning(notice, icon="⚠️")
        st.caption("ⓘ 계산 정보", help=_PV.detail_ko(prov))
    elif fallback:
        st.warning("지금 조건으로는 계산하지 못해 **미리 계산해 둔 예시 결과**를 보여 드려요.", icon="⚠️")

    rec, alt = result["recommended"], result.get("alternative")
    mode_name = MODE_OPTION_LABEL[st.session_state["q_mode"]]

    # ① 검색 조건 + 혼잡 진단 결론 (중복 안내를 하나로)
    st.divider()
    h1, h2 = st.columns([3, 1])
    h1.subheader("추천 결과")
    h2.markdown("<div style='text-align:right;padding-top:14px' class='yc-cond'>%s</div>" % mode_name,
                unsafe_allow_html=True)
    # D-128: 메인 표시 경로 하나 (빠른 도착 모드에서 광역 포함 경로가 같은 기준으로 더 빠를 때만 광역)
    pick = _fast_current()
    main_ext = plan.best if (pick is not None and plan is not None) else None
    base_lines = " + ".join(dict.fromkeys(line_label(sg["line"]) for sg in rec["segments"] if sg.get("kind") == "ride"))
    c = None if fallback else counterfactual_for(o, d_)
    if main_ext is not None:
        # 1~9호선 기준 연구 판정(Time·Route·Dual·Calm·Structural)은 그대로, 대상을 분명히 (광역 경로의 진단이 아님)
        st.markdown(note_card(_KA.FAST_MAIN_TITLE, _KA.FAST_MAIN_BODY), unsafe_allow_html=True)
        if c is not None or result.get("time_shift") is not None:
            with st.expander("1~9호선 기준 혼잡 진단 보기"):
                st.caption("1~9호선 추천 경로(%s) 기준 진단입니다." % base_lines)
                if c is not None:
                    render_verdict(c)
                else:
                    render_time_shift_advice(result["time_shift"])
    elif c is not None:
        render_verdict(c)
    elif result.get("time_shift") is not None:
        render_time_shift_advice(result["time_shift"])

    # ② 핵심 KPI
    if main_ext is not None:
        ext_kpi_card("%s 모드 추천" % MODE_LABEL[st.session_state["q_mode"]], main_ext, o, d_)
    else:
        route_kpi_card("%s 모드 추천" % MODE_LABEL[st.session_state["q_mode"]], rec, o, d_)

    # ③ 광역철도 비교 (켰을 때만)
    if ext_on():
        render_ext_section(plan, ext_searched, rec, promoted=main_ext is not None)

    # ④ 상세 이동 경로
    st.markdown("#### 상세 이동 경로")
    with st.container(border=True):
        if main_ext is not None:
            render_timeline(ext_segments(main_ext))          # D-130 ②: 시각표 기준 설명 문구 제거 ('계산 기준' 펼침에는 남음)
        else:
            render_timeline(rec["segments"], car_hints(rec))
            if rec.get("event_risk_min"):
                st.caption("이벤트 영향으로 혼잡 반영 환산시간 +%.1f분 가산" % rec["event_risk_min"])

    # ⑤ 구간별 예상 혼잡도 (D-119a: 출발 시간·다른 경로보다 위)
    st.markdown("#### 구간별 예상 혼잡도")
    with st.container(border=True):
        if main_ext is not None:
            try:
                psegs = ext_profile_segs(main_ext, st.session_state.get("ext_service") or plan.service)
            except Exception:                            # noqa: BLE001
                psegs = []
            if psegs:
                render_route_congestion_profile({"path": main_ext.path, "edge_congestion": {},
                                                 "segments": ext_segments(main_ext)},
                                                None, key="profile_recommended", segs=psegs)
            st.caption("혼잡도 자료가 제공되는 구간만 표시합니다. 미확인 구간은 혼잡도 평가에 포함하지 않습니다.")  # D-130 ④
        else:
            render_route_congestion_profile(rec, result.get("time_alternative"), key="profile_recommended")
        st.caption(CONG_PROFILE_NOTE)

    # ⑥ 출발 시간 대안 · 다른 경로
    st.markdown("#### 출발 시간과 다른 경로")
    if main_ext is not None:
        st.caption("아래 출발 시간·다른 경로 비교는 1~9호선 추천 경로 기준입니다.")             # D-130 ①
    if c is not None:
        render_time_cta(c)
        if c["type"] not in ("calm", "invalid"):
            with st.expander("경로·출발 시간 대안 비교", expanded=c["type"] == "structural"):
                render_cf_cells(c)
    if alt:
        route_card("최단 경로 대비 덜 붐비는 대안 경로", alt, o, d_,
                   "예상 소요시간은 %.1f분 늘어나지만, 최대 예상 혼잡도는 %.1f%%p 낮습니다."
                   % (alt["time_loss_vs_fastest"], alt["comfort_gain_vs_fastest"]), "good",
                   show_profile=True, profile_key="profile_alternative")
    elif result.get("time_shift") is None:
        # v1 경로 (precomputed fallback 등)
        st.warning("현재 최단 경로 외에 **유의미한 쾌적 대안 경로가 없습니다.** "
                   "대신, 같은 경로에서 더 여유로운 출발 시간을 추천합니다.")
        ta = result.get("time_alternative")
        if ta:
            st.info("대신 **%s 출발**을 권장합니다. 같은 경로의 최대 예상 혼잡도가 "
                    "**%.0f%% → %.0f%%** 로 낮아집니다."
                    % (ta["best_time_bin"][:5], ta["current_max_congestion"],
                       ta["best_max_congestion"]))
    elif c is not None and c["route"]["ok"]:
        # D-119c: 진단은 '경로 변경 효과 있음'인데 추가 대안 경로 조건은 못 맞춘 경우에만 (기준이 다름)
        st.caption("혼잡 진단과 추가 대안 경로는 서로 다른 기준으로 평가합니다.")

    with st.expander("다른 후보 경로와 비교"):
        if not alt and result.get("time_shift") is not None:
            st.markdown("추천 조건을 충족하는 추가 대안 경로가 없습니다.", help=ALT_RULE_TEXT)
        render_candidates_table(result)

    # ⑦ 계산 기준 및 안내
    render_calc_basis(_UT.time_summary(rec), c)


def render_candidates_table(result):
    rows = []
    for c in result["candidates"]:
        _run, _dwell, _walk, _wait = time_breakdown(c)
        _ts = _UT.time_summary(c)
        rows.append({"예상 소요시간": c["actual_time_min"],
                     "예상 도착": _ts["arrive"] if _ts else None,
                     "승차": round(_run, 1),
                     "중간역 정차": round(_dwell, 1),
                     "환승 도보": round(_walk, 1),
                     "환승 대기": c.get("transfer_wait_min"),
                     "혼잡 반영 환산시간": c["perceived_time_min"],
                     "평균 예상 혼잡도": c["avg_congestion"],
                     "최대 예상 혼잡도": c["max_congestion"],
                     "환승": c["transfer_count"],
                     "100% 이상 노출(분)": c.get("exposure_100_min"),
                     "경로": " → ".join(
                         s["to"] for s in c["segments"] if s["kind"] == "ride")})
    st.dataframe(round1(pd.DataFrame(rows)), width="stretch", hide_index=True)
    st.caption("예상 소요시간은 첫 열차 대기를 뺀 값(환승 도보·대기 포함)이고, 예상 도착에는 첫 열차 예상 대기가 "
               "들어 있습니다. 혼잡 반영 환산시간은 경로 비교용 지표입니다.")


def counterfactual_for(o, d_):
    """혼잡 진단 (v2.3 사전 등록 T1, 같은 시각 최속 경로 기준). 실패하면 None — 화면은 진단 없이 계속."""
    day_type, hhmm, qd = _query_args()
    try:
        with st.spinner("경로를 바꾸면, 시간을 바꾸면 어떻게 되는지 계산하는 중…"):
            return counterfactual_card_data(o, d_, day_type, hhmm, qd, ensure_map_fresh())
    except Exception as e:                                   # noqa: BLE001
        st.caption("혼잡 진단을 계산하지 못했습니다 (%s)." % type(e).__name__)
        return None


# ---------------------------------------------------------------- 혼잡 진단 카드 (D-119c 압축형, 사용자 시안)
#   상단 아이콘·제목 / 현재 최단 경로 상태 / ─ / 2열 KPI / ─ / 진단 유형 · 판정 기준 ⓘ
#   판정(c['type'])·숫자는 엔진 결과 그대로. 표시는 원값으로 계산하고 '-0분' 같은 표기를 만들지 않는다.
_ICON = {  # 라인 아이콘 (stroke = currentColor)
    "clock": "<circle cx='12' cy='12' r='9'/><path d='M12 7v5l3 2'/>",
    "route": "<circle cx='6' cy='18' r='2.5'/><circle cx='18' cy='6' r='2.5'/><path d='M8.5 18H15a3 3 0 0 0 0-6H9a3 3 0 0 1 0-6h6.5'/>",
    "shuffle": "<path d='M4 7h3l10 10h3M4 17h3l3-3M14 10l3-3h3M18 4l2 3-2 3M18 14l2 3-2 3'/>",
    "check": "<circle cx='12' cy='12' r='9'/><path d='M8 12.5l2.7 2.7L16 10'/>",
    "alert": "<circle cx='12' cy='12' r='9'/><path d='M12 7.5v5.5M12 16.3v.2'/>",
    "info": "<circle cx='12' cy='12' r='9'/><path d='M12 11v5.5M12 7.7v.2'/>",
}


def _icon(name, size=18):
    return ("<svg width='%d' height='%d' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.8' "
            "stroke-linecap='round' stroke-linejoin='round' style='vertical-align:-3px'>%s</svg>" % (size, size, _ICON[name]))


VERDICT = {   # type: (배경 클래스, 아이콘, 제목, 진단 유형 문구)
    "time_shiftable": ("yc-info", "clock", "출발 시간을 바꾸면 혼잡을 줄일 수 있어요", "시간으로 피할 수 있는 혼잡"),
    "route_shiftable": ("yc-info", "route", "이동 경로를 바꾸면 혼잡을 줄일 수 있어요", "경로로 피할 수 있는 혼잡"),
    "dual": ("yc-info", "shuffle", "출발 시간이나 이동 경로를 바꾸면 혼잡을 줄일 수 있어요", "시간·경로 변경 모두 효과 있음"),
    "calm": ("yc-ok", "check", "현재 출발 시간에도 여유로운 이동이 예상돼요", "여유로운 이동"),
    "structural": ("yc-warn", "alert", "현재 조건에서는 혼잡을 피하기 어려워요", STRUCTURAL_LABEL),
    "invalid": ("yc-warn", "alert", "운행 시간대 밖이라 혼잡 진단을 하지 않았어요", "진단하지 않음"),
}


def cf_criteria_text(th_id: str) -> str:
    """판정 기준 (도움말·계산 기준 공통). 기존 정의 그대로."""
    return ("혼잡 노출시간 = 열차 안에 있는 시간 중 예상 혼잡도 100%% 이상 구간을 지나는 시간. "
            "비교 기준은 추천 경로가 아니라 현재 설정 시각의 최단 소요 경로입니다. "
            "판정 규칙은 분석 전에 고정한 v2.3 사전 등록 %s: 혼잡도 100%% 이상 노출이 5분 이상 또는 절반 이상 줄어야 "
            "'효과 있음'. 경로 변경은 소요 +15분·혼잡 반영 환산시간 +5분·환승 +1회 이내, 출발 시간 변경은 같은(또는 거의 같은) "
            "경로로 ±60분 안·소요 +5분 이내. 이 진단의 대안은 위 추천 경로·추가 대안 경로와 평가 기준이 다를 수 있습니다. "
            "탐색 범위는 출발 ±60분과 탐색된 후보 경로이며, '경로·시간 변경'은 주 판정에 쓰지 않는 참고 선택지입니다."
            % th_id)


def _exp_pair(a, b):
    """'A분 → B분' (B 는 강조) + 감소량 문구."""
    txt, kind = _UT.delta_text(b - a)
    col = OK if kind == "down" else (MUTED if kind in ("none", "") else BAD)
    return ("<div class='yc-v'><span class='yc-v-from'>%s분</span> <span class='yc-v-arrow'>→</span> "
            "<span style='color:%s'>%s분</span></div><div class='yc-v-sub' style='color:%s'>%s</div>"
            % (_UT.fmt_num(a), OK if kind == "down" else TEXT, _UT.fmt_num(b), col, txt))


def _route_head(path):
    lines, stns = _UT.path_transfer_stations(path)
    badges = " <span style='color:%s'>→</span> ".join(line_badges(x) for x in lines)
    tail = (" <b>%s 환승</b>" % "·".join(stns)) if stns else " <b>환승 없음</b>"
    return "<div class='yc-v-route'>%s%s</div>" % (badges, tail)


def _actual_delta(opt, now):
    txt, kind = _UT.delta_text(opt["actual"] - now["actual"])
    return "예상 소요시간 " + txt if kind != "none" else "예상 소요시간 변화 없음"


def render_verdict(c):
    """혼잡 진단 카드 (5유형 공통 구조). 진단 불가(invalid)는 별도 간단 카드."""
    cls, icon, head, type_label = VERDICT[c["type"]]
    now = c["now"]
    sub = "현재 최단 경로 기준 최대 예상 혼잡도 %.0f%% · 혼잡 노출 %s분" % (now["max_cong"], _UT.fmt_num(now["exp100"]))
    cols, note = [], ""
    t, r = c["time"], c["route"]
    if c["type"] == "time_shiftable":
        cols = [("추천 출발 시각", "<div class='yc-v'>%s</div><div class='yc-v-sub'>%s</div>"
                 % (t["depart"], _UT.shift_text(t["shift_min"]))),
                ("예상 혼잡 노출시간", _exp_pair(now["exp100"], t["exp100"]))]
    elif c["type"] == "route_shiftable":
        cols = [("혼잡 회피 대안 경로", _route_head(r["path"]) + "<div class='yc-v-sub'>%s</div>" % _actual_delta(r, now)),
                ("예상 혼잡 노출시간", _exp_pair(now["exp100"], r["exp100"]))]
    elif c["type"] == "dual":
        cols = [(_icon("clock", 14) + " 출발 시간 변경",
                 "<div class='yc-v'>%s 출발</div><div class='yc-v-sub'>%s</div>%s"
                 % (t["depart"], _UT.shift_text(t["shift_min"]), _exp_pair(now["exp100"], t["exp100"]))),
                (_icon("route", 14) + " 이동 경로 변경",
                 _route_head(r["path"]) + "<div class='yc-v-sub'>%s</div>%s"
                 % (_actual_delta(r, now), _exp_pair(now["exp100"], r["exp100"])))]
    elif c["type"] == "calm":
        sub = ("현재 최단 경로 기준 혼잡도 100% 이상 구간이 없습니다." if now["exp100"] < _UT.CHANGE_EPS else
               "현재 최단 경로 기준 혼잡도 100% 이상 구간은 약 %s분입니다." % _UT.fmt_num(now["exp100"]))
        cols = [("최대 예상 혼잡도", "<div class='yc-v' style='color:%s'>%.0f%%</div>" % (OK, now["max_cong"])),
                ("예상 혼잡 노출시간", "<div class='yc-v' style='color:%s'>%s분</div>" % (OK, _UT.fmt_num(now["exp100"])))]
        note = "혼잡 회피를 위해 출발 시간이나 경로를 바꿀 필요가 크지 않습니다."
    elif c["type"] == "structural":
        cols = [("출발 시간 변경", "<div class='yc-v' style='font-size:1.15rem'>개선 효과 제한적</div>"
                 "<div class='yc-v-sub'>출발 시각 ±60분 탐색 기준</div>"),
                ("이동 경로 변경", "<div class='yc-v' style='font-size:1.15rem'>개선 효과 제한적</div>"
                 "<div class='yc-v-sub'>탐색된 대안 경로 기준</div>")]
        note = "이번 탐색 범위에서는 혼잡 개선 기준을 충족하는 시간 또는 경로 대안을 찾지 못했습니다."
    else:                                                   # invalid: 기존 예외 처리 그대로
        sub, note = CF_ADVICE["invalid"], ""
    grid = "".join("<div><div class='yc-k'>%s</div>%s</div>" % kv for kv in cols)
    crit = cf_criteria_text(c.get("threshold_set_id", "T1")) + " " + STRUCTURAL_LABEL + " = " + STRUCTURAL_HELP + "."
    st.markdown(
        "<div class='yc-verdict %s'><div class='h'>%s %s</div><div class='n'>%s</div>%s%s"
        "<div class='yc-foot'><span>진단 유형: %s</span><span class='yc-help' title=\"%s\">판정 기준 ⓘ</span></div></div>"
        % (cls, _icon(icon), head, sub,
           ("<div class='yc-hr'></div><div class='yc-grid2'>%s</div>" % grid) if cols else "",
           ("<div class='n' style='margin-top:8px'>%s</div>" % note) if note else "",
           type_label, crit.replace('"', "'")), unsafe_allow_html=True)


# ---------------------------------------------------------------- 경로·출발 시간 대안 비교 (D-119c)
CF_CELL_TITLE = {"now": "현재 출발 (최단 경로)", "route": "경로 변경", "time": "출발 시간 변경",
                 "joint": "경로·시간 변경 (참고)"}


def _cf_status(opt):
    if opt["kind"] == "now":
        return "비교 기준", "#EEF1F5", MUTED
    if opt["kind"] == "joint":
        return "참고 선택지", "#EEF1F5", MUTED
    return ("개선 기준 충족", "#E6F2EC", OK) if opt["ok"] else ("개선 기준 미충족", "#FBF0DC", WARNC)


def _cf_cell_html(opt, base):
    label, bg, fg = _cf_status(opt)
    head = ("<div><b>%s</b></div><div style='margin-top:4px'><span class='yc-tag' style='background:%s;color:%s'>%s</span></div>"
            % (CF_CELL_TITLE[opt["kind"]], bg, fg, label))
    if opt["actual"] is None:
        return "<div class='yc-card yc-cf'>%s<div class='yc-sub' style='margin-top:10px'>%s</div></div>" % (
            head, opt["reason"] or "이번 탐색 범위에서 대안을 찾지 못했습니다")
    when = ("%s 출발 · %s" % (opt["depart"], _UT.shift_text(opt["shift_min"]))) if opt["shift_min"] else "%s 출발" % opt["depart"]
    same = opt["kind"] == "now"

    def dl(k, unit, down, up, block=False):
        if same:
            return "<div style='min-height:1.25em'></div>" if block else ""
        txt, kind = _UT.delta_text(opt[k] - base[k], unit, down, up)
        col = OK if kind == "down" else (MUTED if kind == "none" else BAD)
        if block:
            return "<div style='color:%s;font-size:0.84rem;min-height:1.25em'>%s</div>" % (col, txt)
        return "<br><span style='color:%s;font-size:0.78rem'>%s</span>" % (col, txt)
    body = ("<div class='yc-sub' style='margin-top:6px'>%s</div>"
            "<div class='yc-k' style='margin-top:10px'>혼잡도 100%% 이상 노출</div>"
            "<div class='yc-v'>%s분</div>%s"
            "<div class='yc-row' style='margin-top:6px'><span>예상 소요</span><span style='text-align:right'>%s분%s</span></div>"
            "<div class='yc-row'><span>최대 혼잡도</span><span style='text-align:right'>%s%%%s</span></div>"
            "<div class='yc-hr'></div><div class='yc-sub'>환승 %d회 · %s</div>"
            % (when, _UT.fmt_num(opt["exp100"]), dl("exp100", "분", "감소", "증가", True),
               _UT.fmt_num(opt["actual"]), dl("actual", "분", "감소", "증가"),
               _UT.fmt_num(opt["max_cong"]), dl("max_cong", "%p", "낮음", "높음"),
               opt["transfers"], _path_lines(opt["path"])))
    if not same and not opt["ok"] and opt["reason"]:
        body += "<div class='yc-sub' style='color:%s'>기준 미충족 사유: %s</div>" % (WARNC, opt["reason"])
    return "<div class='yc-card yc-cf'>%s%s</div>" % (head, body)


def render_cf_cells(c):
    """4가지 선택지를 같은 높이·같은 KPI 위치의 카드로. 혼잡도 100% 이상 노출을 가장 크게."""
    base = c["now"]
    cells = "".join(_cf_cell_html(c[k], base) for k in ("now", "route", "time", "joint"))
    st.markdown("<div class='yc-cf-grid'>%s</div>" % cells, unsafe_allow_html=True)
    st.caption("비교 기준은 추천 경로가 아니라 같은 시각의 최단 경로입니다. 경로·시간 변경은 참고 선택지입니다. "
               "자세한 판정 기준은 아래 '계산 기준 및 안내'에 있습니다.")


def route_kpi_card(title, ev, o, d_):
    """추천 경로 핵심 KPI 카드 (UI-06: 예상 소요시간 = 첫 대기 제외 메인, 예상 도착 = 첫 대기 포함)."""
    ts = _UT.time_summary(ev)
    with st.container(border=True):
        st.markdown("**%s**" % title)
        st.caption(route_summary_line(ev, o, d_))
        c = st.columns(5)
        c[0].metric(_UT.TERM_TIME, "%.0f분" % ev["actual_time_min"], help=_UT.TIME_HELP)
        if ts is not None:
            c[1].metric(_UT.TERM_ARRIVE, ts["arrive"], help=_UT.ARRIVE_HELP)
        else:                                            # 미리 계산한 예시 결과(v1): 시계 도착 값이 없다
            c[1].metric(_UT.TERM_PERCEIVED, "%.0f분" % ev["perceived_time_min"], help=_UT.PERCEIVED_HELP)
        c[2].metric(_UT.TERM_MAX, "%.0f%%" % (ev["max_congestion"] or 0))
        c[3].metric(_UT.TERM_TRANSFER, "%d회" % ev["transfer_count"])
        if ev.get("exposure_100_min") is not None:
            c[4].metric(_UT.TERM_EXP100, "%.0f분" % ev["exposure_100_min"],
                        help=_UT.exp100_help(ev.get("exposure_100_min_p90")))
        else:
            c[4].metric("혼잡 주의 구간", "%d개" % ev.get("p95_exposure_count", 0))


def _ext_card_html(kicker, big, sub, lines_html, rows, foot, kcolor):
    rows_html = "".join("<div class='yc-row' style='justify-content:flex-start'>%s</div>" % r for r in rows)
    return ("<div class='yc-card'><div class='yc-kicker' style='color:%s'>%s</div><div class='yc-big'>%s</div>"
            "<div class='yc-sub'>%s</div><div class='yc-hr'></div><div style='margin-bottom:4px'>%s</div>%s"
            "<div class='yc-hr'></div><div class='yc-sub'>%s</div></div>"
            % (kcolor, kicker, big, sub, lines_html, rows_html, foot))


CURRENT_TAG = "<span class='yc-tag' style='background:#E8F0FA;color:%s;margin-left:6px'>현재 추천</span>" % PRIMARY


def render_ext_section(plan, searched, rec, promoted: bool = False):
    """UI-08: 1~9호선 추천과 광역 포함 경로를 나란히. 상세 표·열차번호·계산 기준은 펼침 안에 그대로.
    D-128: 좌우 배치는 그대로, 지금 메인으로 고른 경로에만 '현재 추천'. 광역 경로가 메인이면 왼쪽 이름은
    '1~9호선 추천 경로' (광역 엔진의 1~9호선 최단 비교 경로와 실제로 같을 때만 '1~9호선 최단 경로')."""
    st.markdown("#### 광역철도 포함 경로와 비교")
    b = getattr(plan, "best", None)
    if plan is None or plan.status != "ok" or b is None:
        render_extension(plan, searched=searched, base_ev=rec)
        return
    ts = _UT.time_summary(rec)
    lines_rec = " → ".join(dict.fromkeys(
        line_badges(sg["line"]) for sg in rec["segments"] if sg.get("kind") == "ride"))
    lines_ext = " → ".join(dict.fromkeys(line_badges(lg.line) for lg in b.legs))
    unknown = any(lg.korail for lg in b.legs)
    if promoted:
        same = list(getattr(plan, "baseline_path", None) or []) == list(rec.get("path") or [])
        left_title = "1~9호선 최단 경로" if same else "1~9호선 추천 경로"
        left_foot, right_foot = "혼잡도 확인 가능 경로", "소요시간 중심으로 탐색한 경로"
        right_title = "광역철도 포함 경로" + CURRENT_TAG
        lcol, rcol = MUTED, PRIMARY
    else:
        left_title = "%s 추천" % MODE_OPTION_LABEL[st.session_state["q_mode"]] + CURRENT_TAG
        left_foot, right_foot = "혼잡도를 고려한 1~9호선 추천 경로", "소요시간 중심으로 탐색한 대안 경로"
        right_title = "광역철도 포함 대안"
        lcol, rcol = PRIMARY, MUTED
    left = _ext_card_html(
        left_title, "%.0f분" % rec["actual_time_min"],
        "%s 도착 기대" % (ts["arrive"] if ts else "-"), lines_rec,
        ["환승 %d회" % rec["transfer_count"],
         "<span style='color:%s'>최대 예상 혼잡도 %.0f%%</span>" % (OK if (rec["max_congestion"] or 0) < 80 else
                                                               (WARNC if (rec["max_congestion"] or 0) < 130 else BAD),
                                                               rec["max_congestion"] or 0)],
        left_foot, lcol)
    right = _ext_card_html(
        right_title, "%.0f분" % b.expected_min,
        "%s 도착 예상" % (b.train_arrive or b.expected_arrive or "-"), lines_ext,
        ["환승 %d회" % b.transfers,
         ("<span class='yc-tag yc-tag-unk'>혼잡도 미확인 구간 포함</span>" if unknown else
          "최대 예상 혼잡도 %.0f%%" % max([lg.max_congestion or 0 for lg in b.legs] or [0]))],
        right_foot, rcol)
    c1, c2 = st.columns(2)
    c1.markdown(left, unsafe_allow_html=True)
    c2.markdown(right, unsafe_allow_html=True)
    ref = getattr(plan, "reference", None)
    if ref is not None:                                  # D-119c: 공항철도 참고 경로를 펼침 밖에서도 보이게 (확정 추천 아님)
        lines_ref = " → ".join(dict.fromkeys(line_badges(lg.line) for lg in ref.legs))
        st.markdown("<div class='yc-card' style='display:flex;flex-wrap:wrap;gap:6px 18px;align-items:center'>"
                    "<span class='yc-tag' style='background:#EEF1F5;color:%s'>%s</span>"
                    "<b style='font-size:1.15rem'>%.0f분</b><span class='yc-sub' style='margin:0'>%s 도착 예상</span>"
                    "<span>%s</span><span class='yc-sub' style='margin:0'>%s</span></div>"
                    % (MUTED, _KA.REFERENCE_TITLE, ref.expected_min, ref.train_arrive or ref.expected_arrive or "-",
                       lines_ref, _KA.AR_REFERENCE), unsafe_allow_html=True)
    with st.expander("광역철도 상세 비교 및 시각표 확인"):
        render_extension(plan, searched=searched, base_ev=rec)


@st.cache_data(show_spinner=False)
def fallback_route(o: str, d: str):
    """precomputed demo case. 실시간 연산 실패 시 자연스럽게 대체."""
    for tag in ["0830"] + precomputed_tags():
        cases = load_mart("route_evaluation_mart_%s" % tag)
        if cases is None:
            continue
        sub = cases[cases["request_id"].str.startswith("%s->%s|calm" % (o, d))]
        if sub.empty:
            continue
        sub = sub.sort_values("route_rank")

        def to_ev(r):
            nodes = r["path_nodes"].split(" -> ")
            segs, cur, start, stops = [], nodes[0].split("_")[0], \
                nodes[0].split("_", 1)[1].split("@")[0], 0
            for u, v in zip(nodes, nodes[1:]):
                un = u.split("_", 1)[1].split("@")[0]
                vn = v.split("_", 1)[1].split("@")[0]
                if un == vn:
                    segs.append({"kind": "ride", "line": cur, "from": start,
                                 "to": un, "n_stops": stops, "minutes": None,
                                 "max_congestion": None, "stations": [],
                                 "direction_label": ""})
                    segs.append({"kind": "transfer", "at": un, "from_line": cur,
                                 "to_line": v.split("_")[0], "minutes": None})
                    cur, start, stops = v.split("_")[0], vn, 0
                else:
                    stops += 1
            segs.append({"kind": "ride", "line": cur, "from": start,
                         "to": nodes[-1].split("_", 1)[1].split("@")[0],
                         "n_stops": stops, "minutes": None,
                         "max_congestion": None, "stations": [],
                         "direction_label": ""})
            return {"path": nodes, "segments": segs,
                    "actual_time_min": r["actual_time_min"],
                    "perceived_time_min": r["perceived_time_min"],
                    "avg_congestion": r["avg_congestion"],
                    "max_congestion": r["max_congestion"],
                    "transfer_count": int(r["transfer_count"]),
                    "p95_exposure_count": int(r["high_congestion_exposure_count"]),
                    "event_risk_min": 0.0}

        cands = [to_ev(r) for _, r in sub.iterrows()]
        altrows = sub[sub["recommendation_policy"] == "meaningful_alternative"]
        alt = None
        if not altrows.empty:
            r = altrows.iloc[0]
            alt = to_ev(r)
            alt["time_loss_vs_fastest"] = float(r["time_loss_vs_fastest"])
            alt["comfort_gain_vs_fastest"] = float(r["max_congestion_reduction_vs_fastest"])
        return {"ok": True, "recommended": cands[0], "fastest": cands[0],
                "alternative": alt, "time_alternative": None,
                "candidates": cands, "n_origin_nodes": 1}
    return None


# --------------------------------------------------------------------------
# 페이지. 시간 분산 (v2.2 Time Shift)
# --------------------------------------------------------------------------
def _ts_inputs_to_canonical():
    """[비교하기] 클릭 시 시간 비교 입력을 공유 입력(canonical)으로 옮긴다."""
    for w in ("ts_origin", "ts_dest", "ts_date", "ts_time"):
        _w2c(w)


def _ts_reset_handoff():
    st.session_state["ts_handoff"] = None


def page_time_shift():
    """경로 추천 > 시간 바꿔 보기.

    - 경로 CTA 에서 넘어왔고, 그 경로 결과(route_query)가 지금 공유 입력과 같으며 기준 path 가 있으면
      → 자동 계산 (Counterfactual 과 같은 엔진·같은 기준 path·같은 T1 → CTA 숫자와 일치)
    - 직접 진입했거나 조건이 바뀌었으면 → 입력부 + [비교하기] (기존 계산 그대로)
    """
    from yeoyuro_v2.temporal_shift import evaluate_time_shift, shift_curve
    from yeoyuro_v2.time_dependent import parse_hhmm, bin_index_of
    from yeoyuro_v2.shift_rules import T1

    st.caption("같은 이동을 조금 일찍 또는 늦게 출발하면 혼잡 노출이 얼마나 줄어드는지 비교합니다.")
    disp = load_display_master()
    if disp is None:
        st.warning("`station_display_master.csv` 가 없습니다.")
        return
    sig = _query_sig()
    ho = st.session_state.get("ts_handoff")
    auto = bool(ho and ho.get("path") and ho.get("sig") is not None
                and ho["sig"] == sig == st.session_state.get("route_query"))

    if auto:
        o, d_, qd, hhmm = sig[0], sig[1], sig[2], sig[3]
        _c = _service_clock(qd, hhmm)                     # 운행일 기준 (D-103 R3), 화면에는 입력 그대로
        day_type, svc_hhmm, svc_qd = _c.day_type, _c.hhmm, str(_c.service_date)
        b1, b2, b3 = st.columns([3, 1, 1])
        b1.markdown("**%s → %s** · %s %s 기준 · 경로 추천 결과의 최속 경로" % (o, d_, qd, hhmm))
        b2.button("← 경로로 돌아가기", key="ts_back", width="stretch",
                  on_click=_go, args=("경로 추천", "경로"))
        b3.button("조건 바꾸기", key="ts_edit", width="stretch", on_click=_ts_reset_handoff)
        with st.spinner("시각별로 같은 경로를 다시 계산하는 중입니다..."):
            try:
                router = get_td_router(day_type, svc_qd)
                t0 = parse_hhmm(svc_hhmm)                    # 00:30 과 24:30 은 같은 1470 (엔진 해석 불변)
                ev = router.evaluator(bin_index_of(t0))
                path = list(ho["path"])
                ts = evaluate_time_shift(ev, path, t0, T1,
                                         reopt=lambda t: (router.evaluate_od(o, d_, t) or [None])[0])
                curve = pd.DataFrame(shift_curve(ev, path, t0))
            except Exception as e:  # noqa: BLE001
                st.warning("계산 중 문제가 발생했습니다: %s" % e)
                return
        _render_time_shift_result(ts, curve, "%s → %s · %s · 기준 출발 %s" % (o, d_, _path_lines(path), hhmm), ev)
        return

    if ho and ho.get("sig") is not None and ho["sig"] != sig:
        st.caption("경로 검색 이후 조건이 바뀌어 자동 비교를 하지 않았습니다. 아래에서 다시 비교해 주세요.")
    keys = sorted(disp["station_key"].tolist())
    lm = dict(zip(disp["station_key"], disp["available_lines"]))
    _seed("ts_origin", "노원" if "노원" in keys else keys[0])
    _seed("ts_dest", "양천구청" if "양천구청" in keys else keys[1])
    _seed("ts_date")
    _seed("ts_time")
    c1, c2 = st.columns(2)
    o = c1.selectbox("출발역", keys, format_func=lambda k: short_label(k, lm.get(k, "")), key="ts_origin",
                     on_change=_w2c, args=("ts_origin",))
    d_ = c2.selectbox("도착역", keys, format_func=lambda k: short_label(k, lm.get(k, "")), key="ts_dest",
                      on_change=_w2c, args=("ts_dest",))
    c3, c4 = st.columns(2)
    q_date = c3.date_input("날짜", key="ts_date", on_change=_w2c, args=("ts_date",))
    q_time = c4.time_input("기준 출발 시각", key="ts_time", on_change=_w2c, args=("ts_time",))
    if not st.button("비교하기", type="primary", key="ts_go", on_click=_ts_inputs_to_canonical):
        st.caption("[비교하기] 를 누르면 ±90분 곡선과 ±60분 안의 추천 시각을 계산합니다.")
        return
    if o is None or d_ is None:
        st.info("출발역과 도착역을 선택해 주세요.")
        return
    if o == d_:
        st.info("출발역과 도착역이 같습니다.")
        return

    _c = _service_clock(q_date, q_time)                   # 운행일 기준 (D-103 R3), 화면에는 입력 그대로
    day_type, svc_hhmm, svc_qd = _c.day_type, _c.hhmm, str(_c.service_date)
    hhmm = _c.input_hhmm
    with st.spinner("시각별로 같은 경로를 다시 계산하는 중입니다..."):
        try:
            rs = get_scorer(day_type, svc_hhmm, svc_qd)
            res = sr_module().find_route_by_station(rs, disp, o, d_, "fast")
            tde = get_td_evaluator(day_type, svc_hhmm, svc_qd)
            if not res.get("ok") or tde is None:
                st.warning("경로를 계산하지 못했습니다.")
                return
            t0 = parse_hhmm(svc_hhmm)
            from yeoyuro_v2.app_bridge import retime_result
            res = retime_result(res, lambda b: tde, t0, "fast")
            path = res["fastest"]["path"]
            ts = evaluate_time_shift(tde, path, t0, T1)
            curve = pd.DataFrame(shift_curve(tde, path, t0))
        except Exception as e:  # noqa: BLE001
            st.warning("계산 중 문제가 발생했습니다: %s" % e)
            return
    _render_time_shift_result(ts, curve, route_summary_line(res["fastest"], o, d_) + " · 기준 출발 " + hhmm, tde)


def _arrive_of(evaluator, path, depart_min):
    """같은 평가기로 같은 경로·출발 시각을 다시 평가해 예상 도착만 읽는다 (D-118 표시용, 판정에는 쓰지 않음)."""
    if evaluator is None:
        return None
    try:
        r = evaluator.evaluate(list(path), depart_min)
    except Exception:                                    # noqa: BLE001 — 표시용 보조 값
        return None
    return _UT.clock_label(r.arrive_min, depart_min)


def _render_time_shift_result(ts, curve, summary: str, evaluator=None):
    """시간 비교 결과 (KPI 5 + 곡선 + 추천 시각 표 + 판정 기준). 자동/직접 두 경로가 함께 쓴다."""
    import plotly.graph_objects as go
    base = ts["base"]
    st.caption(summary)
    m = st.columns(5)
    m[0].metric(_UT.TERM_TIME, "%.0f분" % base.actual_time_min, help=_UT.TIME_HELP)
    m[1].metric(_UT.TERM_ARRIVE, _UT.clock_label(base.arrive_min, base.depart_min),
                help=_UT.ARRIVE_HELP)
    m[2].metric(_UT.TERM_EXP100, "%.0f분" % base.exposure[100])
    m[3].metric(_UT.TERM_MAX, "%.0f%%" % base.max_congestion)
    verdict = {"time_shiftable": "시간 조정 효과 있음", "not_time_shiftable": "시간 조정 효과 작음",
               "calm": "이미 여유로운 이동"}[ts["type"]]
    m[4].metric("판정", verdict)
    st.caption(RESULT_NOTE, help=DISCLAIMER)

    fig = go.Figure()
    fig.add_bar(x=curve["depart"], y=curve["exposure_100_min"], name="혼잡도 100% 이상 노출(분)",
                marker_color=["#1F4E79" if s == 0 else "#9DB4CC" for s in curve["shift_min"]])
    fig.add_scatter(x=curve["depart"], y=curve["max_congestion"], name="최대 예상 혼잡도(%)",
                    yaxis="y2", mode="lines+markers", line=dict(color="#D9534F"))
    fig.add_scatter(x=curve["depart"], y=curve["actual_time_min"], name="예상 소요시간(분)",
                    mode="lines", line=dict(color="#6B7280", dash="dot"))
    fig.update_layout(height=360, margin=dict(l=10, r=10, t=40, b=10), dragmode=False,
                      plot_bgcolor="#FFFFFF", paper_bgcolor="#FFFFFF",
                      legend=dict(orientation="h", y=1.1, x=0),
                      xaxis=dict(title="출발 시각 (진한 막대 = 기준)", fixedrange=True),
                      yaxis=dict(title="분", rangemode="tozero", fixedrange=True),
                      yaxis2=dict(title="%", overlaying="y", side="right", rangemode="tozero",
                                  fixedrange=True, showgrid=False))
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})

    if ts["type"] == "time_shiftable":
        st.subheader("추천 출발 시각")
        st.dataframe(pd.DataFrame([{
            "순위": i + 1, "출발": x.depart, "조정": _shift_label(x.shift_min),
            "예상 도착": _arrive_of(evaluator, x.path, x.depart_min),
            "100% 이상 노출(분)": x.exposure_100_min,
            "노출 감소(분)": x.exposure_100_drop_min,
            "최대 예상 혼잡도(%)": x.max_congestion,
            "소요시간 변화(분)": x.actual_delta_min} for i, x in enumerate(ts["top"])]),
            hide_index=True, width="stretch")
        st.caption("순위는 점수가 아니라 규칙입니다: ① 출발을 덜 옮기는 쪽 ② 노출 감소가 큰 쪽 "
                   "③ 같은 폭이면 늦게 출발하는 쪽. 탐색 범위는 기준 출발 ±30·60분입니다. "
                   "예상 도착에는 첫 열차 예상 대기가 들어 있고, 소요시간 변화는 첫 대기를 뺀 값의 차이입니다.")
    elif ts["type"] == "not_time_shiftable":
        st.warning("±30·60분 어느 쪽으로 옮겨도 판정 기준(100%% 이상 노출 5분 이상 또는 절반 이상 감소, "
                   "소요시간 증가 5분 이하)을 만족하지 않습니다. 주된 이유: %s."
                   % SHIFT_REASON_KO.get(ts["binding_constraint"], ts["binding_constraint"]))
    with st.expander("판정 기준"):
        st.markdown(
            "- 후보: 기준 출발 ±30·60분, 같은 경로를 **각 구간 도착 시각** 기준으로 다시 계산\n"
            "- 성공: 100% 이상 노출이 5분 이상 **또는** 절반 이상 줄고, 소요시간 증가 5분 이하 "
            "(v2.3 사전 등록 기준 T1)\n"
            "- 기준 이동의 100% 이상 노출이 3분 미만이고 최대 예상 혼잡도가 100% 미만이면 '이미 여유로운 이동'\n"
            "- 그래프는 15분 간격 참고값이며, 판정에는 30분 간격 후보만 씁니다.\n"
            "- 실시간 정보가 아니라 과거 혼잡 패턴의 중앙값입니다.")


# --------------------------------------------------------------------------
# 페이지. 혼잡 분산 지도 (v2.4 Mobility Atlas)
# --------------------------------------------------------------------------
ATLAS_DIMS = {
    "congestion_exposure": ("구간 1회 통과당 혼잡도 100% 이상 노출시간(분)", "bad",
                            "표본 이동이 이 구간을 지날 때 예상 혼잡도 100% 이상인 시간의 평균"),
    "exposed_traversal_share": ("혼잡도 100% 이상을 겪은 통과 비율", "bad",
                                "이 구간을 지난 표본 이동 중, 이 구간에서 100% 이상을 겪은 비율"),
    "structural_share": ("혼잡 회피 어려움 비율", "bad",
                         "이 구간에서 100% 이상을 겪은 이동 중, 정해진 경로·시간 대안 범위에서 개선안이 발견되지 않은 "
                         "이동의 비율"),
    "alternative_opportunity": ("경로 변경으로 피할 수 있는 비율", "good",
                                "이 구간에서 100% 이상을 겪은 이동 중, 기준을 만족하는 우회 경로가 있는 비율"),
    "temporal_shift_benefit": ("시간 변경으로 피할 수 있는 비율", "good",
                               "이 구간에서 100% 이상을 겪은 이동 중, ±60분 출발 조정으로 피할 수 있는 비율"),
    "demand_weighted_exposure": ("승하차 수요 추정 가중 노출시간(분)", "bad",
                                 "구간 1회 통과당 노출을 승하차 기반 수요 추정 가중치로 가중한 값 (실제 출발-도착 이동량 아님)"),
}
ATLAS_BAD = ["#FDE7D7", "#F9B98F", "#F0844F", "#D9481F", "#9E2A0E"]
ATLAS_GOOD = ["#E3F0E6", "#B5D9BE", "#7CBC8E", "#3F9A5E", "#1B6B3A"]
TYPE_KO_APP = {"calm": "여유로운 이동", "time_shiftable": "시간 변경만 가능", "dual": "시간·경로 모두 가능",
               "route_shiftable": "경로 변경만 가능", "structural": STRUCTURAL_LABEL}
ATLAS_WEIGHT_KO = {"count": "출발·도착 표본 기준", "proxy": "승하차 수요 추정 가중치"}


def page_atlas():
    import plotly.graph_objects as go
    st.caption("평일 출퇴근 시간대의 혼잡이 어디에서 경로로, 시간으로 피할 수 있고 어디는 둘 다 어려운지 보여줍니다. "
               "역 쌍 620개(무작위 600 + 지정 20) × 평일 기준 출발 6개(3,720건) 표본의 집계이며, "
               "구간을 지나는 모든 승객의 값이 아닙니다.")
    atlas = load_mart("mobility_atlas_mart", "data/marts/v2")
    odm = load_mart("od_shiftability_mart", "data/marts/v2")
    bundle = load_map_bundle(ensure_map_fresh())
    if atlas is None or odm is None or bundle is None:
        st.warning("v2 mart 가 없습니다. `scripts/v2/23_build_od_shiftability.py` 와 "
                   "`scripts/v2/24_build_mobility_atlas.py` 를 먼저 실행하세요.")
        return

    c1, c2, c3 = st.columns([1.1, 1.6, 1.1])
    grp = c1.radio("시간대", ["am", "pm", "all"], horizontal=True, key="atlas_grp",
                   format_func=lambda x: {"am": "오전 피크", "pm": "오후 피크", "all": "전체"}[x])
    dim = c2.selectbox("지표", list(ATLAS_DIMS), key="atlas_dim",
                       format_func=lambda k: ATLAS_DIMS[k][0])
    weight = c3.radio("유형 비율 기준", ["count", "proxy"], horizontal=True, key="atlas_w",
                      format_func=lambda x: ATLAS_WEIGHT_KO[x],
                      help="출발·도착 표본 기준 = 표본 이동 하나를 1로 셉니다. 승하차 수요 추정 가중치 = 역별 승하차로 만든 "
                           "추정 가중치를 곱합니다 (실제 출발-도착 통행량이 아님).")

    # ---- 유형 분포
    times = {"am": ("07:30", "08:00", "08:30"), "pm": ("17:30", "18:00", "18:30")}
    sub = odm if grp == "all" else odm[odm.base_time.isin(times[grp])]
    w = sub.demand_proxy_w if weight == "proxy" else pd.Series(1.0, index=sub.index)
    # D-118 (UI-12): 분모가 다른 두 묶음을 나눠 보인다. 값 계산(분자·분모·가중)은 이전과 같다.
    hot = sub.final_shiftability_type != "calm"
    tot_hot = w[hot].sum()
    n_all, n_hot = len(sub), int(hot.sum())
    wtxt = " · 비율은 승하차 수요 추정 가중치 기준 (표본 수는 가중 전)" if weight == "proxy" else ""
    calm_p = 100 * w[~hot].sum() / w.sum()
    hot_p = 100 * w[hot].sum() / w.sum()
    # D-119: 분모가 다른 두 묶음을 서로 다른 카드·막대로 (값 계산은 D-118 과 같음)
    ga = ("<div class='yc-card'><div class='yc-title'>① 전체 선택 표본 기준</div>"
          "<div class='yc-sub'>표본 이동 %s건%s</div>"
          "<div style='display:flex;justify-content:space-between;margin:10px 0 6px'>"
          "<div><div class='yc-kicker'>%s</div><div class='yc-big' style='color:%s'>%.1f%%</div></div>"
          "<div style='text-align:right'><div class='yc-kicker'>혼잡 이동</div><div class='yc-big'>%.1f%%</div></div></div>"
          "<div class='yc-bar'><div style='width:%.2f%%;background:%s'></div><div style='width:%.2f%%;background:#D9B98C'></div></div>"
          "</div>" % (format(n_all, ","), wtxt, TYPE_KO_APP["calm"], OK, calm_p, hot_p, calm_p, OK, hot_p))
    bar_col = {"time_shiftable": PRIMARY, "dual": "#6E8DB5", "route_shiftable": "#A9B8CC", "structural": BAD}
    rows = []
    for k in ["time_shiftable", "dual", "route_shiftable", "structural"]:
        v = 100 * w[sub.final_shiftability_type == k].sum() / max(tot_hot, 1e-9) if n_hot else None
        rows.append("<div class='yc-row' style='margin-top:6px'><span>%s</span><b>%s</b></div>"
                    "<div class='yc-bar' style='height:8px'><div style='width:%.2f%%;background:%s'></div></div>"
                    % (TYPE_KO_APP[k], "%.1f%%" % v if v is not None else "해당 없음", v or 0, bar_col[k]))
    gb = ("<div class='yc-card'><div class='yc-title'>② 혼잡 이동 중 가능한 대응 방법</div>"
          "<div class='yc-sub'>위 혼잡 이동 %s건만을 분모로 계산한 구성비</div>%s</div>"
          % (format(n_hot, ","), "".join(rows)))
    k1, k2 = st.columns(2)
    k1.markdown(ga, unsafe_allow_html=True)
    k2.markdown(gb, unsafe_allow_html=True)
    st.caption("① 여유·혼잡 비율은 전체 선택 표본을 기준으로 합니다. ② 네 가지 대응 유형은 그중 혼잡 이동만을 기준으로 "
               "계산합니다. 반올림 때문에 합이 100.0%%와 조금 다를 수 있습니다. %s = %s."
               % (STRUCTURAL_LABEL, STRUCTURAL_HELP))
    st.caption("유형 판정 기준은 분석 전에 고정했습니다 (docs/v2/preregistration_v23.md, T1). "
               "'경로 변경'은 한 사람이 옮길 때 기준이며, 많은 사람이 함께 옮기는 효과는 반영하지 않습니다.")

    # ---- 지도
    a = atlas[(atlas.time_group == grp) & (atlas.atlas_dimension == dim)].copy()
    label, tone, desc = ATLAS_DIMS[dim]
    a = a[a.value.notna()]
    if dim in ("congestion_exposure", "demand_weighted_exposure", "exposed_traversal_share"):
        a = a[a.value > 0]
    a["pair"] = a.apply(lambda r: tuple(sorted([r.from_node, r.to_node])), axis=1)
    worst = a.sort_values("value", ascending=(tone == "good")).drop_duplicates("pair")
    palette = ATLAS_BAD if tone == "bad" else ATLAS_GOOD
    if dim.endswith("_share") or dim in ("alternative_opportunity", "temporal_shift_benefit"):
        edges = [0, 0.2, 0.4, 0.6, 0.8, 1.0001]
        fmt = lambda v: "%.0f%%" % (100 * v)
    else:
        q = worst.value.quantile([0, .2, .4, .6, .8]).tolist() + [worst.value.max() + 1e-9]
        edges = sorted(set(round(x, 3) for x in q))
        fmt = lambda v: "%.2f분" % v
    fig = draw_map(bundle, None, show_endpoints=False)
    vn = bundle["map_visual_nodes"]
    for i in range(len(edges) - 1):
        lo, hi = edges[i], edges[i + 1]
        part = worst[(worst.value >= lo) & (worst.value < hi)]
        if part.empty:
            continue
        xs, ys, hx, hy, ht = [], [], [], [], []
        for r in part.itertuples():
            px, py = path_to_visual_nodes([r.from_node, r.to_node], vn)
            if len(px) < 2:
                continue
            xs += px + [None]
            ys += py + [None]
            hx.append(sum(px) / len(px))
            hy.append(sum(py) / len(py))
            ht.append("<b>%s</b><br>%s: %s<br>통과 %d · 이 구간 100%% 이상 %d"
                      % (r.section, label, fmt(r.value), r.n_traversals, r.n_hot_traversals))
        col = palette[min(i, len(palette) - 1)]
        fig.add_trace(go.Scatter(x=xs, y=ys, mode="lines", hoverinfo="skip", showlegend=True,
                                 name="%s ~ %s" % (fmt(lo), fmt(min(hi, worst.value.max()))),
                                 line=dict(color=col, width=11), opacity=0.92))
        fig.add_trace(go.Scatter(x=hx, y=hy, mode="markers", marker=dict(size=14, color="rgba(0,0,0,0)"),
                                 hovertext=ht, hoverinfo="text", showlegend=False))
    # 역명은 layout image(layer="above") 라 혼잡 띠 위에 그려진다 (D-067)
    fig.update_layout(height=760, showlegend=True,
                      legend=dict(orientation="h", y=1.02, x=0, title=dict(text=label + "  ")))
    st.plotly_chart(fig, width="stretch", config=MAP_ZOOM_CONFIG, key="atlas_map")
    st.caption("%s. 양방향 중 %s 쪽 값을 칠했습니다. 비율 지표는 그 구간에서 100%% 이상을 겪은 표본이 5건 이상인 구간만 "
               "표시합니다." % (desc, "더 나쁜" if tone == "bad" else "더 낮은"))
    st.caption("색은 선택한 지표 '%s'의 크기입니다 (%s). 색 자체가 혼잡도 퍼센트를 뜻하지는 않습니다."
               % (label, "붉을수록 이 지표가 높은 구간" if tone == "bad" else "진한 초록일수록 이 비율이 높은 구간"))

    # ---- 표
    st.subheader("선택한 지표가 %s 구간 (10개)" % ("높은" if tone == "bad" else "낮은"))
    top = a.sort_values("value", ascending=(tone == "good")).head(10)
    st.dataframe(pd.DataFrame({
        "구간": top.section, label: [fmt(v) for v in top.value],
        "통과(표본)": top.n_traversals, "이 구간 100% 이상 통과": top.n_hot_traversals}),
        hide_index=True, width="stretch")
    with st.expander("지도와 지표 해석 방법"):
        st.markdown(
            "- **표본**: 역 쌍 620개(무작위 600 + 지정 20) × 평일 출발 6개 = 3,720건. 지금 선택한 시간대 표본은 "
            "%s건입니다.\n"
            "- 전체 이용객의 실제 통행량을 직접 나타내는 자료가 아닙니다.\n"
            "- 경로·시간 변경은 **한 사람이 옮길 때** 기준입니다. 많은 사람이 함께 옮겨 혼잡도 자체가 바뀌는 효과는 "
            "반영하지 않습니다.\n" % format(n_all, ",") +
            "- **종합 점수는 없습니다.** 피로도 정답 데이터가 없어 지표를 하나로 합치면 가중치를 정당화할 수 "
            "없기 때문에, 지표를 따로 보여줍니다.\n"
            "- 회피 어려움 비율(%s)은 시간 조정 창(±60분) 선택에 민감합니다. ±30분이면 커지고 ±90분이면 거의 사라집니다. "
            "숫자의 크기보다 **어느 구간에 몰려 있는가**를 보세요.\n"
            "- 승하차 수요 추정 가중치는 역별 승하차로 만든 대리 가중치이며 실제 출발-도착 통행 수요가 아닙니다."
            % STRUCTURAL_HELP)


# --------------------------------------------------------------------------
# 페이지. 이벤트 시나리오 (v2.5 Event Stress Test)
# --------------------------------------------------------------------------
EVENT_SCENARIOS = {"FW_2025": "서울세계불꽃축제 2025 (9/27 토, 17~19시 출발)",
                   "NYB_2025": "제야의 종 2025 (12/31 수, 21~23시 출발)",
                   "HW_2025": "핼러윈 2025 (10/31 금, 19~21시 출발)",
                   "CB_2025": "여의도 벚꽃 2025 (4/11 금, 12·15·18시 출발)"}
TYPE_SHORT = {"calm": "여유로운 이동", "time_shiftable": "시간 변경만", "dual": "시간·경로 모두",
              "route_shiftable": "경로 변경만", "structural": STRUCTURAL_LABEL}
EVENT_SIM_NOTE = ("이 결과는 실제 행사 당일의 차내 혼잡도 관측값이 아닙니다. 과거 행사의 승하차 기록을 바탕으로 "
                  "혼잡 증가를 가정한 시뮬레이션입니다.")


def page_event_scenario():
    import plotly.graph_objects as go
    st.caption("**가정 기반 시뮬레이션** · 평소에는 경로나 시간 조정으로 피할 수 있던 이동이, 대형 이벤트 날에는 "
               "어떻게 바뀌는지 봅니다.")
    st.warning(EVENT_SIM_NOTE)
    l1, l2 = st.columns([4, 1.3])
    l1.caption("가정: 이벤트 당일 승하차 급증(실측)을 혼잡 배수로 바꾸는 계수 λ=0.3 (관측으로 보정한 값 아님, 아래 "
               "'가정과 한계'). 근거는 **실제 승하차 데이터** 탭의 승하차 급증(전후 비교·DiD 순효과)입니다.")
    l2.button("근거 데이터 보기 →", key="evs_to_past", width="stretch",
              on_click=_go, args=("이벤트 분석", "실제 승하차 데이터"))
    df = load_mart("event_scenario_mart", "data/marts/v2")
    if df is None:
        st.warning("event_scenario_mart 가 없습니다. `scripts/v2/25_event_stress_test.py` 를 먼저 실행하세요.")
        return
    eid = st.selectbox("이벤트", list(EVENT_SCENARIOS), format_func=lambda k: EVENT_SCENARIOS[k],
                       key="evs_event")
    g = df[df.event_id == eid]
    t = g[g.treated]
    # D-118 (UI-14): 단위는 '표본 이동' (실제 이용객 수·관측 사건 수 아님). 값 계산은 이전과 같다.
    n_chg = int((t.baseline_type != t.event_shiftability_type).sum())
    n_st_ev = int((t.event_shiftability_type == "structural").sum())
    n_st_base = int((t.baseline_type == "structural").sum())
    if len(t):
        share = n_chg / len(t)
        head = ("영향 구간 통과 표본의 약 절반에서 혼잡 대응 유형이 달라졌습니다" if 0.4 <= share <= 0.6 else
                "영향 구간 통과 표본의 %.0f%%에서 혼잡 대응 유형이 달라졌습니다" % (100 * share))
        st.markdown("#### " + head)
    c = st.columns(4)
    c[0].metric("전체 분석 표본", "%d" % len(g), help="표본 이동 수 (실제 이용객 수 아님). "
                "무작위 이동 150쌍 + 이벤트 방문 이동 약 100쌍 × 출발 3개")
    c[1].metric("이벤트 영향 구간 통과 표본", "%d" % len(t), help="전체 분석 표본 중 이벤트 배수가 적용된 구간을 지나는 표본")
    c[2].metric("통과 표본 중 대응 유형이 바뀐 비율", "%.0f%%" % (100 * n_chg / len(t)) if len(t) else "-",
                help="분모 = 이벤트 영향 구간 통과 표본")
    c[3].metric("시뮬레이션에서 %s" % STRUCTURAL_LABEL, "%d" % n_st_ev,
                help="이벤트 영향 구간 통과 표본 중 (평시 %d). %s" % (n_st_base, STRUCTURAL_HELP))
    if len(t):
        comp = t.baseline_type.value_counts()
        comp_txt = " · ".join("%s %d" % (TYPE_SHORT[k], int(comp[k])) for k in
                              ["calm", "time_shiftable", "dual", "route_shiftable", "structural"] if k in comp)
        st.info("**핵심 결과** · 전체 분석 표본 %d개 중 %d개가 이벤트 영향 구간을 지나고, 그중 %d개(%.0f%%)의 대응 유형이 "
                "바뀌었습니다. 시뮬레이션에서 %s으로 분류된 표본은 %d개입니다 (평시 %d개). "
                "영향 구간 통과 표본의 평시 유형: %s."
                % (len(g), len(t), n_chg, 100 * n_chg / len(t), STRUCTURAL_LABEL, n_st_ev, n_st_base, comp_txt))
        # D-119: 시뮬레이션 뒤 대응 유형 구성 (영향 구간 통과 표본 기준, 표본 수 그대로)
        ev_cnt = t.event_shiftability_type.value_counts()
        pal = {"calm": OK, "time_shiftable": PRIMARY, "dual": "#6E8DB5", "route_shiftable": "#A9B8CC",
               "structural": BAD}
        order0 = ["calm", "time_shiftable", "dual", "route_shiftable", "structural"]
        segs = "".join("<div style='width:%.2f%%;background:%s' title='%s'></div>"
                       % (100 * ev_cnt.get(k, 0) / len(t), pal[k], TYPE_SHORT[k]) for k in order0)
        rows = "".join("<div class='yc-row'><span><span style='color:%s'>●</span> %s</span><b>%d개</b></div>"
                       % (pal[k], TYPE_SHORT[k], int(ev_cnt.get(k, 0))) for k in order0)
        st.markdown("<div class='yc-card'><div class='yc-title'>시뮬레이션 뒤 혼잡 대응 유형</div>"
                    "<div class='yc-sub'>이벤트 영향 구간 통과 표본 %d개 기준 (실제 이용객 수 아님)</div>"
                    "<div class='yc-bar' style='height:14px;margin:10px 0'>%s</div>%s</div>"
                    % (len(t), segs, rows), unsafe_allow_html=True)

    if len(t):
        order = ["calm", "time_shiftable", "dual", "route_shiftable", "structural"]
        ct = pd.crosstab(t.baseline_type, t.event_shiftability_type).reindex(
            index=order, columns=order, fill_value=0)
        fig = go.Figure(go.Heatmap(
            z=ct.values, x=[TYPE_SHORT[k] for k in order], y=[TYPE_SHORT[k] for k in order],
            colorscale="Oranges", text=ct.values, texttemplate="%{text}", showscale=False,
            hovertemplate="평시 %{y} → 이벤트 %{x}: %{z}건<extra></extra>"))
        fig.update_layout(height=360, margin=dict(l=10, r=10, t=30, b=10),
                          xaxis=dict(title="이벤트 날 유형", side="top"),
                          yaxis=dict(title="평시 유형", autorange="reversed"))
        st.subheader("유형 전이 (이벤트 구간을 지나는 이동)")
        st.plotly_chart(fig, width="stretch", config={"displayModeBar": False}, key="evs_heat")
        st.caption("대각선 밖의 칸이 이벤트 때문에 대응 방법이 바뀐 표본입니다. "
                   "예: 평시 '시간 변경만' → 이벤트 '%s' = 평소엔 조금 일찍 나서면 됐지만 이벤트 날엔 "
                   "탐색한 대안 범위에서 개선안을 찾지 못함. 모두 0인 행은 그 평시 유형의 표본이 영향 구간에 없다는 뜻입니다 "
                   "(위 '평시 유형' 참고)." % STRUCTURAL_LABEL)
        changed = t[t.baseline_type != t.event_shiftability_type]
        if len(changed):
          with st.expander("대응 방법이 바뀐 이동 사례 (최대 예상 혼잡도 상위 10)"):
            ex = changed.sort_values("event_max_congestion_l03", ascending=False).head(10)
            st.dataframe(pd.DataFrame({
                "출발": ex.origin, "도착": ex.destination, "출발 시각": ex.base_time,
                "평시": ex.baseline_type.map(TYPE_SHORT), "이벤트": ex.event_shiftability_type.map(TYPE_SHORT),
                "최대 예상 혼잡도 평시→시뮬레이션": ["%.0f%% → %.0f%%" % (a, b) for a, b in
                                         zip(ex.baseline_max_congestion, ex.event_max_congestion_l03)]}),
                hide_index=True, width="stretch")
    with st.expander("계산 방법 및 분석 한계"):
        st.markdown(
            "- 혼잡 배수 = 1 + 검증 가중치 × (승하차 급증 배율 − 1) × λ. λ=0.3 은 v1 에서 정한 값이며 관측으로 "
            "보정된 값이 아닙니다. 리포트에 λ=0.15·0.6 결과도 함께 있습니다.\n"
            "- 배수는 이벤트 역에서 출발하는 구간에만, 이벤트 시간대에만 적용합니다.\n"
            "- 판정 기준과 가설은 계산 전에 고정했습니다 (docs/v2/preregistration_v25.md).")


# --------------------------------------------------------------------------
# 페이지 2. 혼잡 조회
# --------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# D-127: 역별 혼잡도 카드·표·노선 선택지 = 그래프와 같은 값 (시간대별 예상 혼잡도 = 조사 회차 중앙값)
#   예전 카드의 '최대'는 조사 회차·시간대 칸 중 한 번 관측된 최고값(congestion_station_profile.max)이라
#   그래프(중앙값)와 어긋났다 (예: 한성대입구 4호선 하행 184.5% vs 그래프 최고 139.0%).
#   관측 최고치는 1~8호선에 한해 '조사 중 최고' 보조 줄로만 남긴다. 9호선(일반·급행)도 같은 기준으로 들어온다.
# ---------------------------------------------------------------------------
CONG_PEAK_THRESHOLD = 80.0                  # 04_build_congestion_mart.PEAK_DURATION_THRESHOLD 와 같은 값
CONG_BIN0_MIN, CONG_BIN_W = 5 * 60 + 30, 30  # time_bin_index 0 = 05:30~06:00 (03_build_stg_congestion)
CONG_AM = (7 * 60, 9 * 60 + 30)             # 03 의 is_am_peak 와 같은 범위 (시작 시각 기준)
CONG_PM = (17 * 60, 19 * 60 + 30)           # 03 의 is_pm_peak
OBS_MAX_LABEL = "조사 중 최고"
CONG_BASIS_NOTE = ("카드·표의 값은 그래프와 같은 **시간대별 예상 혼잡도**(조사 회차의 중앙값) 기준입니다. "
                   "'%s'는 조사 회차 가운데 한 번 관측된 가장 높은 값입니다 (1~8호선)." % OBS_MAX_LABEL)


def line_icon_text(line_id) -> str:
    """노선 아이콘 안 글자: 1~8호선 = 번호, 9호선 일반·급행 = 9 (구분은 옆 글자 '9호선 일반·급행'과 색으로)."""
    x = str(line_id)
    return "9" if x in ("9L", "9X") else x


def line_radio_css(key: str, lines: list) -> str:
    """D-127: 그 노선 선택 라디오(st-key-<key>) 안에서만, 선택지 순서대로 노선 색 원형 아이콘을 그린다.
    Streamlit 라디오 선택지는 평문만 받으므로 CSS ::before 로 그린다. 모양은 경로 추천 '출발 ①⑨' 아이콘(.badge)과 같게.
    선택지 i 는 (1) 그 선택지의 input value="i" 를 가진 label, (2) radiogroup 의 i+1 번째 자식 — 둘 중 하나로 찾는다."""
    sc = ".st-key-%s [data-testid='stRadioGroup']" % key
    out = ["%s [data-testid='stRadioOption'] [data-testid='stMarkdownContainer'] p::before {"
           " display:inline-block; padding:1px 8px; margin-right:6px; border-radius:10px; color:#fff;"
           " font-size:0.78rem; font-weight:600; line-height:1.45; vertical-align:1px; }" % sc]
    for i, ln in enumerate(lines):
        sel = ", ".join("%s %s [data-testid='stMarkdownContainer'] p::before" % (sc, x) for x in (
            "label[data-testid='stRadioOption']:has(input[value='%d'])" % i,
            "> :nth-child(%d) label[data-testid='stRadioOption']" % (i + 1)))
        out.append("%s { content:'%s'; background:%s; }" % (sel, line_icon_text(ln),
                                                              LINE_COLORS.get(str(ln), PRIMARY)))
    return "<style>%s</style>" % "\n".join(out)


def line_radio(lines: list, prefix: str, station: str) -> str:
    """D-127: 노선 선택 라디오 (환승역만). 선택지 앞에 노선 색 원형 아이콘.
    key 는 ASCII (역 이름 해시): 한글 key 는 Streamlit 이 CSS 클래스 이름에서 '-' 로 바꿔 역끼리 구분되지 않는다.
    역마다 key 가 달라 한 역에서 고른 노선이 다른 역으로 넘어가지 않는다. 선택 기능·값(line_id)은 그대로."""
    import hashlib
    if len(lines) <= 1:
        return lines[0]
    key = "%s_%s" % (prefix, hashlib.md5(station.encode("utf-8")).hexdigest()[:10])
    st.html(line_radio_css(key, lines))
    return st.radio("노선", lines, horizontal=True, format_func=line_label, key=key)


def station_cong_series(lookup: pd.DataFrame | None, station: str, day_type: str, line: str):
    """(역, 요일, 노선) → (시간대 index × 방향 예상 혼잡도 표, index→시간대 이름).
    그래프와 같은 값: 같은 역 이름의 여러 노드(지선 등)는 평균, 순서는 time_bin_index (자정 뒤 이름이 섞여도 바른 순서)."""
    if lookup is None:
        return None, {}
    lk = lookup[(lookup["station_name"] == station) & (lookup["day_type"] == day_type)
                & (lookup["line_id"].astype(str) == str(line))]
    if lk.empty:
        return None, {}
    piv = lk.pivot_table(index="time_bin_index", columns="direction", values="congestion_median").sort_index()
    labels = lk.drop_duplicates("time_bin_index").set_index("time_bin_index")["time_bin"].to_dict()
    return piv, labels


def cong_summary(col: pd.Series, labels: dict) -> dict:
    """한 방향의 시간대별 예상 혼잡도 → 카드·표 값. 운행 시간대(값이 있는 칸)만, 동률이면 이른 시간대."""
    v = col.dropna()
    if v.empty:
        return {}
    i = int(v.idxmax())                          # idxmax = 처음 나온 최댓값 (index 오름차순 = 이른 시간대)
    start = CONG_BIN0_MIN + v.index.to_numpy() * CONG_BIN_W
    am, pm = v[(start >= CONG_AM[0]) & (start < CONG_AM[1])], v[(start >= CONG_PM[0]) & (start < CONG_PM[1])]
    return {"max": float(v.max()), "peak_bin": labels.get(i, str(i)), "mean": float(v.mean()),
            "dur_min": int((v >= CONG_PEAK_THRESHOLD).sum()) * CONG_BIN_W,
            "am": float(am.mean()) if len(am) else float("nan"), "pm": float(pm.mean()) if len(pm) else float("nan")}


def observed_max(prof: pd.DataFrame | None, station: str, day_type: str, line: str, direction: str):
    """1~8호선 조사 회차 중 관측 최고치 (없으면 None — 9호선은 프로파일 자료가 없다)."""
    if prof is None:
        return None
    r = prof[(prof["station_name"] == station) & (prof["day_type"] == day_type)
             & (prof["line_id"].astype(str) == str(line)) & (prof["direction"] == direction)]
    return None if r.empty else float(r["max_congestion"].max())


def station_lines(lookup: pd.DataFrame | None, station: str, day_type: str) -> list:
    """그 역·요일에 예상 혼잡도가 있는 노선 (1~9호선, 9호선은 일반·급행 따로)."""
    if lookup is None:
        return []
    lk = lookup[(lookup["station_name"] == station) & (lookup["day_type"] == day_type)]
    return sorted(lk["line_id"].astype(str).unique(), key=line_sort_key)


@st.cache_data(show_spinner=False)
def cong_top_table(day_type: str) -> pd.DataFrame:
    """D-127: 최혼잡 구간 Top 표 = 역·노선·방향별 '최대 예상 혼잡도'(그래프 최고점) 순."""
    lookup = load_mart("congestion_edge_lookup")
    if lookup is None:
        return pd.DataFrame()
    lk = lookup[lookup["day_type"] == day_type].assign(line_id=lambda d: d["line_id"].astype(str))
    g = (lk.groupby(["station_name", "line_id", "direction", "time_bin_index"])["congestion_median"].mean()
         .dropna().reset_index())
    tb = {ln: d.drop_duplicates("time_bin_index").set_index("time_bin_index")["time_bin"].to_dict()
          for ln, d in lk.groupby("line_id")}           # 노선마다 시간대 이름 (9호선은 자정 뒤 이름이 다름)
    rows = []
    for (stn, ln, dr), x in g.groupby(["station_name", "line_id", "direction"]):
        smy = cong_summary(x.set_index("time_bin_index")["congestion_median"], tb.get(ln, {}))
        if smy:
            rows.append({"line_id": ln, "station_name": stn, "direction": dr, **smy})
    return pd.DataFrame(rows)


def show_station_info(station_key: str):
    """선택한 역의 혼잡 정보. 환승역은 노선을 골라 하나씩 본다.

    환승역에서 방향만으로 묶으면 서로 다른 노선의 상·하행이 한 그래프에 섞여
    (이수 4호선/7호선처럼) 어느 노선인지 알 수 없다. 노선을 먼저 고르게 한다.
    D-127: 표 값도 그래프와 같은 예상 혼잡도(중앙값) 기준, 9호선 포함, 노선 선택지에 노선 아이콘.
    """
    lookup = load_mart("congestion_edge_lookup")
    lines = station_lines(lookup, station_key, "weekday")
    if not lines:
        st.caption("해당 역의 관측 데이터가 없습니다.")
        return
    line = line_radio(lines, "info_line", station_key)

    piv, labels = station_cong_series(lookup, station_key, "weekday", line)
    if piv is None:
        st.caption("해당 역의 관측 데이터가 없습니다.")
        return
    rows = []
    for dcol in piv.columns:
        smy = cong_summary(piv[dcol], labels)
        if smy:
            rows.append({"방향": DIRECTION_KO.get(dcol, dcol), "하루 평균(%)": smy["mean"],
                         "최대 예상(%)": smy["max"], "가장 혼잡한 시간대": smy["peak_bin"],
                         "80% 이상(분)": smy["dur_min"]})
    if rows:
        st.table(round1(pd.DataFrame(rows)).reset_index(drop=True))
    chart = piv.copy()
    chart.index = [labels.get(i, str(i)) for i in chart.index]
    chart.columns = [DIRECTION_KO.get(c, c) for c in chart.columns]
    congestion_line_chart(chart, 220)


def page_congestion():
    tab_st, tab_line = st.tabs(["역별 혼잡도", "노선별 혼잡도"])
    with tab_st:
        page_congestion_station()
    with tab_line:
        page_congestion_line()


def num_table(df: pd.DataFrame):
    """숫자 열은 소수 1자리·오른쪽 정렬, 글자 열은 왼쪽 정렬로 맞춘 표 (D-119, 값은 그대로)."""
    df = df.reset_index(drop=True)
    cfg = {}
    for c in df.columns:
        if pd.api.types.is_integer_dtype(df[c]):
            cfg[c] = st.column_config.NumberColumn(c, format="%d")
        elif pd.api.types.is_float_dtype(df[c]):
            cfg[c] = st.column_config.NumberColumn(c, format="%.1f")
    st.dataframe(df, hide_index=True, width="stretch", column_config=cfg)


def page_congestion_station():
    lookup = load_mart("congestion_edge_lookup")
    prof = load_mart("congestion_station_profile")          # 관측 최고치(보조 줄)만 — 1~8호선
    if lookup is None:
        st.warning("`04_build_congestion_mart.py` 실행이 필요합니다.")
        return
    disp = load_display_master()
    keys = sorted(disp["station_key"].tolist()) if disp is not None \
        else sorted(lookup["station_name"].unique())
    labels = {}
    if disp is not None:
        lm = dict(zip(disp["station_key"], disp["available_lines"]))
        labels = {k: short_label(k, lm.get(k, "")) for k in keys}

    c1, c2 = st.columns([2, 1])
    key = c1.selectbox("역", keys, index=keys.index("서울역") if "서울역" in keys else 0,
                       format_func=lambda k: labels.get(k, k))
    day_type = c2.selectbox("요일유형", ["weekday", "saturday", "sunday"],
                            format_func=lambda x: DAY_TYPE_KO[x])

    lines = station_lines(lookup, key, day_type)
    if not lines:
        st.info("해당 조합의 관측 데이터가 없습니다.")
        return

    # 환승역은 노선을 골라 하나씩 본다. 섞으면 어느 노선의 값인지 알 수 없다.
    line = line_radio(lines, "cong_line", key)
    piv, tb = station_cong_series(lookup, key, day_type, line)
    if piv is None:
        st.info("해당 조합의 관측 데이터가 없습니다.")
        return

    # D-119: 방향별 결론(최대·가장 혼잡한 시간대·평균)을 먼저, 그래프, 상세 표 순서
    # D-127: 세 값 모두 그래프와 같은 예상 혼잡도(중앙값) 기준. 관측 최고치는 보조 줄 (1~8호선)
    smys = [(dcol, cong_summary(piv[dcol], tb)) for dcol in piv.columns]
    smys = [(dcol, m) for dcol, m in smys if m]
    cols = st.columns(max(len(smys), 1))
    detail = []
    for col, (dcol, m) in zip(cols, smys):
        mx = m["max"]
        colr = OK if mx < 80 else (WARNC if mx < 130 else BAD)
        obs = observed_max(prof, key, day_type, line, dcol)
        obs_row = ("<div class='yc-row' style='color:%s;font-size:0.82rem'><span>%s</span><span>%.1f%%</span></div>"
                   % (MUTED, OBS_MAX_LABEL, obs)) if obs is not None else ""
        col.markdown("<div class='yc-card'><div class='yc-kicker'>%s · %s 최대 예상 혼잡도</div>"
                     "<div class='yc-big' style='color:%s'>%.1f%%</div>"
                     "<div class='yc-row'><span>가장 혼잡한 시간대</span><b>%s</b></div>"
                     "<div class='yc-row'><span>하루 평균</span><span>%.1f%%</span></div>%s</div>"
                     % (line_label(line), DIRECTION_KO.get(dcol, dcol), colr, mx, m["peak_bin"], m["mean"], obs_row),
                     unsafe_allow_html=True)
        detail.append({"방향": DIRECTION_KO.get(dcol, dcol), "하루 평균(%)": m["mean"], "최대 예상(%)": mx,
                       "가장 혼잡한 시간대": m["peak_bin"], "80% 이상 지속(분)": m["dur_min"],
                       "오전피크(%)": m["am"], "오후피크(%)": m["pm"],
                       "%s(%%)" % OBS_MAX_LABEL: float("nan") if obs is None else obs})

    st.subheader("%s 시간대별 예상 혼잡도" % line_label(line))
    chart = piv.copy()
    chart.index = [tb.get(i, str(i)) for i in chart.index]
    chart.columns = [DIRECTION_KO.get(c, c) for c in chart.columns]
    congestion_line_chart(chart, 320)
    st.markdown("**상세 통계**")
    num_table(pd.DataFrame(detail))
    st.caption(CONG_BASIS_NOTE)

    st.divider()
    st.subheader("평일 최혼잡 구간 Top 10")
    top = cong_top_table("weekday")
    if not top.empty:
        top = top.sort_values(["max", "dur_min"], ascending=[False, False]).head(10).copy()
        top["호선"] = top["line_id"].map(line_label)
        top["방향"] = top["direction"].map(DIRECTION_KO).fillna(top["direction"])
        num_table(top[["호선", "station_name", "방향", "peak_bin", "mean", "max", "dur_min"]]
                  .rename(columns={"station_name": "역명", "peak_bin": "가장 혼잡한 시간대",
                                   "mean": "하루 평균(%)", "max": "최대 예상(%)",
                                   "dur_min": "80% 이상 지속(분)"}))
    st.caption("최대 예상 혼잡도(그래프 최고점) 순서입니다. 최댓값이 가장 큰 역과 붐비는 시간이 가장 긴 역은 서로 다릅니다.")


@st.cache_data(show_spinner=False)
def line_node_sequence(line: str, scope: str, start: str, end: str):
    """그래프를 걸어서 노선 계통의 **운행 순서** 노드 목록을 만든다.

    station_code 정렬은 쓸 수 없다. 성수지선이 성수(211) -> 용답(244) -> 신답(245)
    -> 용두(250) -> 신설동(246) 처럼 번호와 운행 순서가 다르기 때문이다.
    분기역은 본선/지선 노드가 나뉘어 있으므로 같은 역 안의 계통 환승도 이어준다.
    """
    ride = load_mart("route_edge_mart")
    if ride is None:
        return []
    r = ride[ride["line_id"].astype(str) == str(line)]

    def sname(n):
        return str(n).split("_", 1)[1].split("@")[0]

    def allowed(n):
        nm, has_branch = sname(n), "@" in str(n)
        if scope == "line2_main":
            return not has_branch and nm not in (SEONGSU_ONLY | SINJEONG_ONLY)
        if scope == "seongsu":
            return ("seongsu" in str(n)) or nm in SEONGSU_ONLY
        if scope == "sinjeong":
            return ("sinjeong" in str(n)) or nm in SINJEONG_ONLY
        if scope == "hanam":
            return "macheon" not in str(n) and nm not in MACHEON_ONLY
        if scope == "macheon":
            return nm not in HANAM_ONLY
        return True

    adj = {}
    for row in r.itertuples():
        a, b = row.from_node, row.to_node
        if allowed(a) and allowed(b):
            adj.setdefault(a, []).append(b)

    # 같은 역 안의 계통 환승(강동/성수/신도림/응암)도 이어준다.
    tr = load_mart("transfer_edge_mart")
    if tr is not None:
        t = tr[(tr["from_line"].astype(str) == str(line))
               & (tr["to_line"].astype(str) == str(line))]
        for row in t.itertuples():
            a, b = row.from_node, row.to_node
            if allowed(a) and allowed(b):
                adj.setdefault(a, []).append(b)
                if scope != "main" or str(line) != "6":
                    adj.setdefault(b, []).append(a)

    nodes = set(adj) | {v for vs in adj.values() for v in vs}
    starts = sorted(n for n in nodes if sname(n) == start)
    ends = {n for n in nodes if sname(n) == end}
    if not starts or not ends:
        return []
    cur = starts[0]
    seq, seen = [cur], {cur}
    while True:
        succ = [v for v in adj.get(cur, []) if v not in seen]
        if not succ:
            break
        # 순환선에서 시작하자마자 끝점으로 붙지 않도록 끝점은 마지막에 고른다.
        pick = next((v for v in succ if v not in ends), succ[0])
        seq.append(pick)
        seen.add(pick)
        cur = pick
        if cur in ends:
            break
    return seq


def page_congestion_line():
    """노선/방향/요일유형/시간대를 고르면 노선 전체 예상 혼잡도를 역 순서대로 본다."""
    lookup = load_mart("congestion_edge_lookup")
    if lookup is None:
        st.warning("`04_build_congestion_mart.py` 실행이 필요합니다.")
        return

    labels = [p["label"] for p in SERVICE_PATTERNS]
    c1, c2 = st.columns([1.2, 1])
    label = c1.selectbox("노선", labels, key="cs_line")
    pat = next(p for p in SERVICE_PATTERNS if p["label"] == label)
    dir_labels = [d[0] for d in pat["directions"]]
    dir_label = c2.selectbox("방향", dir_labels, key="cs_dir_%s" % label)
    _, direction, start, end = next(d for d in pat["directions"] if d[0] == dir_label)

    c3, c4 = st.columns([1, 1.4])
    day_type = c3.selectbox("요일유형", ["weekday", "saturday", "sunday"],
                            format_func=lambda x: DAY_TYPE_KO[x], key="cs_day")
    bins = sorted(lookup["time_bin"].dropna().unique())
    default = bins.index("08:00~08:30") if "08:00~08:30" in bins else 0
    time_bin = c4.selectbox("시간대", bins, index=default, key="cs_bin")

    seq = line_node_sequence(pat["line"], pat["scope"], start, end)
    if not seq:
        st.info("노선 순서를 만들지 못했습니다. `06_build_route_graph.py` 실행을 확인하세요.")
        return

    d = lookup[(lookup["station_uid"].isin(seq))
               & (lookup["direction"] == direction)
               & (lookup["day_type"] == day_type)
               & (lookup["time_bin"] == time_bin)].copy()
    if d.empty:
        st.info("해당 조건의 관측 데이터가 없습니다. 다른 시간대를 선택해 보세요.")
        return

    order = {n: i for i, n in enumerate(seq)}
    d["_ord"] = d["station_uid"].map(order)
    d = d.sort_values("_ord").drop_duplicates("station_uid").reset_index(drop=True)
    d["표시역명"] = d["station_name"].map(lambda x: DISPLAY_STATION_NAME.get(x, x))
    # 같은 역이 본선/지선 노드로 두 번 나오면 계통을 덧붙여 구분한다.
    dup = d["표시역명"].duplicated(keep=False)
    d.loc[dup, "표시역명"] = d.loc[dup].apply(
        lambda r: "%s(순환)" % r["표시역명"] if "eungam" in str(r["station_uid"])
        else r["표시역명"], axis=1)

    # D-119: 결론(가장 혼잡한 역·최대·평균)을 그래프보다 먼저
    top = d.loc[d["congestion_median"].idxmax()]
    st.markdown("<div class='yc-cond'><b style='color:%s'>%s</b> · %s · %s %s</div>"
                % (TEXT, label, dir_label, DAY_TYPE_KO[day_type], time_bin), unsafe_allow_html=True)
    c = st.columns(4)
    c[0].metric("가장 혼잡한 역", top["표시역명"])
    c[1].metric("최대 예상 혼잡도", "%.1f%%" % top["congestion_median"])
    c[2].metric("구간 평균", "%.1f%%" % d["congestion_median"].mean())
    c[3].metric("분석 역 수", "%d개" % len(d))

    import plotly.graph_objects as go
    color = LINE_COLORS.get(pat["line"], PRIMARY)
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=list(range(len(d))), y=d["congestion_median"], mode="lines+markers",
        line=dict(color=color, width=2.6), marker=dict(size=7, color=color),
        customdata=np.stack([d["표시역명"], [label] * len(d), [dir_label] * len(d),
                             [DAY_TYPE_KO[day_type]] * len(d),
                             [time_bin] * len(d)], axis=-1),
        hovertemplate=("<b>%{customdata[0]}</b><br>%{customdata[1]} · %{customdata[2]}"
                       "<br>%{customdata[3]} %{customdata[4]}"
                       "<br>예상 혼잡도 %{y:.1f}%<extra></extra>"),
        showlegend=False))
    for y, cl, t in ((80, "#9CA3AF", "체감 가중 시작 80%"),
                     (100, WARN, "정원 100%"), (130, DANGER, "혼잡 주의 130%")):
        if d["congestion_median"].max() >= y * 0.75:
            fig.add_hline(y=y, line_dash="dot", line_color=cl, opacity=0.55,
                          annotation_text=t, annotation_position="top left",
                          annotation_font_size=10)
    ytop = _cong_axis_max(d["congestion_median"].max(), head=1.15)   # 최고점 이름표 자리
    _cong_bands(fig, ytop)
    imax = int(d.reset_index(drop=True)["congestion_median"].idxmax())
    fig.add_trace(go.Scatter(x=[imax], y=[top["congestion_median"]], mode="markers+text",
                             marker=dict(size=13, color=BAD, line=dict(color="#FFFFFF", width=2)),
                             text=["%s %.1f%%" % (top["표시역명"], top["congestion_median"])],
                             textposition="top center", textfont=dict(color=BAD, size=12),
                             hoverinfo="skip", showlegend=False))
    fig.update_layout(
        height=440, margin=dict(l=8, r=8, t=8, b=8),
        plot_bgcolor="#FFFFFF", paper_bgcolor="#FFFFFF", dragmode=False,
        xaxis=dict(fixedrange=True, tickangle=-60, gridcolor="#F3F4F6",
                   tickmode="array", tickvals=list(range(len(d))),
                   ticktext=d["표시역명"].tolist()),
        yaxis=dict(fixedrange=True, title="예상 혼잡도(%)",
                   gridcolor="#EEF0F2", range=[0, ytop]))
    st.plotly_chart(fig, width="stretch",
                    config={"displayModeBar": False, "scrollZoom": False})

    st.caption("혼잡도 100% = 정원만큼 탄 상태 (1\\~8호선은 열차 1칸 160명 기준, 9호선은 열차 1칸 약 154명 기준). "
               "과거 자료의 중앙값이며 실시간 값이 아닙니다.")
    with st.expander("역별 상세 혼잡도 보기"):
        v = d[["표시역명", "congestion_median", "congestion_p90", "n_snapshots"]].copy()
        v.insert(0, "순서", range(1, len(v) + 1))
        num_table(v.rename(columns={"표시역명": "역명", "congestion_median": "예상 혼잡도(%)",
                                    "congestion_p90": "상위10%(%)", "n_snapshots": "관측 스냅샷"}))


def page_event():
    st.caption("**실제 승하차 데이터** · 지난 이벤트 날의 실제 승하차 기록(관측)으로 본 이벤트 효과입니다 "
               "(사후 분석, 실시간 알림 아님). 승하차 인원은 실측이고, 전후 비교·DiD 순효과는 그 기록으로 계산한 추정치입니다.")
    l1, l2 = st.columns([4, 1.3])
    l1.caption("이 효과(승하차 급증)가 **혼잡 변화 시뮬레이션** 탭의 혼잡 배수 가정의 근거입니다.")
    l2.button("이 기록으로 만든 시뮬레이션 →", key="evp_to_scn", width="stretch",
              on_click=_go, args=("이벤트 분석", "혼잡 변화 시뮬레이션"))
    did = load_mart("event_did_mart")
    spike = load_mart("event_spike_mart")
    if did is None and spike is None:
        st.warning("`05_build_event_spike_mart.py` 실행이 필요합니다.")
        return

    if did is not None:
        peak = (did.sort_values("spike_ratio", ascending=False)
                .groupby(["event_id", "event_name", "station_name"], as_index=False).first())
        st.subheader("이벤트 유형별 순효과")
        st.caption("`spike_ratio` 는 대조군 없는 전후 비교입니다. 그날 도시 전체가 붐볐다면 "
                   "배율이 부풀려집니다. 대조군을 둔 이중차분(DiD)으로 순효과를 분리했습니다.")
        g = (peak.groupby("event_type")
             .agg(건수=("event_id", "size"), 전후비교=("spike_ratio", "median"),
                  DiD순효과=("did_ratio_normalized", "median"),
                  절대증가=("did_absolute_lift", "median")))
        g.index = [EVENT_TYPE_KO.get(x, x) for x in g.index]
        g.index.name = "이벤트 유형"
        g = g.rename(columns={"전후비교": "전후비교(배)", "DiD순효과": "DiD 순효과(배)",
                              "절대증가": "절대증가(명)"})
        st.table(round1(g))
        st.caption("숫자가 작아진 것이 정확해진 것입니다. 비율만 보면 왜곡되므로 "
                   "절대 증가 인원을 함께 봅니다.")

        st.subheader("이벤트별 상세")
        det = peak.nlargest(15, "spike_ratio").sort_values("date")[
            ["event_name", "station_name", "date", "spike_ratio", "control_ratio",
             "did_ratio_normalized", "did_absolute_lift", "parallel_trend_ok"]].copy()
        det["event_name"] = det["event_name"].map(ko_event_name)
        det["parallel_trend_ok"] = det["parallel_trend_ok"].map(
            {True: "충족", False: "위반"}).fillna("판정불가")
        st.table(round1(det.rename(
            columns={"event_name": "이벤트", "station_name": "역", "date": "날짜",
                     "spike_ratio": "전후비교(배)", "control_ratio": "대조군(배)",
                     "did_ratio_normalized": "DiD 순효과(배)",
                     "did_absolute_lift": "절대증가(명)",
                     "parallel_trend_ok": "평행추세"})).reset_index(drop=True))
        n_bad = int((did["parallel_trend_ok"] == False).sum())
        st.caption("평행추세 위반 %d행. 위반 이벤트는 DiD 가정이 깨진 것이므로 "
                   "효과 추정을 신뢰하지 않습니다." % n_bad)

    if spike is not None:
        nb = spike[(spike["event_type"] == "new_year_bell")
                   & (spike["station_name"] == "종각")]
        if not nb.empty:
            st.subheader("일 총량으로는 보이지 않는 이벤트 — 제야의 종")
            cmp = nb.groupby(["event_id", "scope"])["spike_ratio"].max().unstack("scope")
            cmp.columns = [{"daily": "일 총량(배)",
                            "peak_hours": "야간 시간대(배)"}.get(c, c) for c in cmp.columns]
            # NYB_2022 같은 내부 id 대신 연도 표기로 바꾼다.
            cmp.index = ["%s 제야의 종" % str(x).split("_")[-1] for x in cmp.index]
            cmp.index.name = "이벤트"
            st.table(round1(cmp))
            st.caption("일 총량은 1.0배(효과 없음)인데 야간만 보면 4~12배입니다. "
                       "일 총량 피처로 쓰면 이벤트가 사라집니다.")


# --------------------------------------------------------------------------
# 페이지 5. 프로젝트 소개 및 검증 리포트
# --------------------------------------------------------------------------
@st.cache_data(show_spinner=False)
def graph_scope(stamp: float = 0.0) -> dict:
    """현재 앱이 실제로 쓰는 경로 그래프의 범위 (프로젝트 페이지 표기를 하드코딩하지 않기 위해)."""
    ride = load_mart("route_edge_mart")
    te = load_mart("transfer_edge_mart")
    disp = load_display_master()
    out = {"nodes": None, "ride": None, "transfer": None, "stations": None, "lines": []}
    if ride is not None:
        out["nodes"] = len(set(ride["from_node"]) | set(ride["to_node"]))
        out["ride"] = len(ride)
        out["lines"] = sorted(ride["line_id"].astype(str).unique(), key=line_sort_key)
    if te is not None:
        out["transfer"] = len(te)
    if disp is not None:
        out["stations"] = len(disp)
    return out


# ---------------------------------------------------------------- 프로젝트 소개·검증 (D-119b 정보 구조)
#   ① 소개·차별점 ② 혼잡도 기반 연구 성과(1~8호선 v2.3 + 9호선 v2.6 별도) ③ 광역철도 확장(시범) — 연구 통계와 분리
#   ④ 시스템 구조 ⑤ 공통 엔지니어링 검증 ⑥ 데이터 출처·한계 ⑦ GitHub·문서. 아래 탭은 상세 자료.
#   숫자: 연구 수치는 커밋된 mart 에서 계산(HL), 그 밖의 수치는 판정 기록(docs/v2/*_verdict.md·v2_results.md)에 적힌 값만.
GITHUB_URL = "https://github.com/FlightChamp/yeoyuro-seoul"
# docs/v2/v2_results.md H3 (G1 수정 뒤): 혼잡 회피 어려움 노출의 상위 10구간 비중 87.5% (무작위 순열 평균 23.8%, p < 0.001)
H3_TOP10_SHARE, H3_PERM_MEAN = 87.5, 23.8
# docs/v2/d116_verdict.md: 53 광역 확장 평가(3-B 켬 계산기, cand v4, 작업자 8개 동시), plan 1회 p95 — 같은 PC 연달아 1회 측정
P95_V1, P95_FAST = 2.364, 1.672
# 자동 테스트 수 = 이 패치(D-119b)를 적용한 뒤 사용자 PC 전체 pytest 결과 (패치 스크립트의 기대값과 같은 값)
TEST_COUNT, TEST_AT = 716, "D-130"


def _sec(title, sub=""):
    st.markdown("<div style='margin:22px 0 6px'><div class='yc-title' style='font-size:1.15rem'>%s</div>%s</div>"
                % (title, "<div class='yc-sub'>%s</div>" % sub if sub else ""), unsafe_allow_html=True)


def _kcard(k, v, sub, color=None):
    return ("<div class='yc-card'><div class='yc-kicker'>%s</div><div class='yc-big'%s>%s</div>"
            "<div class='yc-sub'>%s</div></div>" % (k, " style='color:%s'" % color if color else "", v, sub))


def render_project_intro():
    st.markdown("<div class='yc-card'><div class='yc-title' style='font-size:1.3rem'>여유로 서울 v2</div>"
                "<div style='font-weight:700;margin-top:4px'>덜 붐비는 길과 시간을 찾는 데이터 기반 지하철 의사결정 지원 서비스</div>"
                "<div class='yc-sub'>시간에 따라 달라지는 지하철 혼잡도를 분석해 이동 경로와 출발 시각을 함께 추천합니다.</div>"
                "</div>", unsafe_allow_html=True)
    diffs = [("시간 진행형 판정", "각 구간에 실제로 도착하는 시각의 혼잡도로 경로를 다시 평가"),
             ("경로 + 출발 시각", "가장 빠른 길이 아니라 덜 붐비는 길과 시간을 함께 비교"),
             ("사전 등록 검증", "판정 규칙을 분석 전에 고정하고, 결과를 본 뒤에는 바꾸지 않음")]
    cols = st.columns(3)
    for col, (a, b) in zip(cols, diffs):
        col.markdown("<div class='yc-card'><div class='yc-title' style='font-size:0.98rem;color:%s'>%s</div>"
                     "<div class='yc-sub'>%s</div></div>" % (PRIMARY, a, b), unsafe_allow_html=True)


def render_v2_results():
    """② 혼잡도 기반 연구 성과. 숫자는 커밋된 mart 에서 계산 — 리포트·테스트와 같은 정의 (D-084)."""
    from yeoyuro_v2 import headline as HL
    v23 = HL.v23_summary(load_mart("od_shiftability_mart", "data/marts/v2"))
    v26 = HL.v26_summary(load_mart("line9_shiftability_mart", "data/marts/v2"))
    _sec("핵심 연구 성과 — 혼잡도 기반 판정",
         "출퇴근 혼잡을 경로나 출발 시각을 바꿔 피할 수 있을까? · 1~8호선 v2.3 (광역철도 구간은 포함하지 않음)")
    if v23 is None:
        st.info("v2.3 결과 데이터(od_shiftability_mart)가 없습니다.")
        return
    cols = st.columns(3)
    cols[0].markdown(_kcard("분석 표본", "%s건" % format(v23["n_units"], ","),
                            "역 쌍 %d개 × 평일 출퇴근 출발 6개" % v23["n_od"]), unsafe_allow_html=True)
    cols[1].markdown(_kcard("혼잡 이동", "%s건" % format(v23["n_hot"], ","), "정원 100% 이상 구간을 지나는 이동"),
                     unsafe_allow_html=True)
    cols[2].markdown(_kcard("혼잡 집중도", "%.1f%%" % H3_TOP10_SHARE,
                            "%s 노출 중 상위 10구간 비중 (무작위 %.1f%%)" % (STRUCTURAL_LABEL, H3_PERM_MEAN)),
                     unsafe_allow_html=True)
    with st.container(border=True):
        c = st.columns(3)
        c[0].metric("출발 시각을 바꿀 대안 있음", "%.1f%%" % v23["time_alternative"],
                    help="혼잡 이동 중 ±60분 안에서 출발 시각을 옮기면 혼잡도 100%% 이상 노출이 기준만큼 줄어드는 비율 "
                         "(시간 조정 %.1f%% + 경로·시간 모두 %.1f%%). 혼잡 감소율이 아닙니다."
                         % (v23["shares"]["time_shiftable"], v23["shares"]["dual"]))
        c[1].metric("경로만 바꿔서 해결", "%.1f%%" % v23["shares"]["route_shiftable"])
        c[2].metric(STRUCTURAL_LABEL, "%.1f%%" % v23["shares"]["structural"],
                    help="경로만 또는 출발 시각만(±60분) 바꿔서는 노출을 기준만큼 줄이지 못하는 이동")
        sh = v23["shares"]
        pal = {"time_shiftable": PRIMARY, "dual": "#6E8DB5", "route_shiftable": "#A9B8CC", "structural": BAD}
        segs = "".join("<div style='width:%.2f%%;background:%s'></div>" % (sh[k], pal[k]) for k in pal)
        legend = " &nbsp; ".join("<span style='color:%s'>●</span> %s %.1f%%" % (pal[k], TYPE_KO_APP[k], sh[k]) for k in pal)
        st.markdown("<div class='yc-bar' style='height:12px;margin:4px 0 8px'>%s</div><div class='yc-sub'>혼잡 이동 %s건의 "
                    "대응 유형 구성 · %s</div>" % (segs, format(v23["n_hot"], ","), legend), unsafe_allow_html=True)
    st.caption("판정 기준은 분석 전에 커밋한 사전 등록(T1)입니다. 근거·재현 방법: `docs/v2/v2_results.md` · 화면 숫자는 저장소에 "
               "커밋된 결과 데이터에서 직접 계산하며, 같은 숫자를 자동 테스트(tests/test_headline_numbers.py)가 확인합니다.")
    with st.expander("9호선 포함 연구 (v2.6, 별도 표본) · 가장 피하기 어려운 혼잡이 몰린 곳"):
        st.dataframe(HL.comparison_table(v23, v26), hide_index=True, width="stretch")
        st.markdown("""
| 표본 | 가장 피하기 어려운 혼잡이 몰린 곳 |
|---|---|
| 1\\~8호선 | **7호선 상봉 → 건대입구 남행** (혼잡 회피 어려움 이동의 노출 상위 7개 구간이 모두 이 회랑) |
| 9호선 포함 | **9호선 급행 동작 ↔ 노량진 ↔ 여의도, 고속터미널 ↔ 신논현** (양방향). 7호선 회랑은 2순위 |
""")
        st.info("**읽을 때 주의**  \n"
                "· 1\\~8호선 결과와 9호선 포함 결과는 **표본이 달라 직접 비교하지 않습니다** "
                "(9호선 포함 표본은 9호선 역을 출발·도착으로 넣은 별도 표본).  \n"
                "· 비율은 무작위로 고른 역 쌍 기준이며 서울 전체 이동량 비율이 아닙니다.  \n"
                "· 9호선 혼잡도 100%%는 1칸 약 154명 기준(1\\~8호선 160명)입니다.  \n"
                "· '%s'은 경로와 출발 시각을 함께 바꾸면 풀리는 경우가 있습니다." % STRUCTURAL_LABEL)


LINE_AVAILABLE, LINE_NOT_YET = "이용 가능", "준비 중"                                  # D-122
LINE_NOT_YET_SUB = "이 배포에서는 아직 켜지지 않았습니다"
# 경로 탐색 방식: 다섯 노선 모두 계획 운행 시각표의 개별 열차로 계산한다 (공항철도 = 2025-12-29 계획 시각표).
LINE_METHOD = {g: "운행 시각표 기반 경로 탐색" for g in ("1", "GJ", "GC", "SB", "AR")}


def render_ext_achievements():
    """③ 광역철도 확장(시범) — 혼잡도 연구 통계와 분리. 공개 범위는 정책 파일(config/data_release.toml)에서 읽는다."""
    _sec("광역철도 확장 (시범) — 소요시간 기준 경로 탐색",
         "혼잡도 연구 통계와 별도 · 광역철도 구간은 혼잡도 자료가 없어 소요시간과 계획 시각표로 안내")
    # D-122 (사용자 문구): 노선별 '이용 가능' + 경로 탐색 방식. 표시는 이 배포에서 실제로 켜진 노선(k3b_on)을 따른다 —
    #   켜지지 않은 노선에 '이용 가능'을 붙이지 않는다 (정책·Secrets 가 꺼 두면 '준비 중').
    chip = ("<div style='display:flex;align-items:center;gap:8px;padding:7px 0;border-bottom:1px solid %s'>"
            "<span style='display:inline-block;width:28px;height:6px;border-radius:3px;background:%%s'></span>"
            "<b style='min-width:150px'>%%s</b><span class='yc-tag' style='background:%%s;color:%%s'>%%s</span>"
            "<span class='yc-sub' style='margin:0'>%%s</span></div>" % BORDER)
    try:
        on = frozenset(k3b_on())
    except Exception:                                    # noqa: BLE001 — 모르면 켜지지 않은 것으로
        on = frozenset()
    rows = [chip % (LINE_COLORS["1"], "코레일 1호선 (서울 구간)", "#E6F2EC", OK, LINE_AVAILABLE,
                    "서울 구간 26개 역 · " + LINE_METHOD["1"])]
    for g, name in (("GJ", "경의중앙선"), ("GC", "경춘선"), ("SB", "수인분당선"), ("AR", "공항철도")):
        if g in on:
            rows.append(chip % (LINE_COLORS[g], name, "#E6F2EC", OK, LINE_AVAILABLE, LINE_METHOD[g]))
        else:
            rows.append(chip % (LINE_COLORS[g], name, "#F1F3F6", MUTED, LINE_NOT_YET, LINE_NOT_YET_SUB))
    c1, c2 = st.columns([1.15, 1])
    c1.markdown("<div class='yc-card'><div class='yc-title'>지원 노선과 공개 범위</div>"
                "<div class='yc-sub'>1~9호선 추천 경로와 별도로, 광역철도를 포함한 더 빠른 경로를 열차번호 단위로 "
                "확인합니다.</div><div style='margin-top:8px'>%s</div></div>" % "".join(rows), unsafe_allow_html=True)
    w_fast = 100 * P95_FAST / P95_V1
    bars = ("<div class='yc-row'><span>개선 전 (Yen v1)</span><b>%.3f초</b></div>"
            "<div class='yc-bar' style='height:12px'><div style='width:100%%;background:#A9B8CC'></div></div>"
            "<div class='yc-row' style='margin-top:8px'><span>개선 후 (Yen fast)</span><b>%.3f초</b></div>"
            "<div class='yc-bar' style='height:12px'><div style='width:%.1f%%;background:%s'></div></div>"
            % (P95_V1, P95_FAST, w_fast, PRIMARY))
    c2.markdown("<div class='yc-card'><div class='yc-kicker'>성능 최적화 · 경로 1회 계산 p95</div>"
                "<div class='yc-big'>%.3f초 → %.3f초 <span style='font-size:1rem;color:%s'>약 %.0f%% 단축</span></div>"
                "<div style='margin-top:10px'>%s</div><div class='yc-sub' style='margin-top:8px'>광역 확장 엔진 평가 환경"
                "(D-116b: 3-B 포함 계산기, 작업자 8개 동시, 같은 PC 1회 측정)의 값입니다. 계산 결과는 개선 전과 같음을 "
                "확인했습니다.</div></div>" % (P95_V1, P95_FAST, OK, 100 * (1 - P95_FAST / P95_V1), bars),
                unsafe_allow_html=True)
    items = [("열차번호 단위 연결 검증", "추천 경로를 계획 시각표의 실제 열차로 이어 탈 수 있는지 확인하고, 이어지지 않으면 "
              "확정 추천에서 뺌"),
             ("후보 탐색 개선 (V4)", "후보 경로 탐색 방식을 개선하고 사전 등록 기준 G0~G5 를 모두 통과해 채택 (D-111b)"),
             ("공개 범위 관리 (fail-closed)", "이용 허락이 확인된 노선만 공개 앱에서 계산, 확인되지 않으면 끈 채로 동작 "
              "(D-107·D-112)")]
    chk = "".join("<div style='margin:6px 0'><span style='color:%s'>✔</span> <b>%s</b><div class='yc-sub' "
                  "style='margin-left:18px'>%s</div></div>" % (OK, a, b) for a, b in items)
    st.markdown("<div class='yc-card'><div class='yc-title'>광역 확장 검증</div>%s<div class='yc-hr'></div>"
                "<div class='yc-sub'>혼잡도 자료가 확인되지 않은 광역철도 구간은 소요시간 중심의 경로 탐색을 제공합니다. "
                "해당 구간은 혼잡도 기반 회피 연구 통계에 포함하지 않습니다.</div></div>" % chk, unsafe_allow_html=True)


def render_project_engineering():
    """④ 시스템 구조 · ⑤ 공통 엔지니어링 검증 (두 엔진 공통) · ⑥ 데이터 출처·한계 · ⑦ GitHub."""
    _sec("시스템 구조와 공통 엔지니어링 검증")
    box = ("<div style='border:1px solid %s;border-radius:10px;padding:10px;text-align:center;background:%s'>"
           "<div style='font-weight:750'>%%s</div><div class='yc-sub'>%%s</div></div>" % (BORDER, BASE_BG))
    arrow = "<div style='text-align:center;color:%s;font-size:1.1rem'>↓</div>" % SECONDARY
    arch = ("<div class='yc-card'><div class='yc-title'>시스템 구조</div>"
            "<div style='display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:10px'>%s%s</div>%s"
            "<div style='display:grid;grid-template-columns:1fr 1fr;gap:10px'>%s%s</div>%s"
            "<div style='display:grid;grid-template-columns:1fr 1fr;gap:10px'>%s%s</div>%s"
            "<div style='margin:0 18%%'>%s</div></div>"
            % (box % ("혼잡도·승하차 데이터", "과거 패턴·통계 (공공데이터)"),
               box % ("노선·운행 시각표", "철도 네트워크 그래프"), arrow,
               box % ("1~9호선 경로 엔진", "시간 진행형 혼잡 판정"),
               box % ("광역 확장 엔진 (시범)", "열차번호 연결 · V4 · Yen fast"), arrow,
               box % ("경로·시간 추천", "혼잡 회피 의사결정"), box % ("연구 및 검증", "사전 등록 · 재현성 · 강건성"),
               arrow, box % ("Streamlit 웹서비스", "공개 범위는 데이터 이용 정책으로 제한")))
    checks = [("시간축 정확성 (G1)", "첫 승차 대기를 도착 시각에 반영하는 수정 — 1~9호선·광역 두 엔진 모두 (D-117b)"),
              ("사전 등록 기반 검증", "판정 규칙을 분석 전에 커밋하고, 결과를 본 뒤 바꾸지 않음 (새 규칙은 새 결정 번호)"),
              ("재현성·강건성", "보류(holdout) 표본, 출발 조정 폭 민감도(±30·±60·±90분), 무작위 순열 검정"),
              ("자동 테스트·회귀 검증", "자동 테스트 %d개 통과 (%s 적용 시점) · 화면 기준값으로 엔진 결과 불변 확인"
               % (TEST_COUNT, TEST_AT)),
              ("데이터 정합성·거버넌스", "원자료 결함 처리 기록, 공개 보류 자료는 공개 저장소·이력에 넣지 않음")]
    chk = "".join("<div style='margin:6px 0'><span style='color:%s'>✔</span> <b>%s</b><div class='yc-sub' "
                  "style='margin-left:18px'>%s</div></div>" % (OK, a, b) for a, b in checks)
    c1, c2 = st.columns([1.1, 1])
    c1.markdown(arch, unsafe_allow_html=True)
    c2.markdown("<div class='yc-card'><div class='yc-title'>공통 엔지니어링 검증</div>%s</div>" % chk,
                unsafe_allow_html=True)
    _sec("데이터 출처와 한계")
    st.markdown("<div class='yc-card'><div class='yc-sub' style='margin:0;line-height:1.8'>"
                "· 혼잡도: 1~8호선 서울교통공사 지하철혼잡도정보(공공데이터포털, 분기 자료), 9호선 2024~2026년 역별 시간별 "
                "혼잡도 자료 — 과거 패턴 기반 예상치이며 실시간 열차 위치·혼잡도가 아닙니다.<br>"
                "· 혼잡도 100%% = 정원만큼 탄 상태 (1~8호선 1칸 160명, 9호선 1칸 약 154명).<br>"
                "· 연구 비율은 무작위로 고른 역 쌍 기준이며 서울 전체 이동량 비율이 아닙니다. 경로·시간 변경은 한 사람이 옮길 때 "
                "기준입니다.<br>"
                "· 광역철도 구간은 혼잡도 미확인으로 표시하고 혼잡도 기반 연구 통계에 넣지 않습니다.</div>"
                "<div style='margin-top:10px'><a href='%s' target='_blank'>GitHub · 소스코드와 연구 문서 ↗</a></div></div>"
                % GITHUB_URL, unsafe_allow_html=True)
    st.write("")
    st.markdown("##### 상세 자료")


def page_project():
    render_project_intro()
    render_v2_results()
    render_ext_achievements()
    render_project_engineering()
    tabs = st.tabs(["프로젝트 개요", "데이터", "방법론", "검증 결과", "한계"])
    gs = graph_scope(ensure_map_fresh())
    has9 = any(x.startswith("9") for x in gs["lines"])
    line_txt = "1~9호선 (9호선 일반·급행)" if has9 else "1~8호선"

    with tabs[0]:
        st.markdown("#### 서울 지하철 %s 혼잡도 기반 쾌적 경로 추천 · v2" % line_txt.split(" ")[0])
        st.dataframe(pd.DataFrame([
            ["버전", "v2 (시간 진행형 경로 판정 · Counterfactual · 혼잡 분산 지도 · 이벤트 시나리오)"],
            ["지원 노선", line_txt + " · 광역철도 확장(시범)은 소요시간 기준 별도 기능"],
            ["경로 그래프", "%s 노드 · 승차 엣지 %s + 환승 엣지 %s · 역 %s곳"
             % (gs["nodes"], gs["ride"], gs["transfer"], gs["stations"])],
            ["Time-dependent 적용", "적용 — 각 구간에 실제로 도착하는 시각의 30분 bin 혼잡도·배차로 다시 판정 "
                                     "(step policy). v1 은 출발 시각 bin 을 경로 전체에 고정"],
            ["경로/시간 대안 판정", "v2.3 사전 등록 기준 T1 (100% 이상 노출 5분 이상 또는 절반 이상 감소)"],
            ["혼잡도 의미", "과거 패턴 기반 기대값 (정원 대비 승차 인원, 100% = 1칸 160명) · 실시간 정보 아님"],
        ], columns=["항목", "현재 앱"]), hide_index=True, width="stretch")
        st.caption("그래프 수치는 앱 데이터 폴더(route_edge_mart · transfer_edge_mart · station_display_master)에서 "
                   "실행 시 직접 셉니다. v2 결과 요약은 docs/v2/v2_results.md 에 정리합니다.")
        c = st.columns(3)
        for col, (a, b, d) in zip(c, [("승하차 원본", "797,946행", "48개월"),
                                      ("혼잡도 셀", "715,065", "11 스냅샷"),
                                      ("검증 이벤트", "87건", "DiD 순효과")]):
            col.metric(a, b, d, delta_color="off")
        st.caption("위 세 수치는 v1 데이터 구축 단계(서울교통공사 1~8호선 자료) 기준입니다.")
        st.markdown("""
##### 핵심 발견 (v1)
v2 결과(경로·출발 시각으로 혼잡을 피할 수 있는지)는 위 **핵심 연구 성과**에 있습니다.

| # | 발견 |
|---|---|
| 1 | 쾌적 대안은 일부 OD 에서만 나타난다 (v1 평가: 08:30 3/13, 18:00 2/13). 저녁의 병목은 혼잡 감소폭 단일 조건 |
| 2 | 이벤트는 대안의 개수가 아니라 구성을 바꾼다 (불꽃축제일 18:00 은 선호 모드별로 결과가 갈린다) |
| 3 | LightGBM 이 groupby 평균 baseline 을 이기지 못했고, 사전 등록한 조건대로 baseline 채택 |
| 4 | 전후 비교는 이벤트 효과를 과대추정한다 (불꽃축제 3.674 → DiD 3.403) |
""")

    with tabs[2]:
        st.markdown("""
##### 경로 점수
경로 추천을 **시간 · 혼잡 · 환승 피로 · 이벤트 위험 · 착석 가능성** 을 함께 고려하는
multi-objective scoring 문제로 재정의했습니다. 혼잡도(%)와 시간(분)은 단위가 달라
그대로 더할 수 없으므로 모든 비용을 **체감 이동시간(분)** 으로 환산했습니다.
""")
        st.code("perceived_time = travel_time × (1 + 0.5 × max(0, 혼잡도 − 80) / 100)")
        st.markdown("""
##### 사용자 UI 와 내부 그래프의 분리
여유로 서울 은 사용자에게 **역 단위 입력**을 제공하지만, 내부 그래프와 혼잡도 계산은
**호선별 station_uid 단위**로 유지합니다. 환승역에서 어떤 노선을 처음 탈지는 사용자가
고정하지 않는 한 알고리즘이 후보로 비교하며, **최초 승차 노선 선택은 환승으로
계산하지 않습니다.**

##### v2 방법
| 기능 | 방법 |
|---|---|
| 시간 진행형 판정 | 각 구간 진입 시각의 30분 bin 혼잡도·배차 간격으로 경로를 다시 평가 (step policy) |
| 혼잡 진단 카드 | 지금 / 경로 변경 / 시간 조정(±60분) / 둘 다 — v2.3 사전 등록 기준 T1 과 같은 classify() |
| 출발 시간 비교 | 같은 경로를 ±30·60분 옮겨 재평가, 판정은 T1. 곡선은 15분 간격 참고값 |
| 혼잡 분산 지도 | OD 620쌍(무작위 600 + 지정 20) × 6시각 표본의 구간별 집계, 종합 점수 없음 |
| 이벤트 시나리오 | 승하차 급증(실측) → 혼잡 배수 가정(λ=0.3), 사전 등록(preregistration_v25) |
""")

    with tabs[1]:
        sv = load_mart("schema_validation", "reports/data_quality")
        cc = load_mart("cross_check", "reports/data_quality")
        if sv is None:
            st.info("`11_validate_schemas.py` 실행이 필요합니다.")
        else:
            c = st.columns(2)
            c[0].metric("테이블 스키마", "PASS %d / FAIL %d"
                        % (int((sv.status == "PASS").sum()), int((sv.status == "FAIL").sum())))
            if cc is not None:
                c[1].metric("교차 검증", "PASS %d / FAIL %d"
                            % (int((cc.status == "PASS").sum()),
                               int((cc.status == "FAIL").sum())))
            st.dataframe(sv, width="stretch", hide_index=True)
            if cc is not None:
                st.dataframe(cc, width="stretch", hide_index=True)
            st.caption("리포트는 읽지 않으면 아무 일도 일어나지 않습니다. "
                       "pandera 스키마 검증은 깨지면 파이프라인이 멈추는 테스트입니다.")

    with tabs[2]:                       # 방법론 (계속) — 탭 컨테이너는 여러 번 들어갈 수 있다
        st.markdown("##### 혼잡도 모델")
        st.warning("**사전에 정한 통과 조건**: LightGBM 이 `역×방향×요일×시간대 평균` "
                   "baseline 을 valid 에서 이기지 못하면 모델을 폐기하고 baseline 을 "
                   "사용한다. → **판정: baseline 채택**")
        for name, sub, cap in [("baseline_ladder", "reports/model",
                                "L1→L2 에서 MAE 11.1→2.4. 혼잡도를 결정하는 것은 '어느 역인가'입니다."),
                               ("ablation_study", "reports/model",
                                "B→C 가 48개월 승하차 데이터를 쓰는 이유입니다. R² 0.450 → 0.734."),
                               ("shap_summary_model2", "reports/model",
                                "폐기한 Model-1 이 아니라 미관측 역 보간에 쓰는 Model-2 를 설명합니다."),
                               ("error_analysis_by_line", "reports/model", "")]:
            df = load_mart(name, sub)
            if df is not None:
                st.subheader(name)
                st.dataframe(df, width="stretch", hide_index=True)
                if cap:
                    st.caption(cap)
        st.error("**혼잡도가 높을수록 부정확합니다.** ~30% 구간 MAE 1.474 → 130%+ 구간 9.227. "
                 "그래서 고혼잡 경고는 절대값이 아니라 **상대 순위(상위 5% 초과)** 로 제공합니다.")

        st.subheader("평가 체계")
        st.dataframe(pd.DataFrame([
            ["데이터 품질", "스키마 검증", "pandera + 교차검증"],
            ["이벤트 효과", "인과 효과 추정", "DiD + 평행추세 검증, absolute_lift"],
            ["혼잡도 예측", "회귀 + 불균형 분류", "Baseline ladder, Skill Score, PR-AUC, Ablation, SHAP"],
            ["경로 추천", "다목적 최적화", "3축 Pareto, Stretch Factor, directed-edge Jaccard"],
            ["경로·시간 대안 (v2)", "사전 등록 판정", "T1 기준 classify(), 강건성 검증"],
            ["착석 가능성", "검증 불가", "정답 데이터 없음 — 한계로 명시"],
        ], columns=["레이어", "문제 유형", "표준 지표"]), width="stretch", hide_index=True)

    with tabs[3]:
        st.markdown("##### v1 경로 추천 평가")
        st.caption("1~8호선, 미리 계산한 대표 OD 기준입니다.")
        tags = precomputed_tags()
        if not tags:
            st.info("`10_evaluate_routes.py` 실행이 필요합니다.")
        else:
            tag = st.selectbox("평가 조건", tags)
            cases = load_mart("route_evaluation_mart_%s" % tag)
            summ = load_mart("route_evaluation_summary_%s" % tag)
            if summ is not None:
                calm = summ[summ["preference_mode"] == "calm"]
                c = st.columns(4)
                c[0].metric("OD쌍", len(calm))
                c[1].metric("유의미한 대안", int(calm["has_meaningful_alternative"].sum()))
                c[2].metric("Pareto front 평균", "%.2f" % calm["n_pareto_routes_3d"].mean())
                c[3].metric("제약 위반", int((cases["constraint_violation"] != "").sum())
                            if cases is not None else 0)
                png = REPORTS / "route" / ("pareto_front_scatter_%s.png" % tag)
                if png.exists():
                    st.image(str(png), width="stretch")
                st.markdown("""
목적함수는 셋이며 모두 작을수록 좋습니다: `actual_time` · `max_congestion` ·
**`transfer_penalty`**. 2축만 쓰면 *31분/122%/환승 0회* 직통이
*30분/120%/환승 2회* 에 지배당해 사라집니다. **Pareto 는 후보 보존 장치이지
최종 순위가 아닙니다.**
""")
                show = calm.copy()
                show["OD"] = (show["origin"].str.split("_").str[1] + " → "
                              + show["destination"].str.split("_").str[1])
                st.dataframe(show[["OD", "n_candidate_routes", "n_pareto_routes_3d",
                                   "best_max_congestion_reduction",
                                   "avg_jaccard_similarity_top3",
                                   "has_meaningful_alternative"]],
                             width="stretch", hide_index=True)
                st.caption("`Pareto front = 1` 인 OD 는 trade-off 자체가 존재하지 않습니다. "
                           "임의 임계값이 아니라 수학적으로 대안이 없음을 보입니다.")

    with tabs[4]:
        st.subheader("데이터가 없어서 못 하는 것")
        st.dataframe(pd.DataFrame([
            ["실시간 혼잡도 예측", "실시간 위치·재차 데이터 없음", "과거 패턴 기반 예상 혼잡도"],
            ["객차별 혼잡도 예측", "객차 단위 재차 데이터 없음", "환승 동선상 유리한 호차/문"],
            ["착석 확률", "좌석 점유 데이터 없음", "착석 가능성 proxy 점수"],
            ["이벤트 당일 실제 혼잡도", "혼잡도가 분기 평균 패턴", "이벤트성 spike 기반 위험 보정"],
            ["신분당선·경의중앙선 등 우회", "1~9호선 외 운영 노선 자료 미포함", "1~9호선 내 대안 경로"],
        ], columns=["못 하는 것", "사유", "대신 제공하는 것"]), width="stretch", hide_index=True)

        st.subheader("알려진 약점")
        st.markdown("""
1. **고혼잡 구간에서 오차가 6배** — 고혼잡 경고는 절대값이 아니라 상대 순위로 제공합니다.
2. **`label_high` 기준 불일치** — 미관측 역은 전역 p95 로 대체되어 분류 지표에 편향이 있습니다.
3. **Pareto front 는 K개 후보 안에서의 front** — Yen's K-shortest 집합에 한정됩니다.
4. **출발 시각의 time_bin 을 경로 전체에 고정** — 시간 전진을 반영하지 않았습니다. (v2 에서 해결)
5. **확인됨 (v2)**: 혼잡도 = 정원 대비 승차 인원 비율, 100% = 1칸 160명.
   **미해결**: 스냅샷 날짜의 의미, 8호선 오차 원인.
""")
        for name, rel in [("평가 전략", "docs/evaluation_strategy.md"),
                          ("모델 카드", "docs/model_card_congestion.md")]:
            p = ROOT / rel
            if p.exists():
                with st.expander("%s 전문" % name):
                    st.markdown(p.read_text(encoding="utf-8-sig"))


# --------------------------------------------------------------------------
# 페이지. 노선도 편집 (개발용, 주소에 ?edit=1 일 때만 메뉴에 보임)
# --------------------------------------------------------------------------
@st.cache_resource(show_spinner=False)
def _map_checker():
    """scripts/v2/29_check_map_workbook.py 를 모듈로 불러온다 (검증 + 1~9호선 경로 그래프 기준 가져오기)."""
    import importlib.util
    import sys as _sys
    if str(ROOT) not in _sys.path:
        _sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location("chk29_app", ROOT / "scripts" / "v2" / "29_check_map_workbook.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _map_editor_view():
    import plotly.graph_objects as go
    from datetime import datetime as _dt
    from yeoyuro_v2.map_workbook import diff as _diff
    stt = st.session_state.setdefault("map_editor", {"mtime": None, "n": 0})
    mt = MAP_WORKBOOK.stat().st_mtime
    if stt["mtime"] != mt:
        chk = _map_checker()
        with st.spinner("저장된 엑셀을 읽어 다시 그리는 중…"):
            res = chk.check(MAP_WORKBOOK)
        if res.get("preview_ok", True) and (chk.CHECK_ROOT / "data" / "master" / "map_visual_nodes.csv").exists():
            bundle = {n: pd.read_csv(chk.CHECK_ROOT / "data" / "master" / f"{n}.csv") for n in
                      ("map_visual_nodes", "map_line_segments", "map_transfer_links", "map_click_areas", "map_labels")}
        else:
            bundle = stt.get("bundle")
        stt.update(changes=_diff(stt.get("snap"), res["snap"]) if stt.get("snap") else None,
                   snap=res["snap"], res=res, bundle=bundle, mtime=mt, n=stt["n"] + 1,
                   saved=_dt.fromtimestamp(mt).strftime("%H:%M:%S"), checked=_dt.now().strftime("%H:%M:%S"))
    res, bundle = stt["res"], stt["bundle"]
    ok = res["ok"] and not res["clash"]
    st.markdown(f"**{'✅ 통과' if ok else ('⚠️ 통과 (겹침 있음)' if res['ok'] else '❌ 확인 필요')}** · "
                f"그림 #{stt['n']} · 엑셀 저장 {stt['saved']} · 확인 {_dt.now():%H:%M:%S} (2초마다 자동 확인)")
    if stt.get("changes"):
        st.info("**이번 저장에서 고친 칸**\n\n" + "\n".join("- " + c for c in stt["changes"][:30]))
    elif stt.get("changes") == []:
        st.warning("저장은 감지했지만 좌표 관련 칸은 바뀌지 않았습니다 (다른 칸을 고쳤거나 같은 값으로 저장).")
    if res["clash"]:
        st.warning("다른 역끼리 같은 좌표: " + " / ".join(f"({x}, {y}) {', '.join(ks)}" for x, y, ks in res["clash"]))
    if not res.get("preview_ok", True):
        st.error("엑셀 내용을 노선도로 바꾸는 단계에서 오류가 났습니다:\n\n" + res.get("stderr", "")[-800:])
    if bundle is None:
        return
    fig = draw_map(bundle, None, show_endpoints=False)
    vn = bundle["map_visual_nodes"]
    fig.add_trace(go.Scatter(x=vn.x_px, y=vn.y_px, mode="markers", marker=dict(size=14, color="rgba(0,0,0,0)"),
                             hovertext=[f"{r.visual_node_id}  ({r.x_px:.0f}, {r.y_px:.0f})" for r in vn.itertuples()],
                             hoverinfo="text", showlegend=False))
    fig.update_layout(height=880, uirevision="map_editor", dragmode="pan")
    st.plotly_chart(fig, width="stretch", key="map_editor_chart",
                    config={"scrollZoom": True, "displayModeBar": True})


def page_map_editor():
    st.title("노선도 편집")
    st.caption("엑셀 기본 파일을 직접 읽어 앱 노선도로 그립니다. 엑셀에서 고치고 Ctrl+S 하면 2초 안에 바뀝니다. "
               "마우스 휠 = 확대, 드래그 = 이동, 점에 마우스를 올리면 노드 이름과 좌표가 보입니다.")
    st.code(str(MAP_WORKBOOK), language=None)
    if not MAP_WORKBOOK.exists():
        st.error("기본 좌표 파일이 없습니다.")
        return
    if hasattr(st, "fragment"):
        st.fragment(run_every=2)(_map_editor_view)()
    else:
        st.button("다시 그리기")
        _map_editor_view()


# --------------------------------------------------------------------------
PAGE_CAPTION = {"경로 추천": "",                       # D-119a: 사용자 요청으로 뺌
                "혼잡 탐색": "역·노선별 시간대별 예상 혼잡도와 전체 철도망의 혼잡 회피 가능성을 확인할 수 있습니다.",
                "이벤트 분석": "과거 이벤트 날의 실제 승하차 기록과, 그 기록을 근거로 만든 가정 기반 혼잡 변화 시뮬레이션을 봅니다.",
                "프로젝트 소개·검증": "데이터·방법론·검증 결과·한계 (면접관·심사위원·개발자용)."}

VIEW_FN = {("경로 추천", "경로"): "page_route",
           ("경로 추천", "출발 시간 비교"): "page_time_shift",
           ("혼잡 탐색", "역·노선별"): "page_congestion",
           ("혼잡 탐색", "네트워크 지도"): "page_atlas",
           ("이벤트 분석", "혼잡 변화 시뮬레이션"): "page_event_scenario",
           ("이벤트 분석", "실제 승하차 데이터"): "page_event",
           ("프로젝트 소개·검증", None): "page_project",
           ("노선도 편집", None): "page_map_editor"}


def _apply_legacy_menu():
    """예전 menu 값(이전 세션·테스트·북마크)을 새 (페이지, subview)로 옮긴다. 한 번 옮기면 지운다."""
    old = st.session_state.get("menu")
    if old in LEGACY_MENU:
        page, view = LEGACY_MENU[old]
        st.session_state["nav_page"] = page
        if view and page in VIEW_KEY:
            st.session_state[VIEW_KEY[page]] = view
    st.session_state["menu"] = None


def main():
    _apply_legacy_menu()
    edit = st.query_params.get("edit") == "1"
    page = st.session_state.get("nav_page")
    if page in PAGE_ALIAS:                                # D-118: 예전 메뉴 이름
        page = st.session_state["nav_page"] = PAGE_ALIAS[page]
    if page not in NAV and not (page == "노선도 편집" and edit):
        page = st.session_state["nav_page"] = PAGES[0]

    st.sidebar.title("🚇 여유로 서울")
    st.sidebar.caption(SIDEBAR_TAGLINE)
    st.sidebar.write("")
    for m in PAGES + (["노선도 편집"] if edit else []):
        st.sidebar.button(m, width="stretch", key="nav_%s" % m, icon=NAV_ICON.get(m),
                          type="primary" if page == m else "secondary",
                          on_click=_go, args=(m,))
    st.sidebar.divider()
    st.sidebar.caption(SIDEBAR_NOTE, help=DISCLAIMER)
    st.sidebar.caption("Yeoyuro Seoul v2")
    if _preview_groups():                                # D-120: 비공개 검토 배포에서만 보임
        st.sidebar.caption(PREVIEW_NOTE)
    if _force_degrade():
        # 점검용 강제 대체가 켜진 채 앱을 쓰는 실수를 막는다 (D-077). 평소에는 표시되지 않는다.
        st.sidebar.warning("🔧 점검 모드: 강제 대체 켜짐 (`YEOYURO_FORCE_DEGRADE=%s`). "
                           "끄려면 터미널에서 `Remove-Item Env:YEOYURO_FORCE_DEGRADE` 후 앱을 다시 실행하세요."
                           % _force_degrade())

    if page == "노선도 편집":
        page_map_editor()
        return
    st.title(page)
    view = None
    if NAV[page]:
        vk = VIEW_KEY[page]
        if st.session_state.get(vk) in VIEW_ALIAS:         # D-118: 예전 subview 이름
            st.session_state[vk] = VIEW_ALIAS[st.session_state[vk]]
        if st.session_state.get(vk) not in NAV[page]:
            st.session_state[vk] = NAV[page][0]
        view = st.segmented_control("보기", NAV[page], key=vk, required=True,
                                    label_visibility="collapsed", on_change=_sync_widgets_from_canonical)
        view = view if view in NAV[page] else NAV[page][0]
    if (page != "경로 추천" or view == "경로") and PAGE_CAPTION.get(page):
        st.caption(PAGE_CAPTION[page])
    globals()[VIEW_FN[(page, view)]]()


try:
    main()
finally:
    _MG.record(ROOT)          # D-113: 이번 실행에서 불러온 저장소 모듈의 파일 시각을 적어 둔다
