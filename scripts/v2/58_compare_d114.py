"""
scripts/v2/58_compare_d114.py — D-114 (사후, D-105 4-3 C4) 환승 5연결 U 교체 뒤 결과 비교
=========================================================================================

비교: d111 (53 --cand v4 --tag d111, 교체 전) ↔ d114a (53 --cand v4 --tag d114a, 교체 뒤, D-114a). 기본 실행(base) 원자료끼리.
판정 기준은 D-114 기록(docs/v2/d114_transfer_u.md 3절)에 결과 전에 고정했다.

| 항목 | 내용 | 종류 |
|---|---|---|
| R1 | D-105 필수 기준 (55 의 G1 과 같은 식: B1·B2·B3·B7·B10·B11·B13·오류·빈칸 정차) | **판정** |
| R2 | 바뀐 5연결을 지나는 확정 추천 수 (교체 전 / 뒤) | 보고 |
| R3 | 확정 추천 바뀜 수, 기대 소요 차이 분포, 상태 이동 | 보고 (좋아짐·나빠짐 판정 안 함 — 보행 값 자체가 바뀌었기 때문) |
| R4 | C3 추가 검증 대상 목록 (교체 뒤) | 보고 |
| R5 | plan 1회 시간 p50·p95·최대 | 보고 |

실행 (사용자 PC, 53 d114a 가 끝난 뒤, 1분 안쪽 (미확인))
----
    python scripts/v2/58_compare_d114.py
    python scripts/v2/58_compare_d114.py --dry       # 연습 (임시 폴더에 저장, 보고 금지)

산출: reports/v2/d114a_compare.{md,json}. 이미 있으면 멈춘다 (덮어쓰기 금지, 다시 하려면 --tag).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT)]
REP = ROOT / "reports" / "v2"
NAME = "d114a_compare"
# D-114a: 효창공원앞 방향 짝을 채운 뒤 새 태그 d114a 로 다시 돈다 (d114 는 중간 결과가 섞일 수 있어 쓰지 않음)
OLD_TAG, NEW_TAG, BASE_TAG = "d111", "d114a", "b"
# D-114 에서 B → U 로 바꾼 연결: (역, 노선 노드 접두어 둘)
CHANGED = {"효창공원앞 6↔GJ": ("효창공원앞", {"6", "GJ"}), "홍대입구 2↔GJ": ("홍대입구", {"2", "GJ"}),
           "선릉 2↔SB": ("선릉", {"2", "SB"}), "상봉 7↔GJ": ("상봉", {"7", "GJ"}), "도곡 3↔SB": ("도곡", {"3", "SB"})}


def load55():
    spec = importlib.util.spec_from_file_location("m55_d114", ROOT / "scripts" / "v2" / "55_compare_d111.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _pre(node: str) -> str:
    p = node.split("_", 1)[0]
    return "9" if p in ("9L", "9X") else p


def transfers_in(path: str) -> list[str]:
    """경로(노드 '|' 연결)가 지나는 D-114 교체 연결 이름."""
    out = []
    p = (path or "").split("|")
    for u, v in zip(p, p[1:]):
        if "_" not in u or "_" not in v:
            continue
        su, sv = u.split("_", 1)[1].split("@")[0], v.split("_", 1)[1].split("@")[0]
        if su != sv:
            continue
        for name, (st, lines) in CHANGED.items():
            if su == st and {_pre(u), _pre(v)} == lines:
                out.append(name)
    return out


def count_use(df) -> dict:
    c: Counter = Counter()
    for p in df.best_path.fillna(""):
        for t in set(transfers_in(p)):
            c[t] += 1
    return {k: int(c[k]) for k in CHANGED}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--tag", default="", help="다시 만들 때 꼬리표 (첫 보고서는 덮어쓰지 않음)")
    a = ap.parse_args()
    name = NAME + (f"_{a.tag}" if a.tag else "")
    dest = Path(tempfile.gettempdir()) / f"{NAME}_dry" if a.dry else REP
    dest.mkdir(parents=True, exist_ok=True)
    if not a.dry and (REP / f"{name}.md").exists():
        raise SystemExit(f"{name}.md 가 이미 있습니다 — 덮어쓰지 않습니다 (다시 하려면 --tag).")
    m55 = load55()
    js = {t: REP / f"korail_3b_eval_{t}.json" for t in (OLD_TAG, NEW_TAG, BASE_TAG)}
    for t, f in js.items():
        if not f.exists():
            raise SystemExit(f"보고서가 없습니다: {f} (53 --cand v4 --tag {t} 먼저)")
    J = {t: json.loads(f.read_text(encoding="utf-8")) for t, f in js.items()}
    for t in (OLD_TAG, NEW_TAG):
        if J[t].get("cand") != "v4":
            raise SystemExit(f"{t} 보고서의 후보 탐색 설정이 v4 가 아닙니다: {J[t].get('cand')}")
    old, new = m55.read_base(OLD_TAG), m55.read_base(NEW_TAG)
    r1 = m55.gate_g1(J[NEW_TAG], J[BASE_TAG])
    C = m55.compare_frames(old, new)
    use = {OLD_TAG: count_use(old[old.status != "error"]), NEW_TAG: count_use(new[new.status != "error"])}
    c3 = (J[NEW_TAG].get("B5") or {}).get("C3") or {}
    c3_old = (J[OLD_TAG].get("B5") or {}).get("C3") or {}
    sec = {t: {"p50": m55.dist(df.sec[df.status != "error"]).get("median"),
               "p95": (J[t].get("base") or {}).get("sec_p95"), "max": (J[t].get("base") or {}).get("sec_max")}
           for t, df in ((OLD_TAG, old), (NEW_TAG, new))}
    S = {"R1": r1, "use": use, "compare": {k: v for k, v in C.items() if k != "changed_keys"},
         "changed_keys": C["changed_keys"], "C3_new": c3, "C3_old": c3_old, "sec": sec,
         "status": {t: (J[t].get("base") or {}).get("status") for t in (OLD_TAG, NEW_TAG)}, "dry": a.dry}
    write(S, dest, name)
    print(f"  R1 {'통과' if r1['pass'] else '실패'} · 확정 추천 바뀜 {C['best_changed']}/{C['compared']} · "
          f"p95 {sec[OLD_TAG]['p95']} → {sec[NEW_TAG]['p95']}", flush=True)
    print(f"  보고서: {dest / (name + '.md')}" + ("  (연습 — 보고 금지)" if a.dry else ""), flush=True)
    return 0 if r1["pass"] else 1


def _f(x, n=3):
    return "—" if x is None else (f"{x:.{n}f}" if isinstance(x, float) else str(x))


def write(S: dict, dest: Path, name: str) -> None:
    r1, C = S["R1"], S["compare"]
    ok = lambda b: "✓" if b else "✗"
    L = [f"# D-114 비교 — 환승 5연결 U 교체 전({OLD_TAG}) ↔ 뒤({NEW_TAG})" + (" (연습, 보고 금지)" if S["dry"] else ""), "",
         "기준: [docs/v2/d114_transfer_u.md](../../docs/v2/d114_transfer_u.md) 3절 (결과 전 고정). "
         "R1 만 판정, 나머지는 보고.", "",
         "| 항목 | 값 | 결과 |", "|---|---|---|",
         f"| R1 D-105 필수 기준 ({NEW_TAG}) | {', '.join(f'{k} {ok(v)}' for k, v in r1['items'].items())} · p95 {_f(r1['p95'])} | "
         f"**{'통과' if r1['pass'] else '실패'}** |",
         f"| R3 확정 추천 바뀜 | {C['best_changed']}/{C['compared']} (참고 경로 바뀜 {C['ref_changed']}) | 보고 |",
         f"| R3 기대 소요 차이 ({NEW_TAG} − {OLD_TAG}, 양쪽 확정 추천) | {C['expected_diff']} | 보고 |",
         f"| R3 상태 이동 | {C['status_transitions'] or '없음'} | 보고 |",
         f"| R5 plan 1회 시간 p50 / p95 / 최대 (초) | d111 {_f(S['sec'][OLD_TAG]['p50'])} / {_f(S['sec'][OLD_TAG]['p95'])} / "
         f"{_f(S['sec'][OLD_TAG]['max'])} → {NEW_TAG} {_f(S['sec'][NEW_TAG]['p50'])} / {_f(S['sec'][NEW_TAG]['p95'])} / "
         f"{_f(S['sec'][NEW_TAG]['max'])} | 보고 |", "",
         "## R2 바뀐 연결을 지나는 확정 추천 수", "", f"| 연결 | {OLD_TAG} | {NEW_TAG} |", "|---|---|---|"]
    L += [f"| {k} | {S['use'][OLD_TAG][k]} | {S['use'][NEW_TAG][k]} |" for k in CHANGED]
    L += ["", "## R4 C3 추가 검증 대상", "",
          f"- 교체 전 ({OLD_TAG}): {S['C3_old'].get('flagged')}",
          f"- 교체 뒤 ({NEW_TAG}): {S['C3_new'].get('flagged')} · 연결별 바뀐 OD {S['C3_new'].get('by_transfer')}", "",
          "## 상태 (base)", "", f"- {OLD_TAG}: {S['status'][OLD_TAG]}", f"- {NEW_TAG}: {S['status'][NEW_TAG]}", "",
          "## 한계", "",
          "- 지도 앱 값은 정수 분 표시값이고 앱 하나(카카오지하철)에서 읽었다. 반올림 폭(±0.5분)만큼 불확실하다.",
          "- 확정 추천이 바뀐 것은 보행 입력값이 바뀐 결과라, 좋아짐·나빠짐으로 판정하지 않는다.",
          "- 시간은 53 실행 중 작업자 여럿이 동시에 잰 값 — PC 상태가 다르면 d111 과 직접 비교하기 어렵다.", ""]
    (dest / f"{name}.md").write_text("\n".join(L) + "\n", encoding="utf-8", newline="\n")
    (dest / f"{name}.json").write_text(json.dumps(S, ensure_ascii=False, indent=1, default=str) + "\n",
                                       encoding="utf-8", newline="\n")


if __name__ == "__main__":
    raise SystemExit(main())
