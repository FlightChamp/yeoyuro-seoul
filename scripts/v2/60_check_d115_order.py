"""
scripts/v2/60_check_d115_order.py — D-115c (사후) S1 JSON 차이 원인 검사: 행 순서인가?
==========================================================================================

59 결과: 원자료 15개 파일은 시간 열을 뺀 값이 모두 같은데(행 불일치 0), 53 보고서 JSON 9곳이 달랐다.
9곳 모두 `*examples` (보기 몇 건을 앞에서부터 자른 목록). 53 은 작업자가 끝나는 순서대로 행을 모으므로
(imap_unordered) 원자료 행 순서가 실행마다 다를 수 있고, 보기 목록은 그 순서에 따라 달라진다.

이 스크립트는 판정을 바꾸지 않는다. 원인이 행 순서뿐인지 확인만 한다.

| 검사 | 내용 |
|---|---|
| O1 | 59 의 JSON 차이가 모두 이름이 `examples` 로 끝나는 키 |
| O2 | 두 실행의 원자료 행 순서가 실제로 다름 (base 기준, 같은 자리 행 비율) |
| O3 | 원자료를 (설정, 날짜, 시각, 출발, 도착) 순으로 정렬한 뒤 53 의 집계 함수(base·B3·B6·B7·B5·CMP·B4)로 다시 계산하면 d114a 와 d115 가 **보기 목록까지 모두 같음** |
| O4 | 다시 계산한 값에서 보기 목록·시간을 빼면 각 실행의 원래 53 JSON 과 같음 (다시 계산이 원래 계산과 같은 식이라는 확인) |

실행 (사용자 PC, 1~3분 (미확인))
----
    python scripts/v2/60_check_d115_order.py

산출: reports/v2/d115_order_check.{md,json}. 이미 있으면 멈춘다 (다시 하려면 --tag). 종료 코드 0 = O1~O4 모두 통과.
"""
from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "app" / "streamlit")]
REP = ROOT / "reports" / "v2"
MARTS = ROOT / "data" / "marts" / "v2"
NAME = "d115_order_check"
TAGS = ("d114a", "d115")
SECTIONS = ("base", "B3", "B7", "B6", "B5", "CMP", "B4")
TIME_KEYS = {"sec_mean", "sec_p95", "sec_max", "build_max"}
SORT = ["variant", "include_3b", "date", "hhmm", "o", "d"]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def strip(o, drop_examples: bool):
    """시간 키 제거 (+ 보기 목록 제거). JSON 왕복으로 형식을 53 저장본과 맞춘다."""
    o = json.loads(json.dumps(o, ensure_ascii=False, default=str))

    def rec(x):
        if isinstance(x, dict):
            return {k: rec(v) for k, v in x.items()
                    if k not in TIME_KEYS and not (drop_examples and k.endswith("examples"))}
        if isinstance(x, list):
            return [rec(v) for v in x]
        return x
    return rec(o)


def diff(a, b, p="") -> list:
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b), key=str):
            out += [f"{p}.{k} (한쪽에만)"] if (k not in a or k not in b) else diff(a[k], b[k], f"{p}.{k}")
        return out
    return [] if a == b else [p]


def recompute(m53, tag: str, sort: bool) -> dict:
    d = MARTS / f"korail_3b_eval_{tag}"
    R = {}
    for f in sorted(d.glob("*.parquet")):
        if f.name.endswith("_dry.parquet"):
            continue
        df = pd.read_parquet(f)
        if sort:
            df = df.sort_values([c for c in SORT if c in df.columns], kind="mergesort").reset_index(drop=True)
        R[f.stem] = df
    plans = {k: v for k, v in R.items() if k in m53.VARIANTS}
    base = plans["base"]
    n_od = len(m53.k3b_sample())
    S = {"base": m53.analyze_base(base), "B3": m53.analyze_b3(base), "B7": m53.analyze_b7(base),
         "B6": m53.analyze_b6(base), "B5": m53.analyze_b5(plans, n_od),
         "CMP": {v: m53.compare(base, plans[v], v) for v in ("noGC", "nodir", "k20", "maxonly")}}
    if "B4_3a" in R and "B4_3b" in R:
        S["B4"] = m53.analyze_b4(R["B4_3a"], R["B4_3b"])
    return S, R


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="")
    a = ap.parse_args()
    name = NAME + (f"_{a.tag}" if a.tag else "")
    if (REP / f"{name}.md").exists():
        raise SystemExit(f"{name}.md 가 이미 있습니다 — 덮어쓰지 않습니다 (다시 하려면 --tag).")
    cmp59 = REP / "d115_compare.json"
    if not cmp59.exists():
        raise SystemExit("reports/v2/d115_compare.json 이 없습니다 (59 먼저)")
    C = json.loads(cmp59.read_text(encoding="utf-8"))
    m53 = _load("m53_d115c", "scripts/v2/53_evaluate_korail_3b.py")
    J = {t: json.loads((REP / f"korail_3b_eval_{t}.json").read_text(encoding="utf-8")) for t in TAGS}

    jd = C["S1"]["json_diff"]
    o1 = bool(jd) and all(p.rsplit(".", 1)[-1].endswith("examples") for p in jd)
    o1_files = C["S1"]["files"]
    o1 = o1 and all(v.get("diff_rows") == 0 for v in o1_files.values())

    S_sorted, raw = {}, {}
    for t in TAGS:
        print(f"  {t}: 정렬 뒤 다시 계산", flush=True)
        S_sorted[t], raw[t] = recompute(m53, t, sort=True)
    ka = raw[TAGS[0]]["base"][["date", "hhmm", "o", "d"]].astype(str).agg("|".join, axis=1)
    kb = raw[TAGS[1]]["base"][["date", "hhmm", "o", "d"]].astype(str).agg("|".join, axis=1)
    ua = pd.read_parquet(MARTS / f"korail_3b_eval_{TAGS[0]}" / "base.parquet")
    ub = pd.read_parquet(MARTS / f"korail_3b_eval_{TAGS[1]}" / "base.parquet")
    ka_u = ua[["date", "hhmm", "o", "d"]].astype(str).agg("|".join, axis=1).tolist()
    kb_u = ub[["date", "hhmm", "o", "d"]].astype(str).agg("|".join, axis=1).tolist()
    same_pos = sum(x == y for x, y in zip(ka_u, kb_u)) / max(1, len(ka_u))
    o2 = same_pos < 1.0
    d3 = diff(strip(S_sorted[TAGS[0]], False), strip(S_sorted[TAGS[1]], False))
    o3 = not d3 and ka.tolist() == kb.tolist()
    o4 = {}
    for t in TAGS:
        orig = {k: J[t].get(k) for k in SECTIONS if k in S_sorted[t]}
        o4[t] = diff(strip(S_sorted[t], True), strip(orig, True))
    o4_pass = all(not v for v in o4.values())
    S = {"O1": {"pass": o1, "json_diff": jd}, "O2": {"pass": o2, "same_position_ratio": round(same_pos, 4)},
         "O3": {"pass": o3, "diff": d3[:50]}, "O4": {"pass": o4_pass, "diff": {t: v[:50] for t, v in o4.items()}},
         "pass": o1 and o2 and o3 and o4_pass}
    ok = lambda b: "✓" if b else "✗"
    L = ["# D-115c 검사 — S1 JSON 차이가 행 순서 때문인가", "",
         "기준: 59 결과(d115_compare)를 본 뒤 만든 **사후 검사**. 판정은 바꾸지 않고 원인만 확인한다.", "",
         "| 검사 | 결과 | 값 |", "|---|---|---|",
         f"| O1 차이 = 모두 `*examples` 키, 원자료 행 불일치 0 | {ok(o1)} | {len(jd)}곳 |",
         f"| O2 두 실행의 원자료 행 순서가 다름 | {ok(o2)} | base 같은 자리 행 비율 {same_pos:.1%} |",
         f"| O3 정렬 뒤 다시 계산 → 보기 목록까지 같음 | {ok(o3)} | 차이 {len(d3)}곳 |",
         f"| O4 다시 계산 = 원래 53 JSON (보기·시간 제외) | {ok(o4_pass)} | "
         + " · ".join(f"{t} 차이 {len(v)}" for t, v in o4.items()) + " |", "",
         f"## 결과: **{'원인 = 행 순서뿐' if S['pass'] else '행 순서만으로 설명 안 됨'}**", ""]
    if d3:
        L += ["O3 차이:", ""] + [f"- {p}" for p in d3[:30]] + [""]
    for t, v in o4.items():
        if v:
            L += [f"O4 차이 ({t}):", ""] + [f"- {p}" for p in v[:30]] + [""]
    (REP / f"{name}.md").write_text("\n".join(L) + "\n", encoding="utf-8", newline="\n")
    (REP / f"{name}.json").write_text(json.dumps(S, ensure_ascii=False, indent=1, default=str) + "\n",
                                      encoding="utf-8", newline="\n")
    print(f"  O1 {ok(o1)} · O2 {ok(o2)} (같은 자리 {same_pos:.1%}) · O3 {ok(o3)} · O4 {ok(o4_pass)} → "
          f"{'원인 = 행 순서뿐' if S['pass'] else '행 순서만으로 설명 안 됨'}", flush=True)
    print(f"  보고서: {REP / (name + '.md')}", flush=True)
    return 0 if S["pass"] else 1


if __name__ == "__main__":
    from yeoyuro_v2.proc import utf8_stdout
    utf8_stdout()
    raise SystemExit(main())
