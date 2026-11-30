"""
70_check_late_bins.py — D-129 사전 등록 합격 기준 확인 (docs/v2/preregistration_d129.md 3절)

같은 코드·같은 자료에서 '수정 전 조회 방식'(시간대 이름을 그대로 비교, 조회 이름을 자정에서 되감음)을 다시 켜서
수정 후 결과와 비교한다. 수정 전 방식에서는 복원한 9호선 23:30 이후 행도 이름이 맞지 않아 읽히지 않으므로 예전 엔진과 같은 결과가 된다.

결과: reports/v2/d129_late_bins.{md,json}. 기준을 하나라도 못 맞추면 종료 코드 1.
실행: python scripts/v2/70_check_late_bins.py [--n 40]
"""
from __future__ import annotations

import argparse
import contextlib
import json
import math
import random
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app" / "streamlit"))
DATA = ROOT / "data" / "app_v26"
DATE = "2026-11-30"
TIMES = ("05:40", "08:00", "12:30", "18:00", "21:00", "22:30", "22:50", "23:00", "23:10", "23:20", "23:29",
         "23:35", "23:50", "00:10", "00:40")
LATE = 23 * 60 + 30
RESEARCH_MARTS = ("od_shiftability_mart", "line9_shiftability_mart", "mobility_atlas_mart", "event_scenario_mart")


@contextlib.contextmanager
def old_lookup():
    """수정 전 조회 방식: canon_bin = 이름 그대로, _hw_bin = 자정에서 되감은 이름."""
    from yeoyuro_v2 import time_dependent as td
    keep_c, keep_h = td.canon_bin, td.TimeDependentEvaluator.__dict__["_hw_bin"]

    def hw_old(minute):
        s = int((minute - 300) // 30) * 30 + 300
        e = s + 30
        return f"{(s // 60) % 24:02d}:{s % 60:02d}~{(e // 60) % 24:02d}:{e % 60:02d}"
    td.canon_bin = lambda x: x
    td.TimeDependentEvaluator._hw_bin = staticmethod(hw_old)
    try:
        yield
    finally:
        td.canon_bin = keep_c
        td.TimeDependentEvaluator._hw_bin = keep_h


def _f(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), 6)


def main() -> int:
    import pandas as pd
    import station_routing as sr
    from yeoyuro_v2.counterfactual import counterfactual
    from yeoyuro_v2.line9 import register_v1_directions
    from yeoyuro_v2.time_dependent import TDRouter, TimeDependentEvaluator, parse_hhmm

    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=40)
    a = ap.parse_args()
    mod = sr.load_scorer_class(ROOT)
    register_v1_directions(mod)
    disp = sr.load_display_master(DATA)
    headway = sr.load_headway(DATA)
    names = sorted(set(disp["station_key"]))
    rng = random.Random(129)
    pairs = [tuple(rng.sample(names, 2)) for _ in range(a.n)]
    # 9호선 경로가 꼭 들어가도록 몇 쌍을 더한다
    pairs += [("가양", "신논현"), ("김포공항", "고속터미널"), ("여의도", "선정릉"), ("서울역", "마곡나루"), ("당산", "종합운동장")]

    rs12 = mod.RouteScorer(DATA, "weekday", "12:00", DATE)
    paths = []
    for o, d in pairs:
        try:
            r = sr.find_route_by_station(rs12, disp, o, d, "fast")
            if r.get("ok"):
                paths.append((o, d, list(r["recommended"]["path"])))
        except Exception:                                        # noqa: BLE001
            pass

    def run_all():
        out = {}
        evs = {}
        for t in TIMES:
            m = parse_hhmm(t)
            rs = mod.RouteScorer(DATA, "weekday", t if m < 1440 else t, DATE)
            ev = evs.setdefault(t, TimeDependentEvaluator(rs, headway, "step"))
            for o, d, p in paths:
                try:
                    r = ev.evaluate(p, m)
                except Exception:                                # noqa: BLE001
                    continue
                out[(o, d, t)] = {"arrive": _f(r.arrive_min), "actual": _f(r.actual_time_min),
                                  "perceived": _f(r.perceived_time_min), "max": _f(r.max_congestion),
                                  "oow": bool(r.out_of_window), "depart": m, "nine": any(x.startswith("9") for x in p)}
        ev = evs["23:35"]
        k = next(k for k, mm in ev.edge_meta.items() if mm["line"] == "2")
        w2 = ev._wait("2", ev.edge_meta[k]["from_station"], ev.edge_meta[k]["direction"], parse_hhmm("23:35"))
        router = TDRouter(DATA, mod, sr, disp, "weekday", policy="step", k=5, multi_bin=True, query_date=DATE)
        cf = counterfactual(router, "서울역", "마곡나루", parse_hhmm("23:00"))
        return out, w2, (cf or {}).get("type"), ev

    with old_lookup():
        old, w2_old, cf_old, _ = run_all()
    new, w2_new, cf_new, ev_new = run_all()

    keys = sorted(set(old) & set(new))
    fields = ("arrive", "actual", "perceived", "max", "oow")
    early = [k for k in keys if old[k]["arrive"] is not None and new[k]["arrive"] is not None
             and old[k]["arrive"] < LATE and new[k]["arrive"] < LATE]
    early_diff = [k for k in early if any(old[k][f] != new[k][f] for f in fields)]
    changed = [k for k in keys if any(old[k][f] != new[k][f] for f in fields)]
    changed_not_late = [k for k in changed if max(old[k]["arrive"] or 0, new[k]["arrive"] or 0) < LATE]
    nine_late = [k for k in keys if new[k]["nine"] and new[k]["depart"] >= LATE]
    oow9_old = sum(old[k]["oow"] for k in nine_late)
    oow9_new = sum(new[k]["oow"] for k in nine_late)

    # B4: 9호선 운행 여부 = 시각표 출발 유무 (23:30 이후, 평일·토·일 × 9L·9X × 상·하행)
    st = pd.read_parquet(ROOT / "data" / "marts" / "v2" / "train_timetable" / "stop_times.parquet",
                         columns=["day_type", "group", "direction", "code", "dep_min"])
    st = st[st.group.isin(["9L", "9X"]) & st.dep_min.notna() & (st.dep_min >= LATE)]
    hs = pd.read_parquet(DATA / "data" / "marts" / "headway_station_30min.parquet")
    hs = hs[hs.line_id.isin(["9L", "9X"]) & (hs.time_bin >= "23:30")]
    from yeoyuro_v2.time_dependent import canon_bin
    tt_cells = {(g, int(c), d.lower(), dt_, canon_bin("%02d:%02d" % ((int((m - 300) // 30) * 30 + 300) // 60,
                                                                    (int((m - 300) // 30) * 30 + 300) % 60)
                                                     + "~00:00"))
                for dt_, g, d, c, m in st.itertuples(index=False)}
    mart_cells = {(r.line_id, int(r.station_code), r.direction, r.day_type, r.time_bin)
                  for r in hs.itertuples() if r.is_operating == 1}
    b4_cells = tt_cells == mart_cells
    last_bins = {(g, dt_): max(c[4] for c in tt_cells if c[0] == g and c[3] == dt_) for g in ("9L", "9X")
                 for dt_ in ("weekday", "saturday", "sunday") if any(c[0] == g and c[3] == dt_ for c in tt_cells)}
    after_last = [(r.line_id, r.day_type, r.time_bin) for r in hs.itertuples()
                  if r.is_operating == 1 and r.time_bin > last_bins.get((r.line_id, r.day_type), "99")]

    porc = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--", "data/marts/v2"],
                          capture_output=True, text=True).stdout
    touched = [l[3:] for l in porc.splitlines() if any(m in l for m in RESEARCH_MARTS)]
    ev_rows = None
    f = ROOT / "data" / "marts" / "v2" / "event_scenario_mart_g1.parquet"
    if f.exists():
        e = pd.read_parquet(f, columns=["base_time"])
        ev_rows = {"total": int(len(e)), "base_22_23": int(e.base_time.isin(["22:00", "23:00"]).sum())}

    checks = {"B1 23:30 이전에 끝나는 평가는 완전히 같음": not early_diff,
              "B2 달라진 평가는 모두 23:30 이후를 지남": not changed_not_late,
              "B3 2호선 23:35 첫 대기 > 0 (수정 전 0)": w2_new > 0 and w2_old == 0,
              "B4 9호선 23:30 이후 운행 여부 = 시각표 출발 유무, 막차 뒤 운행 없음": b4_cells and not after_last,
              "B4 9호선 23:30 이후 출발 경로의 '운행 시간대 밖' 감소": oow9_new < oow9_old or (oow9_old == 0 and oow9_new == 0),
              "B5 서울역→마곡나루 23:00 혼잡 진단이 '운행 시간대 밖'이 아님": cf_new not in (None, "invalid"),
              "B6 공식 연구 mart 파일 불변": not touched}
    out = {"date": DATE, "times": TIMES, "n_paths": len(paths), "n_eval": len(keys), "n_early": len(early),
           "n_changed": len(changed), "early_diff": [list(k) for k in early_diff[:10]],
           "wait_line2_2335": {"old": w2_old, "new": w2_new}, "cf_seoul_magoknaru_2300": {"old": cf_old, "new": cf_new},
           "line9_late_paths": len(nine_late), "line9_late_oow": {"old": int(oow9_old), "new": int(oow9_new)},
           "line9_last_bins": {"%s/%s" % k: v for k, v in last_bins.items()},
           "event_mart_rows": ev_rows, "checks": checks, "pass": all(checks.values())}
    rep = ROOT / "reports" / "v2"
    rep.mkdir(parents=True, exist_ok=True)
    (rep / "d129_late_bins.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    ex = [k for k in changed][:8]
    L = ["# D-129 23:30 이후 시간대 이름 통일 · 9호선 배차 표 복원 — 사전 등록 기준 확인", "",
         "`python scripts/v2/70_check_late_bins.py --n %d` · 평일 %s · 경로 %d개 × 출발 %d개 시각 (무작위 seed 129 + 9호선 사례)"
         % (a.n, DATE, len(paths), len(TIMES)), "",
         "| 항목 | 값 |", "|---|---|",
         "| 비교한 평가 | %d |" % len(keys),
         "| 23:30 이전에 끝나는 평가 / 그중 달라진 것 | %d / %d |" % (len(early), len(early_diff)),
         "| 달라진 평가 (모두 23:30 이후를 지남) | %d |" % len(changed),
         "| 2호선 23:35 첫 대기 (수정 전 → 후) | %.1f → %.1f분 |" % (w2_old, w2_new),
         "| 9호선이 든 경로 23:30 이후 출발 중 '운행 시간대 밖' (수정 전 → 후) | %d → %d / %d |" % (oow9_old, oow9_new, len(nine_late)),
         "| 서울역→마곡나루 23:00 혼잡 진단 (수정 전 → 후) | %s → %s |" % (cf_old, cf_new),
         "| 9호선 시각표 마지막 시간대 | %s |" % ", ".join("%s %s" % (k, v) for k, v in out["line9_last_bins"].items()),
         "| 이벤트 분석 mart (공식, 불변) 중 기준 22:00·23:00 행 (23:30 이후 시각이 들어갈 수 있음) | %s |"
         % (("%d / %d" % (ev_rows["base_22_23"], ev_rows["total"])) if ev_rows else "-"), "",
         "| 기준 | 결과 |", "|---|---|"] + ["| %s | %s |" % (k, "통과" if v else "실패") for k, v in checks.items()] + [
         "", "달라진 평가 예 (출발 → 도착, 수정 전 → 후):", "",
         "| 출발역 | 도착역 | 출발 | 기대 도착 | 소요 | 운행 시간대 밖 |", "|---|---|---|---|---|---|"] + [
         "| %s | %s | %s | %s → %s | %s → %s | %s → %s |" % (k[0], k[1], k[2], old[k]["arrive"], new[k]["arrive"],
                                                          old[k]["actual"], new[k]["actual"], old[k]["oow"], new[k]["oow"])
         for k in ex] + ["",
         "공식 연구 결과(mart)는 덮어쓰지 않았다. 이벤트 분석 기준 22:00·23:00 행의 재계산·비교는 별도 결정으로 남긴다.",
         "1~8호선은 운행 여부 검사가 없어 막차 뒤 시각도 배차 표 마지막 값으로 계산된다 (별도 결정).", "",
         "종합: **%s**" % ("통과" if out["pass"] else "실패")]
    (rep / "d129_late_bins.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))
    return 0 if out["pass"] else 1


if __name__ == "__main__":
    from yeoyuro_v2.proc import utf8_stdout
    utf8_stdout()
    raise SystemExit(main())
