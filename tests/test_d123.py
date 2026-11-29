"""
tests/test_d123.py — D-123 3-B 정차표를 이 저장소에 커밋 (사용자 결정, 저장소는 허락 확인 전까지 비공개)

- 공개 모드: 운영사 repo 가 비어 있으면 저장소 안 stop_times.parquet 를 쓰되, 정책(C1~C3)을 통과한 노선 행만
- 켜질 노선이 없으면 파일을 읽지도 않는다 (fail-closed 유지), 내려받기(HTTP)도 하지 않는다
- 정차표 검사(C6)는 그대로, 파일이 깨졌으면 그 운영사 노선은 꺼짐
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
from yeoyuro_v2 import data_release as DR       # noqa: E402
import test_d112 as T                            # noqa: E402

NOHTTP = lambda *a, **k: pytest.fail("내려받기 요청을 하면 안 됨")     # noqa: E731


def _pol(status=DR.STATUS_PREVIEW, ev=""):
    pol = T._policy(korail=b"", arex=b"")
    for op in pol.operators.values():
        op.update(repo="", sha256="", rows=0)
    for g in pol.groups:
        pol.groups[g].update(enabled=True, status=status, decision="D-123", evidence=ev)
    return pol


def _repo_df():
    return pd.concat([T._synthetic("korail"), T._synthetic("arex")], ignore_index=True)


def test_repo_file_used_only_when_policy_allows():
    calls = []
    loader = lambda: calls.append(1) or _repo_df()                   # noqa: E731
    src = DR.load_public(_pol(), {}, NOHTTP, loader)                  # 미리보기 + 플래그 없음 → 읽지도 않음
    assert src.groups == frozenset() and calls == [] and src.requested == ()
    src = DR.load_public(_pol(), {"release": {"preview": True}}, NOHTTP, loader)
    assert src.groups == DR.ALL_GROUPS and src.preview == DR.ALL_GROUPS and calls == [1] and src.requested == ()
    assert set(src.stop_times.group) == set(_repo_df().group)
    src = DR.load_public(_pol(DR.STATUS_OK, "회신 2026-11-28"), {}, NOHTTP, loader)   # 허용 → 플래그 없이
    assert src.groups == DR.ALL_GROUPS and src.preview == frozenset()


def test_repo_file_partial_and_broken():
    pol = _pol(DR.STATUS_OK, "근거")
    pol.groups["AR"].update(status="보류")
    src = DR.load_public(pol, {}, NOHTTP, _repo_df)
    assert src.groups == {"GJ", "GC", "SB"} and "AR" not in set(src.stop_times.group)
    bad = _repo_df().drop(columns=["dep_min"])
    src = DR.load_public(_pol(DR.STATUS_OK, "근거"), {}, NOHTTP, lambda: bad)
    assert src.groups == frozenset() and set(src.reasons.values()) == {"schema"}
    src = DR.load_public(_pol(DR.STATUS_OK, "근거"), {}, NOHTTP, lambda: (_ for _ in ()).throw(OSError()))
    assert src.groups == frozenset() and set(src.reasons.values()) == {"config"}


def test_remote_repo_still_wins_when_registered():
    kb, ab = T._bytes(T._synthetic("korail")), T._bytes(T._synthetic("arex"))
    pol = T._policy(korail=kb, arex=ab)
    for g in pol.groups:
        pol.groups[g].update(enabled=True, status=DR.STATUS_OK, decision="D-123", evidence="근거")
    http = T._Http({"k.parquet": (200, kb), "a.parquet": (200, ab)})
    src = DR.load_public(pol, T.SECRETS, http, lambda: pytest.fail("등록된 원격 저장소가 있으면 저장소 파일을 쓰지 않음"))
    assert src.groups == DR.ALL_GROUPS and set(src.requested) == {"korail", "arex"}


def test_resolve_public_reads_repo_file(tmp_path):
    f = tmp_path / DR.REPO_STOP_TIMES
    f.parent.mkdir(parents=True)
    _repo_df().to_parquet(f, index=False)
    pol = tmp_path / "p.toml"
    pol.write_text((ROOT / "config" / "data_release.toml").read_text(encoding="utf-8"), encoding="utf-8")
    off = DR.resolve_k3b(tmp_path, secrets={}, environ={}, policy_path=pol, http_get=NOHTTP)
    shipped = DR.policy_groups(DR.load_policy(pol))[0]                 # 허용된 노선만 (지금은 없을 수 있음)
    assert off.mode == "public" and off.groups == shipped
    on = DR.resolve_k3b(tmp_path, secrets={"release": {"preview": True}}, environ={}, policy_path=pol, http_get=NOHTTP)
    assert on.groups == DR.ALL_GROUPS


def test_gitignore_allows_only_stop_times():
    import subprocess
    for f, ign in (("data/marts/v2/korail_3b/stop_times.parquet", False), ("data/marts/v2/korail_3b/stations.csv", True),
                   ("data/private/x.parquet", True)):
        r = subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", f])
        assert (r.returncode == 0) is ign, f
