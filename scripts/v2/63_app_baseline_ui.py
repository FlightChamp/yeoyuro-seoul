"""
scripts/v2/63_app_baseline_ui.py
================================
D-118 (UI Polish 묶음 A): 화면 문구·KPI 배치를 바꾼 뒤의 **화면 기준값**을 새 파일로 만든다.

    python scripts/v2/63_app_baseline_ui.py [--commit <기준 커밋>]

- 원래 기준값 tests/fixtures/app_baseline_g1.json 은 **읽기만** 한다 (덮어쓰지 않음).
- 사례마다 엔진 결과(경로·소요·혼잡·노출·환승·판정)가 원래 기준값과 **완전히 같아야** 진행한다. 하나라도 다르면 중단.
- 화면 metric 은 이름만 바뀌고 숫자는 그대로인지 RENAMED 표로 확인한다. 다르면 중단.
  (혼잡 반영 환산시간은 KPI 칸에서 보조 줄로 옮겼으므로 그 줄에 같은 숫자가 있는지 확인한다.)
- 결과: tests/fixtures/app_baseline_g1_ui.json (이미 있으면 덮어쓰지 않고 중단).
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

SRC = ROOT / "tests" / "fixtures" / "app_baseline_g1.json"
OUT = ROOT / "tests" / "fixtures" / "app_baseline_g1_ui.json"

# 예전 metric 이름 → 새 이름 (숫자는 같아야 함)
RENAMED = {"예상 소요시간": "예상 소요시간", "최대 기대 혼잡도": "최대 예상 혼잡도", "환승": "환승",
           "100%+ 혼잡 노출": "혼잡도 100% 이상 노출", "판정": "판정"}
MOVED_TO_CAPTION = {"쾌적 체감시간": "혼잡 반영 환산시간"}


def check_numbers(old_metrics, new_metrics, captions) -> list[str]:
    """예전 화면 숫자가 새 화면에 그대로 있는지. 문제 목록 (빈 목록 = 통과)."""
    bad = []
    new = [tuple(m) for m in new_metrics]
    pos = 0
    for lab, val, delta in old_metrics:
        if lab in MOVED_TO_CAPTION:
            want = "%s %s" % (MOVED_TO_CAPTION[lab], val)
            if not any(want in c for c in captions):
                bad.append(f"{lab}={val} 이 보조 줄에 없음")
            continue
        if lab not in RENAMED:
            bad.append(f"알 수 없는 예전 metric: {lab}")
            continue
        hit = next((i for i in range(pos, len(new)) if new[i][0] == RENAMED[lab]), None)
        if hit is None or (new[hit][1], new[hit][2]) != (val, delta):
            bad.append(f"{lab}={val}{delta} → {new[hit] if hit is not None else '없음'}")
        else:
            pos = hit + 1
    return bad


def main() -> int:
    utf8_stdout()
    ap = argparse.ArgumentParser()
    ap.add_argument("--commit", default=None, help="기록할 기준 커밋 (기본 = git HEAD)")
    a = ap.parse_args()
    if OUT.exists():
        print(f"[중단] {OUT.name} 이 이미 있습니다 — 기준값은 덮어쓰지 않습니다.")
        return 1
    src = json.loads(SRC.read_text(encoding="utf-8"))
    commit = a.commit or subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
                                        capture_output=True, text=True).stdout.strip()
    out = {"commit": commit, "based_on": {"file": SRC.name, "commit": src["commit"]},
           "note": "D-118 UI 묶음 A: 엔진 부분은 based_on 과 같음(검사 통과), 화면 부분만 새로 저장", "cases": {}}
    fails = 0
    for c in H.CASES:
        cid = H.case_id(c)
        ref = src["cases"][cid]
        eng = H.engine_snapshot(c)
        if eng != ref["engine"]:
            print(f"[중단] 엔진 결과가 원래 기준값과 다름: {cid}")
            return 1
        at = H.search(c)
        scr = H.screen_snapshot(at)
        if scr["exceptions"]:
            print("[중단] 화면 오류:", cid, scr["exceptions"])
            return 1
        caps = [x.value for x in at.caption]
        bad = check_numbers(ref["screen"]["metrics"], scr["metrics"], caps)
        status = "숫자 같음" if not bad else "숫자 다름: " + "; ".join(bad)
        fails += bool(bad)
        out["cases"][cid] = {"engine": eng, "screen": scr,
                             "changed_labels": sorted({m[0] for m in scr["metrics"]} - {m[0] for m in ref["screen"]["metrics"]})}
        print(f"{cid:40s} 엔진 같음 · 화면 metric {len(ref['screen']['metrics'])}→{len(scr['metrics'])}개 · {status}")
    if fails:
        print(f"[중단] 숫자가 바뀐 사례 {fails}개 — 표시만 바꾸는 패치가 아닙니다.")
        return 1
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"저장: {OUT} (기준 커밋 {commit}, 사례 {len(out['cases'])}개, 원래 기준값 {src['commit']} 은 그대로)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
