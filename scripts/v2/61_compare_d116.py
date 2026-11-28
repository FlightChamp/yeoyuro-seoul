"""
scripts/v2/61_compare_d116.py — D-116 판정: 결정성 고친 53 으로 Yen v1 ↔ fast 같은 조건 비교
================================================================================================

기준: docs/v2/preregistration_d116.md 4절 (D-115d 구현·측정 전 고정).

| 항목 | 내용 | 종류 |
|---|---|---|
| T0 | d116v1 원자료 = d114a 원자료 (모든 설정 파일, 고유 키 정렬 뒤, 시간 열 제외) | 판정 (필수) |
| T1 | d116v1 원자료 = d116f 원자료 (**정렬 없이** 행 순서 포함, 시간 열 제외) + 53 JSON 보기 목록까지 전부 같음 (제외 = elapsed_sec·yen·base 시간 4개) | 판정 (필수) |
| T2 | d116f D-105 필수 기준 (55 G1 과 같은 식) | 판정 (필수) |
| T3 | d116f base p95 ≤ 2.0초 | 판정 (목표) |
| T4 | base p50·p95·최대·53 전체 시간, fast ÷ v1 | 보고 |

실행 (사용자 PC, 두 53 실행이 끝난 뒤, 1분 안쪽 (미확인))
----
    python scripts/v2/61_compare_d116.py
    python scripts/v2/61_compare_d116.py --dry       # 연습 (임시 폴더, 보고 금지)

산출: reports/v2/d116_compare.{md,json}. 이미 있으면 멈춘다 (다시 하려면 --tag).
종료 코드: 0 = T0·T1·T2 통과 (T3 은 보고서에), 1 = 하나라도 실패.
"""
from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT)]
REP = ROOT / "reports" / "v2"
MARTS = ROOT / "data" / "marts" / "v2"
NAME = "d116_compare"
REF, V1, FAST, BASE_TAG = "d114a", "d116v1", "d116f", "b"
TARGET = 2.0
TIME_COLS = ["sec", "rss_mb", "build"]
JSON_SKIP = [("elapsed_sec",), ("yen",), ("base", "sec_mean"), ("base", "sec_p95"), ("base", "sec_max"),
             ("base", "build_max")]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def raw_files(tag: str) -> dict:
    d = MARTS / f"korail_3b_eval_{tag}"
    if not d.exists():
        raise SystemExit(f"원자료 폴더가 없습니다: {d}")
    return {f.name: f for f in sorted(d.glob("*.parquet")) if not f.name.endswith("_dry.parquet")}


def exact_file(a: pd.DataFrame, b: pd.DataFrame) -> dict:
    """정렬 없이 그대로 비교 (행 순서 포함, 시간 열 제외)."""
    x = a.drop(columns=[c for c in TIME_COLS if c in a.columns]).reset_index(drop=True)
    y = b.drop(columns=[c for c in TIME_COLS if c in b.columns]).reset_index(drop=True)
    out = {"rows": [len(a), len(b)], "cols_same": list(x.columns) == list(y.columns)}
    if not out["cols_same"] or len(x) != len(y):
        out["equal"] = False
        return out
    out["equal"] = bool(x.equals(y))
    if not out["equal"]:
        xo, yo = x.astype(object).where(x.notna(), None), y.astype(object).where(y.notna(), None)
        neq = (xo != yo).any(axis=1)
        out["diff_rows"] = int(neq.sum())
        if neq.any():
            i = int(neq.idxmax())
            out["first"] = {c: [str(xo.at[i, c])[:120], str(yo.at[i, c])[:120]] for c in x.columns
                            if xo.at[i, c] != yo.at[i, c]}
            out["first_key"] = {k: xo.at[i, k] for k in ("variant", "date", "hhmm", "o", "d") if k in x.columns}
        else:
            out["diff_rows"] = 0
            out["note"] = "값은 같고 자료형만 다름"
    return out


def strip_json(J: dict) -> dict:
    x = copy.deepcopy(J)
    for path in JSON_SKIP:
        d = x
        for k in path[:-1]:
            d = d.get(k, {}) if isinstance(d, dict) else {}
        if isinstance(d, dict):
            d.pop(path[-1], None)
    return x


def json_diff(a, b, p="") -> list:
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b), key=str):
            out += [f"{p}.{k} (한쪽에만)"] if (k not in a or k not in b) else json_diff(a[k], b[k], f"{p}.{k}")
        return out
    return [] if a == b else [p]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--tag", default="")
    a = ap.parse_args()
    name = NAME + (f"_{a.tag}" if a.tag else "")
    dest = Path(tempfile.gettempdir()) / f"{NAME}_dry" if a.dry else REP
    dest.mkdir(parents=True, exist_ok=True)
    if not a.dry and (REP / f"{name}.md").exists():
        raise SystemExit(f"{name}.md 가 이미 있습니다 — 덮어쓰지 않습니다 (다시 하려면 --tag).")
    m55 = _load("m55_d116", "scripts/v2/55_compare_d111.py")
    m59 = _load("m59_d116", "scripts/v2/59_compare_d115.py")
    J = {}
    for t in (REF, V1, FAST, BASE_TAG):
        f = REP / f"korail_3b_eval_{t}.json"
        if not f.exists():
            raise SystemExit(f"보고서가 없습니다: {f}")
        J[t] = json.loads(f.read_text(encoding="utf-8"))
    want = {V1: "v1", FAST: "fast"}
    for t in (V1, FAST):
        if J[t].get("cand") != "v4" or J[t].get("yen") != want[t]:
            raise SystemExit(f"{t} 보고서 설정이 다릅니다: cand {J[t].get('cand')} · yen {J[t].get('yen')} "
                             f"(기대 v4 · {want[t]})")
    fr, f1, ff = raw_files(REF), raw_files(V1), raw_files(FAST)
    names = sorted(set(fr) | set(f1) | set(ff))
    t0f, t1f = {}, {}
    for n in names:
        if n not in fr or n not in f1:
            t0f[n] = {"missing": REF if n not in fr else V1}
        else:
            t0f[n] = m59.compare_file(pd.read_parquet(fr[n]), pd.read_parquet(f1[n]))
        if n not in f1 or n not in ff:
            t1f[n] = {"missing": V1 if n not in f1 else FAST, "equal": False}
        else:
            t1f[n] = exact_file(pd.read_parquet(f1[n]), pd.read_parquet(ff[n]))
    t0 = bool(t0f) and all("missing" not in v and v.get("cols_same") and v.get("key_same") and v.get("diff_rows") == 0
                           for v in t0f.values())
    jd = json_diff(strip_json(J[V1]), strip_json(J[FAST]))
    t1 = bool(t1f) and all(v.get("equal") for v in t1f.values()) and not jd
    t2 = m55.gate_g1(J[FAST], J[BASE_TAG])
    sec = {}
    for t in (V1, FAST):
        b = pd.read_parquet(MARTS / f"korail_3b_eval_{t}" / "base.parquet")
        b = b[b.status != "error"]
        B = J[t].get("base") or {}
        sec[t] = {"p50": float(b.sec.median()), "p95": B.get("sec_p95"), "max": B.get("sec_max"),
                  "build_max": B.get("build_max"), "elapsed_sec": J[t].get("elapsed_sec")}
    p95 = sec[FAST]["p95"]
    t3 = p95 is not None and p95 <= TARGET
    ratio = {k: (sec[FAST][k] / sec[V1][k] if sec[V1].get(k) and sec[FAST].get(k) is not None else None)
             for k in ("p50", "p95", "max", "elapsed_sec")}
    if not t0:
        verdict = "측정 무효 (T0 실패 — 결정성 수정이 결과를 바꿈, 원인 조사)"
    elif not (t1 and t2["pass"]):
        verdict = "채택 안 함"
    elif t3:
        verdict = "fast 채택"
    else:
        verdict = "v1 유지·목표 미달 (fast 는 실험 코드로 보존)"
    S = {"T0": {"pass": t0, "files": t0f}, "T1": {"pass": t1, "files": t1f, "json_diff": jd},
         "T2": t2, "T3": {"pass": t3, "p95": p95, "target": TARGET}, "T4": {"sec": sec, "ratio": ratio},
         "verdict": verdict, "dry": a.dry}
    write(S, dest, name)
    ok = lambda b: "통과" if b else "실패"
    print(f"  T0 재현 {ok(t0)} · T1 결과 동일 {ok(t1)} · T2 필수 기준 {ok(t2['pass'])} · "
          f"T3 p95 v1 {sec[V1]['p95']:.3f} / fast {p95:.3f}초 ({'≤' if t3 else '>'} {TARGET}) → {verdict}", flush=True)
    print(f"  보고서: {dest / (name + '.md')}" + ("  (연습 — 보고 금지)" if a.dry else ""), flush=True)
    return 0 if (t0 and t1 and t2["pass"]) else 1


def _f(x, n=3):
    return "—" if x is None else (f"{x:.{n}f}" if isinstance(x, float) else str(x))


def write(S: dict, dest: Path, name: str) -> None:
    ok = lambda b: "✓" if b else "✗"
    t0, t1, t2, t3, t4 = S["T0"], S["T1"], S["T2"], S["T3"], S["T4"]
    o, n = t4["sec"][V1], t4["sec"][FAST]
    L = [f"# D-116 비교 — Yen v1 ({V1}) ↔ fast ({FAST}), 기준 재현 {REF}" + (" (연습, 보고 금지)" if S["dry"] else ""), "",
         "기준: [docs/v2/preregistration_d116.md](../../docs/v2/preregistration_d116.md) 4절 (D-115d 구현·측정 전 고정).", "",
         f"## 판정: **{S['verdict']}**", "",
         "| 항목 | 값 | 결과 |", "|---|---|---|",
         f"| T0 재현 ({V1} = {REF}, 정렬 뒤) | 설정 파일 {len(t0['files'])}개, 값 다른 행 "
         f"{sum((v.get('diff_rows') or 0) for v in t0['files'].values())} | **{'통과' if t0['pass'] else '실패'}** |",
         f"| T1 결과 동일 ({V1} = {FAST}, 행 순서 포함 + JSON 전부) | 파일 {sum(1 for v in t1['files'].values() if v.get('equal'))}"
         f"/{len(t1['files'])} 같음, JSON 차이 {len(t1['json_diff'])} | **{'통과' if t1['pass'] else '실패'}** |",
         f"| T2 D-105 필수 기준 ({FAST}) | {', '.join(f'{k} {ok(v)}' for k, v in t2['items'].items())} | "
         f"**{'통과' if t2['pass'] else '실패'}** |",
         f"| T3 fast base p95 ≤ {t3['target']}초 | v1 {_f(o['p95'])} · fast **{_f(t3['p95'])}초** | "
         f"**{'통과' if t3['pass'] else '실패'}** |", "",
         "## T4 시간 (보고)", "", "| 항목 | v1 | fast | fast ÷ v1 |", "|---|---|---|---|"]
    for k, lab in (("p50", "p50 (초)"), ("p95", "p95 (초)"), ("max", "최대 (초)"), ("elapsed_sec", "53 전체 실행 (초)")):
        L.append(f"| {lab} | {_f(o.get(k))} | {_f(n.get(k))} | {_f(t4['ratio'].get(k), 2)} |")
    L.append(f"| 계산기 생성 최대 (초) | {_f(o.get('build_max'))} | {_f(n.get('build_max'))} | — |")
    L += ["", "## 설정 파일별", "", f"| 파일 | T0 행 수 ({REF} / {V1}) | T0 값 다른 행 | T1 그대로 같음 |", "|---|---|---|---|"]
    for f in t1["files"]:
        a, b = t0["files"].get(f, {}), t1["files"][f]
        L.append(f"| {f} | {'/'.join(map(str, a.get('rows', ['—'])))} | "
                 f"{a.get('missing', a.get('diff_rows'))} | {ok(b.get('equal'))}"
                 + (f" ({b['missing']} 에 없음)" if b.get("missing") else "") + " |")
    bad0 = {f: v for f, v in t0["files"].items() if v.get("diff_rows")}
    bad1 = {f: v for f, v in t1["files"].items() if not v.get("equal")}
    if bad0 or bad1 or t1["json_diff"]:
        L += ["", "### 다른 곳", ""]
        L += [f"- T0 {f}: 열 {v.get('diff_cols')} · 첫 행 {v.get('first')}" for f, v in bad0.items()]
        L += [f"- T1 {f}: 다른 행 {v.get('diff_rows')} · 첫 행 {v.get('first_key')} {v.get('first')} {v.get('note', '')}"
              for f, v in bad1.items()]
        L += [f"- T1 JSON {p}" for p in t1["json_diff"][:30]]
    L += ["", "## 한계", "",
          "- 시간은 작업자 8개가 동시에 잰 값이다. v1·fast 를 연달아 한 번씩만 돌렸으므로 실행 간 흔들림은 재지 않았다.",
          f"- T0 는 {REF}(옛 53, 행 순서 무작위)와 비교하므로 행을 정렬한 뒤 비교했다. T1 만 행 순서까지 본다.",
          "- 두 실행이 같은 커밋이었는지는 이 스크립트가 확인하지 못한다 (사전 등록 3절).", ""]
    (dest / f"{name}.md").write_text("\n".join(L) + "\n", encoding="utf-8", newline="\n")
    (dest / f"{name}.json").write_text(json.dumps(S, ensure_ascii=False, indent=1, default=str) + "\n",
                                       encoding="utf-8", newline="\n")


if __name__ == "__main__":
    raise SystemExit(main())
