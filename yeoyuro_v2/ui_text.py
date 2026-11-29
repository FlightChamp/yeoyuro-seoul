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

# 사용자 확정 문구 (D-121, 2026-11-29 — KPI 도움말 통일)
TIME_HELP = ("첫 열차 대기시간을 제외한 예상 이동시간입니다. 환승 이동 및 대기시간은 포함되며, "
             "예상 도착 시각에는 첫 열차 대기시간도 반영됩니다.")
ARRIVE_HELP = ("출발 시각에 첫 열차 예상 대기시간과 예상 소요시간을 더한 시각입니다. 과거 배차 및 운행 패턴을 기반으로 "
               "계산하며, 실시간 운행 상황은 반영하지 않습니다.")
PERCEIVED_HELP = ("열차 안에 있는 시간에 예상 혼잡도 80% 초과분만큼 가중치를 곱하고, 환승 도보·환승 대기 부담을 더한 "
                  "경로 비교용 지표입니다. 실제 걸리는 시간과 다를 수 있습니다.")
EXP100_HELP_BASE = ("전체 열차 탑승시간 중 예상 혼잡도가 100% 이상인 구간을 지나는 시간입니다. "
                    "과거 혼잡도의 중앙값을 기준으로 계산")
EXP100_HELP_P90 = "하며, 혼잡도가 높은 경우에는 약 %.0f분으로 예상됩니다."


def exp100_help(p90) -> str:
    """D-121: '혼잡도 100% 이상 노출' 도움말. p90 = 엔진이 낸 붐비는 날(p90) 노출 분 (그대로 표시, 고정값 없음).
    값이 없거나 숫자가 아니면(결측·미확인) p90 문장을 빼고 기본 문장만."""
    try:
        v = float(p90)
    except (TypeError, ValueError):
        v = float("nan")
    if v != v or v < 0:                                  # NaN·음수 = 결측
        return EXP100_HELP_BASE + "합니다."
    return EXP100_HELP_BASE + EXP100_HELP_P90 % v
EXPECTED_VS_TIMETABLE = ("1~9호선 결과는 과거 배차 패턴의 **기대값**으로 계산하고, 광역철도 포함 경로의 '시각표 기준 도착'은 "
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


# ---------------------------------------------------------------- 노선도 범례 (UI-04 → D-119b 사용자 시안)
K3B_NAMES = {"GJ": "경의중앙선", "GC": "경춘선", "SB": "수인분당선", "AR": "공항철도"}
K3B_ORDER = ("GJ", "GC", "SB", "AR")
LINE1_KORAIL = "코레일 1호선(서울 구간)"
LEGEND_SOLID = "검색 가능 노선"
LEGEND_DOTTED = "검색 제외 노선"


def _reason_kind(mode: str, code: str | None) -> str:
    """끈 이유 코드(data_release) → 짧은 사용자 설명. 코드 자체는 화면에 내보내지 않는다."""
    if code == "policy":
        return "이용 허락 확인 전 공개 보류"
    if mode == "local" and code in (None, "local_missing"):
        return "이 환경에 시각표 자료 없음"
    return "시각표 자료를 불러오거나 검증하지 못함"


def _join(gs) -> str:
    return " · ".join(K3B_NAMES[g] for g in K3B_ORDER if g in gs)


def map_legend(ext_on: bool, groups, reasons: dict | None = None, mode: str = "local",
               toggle_label: str = "광역철도 노선 포함") -> dict:
    """노선도 아래 범례 (사용자 시안: 선 견본 한 줄 + ⓘ 안내 + 확장 대상).

    groups = 실제로 켜진 3-B 노선(앱 k3b_on()), reasons = {노선: 끈 이유 코드}.
    회색 점선이 화면에 없으면(켬 + 전 노선 계산) show=False — 범례를 그리지 않는다.
    반환: {"show", "hint", "targets", "excluded": [문구...]}
    """
    on3b = frozenset(groups or ()) & frozenset(K3B_ORDER)
    off3b = [g for g in K3B_ORDER if g not in on3b]
    reasons = reasons or {}
    by_kind: dict[str, list] = {}
    for g in off3b:
        by_kind.setdefault(_reason_kind(mode, reasons.get(g)), []).append(g)
    excluded = ["%s (%s)" % (_join(gs), kind) for kind, gs in by_kind.items()]
    if not ext_on:
        targets = "확장 대상: " + " · ".join([LINE1_KORAIL] + ([_join(on3b)] if on3b else []))
        return {"show": True, "hint": "'%s'을 켜면 검색 범위를 넓혀 추가 경로를 확인할 수 있습니다." % toggle_label,
                "targets": targets, "excluded": excluded}
    return {"show": bool(off3b), "hint": "", "targets": "", "excluded": excluded}


# ---------------------------------------------------------------- 숫자·증감 표시 (D-119c)
# 원값으로 계산하고 표시만 다듬는다. '-0분'·'+0%p' 를 만들지 않는다.
CHANGE_EPS = 0.05          # 이보다 작은 차이는 '변화 없음' (원값 기준)


def fmt_num(v: float) -> str:
    """정수에 가까우면 정수, 아니면 소수 한 자리 (0.4 → '0.4', 12.96 → '13', 12.3 → '12.3')."""
    v = float(v)
    return "%.0f" % v if abs(v - round(v)) < CHANGE_EPS else "%.1f" % v


def delta_text(d: float | None, unit: str = "분", down: str = "감소", up: str = "증가") -> tuple[str, str]:
    """(문구, 종류) — 종류: 'none'(변화 없음) / 'down' / 'up' / ''(값 없음). 반올림하면 0 이 되는 작은 변화는 소수 한 자리로."""
    if d is None:
        return "", ""
    d = float(d)
    if abs(d) < CHANGE_EPS:
        return "변화 없음", "none"
    a = abs(d)
    s = "%.0f" % a if a >= 0.5 and abs(a - round(a)) < CHANGE_EPS else "%.1f" % a
    return ("%s%s %s" % (s, unit, down if d < 0 else up)), ("down" if d < 0 else "up")


def shift_text(m: int) -> str:
    m = int(m)
    return "같은 시각 출발" if m == 0 else "%d분 %s 출발" % (abs(m), "일찍" if m < 0 else "늦게")


def path_transfer_stations(path: list) -> tuple[list, list]:
    """노드 경로 → (노선 순서, 환승역 순서). 'line_역' 노드 형식 (counterfactual 경로와 같음)."""
    lines, stations, prev = [], [], None
    for n in path or []:
        line, rest = str(n).split("_", 1)
        st = rest.split("@")[0]
        if prev is None or line != prev[0]:
            if prev is not None and prev[1] == st:
                stations.append(st)
            lines.append(line)
        prev = (line, st)
    return lines, stations
