"""
scripts/v2/66_local_all_on.py — 내 PC(로컬)에서 앱 기능을 모두 켜기 (D-121)
==========================================================================

로컬 모드 표시 파일 `.yeoyuro_local_dev`(git 무시)를 만들고, 앱이 쓰는 자료가 있는지 확인한다.
로컬 모드에서는 정책 파일·Secrets 와 상관없이 이 PC 에 있는 3-B 정차표로 광역철도 4노선을 모두 켠다 (D-112).
파일을 지우거나 받지 않는다. 자료가 없으면 만드는 명령만 알려 준다.

    python scripts/v2/66_local_all_on.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT)]
from yeoyuro_v2 import data_release as DR          # noqa: E402

CHECKS = [   # (이름, 경로, 없을 때 만드는 명령)
    ("앱 자료 (1~9호선)", "data/app_v26/data/marts/route_edge_mart.parquet", "python scripts/v2/30_build_app_data.py"),
    ("열차 시각표 (코레일 1호선·1~9호선)", "data/marts/v2/train_timetable/stop_times.parquet",
     "python scripts/v2/45_build_train_timetable.py"),
    ("3-B 정차표 (경의중앙·경춘·수인분당·공항철도)", "data/marts/v2/korail_3b/stop_times.parquet",
     "python scripts/v2/52_build_korail_3b.py"),
]
NAMES = {"GJ": "경의중앙선", "GC": "경춘선", "SB": "수인분당선", "AR": "공항철도"}


def main() -> int:
    flag = ROOT / DR.LOCAL_FLAG
    if flag.is_file():
        print(f"[OK  ] 로컬 모드 표시 파일 있음 ({DR.LOCAL_FLAG})")
    else:
        flag.write_text("", encoding="utf-8")
        print(f"[OK  ] 로컬 모드 표시 파일 만듦 ({DR.LOCAL_FLAG}, git 무시)")
    env = os.environ.get(DR.ENV_MODE, "")
    if env.strip().lower() == "public":
        print(f"[WARN] 환경 변수 {DR.ENV_MODE}=public 이 켜져 있어 로컬 모드가 무시됩니다. "
              f"PowerShell 에서 'Remove-Item Env:{DR.ENV_MODE}' 후 다시 실행하세요.")
    missing = 0
    for name, rel, cmd in CHECKS:
        ok = (ROOT / rel).exists()
        missing += not ok
        print(f"[{'OK  ' if ok else 'MISS'}] {name}: {rel}" + ("" if ok else f"  → 만들기: {cmd}"))
    src = DR.resolve_k3b(ROOT)
    on = ", ".join(NAMES[g] for g in sorted(src.groups)) or "없음"
    print(f"[{'OK  ' if src.groups == DR.ALL_GROUPS else 'WARN'}] 모드 {src.mode} · 켜지는 광역철도 노선: {on}")
    print("앱 실행: streamlit run app/streamlit/yeoyuro_seoul_app.py  (광역철도 노선 포함은 기본 켬)")
    return 0 if missing == 0 and src.groups == DR.ALL_GROUPS else 1


if __name__ == "__main__":
    from yeoyuro_v2.proc import utf8_stdout
    utf8_stdout()
    raise SystemExit(main())
