"""
scripts/v2/67_check_repo_private.py — 이 저장소(origin)가 GitHub 에서 비공개인지 확인 (D-123)
==========================================================================================

D-123 으로 3-B 정차표(data/marts/v2/korail_3b/stop_times.parquet)를 이 저장소에 커밋한다.
이용 허락(공항철도 포함)이 확인될 때까지 저장소는 비공개여야 하므로, 커밋·push 전에 토큰 없이 확인한다.
  - 인증 없이 404  → 비공개(또는 없음) → 통과
  - 200            → 공개 → 멈춤 (GitHub 에서 Private 으로 바꾼 뒤 다시)
  - 네트워크 실패   → 멈춤 (확인 못 하면 진행하지 않음)
그다음 커밋할 정차표가 있고 운영사별 검사(D-112 C6)를 통과하는지 확인한다.

    python scripts/v2/67_check_repo_private.py
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def origin_repo() -> str | None:
    url = subprocess.run(["git", "remote", "get-url", "origin"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", url)
    return m.group(1) if m else None


def visibility(repo: str) -> str:
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}",
                                 headers={"User-Agent": "yeoyuro-seoul", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:       # noqa: S310 — api.github.com 고정
            return "public" if r.status == 200 else "unknown"
    except urllib.error.HTTPError as e:
        return "hidden" if e.code == 404 else "unknown"
    except Exception:                                    # noqa: BLE001
        return "unknown"


def check_file() -> int:
    sys.path[:0] = [str(ROOT)]
    import pandas as pd
    from yeoyuro_v2 import data_release as DR
    f = ROOT / DR.REPO_STOP_TIMES
    if not f.is_file():
        print(f"[FAIL] 커밋할 정차표가 없습니다: {DR.REPO_STOP_TIMES} — python scripts/v2/52_build_korail_3b.py 로 먼저 만드세요")
        return 4
    df = pd.read_parquet(f)
    for op, gs in sorted(DR.OPERATOR_GROUPS.items()):
        bad = DR.validate_stop_times(df[df.group.isin(gs)].reset_index(drop=True), op)
        if bad:
            print(f"[FAIL] 정차표 검사 실패 ({op}): {', '.join(bad)}"); return 5
    print(f"[OK  ] 정차표 {len(df):,}행 · 노선 {', '.join(sorted(set(df.group)))} · 검사 통과 ({f.stat().st_size // 1024} KB)")
    return 0


def main() -> int:
    if os.environ.get("YEOYURO_SKIP_VISIBILITY") == "1":         # 시험 저장소(인터넷 없음)에서만
        print("[SKIP] 공개 여부 확인 건너뜀 (YEOYURO_SKIP_VISIBILITY=1)")
        return check_file()
    repo = origin_repo()
    if not repo:
        print("[FAIL] origin 이 GitHub 저장소가 아닙니다"); return 1
    v = visibility(repo)
    if v == "hidden":
        print(f"[OK  ] {repo} 는 인증 없이 보이지 않음 (비공개)")
        return check_file()
    if v == "public":
        print(f"[FAIL] {repo} 가 공개 저장소입니다 — GitHub 에서 Settings → Change visibility → Private 으로 바꾼 뒤 다시 실행하세요")
        return 2
    print("[FAIL] 네트워크 문제로 공개 여부를 확인하지 못했습니다 — 잠시 뒤 다시 실행하세요"); return 3


if __name__ == "__main__":
    sys.path[:0] = [str(ROOT)]
    from yeoyuro_v2.proc import utf8_stdout                     # Windows 파이프(cp1252)에서도 한글 출력
    utf8_stdout()
    raise SystemExit(main())
