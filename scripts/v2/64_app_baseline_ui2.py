"""
scripts/v2/64_app_baseline_ui2.py
=================================
D-119c: 혼잡 진단 4가지 선택지(지금·경로·시간·둘 다)를 st.metric 에서 같은 높이의 HTML 카드로 바꾼 뒤의 화면 기준값.

    python scripts/v2/64_app_baseline_ui2.py [--commit <기준 커밋>]

- 원래 기준값 app_baseline_g1.json(엔진) · D-118 화면 기준값 app_baseline_g1_ui.json 은 **읽기만** 한다.
- 사례마다 확인하고 하나라도 어긋나면 중단:
  1. 엔진 결과(경로·소요·혼잡·노출·환승·진단 판정) = 원래 기준값
  2. 새 화면 metric = D-118 화면 metric 에서 진단 카드 metric 만 빠진 것 (순서·값 그대로, 추천 카드 5개는 맨 앞 그대로)
  3. 빠진 개수 = 진단 칸 중 값이 있는 칸 수 × 3 (노출·소요·최대 혼잡) — 엔진 기준값에서 센다
- 결과: tests/fixtures/app_baseline_g1_ui2.json (이미 있으면 덮어쓰지 않고 중단).
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from yeoyuro_v2.proc import utf8_stdout   # noqa: E402
import app_harness as H                    # noqa: E402

SRC_ENGINE = ROOT / "tests" / "fixtures" / "app_baseline_g1.json"
SRC_SCREEN = ROOT / "tests" / "fixtures" / "app_baseline_g1_ui.json"
OUT = ROOT / "tests" / "fixtures" / "app_baseline_g1_ui2.json"


def is_subsequence(small, big) -> bool:
    it = iter(big)
    return all(any(x == y for y in it) for x in small)


def main() -> int:
    utf8_stdout()
    ap = argparse.ArgumentParser()
    ap.add_argument("--commit", default=None)
    a = ap.parse_args()
    if OUT.exists():
        print(f"[중단] {OUT.name} 이 이미 있습니다 — 기준값은 덮어쓰지 않습니다.")
        return 1
    eng0 = json.loads(SRC_ENGINE.read_text(encoding="utf-8"))
    scr0 = json.loads(SRC_SCREEN.read_text(encoding="utf-8"))
    commit = a.commit or subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
                                        capture_output=True, text=True).stdout.strip()
    out = {"commit": commit, "based_on": {"engine": [SRC_ENGINE.name, eng0["commit"]],
                                          "screen": [SRC_SCREEN.name, scr0["commit"]]},
           "note": "D-119c: 진단 4칸을 HTML 카드로 — 엔진 같음·추천/대안 카드 metric 같음·빠진 것은 진단 칸 metric 뿐(검사 통과)",
           "cases": {}}
    for c in H.CASES:
        cid = H.case_id(c)
        eng = H.engine_snapshot(c)
        if eng != eng0["cases"][cid]["engine"]:
            print(f"[중단] 엔진 결과가 원래 기준값과 다름: {cid}")
            return 1
        scr = H.screen_snapshot(H.search(c))
        if scr["exceptions"]:
            print("[중단] 화면 오류:", cid, scr["exceptions"])
            return 1
        old = [tuple(m) for m in scr0["cases"][cid]["screen"]["metrics"]]
        new = [tuple(m) for m in scr["metrics"]]
        cf = eng["counterfactual"]
        n_cf = 0 if cf is None or cf["type"] in ("calm", "invalid") else \
            3 * sum(1 for k in ("now", "route", "time", "joint") if cf[k]["actual"] is not None)
        ok = new[:5] == old[:5] and is_subsequence(new, old) and len(old) - len(new) == n_cf
        if not ok:
            print(f"[중단] 화면 숫자 검사 실패: {cid}\n  예전 {old}\n  새   {new}\n  진단 칸 metric {n_cf}")
            return 1
        out["cases"][cid] = {"engine": eng, "screen": scr}
        print(f"{cid:40s} 엔진 같음 · metric {len(old)}→{len(new)}개 (진단 칸 {n_cf}개 뺌) · 남은 값 같음")
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"저장: {OUT} (기준 커밋 {commit}, 사례 {len(out['cases'])}개)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
