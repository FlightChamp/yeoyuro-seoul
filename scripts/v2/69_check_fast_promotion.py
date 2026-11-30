"""
69_check_fast_promotion.py — D-128 사전 등록 합격 기준 확인 (docs/v2/preregistration_d128.md 4절)

앱과 같은 계산 경로를 Streamlit 없이 그대로 쓴다:
  1~9호선 추천 = station_routing.find_route_by_station(mode) → retime_result (앱 retime_with_v2 와 같은 평가기)
  광역 포함   = ExtensionPlanner.plan (앱 get_ext_planner 와 같은 인자, ar_confirmed = AR_CONFIRMED_APP)
  판정        = korail_app.fast_pick (앱과 같은 함수), 1~9호선 경로의 비교값 = ExtensionPlanner.total_min

결과: reports/v2/d128_fast_promotion.{md,json}. 기준을 하나라도 못 맞추면 종료 코드 1.
실행: python scripts/v2/69_check_fast_promotion.py [--n 60]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app" / "streamlit"))

DATA = ROOT / "data" / "app_v26"
DATE = "2026-11-30"
TIMES = ("08:00", "12:30", "18:00")
USER_CASES = [("왕십리", "대치", "12:30", True), ("왕십리", "도곡", "12:30", True), ("노량진", "이수", "12:30", False)]


def main() -> int:
    import pandas as pd
    import station_routing as sr
    from yeoyuro_v2 import data_release as DR
    from yeoyuro_v2 import korail_app as KA
    from yeoyuro_v2.app_bridge import retime_result
    from yeoyuro_v2.line9 import register_v1_directions
    from yeoyuro_v2.time_dependent import TimeDependentEvaluator, bin_index_of, parse_hhmm

    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=60, help="시각마다 무작위 출발·도착 쌍 수")
    a = ap.parse_args()

    mod = sr.load_scorer_class(ROOT)
    register_v1_directions(mod)
    disp = sr.load_display_master(DATA)
    master = pd.read_csv(DATA / "data" / "master" / "station_display_master.csv")
    src = DR.resolve_k3b(ROOT)
    headway = sr.load_headway(DATA)
    day = dt.date.fromisoformat(DATE)
    names = sorted(set(disp["station_key"]))
    rng = random.Random(128)
    pairs = {t: [tuple(rng.sample(names, 2)) for _ in range(a.n)] for t in TIMES}
    for o, d, t, _ in USER_CASES:
        pairs[t].append((o, d))

    planner = None
    rows = []
    for t in TIMES:
        sd = KA.service_day(day, t)
        if planner is None:
            planner = KA.ExtensionPlanner(DATA, mod, sr, master, sd.timetable_day_type, query_date=DATE,
                                          repo_root=ROOT, include_3b=src.groups, k3b_stop_times=src.stop_times,
                                          k3b_local=(src.mode == "local"), ar_confirmed=KA.AR_CONFIRMED_APP)
        rs = mod.RouteScorer(DATA, sd.day_type, t, DATE)
        ev = TimeDependentEvaluator(rs, headway, "step")
        m = parse_hhmm(t)
        for o, d in pairs[t]:
            try:
                plan = planner.plan(o, d, sd)
            except Exception:                                    # noqa: BLE001
                continue
            for mode in ("fast", "calm"):
                try:
                    res = sr.find_route_by_station(rs, disp, o, d, mode)
                    if not res.get("ok"):
                        continue
                    res = retime_result(res, lambda b: ev, m, mode)
                except Exception:                                # noqa: BLE001
                    continue
                rec = res["recommended"]
                base_total = planner.total_min(rec["path"], sd) if plan.status == "ok" else None
                pk = KA.fast_pick(mode, True, plan, base_total)
                base_actual = None
                if pk.promoted:
                    r2 = planner.on.evaluator(bin_index_of(m)).evaluate(list(rec["path"]), m)
                    base_actual = float(r2.actual_time_min)
                rows.append({"time": t, "o": o, "d": d, "mode": mode, "status": plan.status,
                             "promoted": pk.promoted, "reason": pk.reason,
                             "base_total": pk.base_total_min, "ext_total": pk.ext_total_min,
                             "saving_min": plan.saving_min, "app_actual": float(rec["actual_time_min"]),
                             "reeval_actual": base_actual,
                             "ext_lines": [lg.line for lg in plan.best.legs] if plan.best else []})

    df = pd.DataFrame(rows)
    eps = KA.FAST_PROMOTE_EPS_MIN
    fast, calm = df[df["mode"] == "fast"], df[df["mode"] == "calm"]
    prom = fast[fast["promoted"]]
    okc = fast[(fast["status"] == "ok") & ~fast["promoted"]]
    a1 = bool((prom["ext_total"] < prom["base_total"] - eps).all())
    a2 = bool(okc.apply(lambda r: r["base_total"] is None or r["ext_total"] is None
                        or pd.isna(r["base_total"]) or r["ext_total"] >= r["base_total"] - eps, axis=1).all())
    blocked = okc[(okc["saving_min"].fillna(0) > 0) & (okc["reason"] == "not_faster")]
    uc = {}
    for o, d, t, want in USER_CASES:
        x = fast[(fast.o == o) & (fast.d == d) & (fast.time == t)]
        uc["%s→%s %s" % (o, d, t)] = {"want": want, "got": bool(x["promoted"].iloc[0]) if len(x) else None}
    a4 = all(v["got"] == v["want"] for v in uc.values())
    a5 = int(calm["promoted"].sum()) == 0
    diff = (prom["reeval_actual"] - prom["app_actual"]).abs()
    a6 = bool((diff <= 0.1).all())
    checks = {"A1 승격 = 같은 기준으로 더 빠름": a1, "A2 미승격 ok 사례 = 더 빠르지 않음/비교 불가": a2,
              "A4 사용자 사례": a4, "A5 혼잡 회피 모드 승격 0건": a5, "A6 다시 평가한 1~9호선 소요 = 앱 값(±0.1분)": a6}

    out = {"date": DATE, "times": TIMES, "n_per_time": a.n, "eps_min": eps, "allow_ar": KA.FAST_PROMOTE_AR,
           "n_fast": int(len(fast)), "n_fast_status_ok": int((fast["status"] == "ok").sum()),
           "n_promoted": int(len(prom)), "n_promoted_ar": int(prom["ext_lines"].map(lambda x: "AR" in x).sum()),
           "n_blocked_saving_positive": int(len(blocked)),
           "reasons_fast": fast["reason"].value_counts().to_dict(), "user_cases": uc,
           "max_reeval_diff_min": float(diff.max()) if len(diff) else 0.0,
           "checks": checks, "pass": all(checks.values()),
           "blocked_examples": blocked.head(8)[["time", "o", "d", "saving_min", "base_total", "ext_total"]]
           .round(2).to_dict("records")}
    rep = ROOT / "reports" / "v2"
    rep.mkdir(parents=True, exist_ok=True)
    (rep / "d128_fast_promotion.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str),
                                                  encoding="utf-8")
    L = ["# D-128 빠른 도착 메인 추천 — 사전 등록 기준 확인", "",
         "`python scripts/v2/69_check_fast_promotion.py --n %d` · 평일 %s · 출발 %s · 시각마다 무작위 %d쌍 + 사용자 사례 · seed 128"
         % (a.n, DATE, "·".join(TIMES), a.n), "",
         "| 항목 | 값 |", "|---|---|",
         "| 빠른 도착 표본 (출발·도착 × 시각) | %d |" % out["n_fast"],
         "| 광역 엔진 확정 추천이 광역 구간 포함 (status ok) | %d |" % out["n_fast_status_ok"],
         "| 메인으로 승격 | %d (공항철도 포함 %d) |" % (out["n_promoted"], out["n_promoted_ar"]),
         "| saving_min 으로는 광역이 빠르지만 첫 대기 포함으로는 아니어서 승격 안 함 (A3) | %d |" % out["n_blocked_saving_positive"],
         "| 다시 평가한 1~9호선 소요와 앱 값 최대 차 | %.3f분 |" % out["max_reeval_diff_min"], "",
         "| 기준 | 결과 |", "|---|---|"] + ["| %s | %s |" % (k, "통과" if v else "실패") for k, v in checks.items()] + [
         "", "판정 사유 (빠른 도착): " + ", ".join("%s %d" % kv for kv in out["reasons_fast"].items()), "",
         "사용자 사례: " + ", ".join("%s → %s" % (k, "승격" if v["got"] else "유지") for k, v in uc.items()), "",
         "A3 예 (saving_min > 0 이지만 첫 대기 포함 기대 도착은 1~9호선이 같거나 빠름):", "",
         "| 시각 | 출발 | 도착 | saving_min | 1~9호선 (첫 대기 포함) | 광역 (첫 대기 포함) |", "|---|---|---|---|---|---|"] + [
         "| %s | %s | %s | %.2f | %.2f | %.2f |" % (r["time"], r["o"], r["d"], r["saving_min"], r["base_total"], r["ext_total"])
         for r in out["blocked_examples"]] + ["", "종합: **%s**" % ("통과" if out["pass"] else "실패")]
    (rep / "d128_fast_promotion.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))
    return 0 if out["pass"] else 1


if __name__ == "__main__":
    from yeoyuro_v2.proc import utf8_stdout
    utf8_stdout()
    raise SystemExit(main())
