"""
scripts/v2/59_compare_d115.py — D-115 결과 불변 속도 개선 판정 (d114a ↔ d115)
==============================================================================

기준: docs/v2/preregistration_d115.md 4절 (구현·측정 전 고정).

| 항목 | 내용 | 종류 |
|---|---|---|
| S1 | 원자료 모든 설정 파일(같은 이름 전부)에서 행 집합 같음 + 시간 열(sec·rss_mb·build) 뺀 모든 값 같음, 53 보고서 JSON 판정 값 같음 | 판정 (필수) |
| S2 | D-105 필수 기준 (55 G1 과 같은 식) | 판정 (필수) |
| S3 | d115 base p95 ≤ 2.0초 | 판정 (목표) |
| S4 | base p50·p95·최대·계산기 생성 시간, d115 ÷ d114a | 보고 |

실행 (사용자 PC, 53 --workers 8 --cand v4 --tag d115 가 끝난 뒤, 1분 안쪽 (미확인))
----
    python scripts/v2/59_compare_d115.py
    python scripts/v2/59_compare_d115.py --dry       # 연습 (임시 폴더, 보고 금지)

산출: reports/v2/d115_compare.{md,json}. 이미 있으면 멈춘다 (다시 하려면 --tag).
종료 코드: 0 = S1·S2 통과 (S3 은 보고서에), 1 = S1 또는 S2 실패.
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
NAME = "d115_compare"
OLD, NEW, BASE_TAG = "d114a", "d115", "b"
TARGET = 2.0
TIME_COLS = {"sec", "rss_mb", "build"}
JSON_TIME = {("base", "sec_mean"), ("base", "sec_p95"), ("base", "sec_max"), ("base", "build_max"), ("elapsed_sec",)}
KEYS = ["variant", "include_3b", "date", "hhmm", "o", "d"]


def load55():
    spec = importlib.util.spec_from_file_location("m55_d115", ROOT / "scripts" / "v2" / "55_compare_d111.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def raw_dir(tag: str) -> Path:
    return MARTS / f"korail_3b_eval_{tag}"


def raw_files(tag: str) -> dict:
    d = raw_dir(tag)
    if not d.exists():
        raise SystemExit(f"원자료 폴더가 없습니다: {d} (53 --cand v4 --tag {tag} 먼저)")
    return {f.name: f for f in sorted(d.glob("*.parquet")) if not f.name.endswith("_dry.parquet")}


def _norm(df: pd.DataFrame) -> pd.DataFrame:
    x = df.drop(columns=[c for c in df.columns if c in TIME_COLS])
    keys = [k for k in KEYS if k in x.columns]
    x = x.astype(object).where(x.notna(), None)
    return x.sort_values(keys, kind="mergesort").reset_index(drop=True)[sorted(x.columns)], keys


def compare_file(a: pd.DataFrame, b: pd.DataFrame) -> dict:
    """같은 설정 파일 하나: 행 수·열·행별 값."""
    na, ka = _norm(a)
    nb, kb = _norm(b)
    out = {"rows": [len(a), len(b)], "cols_same": list(na.columns) == list(nb.columns)}
    if not out["cols_same"]:
        out.update(diff_rows=None, cols=[sorted(set(na.columns) ^ set(nb.columns))])
        return out
    if len(na) != len(nb) or not na[ka].equals(nb[ka]):
        out["diff_rows"] = None
        out["key_same"] = False
        return out
    out["key_same"] = True
    neq = (na != nb) & ~(na.isna() & nb.isna())
    rows = neq.any(axis=1)
    out["diff_rows"] = int(rows.sum())
    out["diff_cols"] = {c: int(v) for c, v in neq.sum().items() if v}
    if out["diff_rows"]:
        i = int(rows.idxmax())
        out["first"] = {"key": {k: na.at[i, k] for k in ka},
                        "cols": {c: [str(na.at[i, c])[:120], str(nb.at[i, c])[:120]] for c in out["diff_cols"]}}
    return out


def strip_json(J: dict) -> dict:
    x = copy.deepcopy(J)
    for path in JSON_TIME:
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
            if k not in a or k not in b:
                out.append(f"{p}.{k} (한쪽에만)")
            else:
                out += json_diff(a[k], b[k], f"{p}.{k}")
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
    m55 = load55()
    J = {}
    for t in (OLD, NEW, BASE_TAG):
        f = REP / f"korail_3b_eval_{t}.json"
        if not f.exists():
            raise SystemExit(f"보고서가 없습니다: {f}")
        J[t] = json.loads(f.read_text(encoding="utf-8"))
    for t in (OLD, NEW):
        if J[t].get("cand") != "v4":
            raise SystemExit(f"{t} 보고서의 후보 탐색 설정이 v4 가 아닙니다: {J[t].get('cand')}")
    fa, fb = raw_files(OLD), raw_files(NEW)
    files = {}
    for n in sorted(set(fa) | set(fb)):
        if n not in fa or n not in fb:
            files[n] = {"missing": "d114a" if n not in fa else "d115"}
            continue
        files[n] = compare_file(pd.read_parquet(fa[n]), pd.read_parquet(fb[n]))
    jd = json_diff(strip_json(J[OLD]), strip_json(J[NEW]))
    s1_files = bool(files) and all("missing" not in v and v.get("cols_same") and v.get("key_same")
                                   and v.get("diff_rows") == 0 for v in files.values())
    s1 = s1_files and not jd
    s2 = m55.gate_g1(J[NEW], J[BASE_TAG])
    sec = {}
    for t in (OLD, NEW):
        b = pd.read_parquet(raw_dir(t) / "base.parquet")
        b = b[b.status != "error"]
        B = J[t].get("base") or {}
        sec[t] = {"p50": float(b.sec.median()), "p95": B.get("sec_p95"), "max": B.get("sec_max"),
                  "build_max": B.get("build_max"), "elapsed_sec": J[t].get("elapsed_sec")}
    p95 = sec[NEW]["p95"]
    s3 = p95 is not None and p95 <= TARGET
    ratio = {k: (sec[NEW][k] / sec[OLD][k] if sec[OLD].get(k) and sec[NEW].get(k) is not None else None)
             for k in ("p50", "p95", "max", "elapsed_sec")}
    S = {"S1": {"pass": s1, "files": files, "json_diff": jd}, "S2": s2, "S3": {"pass": s3, "p95": p95, "target": TARGET},
         "S4": {"sec": sec, "ratio": ratio}, "dry": a.dry,
         "verdict": ("채택" if s1 and s2["pass"] and s3 else
                     "코드 유지·목표 미달" if s1 and s2["pass"] else "채택 안 함")}
    write(S, dest, name)
    print(f"  S1 결과 동일 {'통과' if s1 else '실패'} · S2 필수 기준 {'통과' if s2['pass'] else '실패'} · "
          f"S3 p95 {sec[OLD]['p95']:.3f} → {p95:.3f}초 ({'≤' if s3 else '>'} {TARGET}) → {S['verdict']}", flush=True)
    print(f"  보고서: {dest / (name + '.md')}" + ("  (연습 — 보고 금지)" if a.dry else ""), flush=True)
    return 0 if s1 and s2["pass"] else 1


def _f(x, n=3):
    return "—" if x is None else (f"{x:.{n}f}" if isinstance(x, float) else str(x))


def write(S: dict, dest: Path, name: str) -> None:
    ok = lambda b: "✓" if b else "✗"
    s1, s2, s3, s4 = S["S1"], S["S2"], S["S3"], S["S4"]
    o, n = s4["sec"][OLD], s4["sec"][NEW]
    L = [f"# D-115 비교 — 결과 불변 속도 개선 ({OLD} ↔ {NEW})" + (" (연습, 보고 금지)" if S["dry"] else ""), "",
         "기준: [docs/v2/preregistration_d115.md](../../docs/v2/preregistration_d115.md) 4절 (구현·측정 전 고정).", "",
         f"## 판정: **{S['verdict']}**", "",
         "| 항목 | 값 | 결과 |", "|---|---|---|",
         f"| S1 결과 동일 | 설정 파일 {len(s1['files'])}개, 행 불일치 "
         f"{sum((v.get('diff_rows') or 0) for v in s1['files'].values())}, JSON 판정 값 차이 {len(s1['json_diff'])} | "
         f"**{'통과' if s1['pass'] else '실패'}** |",
         f"| S2 D-105 필수 기준 | {', '.join(f'{k} {ok(v)}' for k, v in s2['items'].items())} | "
         f"**{'통과' if s2['pass'] else '실패'}** |",
         f"| S3 base p95 ≤ {s3['target']}초 | {_f(o['p95'])} → **{_f(s3['p95'])}초** | **{'통과' if s3['pass'] else '실패'}** |", "",
         "## S4 시간 (보고)", "", f"| 항목 | {OLD} | {NEW} | 비율 |", "|---|---|---|---|"]
    for k, lab in (("p50", "p50 (초)"), ("p95", "p95 (초)"), ("max", "최대 (초)"), ("elapsed_sec", "53 전체 실행 (초)")):
        L.append(f"| {lab} | {_f(o.get(k))} | {_f(n.get(k))} | {_f(s4['ratio'].get(k), 2)} |")
    L.append(f"| 계산기 생성 최대 (초) | {_f(o.get('build_max'))} | {_f(n.get('build_max'))} | — |")
    L += ["", "## S1 설정 파일별", "", "| 파일 | 행 수 | 열 같음 | 키 같음 | 값 다른 행 |", "|---|---|---|---|---|"]
    for f, v in s1["files"].items():
        if "missing" in v:
            L.append(f"| {f} | {v['missing']} 에 없음 | — | — | — |")
        else:
            L.append(f"| {f} | {v['rows'][0]} / {v['rows'][1]} | {ok(v['cols_same'])} | {ok(v.get('key_same'))} | "
                     f"{v.get('diff_rows')} |")
    bad = {f: v for f, v in s1["files"].items() if v.get("diff_rows")}
    if bad or s1["json_diff"]:
        L += ["", "### 다른 곳 (첫 행)", ""]
        L += [f"- {f}: 열 {v['diff_cols']} · 첫 행 {v.get('first')}" for f, v in bad.items()]
        L += [f"- JSON {p}" for p in s1["json_diff"][:30]]
    L += ["", "## 한계", "",
          "- 시간은 53 실행 중 작업자 8개가 동시에 잰 값이라 PC 상태에 따라 흔들린다. 같은 코드 반복 실행 간 차이는 재지 않았다.",
          "- 공개 앱(3-B 없음)의 3-A 켬 계산 시간은 따로 재지 않았다.", ""]
    (dest / f"{name}.md").write_text("\n".join(L) + "\n", encoding="utf-8", newline="\n")
    (dest / f"{name}.json").write_text(json.dumps(S, ensure_ascii=False, indent=1, default=str) + "\n",
                                       encoding="utf-8", newline="\n")


if __name__ == "__main__":
    raise SystemExit(main())
