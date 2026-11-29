"""
scripts/v2/62_compare_d117.py — D-117 G1 시간축 수정: 끔(기존) ↔ 켬(_g1) 비교·판정
=====================================================================================

기준: docs/v2/preregistration_d117.md 4절 (구현·측정 전 고정). 정확성 수정이므로 헤드라인 방향은 판정 조건이 아니다.

| 항목 | 내용 | 종류 |
|---|---|---|
| K3 | `_g1` 산출이 모두 있음 · 21 경로 점검 위반 0 · 20 v1 재현(고정 정책) 판정 통과 · 53 d117g1 D-105 필수 기준 | 판정 (필수) |
| R1 | v2.3 4유형 비율, H1·H2·H3·H5 줄 (23 보고서), 강건성 보고서 판정 줄 | 보고 |
| R2 | v2.6 A·B군 비율, 가설 줄 (27 보고서) | 보고 |
| R3 | v2.5 H4 줄, v2.4 구조적 회랑 상위 5, v2.1·v2.2 판정 줄 | 보고 |
| R4 | 같은 (OD, 시각) 유형 변화 표, 기준 경로 소요 변화 분포 | 보고 |
| R5 | 3-B d116f ↔ d117g1 확정 추천 바뀜·상태 이동·p95 | 보고 |

K1(정확성 CI)·K2(끔 불변, 기존 테스트)는 pytest 로 확인한다 (D-117a 커밋·이 스크립트 실행 시 패치가 돌린다).

실행 (사용자 PC, 측정이 모두 끝난 뒤, 1분 안쪽 (미확인))
----
    python scripts/v2/62_compare_d117.py

산출: reports/v2/d117_compare.{md,json}. 이미 있으면 멈춘다 (다시 하려면 --tag). 종료 코드 0 = K3 통과.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT)]
from yeoyuro_v2 import headline as HL           # noqa: E402

REP = ROOT / "reports" / "v2"
MV2 = ROOT / "data" / "marts" / "v2"
NAME = "d117_compare"
TAG3B_OLD, TAG3B_NEW, BASE_TAG = "d116f", "d117g1", "b"
# D-117b: 첫 실행에서 v2.6 가설 줄·v2.1 헤드라인 줄을 못 옮긴 정규식 수정 (--tag fix 로 다시 저장)
HYP26 = r"^- H[1-5] |결론 유지|유형 유지율|^- 기준:|Structural: 기본"
HL21 = r"^\*\*판정|^- \*\*헤드라인\*\*"


def g1(name: str) -> str:
    for ext in (".pkl.gz", ".parquet", ".md", ".csv", ".json"):
        if name.endswith(ext):
            return name[: -len(ext)] + "_g1" + ext
    return name + "_g1"


REPORTS = ["td_engine_validation.md", "exposure_metrics_report.md", "temporal_shift_report.md",
           "od_shiftability_report.md", "robustness_report.md", "mobility_atlas_report.md",
           "event_stress_test_report.md", "line9_evaluation_report.md"]
MARTS = ["route_profile_mart.parquet", "temporal_shift_mart.parquet", "temporal_shift_od_summary.parquet",
         "od_shiftability_mart.parquet", "mobility_atlas_mart.parquet", "event_scenario_mart.parquet",
         "line9_shiftability_mart.parquet"]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def read(p: Path) -> str:
    return p.read_text(encoding="utf-8") if p.exists() else ""


def lines_like(text: str, pat: str, n: int = 12) -> list[str]:
    rx = re.compile(pat)
    return [x for x in text.splitlines() if rx.search(x)][:n]


def section_rows(text: str, head: str, n: int = 5) -> list[str]:
    """`## …head…` 절의 표 행 앞 n 개 (머리·구분 줄 제외)."""
    out, on = [], False
    for x in text.splitlines():
        if x.startswith("## "):
            on = head in x
            continue
        if on and x.startswith("|") and not set(x) <= set("|-: "):
            out.append(x)
    return out[1:n + 1]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="")
    a = ap.parse_args()
    name = NAME + (f"_{a.tag}" if a.tag else "")
    if (REP / f"{name}.md").exists():
        raise SystemExit(f"{name}.md 가 이미 있습니다 — 덮어쓰지 않습니다 (다시 하려면 --tag).")
    # ---------------- K3
    missing = [f"reports/v2/{g1(r)}" for r in REPORTS if not (REP / g1(r)).exists()]
    missing += [f"data/marts/v2/{g1(m)}" for m in MARTS if not (MV2 / g1(m)).exists()]
    for t in (TAG3B_NEW, TAG3B_OLD, BASE_TAG):
        if not (REP / f"korail_3b_eval_{t}.json").exists():
            missing.append(f"reports/v2/korail_3b_eval_{t}.json")
    r21 = read(REP / g1("exposure_metrics_report.md"))
    m21 = re.search(r"위반 ([\d,]+)개", r21)
    v21 = int(m21.group(1).replace(",", "")) if m21 else None
    r20 = read(REP / g1("td_engine_validation.md"))
    m20 = re.search(r"## A\. 회귀.*?\*\*판정\*\*: (\S+)", r20, re.S)
    j20 = m20.group(1) if m20 else None
    k3b = {}
    if (REP / f"korail_3b_eval_{TAG3B_NEW}.json").exists() and (REP / f"korail_3b_eval_{BASE_TAG}.json").exists():
        m55 = _load("m55_d117", "scripts/v2/55_compare_d111.py")
        JN = json.loads(read(REP / f"korail_3b_eval_{TAG3B_NEW}.json"))
        JB = json.loads(read(REP / f"korail_3b_eval_{BASE_TAG}.json"))
        k3b = m55.gate_g1(JN, JB)
        k3b["first_wait_clock"] = JN.get("first_wait_clock")
    k3 = {"missing": missing, "v21_violations": v21, "v20_regression": j20, "53": k3b}
    k3_pass = (not missing and v21 == 0 and j20 == "통과" and bool(k3b.get("pass"))
               and k3b.get("first_wait_clock") is True)
    # ---------------- R1·R2
    old23, new23 = (pd.read_parquet(MV2 / m) if (MV2 / m).exists() else None
                    for m in ("od_shiftability_mart.parquet", g1("od_shiftability_mart.parquet")))
    old26, new26 = (pd.read_parquet(MV2 / m) if (MV2 / m).exists() else None
                    for m in ("line9_shiftability_mart.parquet", g1("line9_shiftability_mart.parquet")))
    R1 = {"old": HL.v23_summary(old23), "new": HL.v23_summary(new23),
          "hyp_old": lines_like(read(REP / "od_shiftability_report.md"), r"^\| H[1-5] "),
          "hyp_new": lines_like(read(REP / g1("od_shiftability_report.md")), r"^\| H[1-5] "),
          "robust_old": lines_like(read(REP / "robustness_report.md"), r"판정|유지|격하", 10),
          "robust_new": lines_like(read(REP / g1("robustness_report.md")), r"판정|유지|격하", 10)}
    R2 = {"old": HL.v26_summary(old26), "new": HL.v26_summary(new26),
          "hyp_old": lines_like(read(REP / "line9_evaluation_report.md"), HYP26, 15),
          "hyp_new": lines_like(read(REP / g1("line9_evaluation_report.md")), HYP26, 15)}
    R3 = {"h4_old": lines_like(read(REP / "event_stress_test_report.md"), r"H4", 8),
          "h4_new": lines_like(read(REP / g1("event_stress_test_report.md")), r"H4", 8),
          "atlas_old": section_rows(read(REP / "mobility_atlas_report.md"), "구조적 혼잡 비율이 높은 구간"),
          "atlas_new": section_rows(read(REP / g1("mobility_atlas_report.md")), "구조적 혼잡 비율이 높은 구간"),
          "v21_old": lines_like(read(REP / "exposure_metrics_report.md"), HL21, 6),
          "v21_new": lines_like(r21, HL21, 6),
          "v22_old": lines_like(read(REP / "temporal_shift_report.md"), r"^\*\*판정|±30분 안에서", 6),
          "v22_new": lines_like(read(REP / g1("temporal_shift_report.md")), r"^\*\*판정|±30분 안에서", 6)}
    # ---------------- R4
    R4 = {}
    if old23 is not None and new23 is not None:
        k = ["origin", "destination", "base_time"]
        mm = old23.merge(new23, on=k, suffixes=("_old", "_new"))
        R4["n_merged"] = int(len(mm))
        R4["n_old"], R4["n_new"] = int(len(old23)), int(len(new23))
        ch = mm[mm.final_shiftability_type_old != mm.final_shiftability_type_new]
        R4["type_changed"] = int(len(ch))
        R4["crosstab"] = (pd.crosstab(mm.final_shiftability_type_old, mm.final_shiftability_type_new)
                          .to_dict())
        d = (mm.base_actual_min_new - mm.base_actual_min_old).to_numpy(dtype=float)
        R4["base_actual_diff"] = {"mean": float(np.nanmean(d)), "p05": float(np.nanpercentile(d, 5)),
                                  "p95": float(np.nanpercentile(d, 95)), "min": float(np.nanmin(d)),
                                  "max": float(np.nanmax(d)), "nonzero": int(np.sum(np.abs(d) > 1e-6))}
        e = (mm.base_exposure_100_min_new - mm.base_exposure_100_min_old).to_numpy(dtype=float)
        R4["base_exposure100_diff"] = {"mean": float(np.nanmean(e)), "nonzero": int(np.sum(np.abs(e) > 1e-6))}
    # ---------------- R5
    R5 = {}
    try:
        m55 = _load("m55_d117b", "scripts/v2/55_compare_d111.py")
        o, n = m55.read_base(TAG3B_OLD), m55.read_base(TAG3B_NEW)
        C = m55.compare_frames(o, n)
        R5 = {k: v for k, v in C.items() if k != "changed_keys"}
        R5["p95"] = [json.loads(read(REP / f"korail_3b_eval_{t}.json")).get("base", {}).get("sec_p95")
                     for t in (TAG3B_OLD, TAG3B_NEW)]
    except SystemExit as e:                       # 원자료 없음
        R5 = {"error": str(e)}
    S = {"K3": {"pass": k3_pass, **k3}, "R1": R1, "R2": R2, "R3": R3, "R4": R4, "R5": R5,
         "verdict": "채택 조건 충족 (K1·K2 는 pytest)" if k3_pass else "채택 안 함 (K3 실패)"}
    write(S, name)
    print(f"  K3 {'통과' if k3_pass else '실패'} · 빠진 산출 {len(missing)} · 21 위반 {v21} · 20 회귀 {j20} · "
          f"53 필수 기준 {'통과' if k3b.get('pass') else '실패'} · 유형 바뀜 {R4.get('type_changed')}", flush=True)
    print(f"  보고서: {REP / (name + '.md')}", flush=True)
    return 0 if k3_pass else 1


def _sh(s: dict | None) -> str:
    if not s:
        return "—"
    sh = s.get("shares", {})
    return (f"Time {sh.get('time_shiftable')}% · Dual {sh.get('dual')}% · Structural {sh.get('structural')}% · "
            f"Route {sh.get('route_shiftable')}% (혼잡 {s.get('n_hot')}건)")


def write(S: dict, name: str) -> None:
    ok = lambda b: "✓" if b else "✗"
    K = S["K3"]
    L = ["# D-117 비교 — G1 시간축 수정: 끔(기존) ↔ 켬(`_g1`)", "",
         "기준: [docs/v2/preregistration_d117.md](../../docs/v2/preregistration_d117.md) 4절 (구현·측정 전 고정). "
         "정확성 수정 — 헤드라인 방향은 판정 조건이 아니다. K1·K2 는 pytest.", "",
         f"## 판정 (K3): **{'통과' if K['pass'] else '실패'}** — {S['verdict']}", "",
         "| 항목 | 값 | 결과 |", "|---|---|---|",
         f"| `_g1` 산출 모두 있음 | 빠진 것 {len(K['missing'])}개 | {ok(not K['missing'])} |",
         f"| 21 경로 점검 위반 | {K['v21_violations']} | {ok(K['v21_violations'] == 0)} |",
         f"| 20 v1 재현 (고정 정책) | {K['v20_regression']} | {ok(K['v20_regression'] == '통과')} |",
         f"| 53 d117g1 D-105 필수 기준 | "
         + (", ".join(f"{k} {ok(v)}" for k, v in (K['53'].get('items') or {}).items()) or "—")
         + f" · G1 켬 {K['53'].get('first_wait_clock')} | {ok(K['53'].get('pass') and K['53'].get('first_wait_clock') is True)} |"]
    if K["missing"]:
        L += ["", "빠진 산출: " + ", ".join(f"`{x}`" for x in K["missing"])]
    R1, R2, R3, R4, R5 = S["R1"], S["R2"], S["R3"], S["R4"], S["R5"]
    L += ["", "## R1 v2.3 (1~8호선, 보고)", "", "| | 끔 (기존) | 켬 (G1) |", "|---|---|---|",
          f"| 혼잡 이동 중 4유형 | {_sh(R1['old'])} | {_sh(R1['new'])} |",
          f"| 시간 대안 있음 (Time + Dual) | {(R1['old'] or {}).get('time_alternative')}% | {(R1['new'] or {}).get('time_alternative')}% |",
          "", "가설 (끔):", ""] + R1["hyp_old"] + ["", "가설 (켬):", ""] + R1["hyp_new"]
    L += ["", "강건성 판정 줄 (끔 → 켬):", ""] + [f"- 끔: {x}" for x in R1["robust_old"]] + [f"- 켬: {x}" for x in R1["robust_new"]]
    L += ["", "## R2 v2.6 (9호선, 보고)", "", "| 군 | 끔 | 켬 |", "|---|---|---|"]
    for g in ("A", "B"):
        L.append(f"| {g} | {_sh((R2['old'] or {}).get(g))} | {_sh((R2['new'] or {}).get(g))} |")
    L += ["", "가설·기준 줄 (끔):", ""] + R2["hyp_old"] + ["", "가설·기준 줄 (켬):", ""] + R2["hyp_new"]
    L += ["", "## R3 v2.5·v2.4·v2.1·v2.2 (보고)", "", "v2.5 H4 (끔):", ""] + R3["h4_old"] + ["", "v2.5 H4 (켬):", ""] + R3["h4_new"]
    L += ["", "v2.4 구조적 회랑 상위 5 (끔):", ""] + R3["atlas_old"] + ["", "(켬):", ""] + R3["atlas_new"]
    L += ["", "v2.1 (끔 → 켬):", ""] + [f"- {x}" for x in R3["v21_old"]] + [f"- {x}" for x in R3["v21_new"]]
    L += ["", "v2.2 (끔 → 켬):", ""] + [f"- {x}" for x in R3["v22_old"]] + [f"- {x}" for x in R3["v22_new"]]
    L += ["", "## R4 같은 (OD, 시각) 의 변화 (v2.3, 보고)", ""]
    if R4:
        ct = R4["crosstab"]
        cols = sorted(ct)
        rows = sorted({r for c in ct.values() for r in c})
        L += [f"- 맞춘 행 {R4['n_merged']:,} (끔 {R4['n_old']:,} · 켬 {R4['n_new']:,}), **유형 바뀜 {R4['type_changed']:,}**",
              f"- 기준 경로 소요 차이 (켬 − 끔, 분): 평균 {R4['base_actual_diff']['mean']:+.3f}, "
              f"p05 {R4['base_actual_diff']['p05']:+.3f}, p95 {R4['base_actual_diff']['p95']:+.3f}, "
              f"최소 {R4['base_actual_diff']['min']:+.3f}, 최대 {R4['base_actual_diff']['max']:+.3f}, 0 아님 {R4['base_actual_diff']['nonzero']:,}",
              f"- 기준 경로 100%+ 노출 차이 평균 {R4['base_exposure100_diff']['mean']:+.3f}분, 0 아님 {R4['base_exposure100_diff']['nonzero']:,}",
              "", "| 끔 \\ 켬 | " + " | ".join(cols) + " |", "|---|" + "---|" * len(cols)]
        L += [f"| {r} | " + " | ".join(str(ct[c].get(r, 0)) for c in cols) + " |" for r in rows]
    L += ["", f"## R5 3-B ({TAG3B_OLD} ↔ {TAG3B_NEW}, 보고)", ""]
    if "error" in R5:
        L.append(f"- 비교 못 함: {R5['error']}")
    else:
        L += [f"- 확정 추천 바뀜 {R5.get('best_changed')}/{R5.get('compared')} (참고 경로 바뀜 {R5.get('ref_changed')})",
              f"- 기대 소요 차이 (켬 − 끔, 양쪽 확정 추천) {R5.get('expected_diff')}",
              f"- 상태 이동 {R5.get('status_transitions') or '없음'}",
              f"- p95 {R5.get('p95')}"]
    L += ["", "## 한계", "",
          "- 가설·판정 줄은 각 스크립트 보고서에서 그대로 옮겼다. 판정 기준은 각 사전 등록 그대로다.",
          "- 26(9호선 자료 생성)의 수요 proxy 보조 표는 다시 만들지 않았다.",
          "- 1~9호선 첫 대기는 배차÷2 기대값, 코레일은 30분 구간 E — 실제 열차 시각이 아니다.", ""]
    (REP / f"{name}.md").write_text("\n".join(L) + "\n", encoding="utf-8", newline="\n")
    (REP / f"{name}.json").write_text(json.dumps(S, ensure_ascii=False, indent=1, default=str) + "\n",
                                      encoding="utf-8", newline="\n")


if __name__ == "__main__":
    from yeoyuro_v2.proc import utf8_stdout       # D-117b: 패치가 출력을 받을 때 Windows cp1252 로 깨지지 않게
    utf8_stdout()
    raise SystemExit(main())
