"""
tests/test_d116.py — D-115d (D-116 사전 등록 2·5절): 53 결정성 + Yen 스위치

- YEN_IMPL 기본값 = fast (D-116b 채택. D-115d 때는 v1)
- 53 sort_rows: 섞어 넣어도 같은 결과, 키가 겹치면 멈춤
- 53 --yen 옵션: fast 는 --tag 필수, _init_worker 가 엔진 설정을 바꿈
"""
import importlib.util
from pathlib import Path

import pandas as pd
import pytest

from yeoyuro_v2 import korail_engine as KE

ROOT = Path(__file__).resolve().parents[1]


def _m53():
    spec = importlib.util.spec_from_file_location("m53_t116", ROOT / "scripts" / "v2" / "53_evaluate_korail_3b.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_default_fast():
    assert KE.YEN_IMPL == "fast" and KE.YEN_IMPLS == ("v1", "fast")        # D-116b


def test_sort_rows_order_free():
    m = _m53()
    rows = [{"variant": v, "include_3b": b, "date": "2026-10-14", "hhmm": h, "o": o, "d": d, "x": i}
            for i, (v, b, h, o, d) in enumerate([("base", True, "08:00", "가", "나"), ("base", True, "18:00", "가", "나"),
                                                  ("k20", True, "08:00", "가", "다"), ("base", False, "08:00", "라", "나"),
                                                  ("base", True, "08:00", "가", "다")])]
    a = m.sort_rows(rows)
    b = m.sort_rows(rows[::-1])
    c = m.sort_rows([rows[i] for i in (2, 0, 4, 1, 3)])
    assert a.equals(b) and a.equals(c)
    assert list(a.index) == list(range(5))
    with pytest.raises(RuntimeError):
        m.sort_rows(rows + [rows[0]])
    assert m.sort_rows([]).empty


def test_sort_rows_error_rows():
    m = _m53()
    rows = [{"variant": "base", "date": "2026-10-14", "hhmm": "08:00", "o": "가", "d": "나", "status": "error"},
            {"variant": "base", "include_3b": True, "date": "2026-10-14", "hhmm": "08:00", "o": "가", "d": "다",
             "status": "ok"}]
    a, b = m.sort_rows(rows), m.sort_rows(rows[::-1])
    assert a.equals(b) and list(a.columns) == list(b.columns)          # 열 순서도 같음


def test_init_worker_sets_engine():
    m = _m53()
    old = KE.YEN_IMPL
    try:
        m._init_worker("v4", "fast")
        assert KE.YEN_IMPL == "fast" and m._W["yen"] == "fast"
        m._init_worker("v4", "v1")
        assert KE.YEN_IMPL == "v1"
        m._init_worker("v4")
        assert KE.YEN_IMPL == "fast"                                        # D-116b 기본
        with pytest.raises(ValueError):
            m._init_worker("v4", "fastest")
    finally:
        KE.YEN_IMPL = old
        m._init_worker("v0")


def test_53_cli_has_yen():
    src = (ROOT / "scripts" / "v2" / "53_evaluate_korail_3b.py").read_text(encoding="utf-8")
    assert '"--yen", choices=["v1", "fast"], default="fast"' in src
    assert "--yen v1 은 --tag 를 주세요" in src
