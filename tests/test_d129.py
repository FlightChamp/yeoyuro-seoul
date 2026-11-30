"""
tests/test_d129.py — D-129 23:30 이후 시간대 이름 통일 · 9호선 배차 표 복원 (docs/v2/preregistration_d129.md)
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app" / "streamlit"))
DATA = ROOT / "data" / "app_v26"
HW = DATA / "data" / "marts" / "headway_station_30min.parquet"
TT = ROOT / "data" / "marts" / "v2" / "train_timetable" / "stop_times.parquet"
need = pytest.mark.skipif(not HW.exists() or not TT.exists()
                          or not (DATA / "data" / "marts" / "route_edge_mart.parquet").exists(), reason="mart 없음")

from yeoyuro_v2 import time_dependent as td  # noqa: E402


@pytest.mark.parametrize("a,b", [("23:30~00:00", "23:30~24:00"), ("00:00~00:30", "24:00~24:30"),
                                 ("00:30~01:00", "24:30~25:00"), ("23:30~24:00", "23:30~24:00"),
                                 ("24:00~24:30", "24:00~24:30"), ("23:00~23:30", "23:00~23:30"),
                                 ("05:00~05:30", "05:00~05:30"), ("05:30~06:00", "05:30~06:00"),
                                 ("x", "x")])
def test_canon_bin(a, b):
    assert td.canon_bin(a) == b


def test_hw_bin_and_display_label():
    h = td.TimeDependentEvaluator._hw_bin
    assert h(23 * 60) == "23:00~23:30" and h(23 * 60 + 35) == "23:30~24:00" and h(24 * 60 + 10) == "24:00~24:30"
    assert h(8 * 60) == "08:00~08:30"                                     # 23:30 이전은 예전과 같음
    assert td.bin_label(td.bin_index_of(24 * 60 + 10)) == "00:00~00:30"   # 화면·보고용 이름은 그대로


def _script(name):
    spec = importlib.util.spec_from_file_location(name.replace(".py", ""), ROOT / "scripts" / "v2" / name)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@need
def test_line9_headway_restored_and_early_unchanged():
    """복원 스크립트를 확인 모드로 다시 돌리면 23:30 이전 불일치 0, 이미 복원된 상태(23:30 이후 출발 수 그대로)."""
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "v2" / "68_fix_line9_headway_late.py"), "--check"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "23:30 이전 불일치 0" in r.stdout and "출발 수 1118 → 1118" in r.stdout
    h = pd.read_parquet(HW)
    g = h[h.line_id.isin(["9L", "9X"])].groupby(["line_id", "day_type", "time_bin"]).n_departures.sum()
    assert g[("9L", "weekday", "23:30~24:00")] > 0 and g[("9L", "weekday", "24:00~24:30")] > 0
    assert g[("9X", "saturday", "24:00~24:30")] == 0                     # 시각표에 열차가 없는 시간대는 0 그대로


def test_line9_builder_counts_with_canonical_names():
    src = (ROOT / "yeoyuro_v2" / "line9.py").read_text(encoding="utf-8")
    assert 't["time_bin"] = t.p.map(lambda m: canon_bin(bin_label_of(m)))' in src


@need
def test_engine_late_waits_and_line9_operating():
    import station_routing as sr
    from yeoyuro_v2.line9 import register_v1_directions
    mod = sr.load_scorer_class(ROOT)
    register_v1_directions(mod)
    rs = mod.RouteScorer(DATA, "weekday", "23:30", "2026-11-30")
    ev = td.TimeDependentEvaluator(rs, sr.load_headway(DATA), "step")
    k = next(k for k, m in ev.edge_meta.items() if m["line"] == "2")
    m = ev.edge_meta[k]
    assert ev._wait("2", m["from_station"], m["direction"], td.parse_hhmm("23:35")) > 0      # 전에는 0분
    assert ev._wait("2", m["from_station"], m["direction"], td.parse_hhmm("23:20")) > 0
    assert any(x[0] == "9L" and x[3] == "23:30~24:00" for x in ev.operating)                 # 전에는 운행 안 함
    assert all(x[3] != "23:30~00:00" for x in ev.operating)


@need
def test_early_evaluations_identical_to_old_lookup():
    """B1: 23:30 이전에 끝나는 평가는 수정 전 조회 방식과 완전히 같다 (같은 코드에서 수정 전 방식을 다시 켜 비교)."""
    import station_routing as sr
    from yeoyuro_v2.line9 import register_v1_directions
    chk = _script("70_check_late_bins.py")
    mod = sr.load_scorer_class(ROOT)
    register_v1_directions(mod)
    disp = sr.load_display_master(DATA)
    hw = sr.load_headway(DATA)
    rs = mod.RouteScorer(DATA, "weekday", "12:00", "2026-11-30")
    paths = [sr.find_route_by_station(rs, disp, o, d, "fast")["recommended"]["path"]
             for o, d in (("가양", "신논현"), ("신림", "강남"), ("서울역", "잠실"))]

    def run():
        out = []
        for t in ("08:00", "18:00", "22:30", "22:50"):
            ev = td.TimeDependentEvaluator(mod.RouteScorer(DATA, "weekday", t, "2026-11-30"), hw, "step")
            for p in paths:
                r = ev.evaluate(p, td.parse_hhmm(t))
                out.append((round(r.arrive_min, 9), round(r.actual_time_min, 9), round(r.perceived_time_min, 9),
                            r.out_of_window))
        return out
    with chk.old_lookup():
        old = run()
    new = run()
    early = [(o, n) for o, n in zip(old, new) if o[0] < 23 * 60 + 30 and n[0] < 23 * 60 + 30]
    assert len(early) >= 9 and all(o == n for o, n in early)


def test_report_passed():
    rep = ROOT / "reports" / "v2" / "d129_late_bins.md"
    assert rep.exists() and "종합: **통과**" in rep.read_text(encoding="utf-8")
    assert "종합: **통과**" in (ROOT / "reports" / "v2" / "d128_fast_promotion.md").read_text(encoding="utf-8")
