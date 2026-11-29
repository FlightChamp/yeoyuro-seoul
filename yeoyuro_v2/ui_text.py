"""
yeoyuro_v2/ui_text.py — 화면 문구·표시값 도우미 (UI Polish 묶음 A, D-118)
=========================================================================

엔진 결과를 **읽기만** 해서 화면에 보일 문구·숫자를 만든다. 계산 값은 바꾸지 않는다.
Streamlit 에 의존하지 않으므로 pytest 로 검증한다.

시간 정의 (사용자 결정, 2026-11-29)
- 예상 소요시간      = 엔진 actual_time_min. 첫 열차 대기 제외, 환승 도보·환승 대기 포함 (R4, 추천 비용과 같은 값)
- 첫 열차 예상 대기  = 엔진 clock_wait_min. G1 에서 시각에만 더한 첫 승차 대기 (기대값)
- 예상 도착 시각     = 엔진 arrive_min (첫 열차 대기 포함 시계 도착)
- 대기 포함 총 소요  = arrive_min − depart_min (원값끼리 뺀다. 반올림한 화면 숫자로 역산하지 않음)
- 혼잡 반영 환산시간 = 엔진 perceived_time_min (경로 비교용 지표, 실제 걸리는 시간 아님)
"""
from __future__ import annotations

# ---------------------------------------------------------------- 용어 (UI-16) — 화면 표시용. 내부 변수명은 그대로.
TERM_TIME = "예상 소요시간"
TERM_ARRIVE = "예상 도착"
TERM_MAX = "최대 예상 혼잡도"
TERM_TRANSFER = "환승"
TERM_EXP100 = "혼잡도 100% 이상 노출"
TERM_PERCEIVED = "혼잡 반영 환산시간"
TERM_FIRST_WAIT = "첫 열차 예상 대기"
TERM_TOTAL = "대기 포함 총 예상 소요"

# 사용자 확정 문구 (2026-11-29)
TIME_HELP = ("예상 소요시간은 첫 열차 대기를 제외하며, 환승 이동 및 환승 대기시간은 포함합니다. "
             "예상 도착 시각에는 첫 열차의 예상 대기시간도 반영됩니다.")
ARRIVE_HELP = ("출발 시각 + 첫 열차 예상 대기 + 예상 소요시간. 과거 배차·운행 패턴으로 계산한 예상 시각이며, "
               "실제 열차 위치를 반영한 실시간 시각이 아닙니다.")
PERCEIVED_HELP = ("열차 안에 있는 시간에 예상 혼잡도 80% 초과분만큼 가중치를 곱하고, 환승 도보·환승 대기 부담을 더한 "
                  "경로 비교용 지표입니다. 실제 걸리는 시간과 다를 수 있습니다.")
EXP100_HELP = ("열차 안에 있는 시간 중 예상 혼잡도 100%% 이상 구간을 지나는 시간. "
               "과거 패턴의 중앙값 기준이며, 붐비는 날(p90) 기준으로는 %.0f분.")
EXPECTED_VS_TIMETABLE = ("1~9호선 결과는 과거 배차 패턴의 **기대값**으로 계산하고, 광역철도 포함 경로의 '시각표 확인 도착'은 "
                         "**계획 시각표의 개별 열차**를 이어 타 계산합니다. 두 방식의 도착 시각은 같은 의미의 값이 아니므로 "
                         "직접 빼서 비교하지 않습니다.")


def _round_min(minute: float) -> int:
    return int(round(float(minute)))


def clock_label(minute: float, depart_min: float | None = None) -> str:
    """운행일 기준 분 → 'HH:MM'. 24시를 넘겨 날짜가 바뀌면 ' (다음 날)'.

    depart_min 도 운행일 기준 분이다 (00:30 입력 = 전날 운행일의 24:30 = 1470, D-103).
    날짜 바뀜은 '분 // 1440' 이 출발보다 커졌는지로만 본다 → 00:30 출발·01:00 도착은 같은 날.
    """
    m = _round_min(minute)
    s = f"{(m // 60) % 24:02d}:{m % 60:02d}"
    if depart_min is not None and m // 1440 > _round_min(depart_min) // 1440:
        s += " (다음 날)"
    return s


def time_summary(ev: dict) -> dict | None:
    """경로 카드 시간 값. 시간 진행형 결과(arrive_min·depart_min 있음)가 아니면 None (미리 계산한 예시 결과 등)."""
    if ev.get("arrive_min") is None or ev.get("depart_min") is None:
        return None
    dep, arr = float(ev["depart_min"]), float(ev["arrive_min"])
    wait = float(ev.get("clock_wait_min") or 0.0)
    return {"actual": float(ev["actual_time_min"]), "first_wait": wait, "total": arr - dep,
            "arrive": clock_label(arr, dep), "perceived": float(ev["perceived_time_min"])}


def time_detail_line(ts: dict) -> str:
    """KPI 아래 보조 한 줄. 첫 대기가 0 이면 (G1 끔 등) 대기 항목은 쓰지 않는다."""
    parts = []
    if ts["first_wait"] > 0:
        parts.append("%s 약 %.0f분" % (TERM_FIRST_WAIT, ts["first_wait"]))
        parts.append("%s 약 %.0f분" % (TERM_TOTAL, ts["total"]))
    parts.append("%s %.0f분" % (TERM_PERCEIVED, ts["perceived"]))
    return " · ".join(parts)


# ---------------------------------------------------------------- 노선도 범례 (UI-04)
K3B_NAMES = {"GJ": "경의중앙선", "GC": "경춘선", "SB": "수인분당선", "AR": "공항철도"}
K3B_ORDER = ("GJ", "GC", "SB", "AR")
LINE1_KORAIL = "코레일 1호선(서울 안 구간)"
MAP_HOWTO = "역을 직접 검색하거나, 노선도에서 역을 눌러 출발역·도착역으로 선택할 수 있습니다."
LEGEND_SOLID = "실선: 현재 검색에 포함되는 노선"
LEGEND_ENDPOINTS = "초록 원 = 출발역 · 빨간 원 = 도착역"


def _reason_kind(mode: str, code: str | None) -> str:
    """끈 이유 코드(data_release) → 사용자 설명 묶음. 코드 자체는 화면에 내보내지 않는다."""
    if code == "policy":
        return "공개 앱에서 자료 이용 허락이 확인되지 않아 비활성화"
    if mode == "local" and code in (None, "local_missing"):
        return "이 환경에 시각표 자료가 없어 계산하지 않음"
    return "시각표 자료를 불러오거나 검증하지 못해 계산하지 않음"


def _join(gs) -> str:
    return "·".join(K3B_NAMES[g] for g in K3B_ORDER if g in gs)


def map_legend(ext_on: bool, groups, reasons: dict | None = None, mode: str = "local") -> dict:
    """노선도 아래 범례. groups = 실제로 켜진 3-B 노선 집합(앱 k3b_on()), reasons = {노선: 끈 이유 코드}.

    회색 점선의 이유를 둘로 나눈다: (1) 확장을 꺼서 검색에 포함되지 않음 (2) 켰지만 이 환경에서 자료를 쓸 수 없음.
    반환: {"solid": 문구, "dotted": [문구...], "hint": 문구 또는 "", "endpoints": 문구, "howto": 문구}
    """
    on3b = frozenset(groups or ()) & frozenset(K3B_ORDER)
    off3b = [g for g in K3B_ORDER if g not in on3b]
    reasons = reasons or {}
    by_kind: dict[str, list] = {}
    for g in off3b:
        by_kind.setdefault(_reason_kind(mode, reasons.get(g)), []).append(g)
    unavailable = ["%s — %s" % (_join(gs), kind) for kind, gs in by_kind.items()]
    if not ext_on:
        dotted = ["회색 점선: 광역철도 비교가 꺼져 있어 검색에 포함되지 않는 구간 (%s%s)"
                  % (LINE1_KORAIL, "·" + _join(K3B_ORDER))]
        can = LINE1_KORAIL + ("·" + _join(on3b) if on3b else "")
        hint = "'광역철도 경로도 함께 비교'를 켜면 %s을 함께 검색합니다." % can
        if unavailable:
            hint += " 켜도 계산하지 않는 노선: " + " / ".join(unavailable) + "."
        solid = LEGEND_SOLID + " (1~9호선)"
    else:
        solid = LEGEND_SOLID + " (1~9호선 · %s%s)" % (LINE1_KORAIL, "·" + _join(on3b) if on3b else "")
        dotted = ["회색 점선: " + u for u in unavailable]
        hint = ""
    return {"solid": solid, "dotted": dotted, "hint": hint, "endpoints": LEGEND_ENDPOINTS, "howto": MAP_HOWTO}


# ---------------------------------------------------------------- 대표 예시 (UI-03, D-119)
# 버튼을 누르면 입력값만 채우고 실제 엔진으로 검색한다 (결과를 적어 두지 않음).
# 기대 판정은 tests/test_d119.py 가 같은 날짜 규칙으로 엔진을 직접 돌려 확인한다.
EXAMPLES = [
    {"key": "ex_time", "icon": ":material/schedule:", "title": "출발 시간 조정", "desc": "출근길 혼잡을 출발 시각으로 피하기",
     "o": "신림", "d": "강남", "hhmm": "08:15", "mode": "calm", "ext": False, "expect": "time"},
    {"key": "ex_route", "icon": ":material/alt_route:", "title": "경로 변경", "desc": "덜 붐비는 다른 경로 찾기",
     "o": "서울역", "d": "강남", "hhmm": "08:00", "mode": "calm", "ext": False, "expect": "route"},
    {"key": "ex_ext", "icon": ":material/train:", "title": "광역철도 비교", "desc": "코레일 1호선을 포함한 이동 대안",
     "o": "신도림", "d": "석계", "hhmm": "08:00", "mode": "calm", "ext": True, "expect": "ext"},
]


def example_date(today, is_holiday, event_ranges=()):
    """대표 예시 날짜: 오늘 다음 날부터 첫 평일 중 공휴일·이벤트 영향 기간(YYYY-MM-DD 문자열 쌍)이 아닌 날."""
    import datetime as _dt
    d = today
    for _ in range(60):
        d = d + _dt.timedelta(days=1)
        s = d.isoformat()
        if d.weekday() < 5 and not is_holiday(d) and not any(a <= s <= b for a, b in event_ranges):
            return d
    return d
