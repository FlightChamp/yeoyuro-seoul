"""
tests/test_d114.py — D-114 (사후, D-105 4-3 C4): C3 추가 검증 5연결을 사용자 지도 앱 값(U 등급)으로 교체.

- 근거 표 값이 사용자 확인 값과 같은지
- 효창공원앞 6↔경의중앙 방향별 보행: 실제 내리는·타는 열차 진행 방향 값, 표에 없는 짝은 최댓값
- 방향 키 정렬이 노선 기준으로 바뀐 뒤에도 김포공항 값이 그대로인지
- B 계수 기본값 ×1.81 은 바꾸지 않음 (C4)
"""
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from yeoyuro_v2 import korail_engine as KE

ROOT = Path(__file__).resolve().parents[1]
EV = ROOT / "data" / "master" / "transfer_3b_evidence.csv"

EXPECTED = {("도곡", "3", "SB"): {("*", "*"): 2.0}, ("상봉", "7", "GJ"): {("*", "*"): 4.0},
            ("선릉", "2", "SB"): {("*", "*"): 2.0}, ("홍대입구", "2", "GJ"): {("*", "*"): 5.0},
            ("효창공원앞", "6", "GJ"): {("봉화산", "양원"): 2.0, ("응암", "수색"): 4.0,
                                       ("봉화산", "수색"): 4.0, ("응암", "양원"): 2.0}}   # 뒤 두 짝 = D-114a


def _ev() -> pd.DataFrame:
    return pd.read_csv(EV, dtype={"line_a": str, "line_b": str})


def test_values_and_grade():
    t = _ev()
    for (st, la, lb), want in EXPECTED.items():
        g = t[(t.station == st) & (t.line_a == la) & (t.line_b == lb)]
        assert set(g.grade) == {"U"}, (st, la, lb)
        assert {(r.dir_a, r.dir_b): float(r.minutes) for r in g.itertuples()} == want
        assert g.source.str.contains("D-114").all() and g.note.str.startswith("D-114").all()   # D-114a 포함
        assert g.official_time.notna().all()                    # 공식 거리시간 기록은 남긴다
    # 상봉 7↔경춘은 추가 검증 대상이 아니므로 B 그대로
    assert t[(t.station == "상봉") & (t.line_a == "7") & (t.line_b == "GC")].grade.tolist() == ["B"]


def test_factor_unchanged():
    assert KE.B_FACTOR_DEFAULT == 1.81


def test_hyochang_direction_names():
    td = KE.train_direction
    assert td("효창공원앞", "6_효창공원앞", "6_공덕", arriving=True) == "봉화산"      # 공덕에서 옴 = 동쪽으로
    assert td("효창공원앞", "6_효창공원앞", "6_공덕", arriving=False) == "응암"
    assert td("효창공원앞", "GJ_효창공원앞", "GJ_용산", arriving=False) == "양원"
    assert td("효창공원앞", "GJ_효창공원앞", "GJ_용산", arriving=True) == "수색"


def _walk(spec_rows: pd.DataFrame, la: str, lb: str, path: list[str]) -> float:
    i = next(k for k in range(len(path) - 1) if path[k].split("_", 1)[0] != path[k + 1].split("_", 1)[0])
    u, v = path[i], path[i + 1]
    spec = KE._dir_spec(spec_rows)
    d = {"station": u.split("_", 1)[1], "line_a": la, "line_b": lb, "spec": spec,
         "max": float(spec_rows.minutes.max()), "min": float(spec_rows.minutes.min())}
    me = SimpleNamespace(dir_transfer={(u, v): d, (v, u): d})
    return KE.KorailTDEvaluator.walk_actual(me, path, i, u, v, {"time": -1.0})


def test_hyochang_walk_by_direction():
    t = _ev()
    g = t[(t.station == "효창공원앞") & (t.line_a == "6") & (t.line_b == "GJ")]
    w = lambda p: _walk(g, "6", "GJ", p)
    assert w(["6_공덕", "6_효창공원앞", "GJ_효창공원앞", "GJ_용산"]) == 2.0         # 봉화산행 → 양원행
    assert w(["GJ_용산", "GJ_효창공원앞", "6_효창공원앞", "6_공덕"]) == 4.0         # 수색행 → 응암행
    assert w(["GJ_공덕", "GJ_효창공원앞", "6_효창공원앞", "6_삼각지"]) == 2.0       # 양원행 → 봉화산행 (경의중앙에서 6호선)
    assert w(["6_공덕", "6_효창공원앞", "GJ_효창공원앞", "GJ_공덕"]) == 4.0         # 봉화산행 → 수색행 (D-114a)
    assert w(["GJ_용산", "GJ_효창공원앞", "6_효창공원앞", "6_삼각지"]) == 4.0       # 수색행 → 봉화산행 (같은 짝, 대칭 가정)
    assert w(["6_삼각지", "6_효창공원앞", "GJ_효창공원앞", "GJ_용산"]) == 2.0       # 응암행 → 양원행 (D-114a)
    assert w(["GJ_공덕", "GJ_효창공원앞", "6_효창공원앞", "6_공덕"]) == 2.0         # 양원행 → 응암행


def test_gimpo_unchanged_after_key_change():
    t = _ev()
    g = t[(t.station == "김포공항") & (t.line_a == "9") & (t.line_b == "AR")]
    w = lambda p: _walk(g, "9", "AR", p)
    assert w(["9L_개화", "9L_김포공항", "AR_김포공항", "AR_마곡나루"]) == 0.0      # 중앙보훈병원행 → 서울역행
    assert w(["AR_마곡나루", "AR_김포공항", "9L_김포공항", "9L_개화"]) == 0.0      # 인천공항행 → 개화행
    assert w(["9L_개화", "9L_김포공항", "AR_김포공항", "AR_계양"]) == 1.0          # 중앙보훈병원행 → 인천공항행


def test_58_transfers_in():
    import importlib.util
    spec = importlib.util.spec_from_file_location("m58", ROOT / "scripts" / "v2" / "58_compare_d114.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert m.transfers_in("6_공덕|6_효창공원앞|GJ_효창공원앞|GJ_용산") == ["효창공원앞 6↔GJ"]
    assert m.transfers_in("SB_한티|SB_선릉|2_선릉|2_역삼") == ["선릉 2↔SB"]
    assert m.transfers_in("GJ_중랑|GJ_상봉|GC_상봉|GC_망우") == []          # 상봉 경의중앙↔경춘은 대상 아님
    assert m.transfers_in("7_중화|7_상봉|GJ_상봉|GJ_중랑") == ["상봉 7↔GJ"]
    assert m.transfers_in("") == []
