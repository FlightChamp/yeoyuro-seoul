"""
tests/test_d120.py — D-120 검토용 미리보기 (이용허락 확인 전, 비공개 검토 배포에서만 3-B 전체 켜기)

- '미리보기' 노선은 Secrets [release] preview = true 일 때만 C1·C2 를 통과한다 (근거 없이).
- 플래그가 없거나 모양이 이상하면 '보류'와 똑같이 꺼진다 (fail-closed). '허용'(근거 필요) 규칙은 그대로.
- C4~C6(토큰·해시·검사)은 미리보기에도 그대로 적용된다.
- 65 스크립트: 정책 값만 바꾸고(주석 유지), 공개 저장소에는 올리지 않으며, approve 는 근거·새 D 번호를 요구한다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.util
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "app" / "streamlit")]
from yeoyuro_v2 import data_release as DR       # noqa: E402
import test_d112 as T                            # noqa: E402  합성 자료·모의 HTTP 재사용

PV = {"release": {"preview": True}}


def _m65():
    spec = importlib.util.spec_from_file_location("m65", ROOT / "scripts" / "v2" / "65_k3b_release.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _preview_policy(**over):
    kb, ab = T._bytes(T._synthetic("korail")), T._bytes(T._synthetic("arex"))
    pol = T._policy(korail=kb, arex=ab)
    for g in pol.groups:
        pol.groups[g].update(status=DR.STATUS_PREVIEW, decision="D-120", evidence="")
    for k, v in over.items():
        pol.groups[k].update(v)
    return pol, kb, ab


# ---------------------------------------------------------------------- 플래그·정책
@pytest.mark.parametrize("sec, want", [
    (None, False), ({}, False), ({"release": {}}, False), ({"release": {"preview": False}}, False),
    ({"release": {"preview": "no"}}, False), ({"release": "이상한 값"}, False), ({"release": None}, False),
    ({"release": {"preview": True}}, True), ({"release": {"preview": "true"}}, True), ({"release": {"preview": 1}}, True),
])
def test_preview_flag(sec, want):
    assert DR.preview_flag(sec) is want


def test_preview_policy_rules():
    pol, _, _ = _preview_policy()
    assert DR.policy_groups(pol) == (frozenset(), {g: "policy" for g in DR.ALL_GROUPS})
    assert DR.policy_groups(pol, preview=True) == (DR.ALL_GROUPS, {})
    pol, _, _ = _preview_policy(GJ={"enabled": False})                       # C3 는 그대로, GC 는 GJ 에 따라감
    g, why = DR.policy_groups(pol, preview=True)
    assert g == {"SB", "AR"} and why == {"GJ": "policy", "GC": "policy"}
    pol, _, _ = _preview_policy(SB={"decision": ""})                         # 결정 번호 없으면 안 됨
    assert "SB" not in DR.policy_groups(pol, preview=True)[0]
    pol, _, _ = _preview_policy(AR={"status": "보류"})                        # 보류는 플래그가 있어도 꺼짐
    assert "AR" not in DR.policy_groups(pol, preview=True)[0]
    pol, _, _ = _preview_policy(AR={"status": DR.STATUS_OK, "evidence": "", "decision": "D-121"})   # 허용인데 근거 없음
    assert "AR" not in DR.policy_groups(pol, preview=True)[0]


def test_shipped_policy_preview_only_with_flag():
    pol = DR.load_policy()
    pv = DR.policy_groups(pol, preview=True)[0]
    assert pv == DR.ALL_GROUPS                                                 # 사용자 결정: 미리보기는 4노선 전부
    assert "D-120" in (ROOT / "docs" / "v2" / "decision_log.md").read_text(encoding="utf-8")


def test_load_public_preview_and_token_hash_still_apply(caplog):
    pol, kb, ab = _preview_policy()
    http = T._Http({"k.parquet": (200, kb), "a.parquet": (200, ab)})
    src = DR.load_public(pol, {**T.SECRETS, **PV}, http)
    assert src.groups == DR.ALL_GROUPS and src.preview == DR.ALL_GROUPS and not src.reasons
    src = DR.load_public(pol, T.SECRETS, T._Http({}))                          # 플래그 없음 → 요청조차 안 함
    assert src.groups == frozenset() and src.requested == () and src.preview == frozenset()
    src = DR.load_public(pol, PV, T._Http({}))                                 # 토큰 없음 → secret
    assert src.groups == frozenset() and set(src.reasons.values()) == {"secret"}
    bad = T._Http({"k.parquet": (200, kb + b"x"), "a.parquet": (200, ab)})    # 해시 불일치 → 그 운영사만 꺼짐
    src = DR.load_public(pol, {**T.SECRETS, **PV}, bad)
    assert src.groups == {"AR"} and src.reasons == {g: "hash" for g in ("GJ", "GC", "SB")}
    assert T.FAKE not in caplog.text


def test_mixed_allowed_and_preview():
    pol, kb, ab = _preview_policy(AR={"status": DR.STATUS_OK, "evidence": "근거", "decision": "D-121"})
    http = T._Http({"k.parquet": (200, kb), "a.parquet": (200, ab)})
    src = DR.load_public(pol, T.SECRETS, http)                                 # 공개 배포: 허용 노선만
    assert src.groups == {"AR"} and src.preview == frozenset()
    src = DR.load_public(pol, {**T.SECRETS, **PV}, http)
    assert src.groups == DR.ALL_GROUPS and src.preview == {"GJ", "GC", "SB"}


# ---------------------------------------------------------------------- 65 스크립트
def test_65_set_value_keeps_comments_and_approve():
    m = _m65()
    text = (ROOT / "config" / "data_release.toml").read_text(encoding="utf-8")
    t2 = m.set_value(text, "operators.korail", "repo", "o/k")
    assert 'repo = "o/k"  # 비' in t2 and t2.count("\n") == text.count("\n")             # 주석 유지
    t3 = m.approve_text(t2, ["GJ", "GC"], "D-199", "기관 회신 2026-12-01")
    import tomllib
    before, raw = tomllib.loads(text), tomllib.loads(t3)
    assert raw["groups"]["GJ"]["status"] == "허용" and raw["groups"]["GC"]["evidence"] == "기관 회신 2026-12-01"
    for g in ("SB", "AR"):                                                    # 고르지 않은 노선은 그대로 (승인 뒤에도 성립)
        assert raw["groups"][g] == before["groups"][g]
    with pytest.raises(ValueError):
        m.set_value(text, "groups.ZZ", "status", "허용")


@pytest.mark.parametrize("code, want", [(200, "public"), (404, "hidden"), (500, "unknown")])
def test_65_visibility(code, want):
    assert _m65().repo_visibility("o/r", getter=lambda url: code) == want
    assert _m65().repo_visibility("o/r", getter=lambda url: (_ for _ in ()).throw(OSError())) == "unknown"


def test_65_prepare_refuses_public_repo(monkeypatch, capsys):
    m = _m65()
    monkeypatch.setattr(m, "repo_visibility", lambda r, getter=None: "public")
    rc = m.cmd_prepare(argparse.Namespace(korail_repo="o/k", arex_repo="o/a", no_push=False))
    assert rc == 3 and "공개 저장소에는 올리지 않습니다" in capsys.readouterr().out
    rc = m.cmd_prepare(argparse.Namespace(korail_repo="o/k", arex_repo="O/K", no_push=False))
    assert rc == 2                                                             # 운영사 분리


def test_65_push_package_local_bare(tmp_path, monkeypatch):
    m = _m65()
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    monkeypatch.setattr(m, "REPOS", tmp_path / "repos")
    monkeypatch.setattr(m, "REMOTE_FMT", str(bare))
    f = tmp_path / "korail_3b_korail.parquet"
    T._synthetic("korail").to_parquet(f, index=False)
    assert m._push_package("korail", "o/k", f)
    files = subprocess.run(["git", "--git-dir", str(bare), "ls-tree", "--name-only", "main"],
                           capture_output=True, text=True).stdout.split()
    assert files == ["README.md", "korail_3b_korail.parquet"]                 # 그 운영사 파일만
    assert m._push_package("korail", "o/k", f)                                # 다시 실행해도 됨


def test_main_repo_never_tracks_packages():
    """D-123 뒤: 운영사 꾸러미(data/private)는 계속 커밋하지 않고, 3-B 는 stop_times.parquet 하나만 커밋할 수 있다."""
    tracked = subprocess.run(["git", "-C", str(ROOT), "ls-files", "data/private"],
                             capture_output=True, text=True).stdout.split()
    assert tracked == []
    k3b = subprocess.run(["git", "-C", str(ROOT), "ls-files", "data/marts/v2/korail_3b"],
                         capture_output=True, text=True).stdout.split()
    assert set(k3b) <= {"data/marts/v2/korail_3b/stop_times.parquet"}
    for f, ignored in (("data/private/k3b_repos/korail/x.parquet", True), ("data/marts/v2/korail_3b/stations.csv", True),
                       ("data/marts/v2/korail_3b/stop_times.parquet", False)):
        r = subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", f])
        assert (r.returncode == 0) is ignored, f


# ---------------------------------------------------------------------- 앱
@T.need_3b
def test_app_preview_all_lines(monkeypatch):
    from streamlit.testing.v1 import AppTest
    st = pd.read_parquet(T.KA_K3B())
    fake = DR.K3BSource("public", DR.ALL_GROUPS, st, {}, ("arex", "korail"), DR.ALL_GROUPS)
    monkeypatch.setenv(DR.ENV_MODE, "public")
    monkeypatch.setattr(DR, "resolve_k3b", lambda *a, **k: fake)
    T._fresh_cache()
    try:
        at = AppTest.from_file(str(T.APP), default_timeout=900)
        T._route(at)
        at.run()
        assert not at.exception
        sb = " ".join(c.value for c in at.sidebar.caption)
        assert "검토용 미리보기" in sb
        opts = " ".join(at.selectbox(key="sel_origin").options)
        assert "야탑" in opts and "서빙고" in opts and "마곡나루" in opts
        at.selectbox(key="sel_origin").set_value("마곡나루")
        at.selectbox(key="sel_dest").set_value("서울역")
        at.date_input[0].set_value(dt.date(2026, 12, 1))
        at.time_input[0].set_value(dt.time(10, 0))
        at.run()
        [b for b in at.button if b.label == "추천 경로 찾기"][0].click()
        at.run()
        assert not at.exception
        at.session_state["nav_page"] = "프로젝트 소개·검증"
        at.run()
        mds = " ".join(m.value for m in at.markdown)
        # D-122: 칩은 이 배포에서 켜진 노선 기준 '이용 가능' (미리보기 구분은 사이드바 안내가 맡음)
        assert mds.count(">이용 가능<") == 5 and ">준비 중<" not in mds and ">공개 보류<" not in mds
    finally:
        T._fresh_cache()
