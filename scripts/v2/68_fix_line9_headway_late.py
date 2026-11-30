"""
68_fix_line9_headway_late.py — D-129: 9호선 배차 표의 23:30 이후 출발 수 복원

문제 (D-122 발견, D-129): 9호선 배차 표(headway_station_30min 의 9L·9X 행)는 시간대 이름이 '23:30~24:00'·'24:00~24:30' 처럼
05:00 기준으로 이어지는데, 만들 때(line9.headway_tables) 출발 시각을 '23:30~00:00' 처럼 자정에서 되감은 이름으로 세어
23:30 이후 출발 수가 모두 0 이 됐다 → 엔진이 23:30 이후 9호선을 '운행 안 함'으로 봄.

방법: 저장소에 커밋된 열차 시각표(data/marts/v2/train_timetable/stop_times.parquet, 9L·9X)로 역·방향·요일·시간대별 출발 수를
다시 센다. **23:30 이전 모든 행이 지금 표와 한 건도 다르지 않을 때만** 23:30 이후 행(출발 수·운행 여부·배차·기대 대기)을 고친다.
노선 평균 표(headway_line)는 고친 역 표에서 같은 식(운행 역 평균, 소수 둘째 자리)으로 9L·9X 행만 다시 만든다 (23:30 이전 값 일치 확인).
다른 노선 행·다른 열은 건드리지 않는다. 다시 실행해도 결과가 같다.

고치는 파일:
  data/app_v26/data/marts/headway_station_30min.parquet · headway_line_30min.parquet   (앱·엔진이 읽는 표)
  data/marts/v2/line9/headway_station.parquet · headway_line.parquet                  (9호선 중간 산출물)
실행: python scripts/v2/68_fix_line9_headway_late.py [--check]   (--check: 쓰지 않고 확인만)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
TT = ROOT / "data" / "marts" / "v2" / "train_timetable" / "stop_times.parquet"
PAIRS = [(ROOT / "data" / "app_v26" / "data" / "marts" / "headway_station_30min.parquet",
          ROOT / "data" / "app_v26" / "data" / "marts" / "headway_line_30min.parquet"),
         (ROOT / "data" / "marts" / "v2" / "line9" / "headway_station.parquet",
          ROOT / "data" / "marts" / "v2" / "line9" / "headway_line.parquet")]
L9 = ("9L", "9X")
LATE_FROM = "23:30"          # 05:00 기준 이어지는 이름에서 '23:30~24:00' 이후 (문자열 비교로 24:xx·25:xx 포함)


def canon_label(minute: float) -> str:
    """출발 시각(분, 자정 뒤는 1440 이상) → 05:00 기준 30분 시간대 이름 (되감지 않음: '24:00~24:30')."""
    s = int((minute - 300) // 30) * 30 + 300
    e = s + 30
    return f"{s // 60:02d}:{s % 60:02d}~{e // 60:02d}:{e % 60:02d}"


def counts() -> pd.DataFrame:
    st = pd.read_parquet(TT, columns=["day_type", "group", "direction", "code", "dep_min"])
    s = st[st.group.isin(L9) & st.dep_min.notna()].copy()
    s["time_bin"] = s.dep_min.map(canon_label)
    s["direction"] = s.direction.str.lower()
    return (s.groupby(["group", "code", "direction", "day_type", "time_bin"]).size().rename("n_new").reset_index()
            .rename(columns={"group": "line_id", "code": "station_code"}))


def fix_station(h: pd.DataFrame, c: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    nine = h.line_id.isin(L9)
    key = ["line_id", "station_code", "direction", "day_type", "time_bin"]
    cc = c.assign(station_code=c.station_code.astype(h.station_code.dtype))
    j = h.loc[nine, key].merge(cc, on=key, how="left")
    n_new = j.n_new.fillna(0).astype(int).to_numpy()
    sub = h.loc[nine]
    late = (sub.time_bin >= LATE_FROM).to_numpy()
    early_bad = int((n_new[~late] != sub.n_departures.to_numpy()[~late]).sum())
    missing = len(cc.merge(h.loc[nine, key], on=key, how="left", indicator=True).query("_merge == 'left_only'"))
    info = {"rows_9": int(nine.sum()), "early_mismatch": early_bad, "timetable_cells_without_row": missing,
            "late_rows": int(late.sum()), "late_before": int(sub.n_departures.to_numpy()[late].sum()),
            "late_after": int(n_new[late].sum())}
    if early_bad or missing:
        return h, info
    out = h.copy()
    idx = out.index[nine][late]
    n = pd.Series(n_new[late], index=idx)
    out.loc[idx, "n_departures"] = n.astype(out["n_departures"].dtype)
    out.loc[idx, "is_operating"] = (n > 0).astype(out["is_operating"].dtype)
    hw = np.where(n > 0, 30.0 / n.clip(lower=1), np.nan)
    out.loc[idx, "headway_freq_min"] = hw
    out.loc[idx, "expected_wait_min"] = hw / 2
    return out, info


def line_table(st: pd.DataFrame) -> pd.DataFrame:
    """line9.headway_tables 의 노선 평균과 같은 식."""
    s = st[st.line_id.isin(L9) & (st.is_operating == 1)]
    return (s.groupby(["line_id", "day_type", "direction", "time_bin"])
            .agg(avg_headway_freq_min=("headway_freq_min", "mean"),
                 avg_expected_wait_min=("expected_wait_min", "mean")).reset_index().round(2))


def fix_line(ln: pd.DataFrame, st_new: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    new9 = line_table(st_new)
    old9 = ln[ln.line_id.isin(L9)]
    key = ["line_id", "day_type", "direction", "time_bin"]
    e_old = old9[old9.time_bin < LATE_FROM].sort_values(key).reset_index(drop=True)
    e_new = new9[new9.time_bin < LATE_FROM].sort_values(key).reset_index(drop=True)
    same = (len(e_old) == len(e_new) and (e_old[key] == e_new[key]).all().all()
            and np.allclose(e_old[["avg_headway_freq_min", "avg_expected_wait_min"]].to_numpy(float),
                            e_new[["avg_headway_freq_min", "avg_expected_wait_min"]].to_numpy(float), equal_nan=True))
    info = {"line_rows_before": int(len(old9)), "line_rows_after": int(len(new9)), "line_early_same": bool(same)}
    if not same:
        return ln, info
    out = pd.concat([ln[~ln.line_id.isin(L9)], new9[ln.columns]], ignore_index=True)
    for c in ln.columns:
        out[c] = out[c].astype(ln[c].dtype)
    return out, info


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="파일을 쓰지 않고 확인만")
    a = ap.parse_args()
    c = counts()
    ok = True
    for fs, fl in PAIRS:
        h, ln = pd.read_parquet(fs), pd.read_parquet(fl)
        h2, i1 = fix_station(h, c)
        print("%s: 9호선 %d행 · 23:30 이전 불일치 %d · 시각표에만 있는 칸 %d · 23:30 이후 %d행 출발 수 %d → %d"
              % (fs.relative_to(ROOT).as_posix(), i1["rows_9"], i1["early_mismatch"], i1["timetable_cells_without_row"],
                 i1["late_rows"], i1["late_before"], i1["late_after"]))
        if i1["early_mismatch"] or i1["timetable_cells_without_row"]:
            print("  [FAIL] 23:30 이전 값이 지금 표와 다르거나 표에 없는 칸이 있어 고치지 않음")
            ok = False
            continue
        ln2, i2 = fix_line(ln, h2)
        print("%s: 9호선 노선 평균 %d행 → %d행 · 23:30 이전 같음 %s"
              % (fl.relative_to(ROOT).as_posix(), i2["line_rows_before"], i2["line_rows_after"], i2["line_early_same"]))
        if not i2["line_early_same"]:
            print("  [FAIL] 노선 평균 23:30 이전 값이 달라 고치지 않음")
            ok = False
            continue
        if not a.check:
            h2.to_parquet(fs, index=False)
            ln2.to_parquet(fl, index=False)
    print("OK" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    from yeoyuro_v2.proc import utf8_stdout
    utf8_stdout()
    raise SystemExit(main())
