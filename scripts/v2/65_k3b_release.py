"""
scripts/v2/65_k3b_release.py — 3-B 정차표 검토용 미리보기 배포 준비와 공개 전환 (D-120)
=====================================================================================

D-120: 이용허락 확인 전이라도, 사용자가 **비공개 검토 배포**(Secrets 에 [release] preview = true)에서 3-B 노선 전체를
켜 보고 UI 를 확인할 수 있게 한다. 이용허락 판단이 아니며 D-107 보류는 그대로다.

    python scripts/v2/65_k3b_release.py status
        정책 파일 상태와 '공개 배포 / 비공개 검토 배포'에서 각각 켜질 노선을 보여 준다 (네트워크·업로드 없음).

    python scripts/v2/65_k3b_release.py prepare --korail-repo 소유자/이름 --arex-repo 소유자/이름 [--create]
        --create (D-121): GitHub CLI(gh)가 로그인돼 있으면 없는 저장소를 **비공개로** 만든다 (있으면 그대로 씀).
        1) 두 저장소가 GitHub 에서 **공개로 보이지 않는지** 확인 (공개면 멈춤)
        2) 로컬 정차표를 운영사별로 나눔 (57 과 같은 방법, data/private/ — git 무시)
        3) 운영사별 비공개 저장소에 그 운영사 파일만 올림 (코레일·공항철도 물리적 분리)
        4) config/data_release.toml 에 저장소·SHA-256·행 수·열차 수를 적고, 받기·검사를 로컬에서 흉내 내 확인
        5) 정책 파일만 로컬 커밋 (push 없음). 정차표는 이 저장소 git 에 절대 들어가지 않는다.
        끝에 Streamlit Secrets 에 붙일 모양을 보여 준다 (토큰 값은 사용자가 직접 넣음 — 이 스크립트는 토큰을 다루지 않음).

    python scripts/v2/65_k3b_release.py approve --groups GJ,GC,SB --decision D-121 --evidence "근거(기관·날짜·문서)"
        이용허락 근거를 받은 노선만 status = "허용" 으로 바꾸고 decision_log 에 한 줄을 붙여 로컬 커밋한다.
        그 뒤에는 Secrets 의 preview 없이도(공개 배포에서도) 그 노선이 켜진다.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT)]
from yeoyuro_v2 import data_release as DR          # noqa: E402

POLICY = ROOT / "config" / "data_release.toml"
DLOG = ROOT / "docs" / "v2" / "decision_log.md"
REPOS = ROOT / "data" / "private" / "k3b_repos"    # git 무시 (data/private/)
NAMES = {"GJ": "경의중앙선", "GC": "경춘선", "SB": "수인분당선", "AR": "공항철도"}
REMOTE_FMT = "https://github.com/{}.git"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


# ---------------------------------------------------------------------- 정책 파일 (주석을 지키며 값만 바꿈)
def set_value(text: str, section: str, key: str, value) -> str:
    """[section] 안의 `key = ...` 한 줄만 바꾼다. 없으면 오류 (모양이 바뀐 정책 파일을 함부로 고치지 않음)."""
    lit = json.dumps(value, ensure_ascii=False) if isinstance(value, str) else (
        "true" if value is True else "false" if value is False else str(value))
    m = re.search(r"(?ms)^\[%s\]\n(.*?)(?=^\[|\Z)" % re.escape(section), text)
    if not m:
        raise ValueError(f"정책 파일에 [{section}] 이 없습니다")
    body = m.group(1)
    pat = re.compile(r"(?m)^(%s = )[^\n#]*?([ \t]*(#.*)?)$" % re.escape(key))
    if len(pat.findall(body)) != 1:
        raise ValueError(f"[{section}] 에 {key} 줄이 정확히 하나가 아닙니다")
    body2 = pat.sub(lambda x: x.group(1) + lit + (("  " + x.group(3)) if x.group(3) else ""), body, count=1)
    return text[:m.start(1)] + body2 + text[m.end(1):]


def approve_text(text: str, groups: list[str], decision: str, evidence: str) -> str:
    for g in groups:
        text = set_value(text, f"groups.{g}", "status", DR.STATUS_OK)
        text = set_value(text, f"groups.{g}", "decision", decision)
        text = set_value(text, f"groups.{g}", "evidence", evidence)
        text = set_value(text, f"groups.{g}", "enabled", True)
    return text


# ---------------------------------------------------------------------- GitHub 공개 여부 (토큰 없이)
def repo_visibility(repo: str, getter=None) -> str:
    """'public' | 'hidden'(비공개이거나 없음 — 인증 없이 404) | 'unknown'(네트워크 실패)."""
    url = f"https://{DR.API_HOST}/repos/{repo}"
    try:
        if getter is not None:
            code = getter(url)
        else:
            req = urllib.request.Request(url, headers={"User-Agent": "yeoyuro-seoul",
                                                       "Accept": "application/vnd.github+json"})
            try:
                with urllib.request.urlopen(req, timeout=10) as r:   # noqa: S310 — api.github.com 고정
                    code = int(r.status)
            except urllib.error.HTTPError as e:
                code = int(e.code)
    except Exception:                                    # noqa: BLE001
        return "unknown"
    return "public" if code == 200 else "hidden" if code == 404 else "unknown"


def git(*a, cwd=ROOT, check=True):
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, check=check)


# ---------------------------------------------------------------------- 명령
def cmd_status() -> int:
    pol = DR.load_policy(POLICY)
    print("정책 파일:", POLICY.relative_to(ROOT), "· 문제" if pol.problems else "")
    for g in ("GJ", "GC", "SB", "AR"):
        s = pol.groups.get(g, {})
        print(f"  {g} {NAMES[g]:6s} status={s.get('status')} enabled={s.get('enabled')} decision={s.get('decision')}"
              f" evidence={'있음' if str(s.get('evidence', '')).strip() else '없음'}")
    for op, spec in pol.operators.items():
        ok = bool(spec.get("repo")) and len(str(spec.get("sha256", ""))) == 64
        print(f"  [{op}] 저장소 {'등록됨' if ok else '미등록'} {spec.get('repo') or ''} · 행 {spec.get('rows')}")
    pub, _ = DR.policy_groups(pol)
    pv, _ = DR.policy_groups(pol, preview=True)
    print("공개 배포에서 켜질 노선     :", ", ".join(NAMES[g] for g in sorted(pub)) or "없음")
    print("비공개 검토 배포에서 켜질 노선:", ", ".join(NAMES[g] for g in sorted(pv)) or "없음",
          "(Secrets [release] preview = true + 운영사 토큰 필요)")
    return 0


def _load_57():
    spec = importlib.util.spec_from_file_location("split57", ROOT / "scripts" / "v2" / "57_split_k3b_packages.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _push_package(op: str, repo: str, src: Path) -> bool:
    d = REPOS / op
    d.mkdir(parents=True, exist_ok=True)
    if not (d / ".git").exists():
        git("init", "-b", "main", cwd=d)
    shutil.copyfile(src, d / src.name)
    (d / "README.md").write_text("비공개 자료 — 여유로 서울 3-B 정차표 (%s). 공개·재배포 금지 (D-120).\n" % op,
                                 encoding="utf-8", newline="\n")
    git("add", "-A", cwd=d)
    if git("diff", "--cached", "--quiet", cwd=d, check=False).returncode:
        git("-c", "user.name=yeoyuro-release", "-c", "user.email=release@localhost",
            "commit", "-qm", "3-B 정차표 %s (D-120 검토용)" % op, cwd=d)
    url = REMOTE_FMT.format(repo)
    rem = git("remote", cwd=d).stdout.split()
    git("remote", "set-url" if "origin" in rem else "add", "origin", url, cwd=d)
    r = git("push", "-u", "origin", "main", cwd=d, check=False)
    if r.returncode:
        print(f"  ✖ [{op}] {repo} 에 올리지 못했습니다. 저장소를 README 없이 '빈 비공개 저장소'로 만들었는지, "
              f"GitHub 로그인(이 PC 의 git)이 되어 있는지 확인하세요.")
        return False
    print(f"  ✔ [{op}] {repo} 에 올림 ({src.name})")
    return True


def gh_ensure_private(repo: str, run=None) -> str:
    """D-121: gh 로 저장소를 확인·생성. 'exists-private' | 'exists-public' | 'created' | 'no-gh' | 'failed'."""
    run = run or (lambda args: subprocess.run(args, capture_output=True, text=True))
    try:
        r = run(["gh", "repo", "view", repo, "--json", "visibility", "-q", ".visibility"])
    except FileNotFoundError:
        return "no-gh"
    if r.returncode == 0:
        return "exists-public" if r.stdout.strip().upper() == "PUBLIC" else "exists-private"
    try:
        r = run(["gh", "repo", "create", repo, "--private", "--description", "여유로 서울 3-B 정차표 (비공개, D-120)"])
    except FileNotFoundError:
        return "no-gh"
    return "created" if r.returncode == 0 else "failed"


def cmd_prepare(a) -> int:
    for op, repo in (("korail", a.korail_repo), ("arex", a.arex_repo)):
        if not REPO_RE.match(repo or ""):
            print(f"✖ --{op}-repo 는 '소유자/이름' 모양이어야 합니다"); return 2
    if a.korail_repo.lower() == a.arex_repo.lower():
        print("✖ 코레일과 공항철도는 서로 다른 저장소여야 합니다 (물리적 분리)"); return 2
    if getattr(a, "create", False):
        print("[0] 비공개 저장소 확인·생성 (gh)")
        for repo in (a.korail_repo, a.arex_repo):
            r = gh_ensure_private(repo) if shutil.which("gh") else "no-gh"
            print(f"  {repo}: " + {"exists-private": "이미 있음 (비공개)", "created": "비공개로 새로 만듦",
                                    "exists-public": "⚠ 공개 저장소로 이미 있음", "failed": "만들지 못함",
                                    "no-gh": "gh 가 없음"}[r])
            if r == "exists-public":
                print("✖ 공개 저장소에는 올리지 않습니다. GitHub 에서 Private 으로 바꾼 뒤 다시 실행하세요."); return 3
            if r in ("no-gh", "failed"):
                print("✖ GitHub 웹에서 README 없이 빈 Private 저장소를 만들거나, GitHub CLI 설치 뒤 'gh auth login' 을 하고"
                      " 다시 실행하세요 (https://cli.github.com)."); return 3
    print("[1] 저장소 공개 여부 (토큰 없이 확인 — 비공개면 '보이지 않음'이 정상)")
    for repo in (a.korail_repo, a.arex_repo):
        v = repo_visibility(repo)
        print(f"  {repo}: {'⚠ 공개 저장소' if v == 'public' else '보이지 않음 (비공개)' if v == 'hidden' else '확인 실패'}")
        if v == "public":
            print("✖ 공개 저장소에는 올리지 않습니다. GitHub 에서 Private 으로 바꾼 뒤 다시 실행하세요."); return 3
        if v == "unknown":
            print("✖ 네트워크 문제로 공개 여부를 확인하지 못했습니다. 잠시 뒤 다시 실행하세요."); return 3
    print("[2] 운영사별로 나누기")
    m57 = _load_57()
    if not m57.SRC.exists():
        print(f"✖ 로컬 정차표가 없습니다: {m57.SRC.relative_to(ROOT)}"); return 1
    import pandas as pd
    st = pd.read_parquet(m57.SRC)
    parts = m57.split(st)
    m57.OUT.mkdir(parents=True, exist_ok=True)
    pol = DR.load_policy(POLICY)
    files, info = {}, {}
    for op, df in parts.items():
        bad = DR.validate_stop_times(df, op)
        if bad:
            print(f"✖ [{op}] 검사 실패: {bad}"); return 4
        f = m57.OUT / pol.operators[op]["path"]
        df.to_parquet(f, index=False)
        body = f.read_bytes()
        files[op] = f
        info[op] = {"sha": hashlib.sha256(body).hexdigest(), "rows": int(len(df)),
                    "trains": {g: int(n) for g, n in df.groupby("group").train.nunique().items()}}
        print(f"  {op}: {len(df):,}행 · 열차 {info[op]['trains']} · sha256 {info[op]['sha'][:12]}…")
    if not a.no_push:
        print("[3] 운영사별 비공개 저장소에 올리기")
        for op, repo in (("korail", a.korail_repo), ("arex", a.arex_repo)):
            if not _push_package(op, repo, files[op]):
                return 5
    else:
        print("[3] --no-push: 올리지 않음")
    print("[4] 정책 파일 갱신과 확인")
    text = POLICY.read_text(encoding="utf-8")
    for op, repo in (("korail", a.korail_repo), ("arex", a.arex_repo)):
        text = set_value(text, f"operators.{op}", "repo", repo)
        text = set_value(text, f"operators.{op}", "sha256", info[op]["sha"])
        text = set_value(text, f"operators.{op}", "rows", info[op]["rows"])
        for g, n in info[op]["trains"].items():
            text = set_value(text, f"groups.{g}", "trains", n)
    POLICY.write_text(text, encoding="utf-8", newline="\n")
    pol = DR.load_policy(POLICY)
    by_repo = {pol.operators[op]["repo"]: files[op].read_bytes() for op in files}

    def fake_get(url, headers, timeout, max_bytes):     # 받기를 흉내 냄 (네트워크 없음)
        repo = url.split("/repos/")[1].split("/contents/")[0]
        return 200, by_repo[repo]
    tok = {"k3b_remote": {op: {"token": "dummy"} for op in files}}
    on_pv = DR.load_public(pol, {**tok, "release": {"preview": True}}, fake_get)
    on_pub = DR.load_public(pol, tok, fake_get)
    print("  비공개 검토 배포(preview) :", ", ".join(NAMES[g] for g in sorted(on_pv.groups)) or "없음",
          "· 끈 이유" if on_pv.reasons else "", on_pv.reasons or "")
    print("  공개 배포(preview 없음)   :", ", ".join(NAMES[g] for g in sorted(on_pub.groups)) or "없음 (정상: 허용 전)")
    if on_pv.groups != DR.ALL_GROUPS:
        print("✖ 미리보기에서 4개 노선이 모두 켜지지 않습니다 — 커밋하지 않습니다."); return 6
    print("[5] 정책 파일 로컬 커밋 (push 없음)")
    git("add", "config/data_release.toml")
    r = git("commit", "-qm", "D-120a 3-B 미리보기 데이터 등록 (비공개 저장소·SHA-256·행 수)\n\n"
            "정차표는 운영사별 비공개 저장소에만 있다. 이 저장소에는 정책 값만 커밋한다.", check=False)
    print("  " + ("커밋함" if r.returncode == 0 else "바뀐 것 없음 (이미 같은 값)"))
    print("\n── Streamlit Cloud → 앱 Settings → Secrets 에 아래를 붙이고, 따옴표 안에 토큰을 넣으세요 ──")
    print('[release]\npreview = true\n\n[k3b_remote.korail]\ntoken = "코레일 저장소 읽기 전용 토큰"\n\n'
          '[k3b_remote.arex]\ntoken = "공항철도 저장소 읽기 전용 토큰"')
    print("── 되돌리기: [release] 두 줄을 지우면 미리보기 노선이 바로 모두 꺼집니다 ──")
    return 0


def cmd_approve(a) -> int:
    groups = [g.strip().upper() for g in a.groups.split(",") if g.strip()]
    if not groups or not set(groups) <= DR.ALL_GROUPS:
        print("✖ --groups 는 GJ,GC,SB,AR 중에서 고르세요"); return 2
    if not re.match(r"^D-\d{3}[a-z]?$", a.decision):
        print("✖ --decision 은 D-121 같은 새 결정 번호여야 합니다"); return 2
    if len(a.evidence.strip()) < 8:
        print("✖ --evidence 에 근거(기관·날짜·문서/메일)를 적어 주세요"); return 2
    if f"| {a.decision} |" in DLOG.read_text(encoding="utf-8"):
        print(f"✖ {a.decision} 은 이미 decision_log 에 있습니다 — 새 번호를 쓰세요"); return 2
    pol = DR.load_policy(POLICY)
    if "GC" in groups and "GJ" not in groups and pol.groups.get("GJ", {}).get("status") != DR.STATUS_OK:
        print("✖ 경춘선(GC)은 경의중앙선(GJ)이 함께 허용돼야 켜집니다 (GC 가 GJ 구간을 지남)"); return 2
    text = approve_text(POLICY.read_text(encoding="utf-8"), groups, a.decision, a.evidence.strip())
    POLICY.write_text(text, encoding="utf-8", newline="\n")
    pub, _ = DR.policy_groups(DR.load_policy(POLICY))
    row = (f"| {a.decision} | {date.today().isoformat()} | 3-B 공개 전환 — {', '.join(NAMES[g] for g in groups)}: "
           f"status '허용' (근거: {a.evidence.strip()}). D-120 미리보기였던 이 노선은 공개 배포에서도 켜진다. "
           f"나머지 노선은 그대로. |\n")
    with DLOG.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(row)
    git("add", "config/data_release.toml", "docs/v2/decision_log.md")
    git("commit", "-qm", f"{a.decision} 3-B 공개 전환: {','.join(groups)} (이용허락 근거 기록)")
    print("커밋함. 공개 배포에서 켜질 노선:", ", ".join(NAMES[g] for g in sorted(pub)) or "없음")
    print("push 는 하지 않았습니다. 확인 뒤 직접 push 하세요.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    p = sub.add_parser("prepare")
    p.add_argument("--korail-repo", required=True)
    p.add_argument("--arex-repo", required=True)
    p.add_argument("--no-push", action="store_true")
    p.add_argument("--create", action="store_true", help="gh 로 없는 저장소를 비공개로 만듦 (D-121)")
    q = sub.add_parser("approve")
    q.add_argument("--groups", required=True)
    q.add_argument("--decision", required=True)
    q.add_argument("--evidence", required=True)
    a = ap.parse_args()
    return {"status": lambda: cmd_status(), "prepare": lambda: cmd_prepare(a), "approve": lambda: cmd_approve(a)}[a.cmd]()


if __name__ == "__main__":
    from yeoyuro_v2.proc import utf8_stdout
    utf8_stdout()
    raise SystemExit(main())
