# D-117 사전 등록 — G1 시간축 결함 수정 (첫 승차 대기만큼 시각 진행, 비용은 R4 그대로)

> 상태: **고정** (구현·측정 전, 2026-11-29). 결과를 본 뒤 고치지 않는다. 바꿀 일은 새 D 번호(사후)로.
> 범위 결정: 사용자 선택 "두 엔진 모두" (2026-11-29) — 1~9호선 엔진(`TimeDependentEvaluator`)과
> 광역 확장 엔진(`KorailTDEvaluator`, 3-A·3-B).

## 1. 결함 (G1)

[로드맵](v2_roadmap.md) 결함 후보 G1 (3B 설계 검토 부록 A). 평가기는 첫 승차 대기를 **비용에서 뺄 뿐 아니라(R4) 시각도
진행시키지 않는다** (`include_initial_wait=False` 일 때 `t += init_wait` 가 실행되지 않음). 그래서 첫 열차 이후 모든 구간의
30분 구간 선택(혼잡·주행·정차·환승 대기 배차), 코레일 운행 여부(R3), 자료 범위 밖 표시가 "출발 시각에 바로 탔다"는
시계로 계산된다. 열차 단위 검증(`verify_connection`)만 첫 대기를 시각에 넣는다.

## 2. 고치는 방식 (허용하는 변경)

| 항목 | 지금 | 수정 (G1 켬) |
|---|---|---|
| 첫 승차 대기 계산 | `include_initial_wait=True` 일 때만 | 언제나 계산: 1~9호선 = `_wait`(지금과 같은 식), 코레일 첫 구간 = `plan_leg` 의 E (NaN 이면 0) |
| 시각 | 진행 안 함 | **첫 대기만큼 진행** (`t += 첫 대기`) |
| 기대 소요 `actual_time_min` | 도착 − 출발 | 도착 − 출발 − 첫 대기 (**R4 그대로: 첫 대기는 비용에 넣지 않음**) |
| 체감 `perceived_time_min` | 첫 대기 없음 | 그대로 (첫 대기 없음) |
| 도착 `arrive_min` | 출발 + 소요 | **실제 시계 도착** (출발 + 첫 대기 + 소요) — 구간 기록(trace) 끝과 같음 |
| 새 필드 | — | `clock_wait_min` = 시계에만 넣은 첫 대기 (분) |
| `include_initial_wait=True` | 비용·시각 모두 넣음 | 그대로 (G1 과 무관) |

- 스위치: `time_dependent.FIRST_WAIT_CLOCK` (환경 변수 `YEOYURO_FIRST_WAIT_CLOCK=1` 로 켬). 측정 동안 기본값 **끔**.
  두 엔진 모두 이 값 하나를 따른다.
- 켬일 때 산출 파일 이름에 `_g1` 를 붙인다 (`time_dependent.g1_name`). 기존(끔) 산출·보고서는 덮어쓰지 않는다.
- 바꾸지 않는 것: 후보 탐색(K·규칙), 그래프, 혼잡 값, 배차·대기 식, 분류 규칙·임계값, 표본·씨앗, 사전 등록된 v2.x 판정 기준.

## 3. 측정 (D-117a 구현 커밋 뒤, 사용자 PC, 환경 변수 켬)

| 단계 | 스크립트 | 산출 (`_g1`) |
|---|---|---|
| v2.0 v1 재현 | `20_validate_td_engine.py` | `td_engine_validation_g1.md` |
| v2.1 노출 | `21_build_route_profile_mart.py` | `route_profile_mart_g1`, `exposure_metrics_report_g1.md` |
| v2.2 시간 분산 | `22_build_temporal_shift_mart.py` | `temporal_shift_*_g1`, `temporal_shift_report_g1.md` |
| v2.3 분류 | `23_build_od_shiftability.py` | `od_shiftability_*_g1`, `od_shiftability_report_g1.md` |
| v2.3b 강건성 | `23b_robustness.py` | `robust_g1_*`, `robustness_report_g1.md` |
| v2.4 지도 | `24_build_mobility_atlas.py` | `mobility_atlas_*_g1` |
| v2.5 이벤트 | `25_event_stress_test.py` | `event_scenario_*_g1` |
| v2.6 9호선 | `27_line9_evaluation.py` | `l9_g1_*`, `line9_*_g1` |
| 3-B | `53_evaluate_korail_3b.py --workers 8 --cand v4 --tag d117g1` | `korail_3b_eval_d117g1` (B1 v2.3 비교는 `_g1` mart 와) |
| 비교 | `62_compare_d117.py` | `d117_compare.md` |

`26_build_line9.py`(9호선 자료 생성)는 엔진을 쓰지 않으므로 다시 돌리지 않는다. 그 안의 "수요 proxy 통일" 보조 표는 갱신하지 않는다 (한계).

## 4. 판정 기준

이것은 **정확성 수정**이다. 헤드라인 숫자가 좋아지는지·나빠지는지는 채택 조건이 아니다.

| 항목 | 기준 | 종류 |
|---|---|---|
| K1 정확성 (CI) | 합성·실제 경로에서: 켬일 때 첫 구간 시작 = 출발 + 첫 대기, `actual = 도착 − 출발 − 첫 대기`, 구성 합(차내+도보+환승 대기+초기 대기) = actual, trace 끝 = arrive, 체감 불변. 끔일 때 지금과 완전히 같음. `include_initial_wait=True` 결과는 켬·끔 같음 | **판정 (필수)** |
| K2 끔 불변 | 스위치 끔 상태에서 기존 테스트 전부 통과 (기존 mart·보고서 재현 포함) | **판정 (필수)** |
| K3 켬 무결성 | `_g1` 실행이 모두 오류 없이 끝남. 21 의 경로 점검 위반 0 (`time_decomposition`·`trace_end_ne_arrival` 포함). 20 의 v1 재현(고정 정책) 불일치 0. 53 d117g1 이 D-105 필수 기준 통과 (B1 v2.3 은 `_g1` mart 와) | **판정 (필수)** |
| R1 | v2.3 4유형 비율·95% 구간, H1·H2·H3·H5 판정 (v2.3 사전 등록 기준 그대로), holdout·민감도 | 보고 |
| R2 | v2.6 A·B군 비율, v2.6 가설 판정 (v2.6 사전 등록 기준 그대로) | 보고 |
| R3 | v2.5 H4a·H4b, v2.4 구조적 회랑 상위, v2.1·v2.2 요약 | 보고 |
| R4 | 같은 (OD, 시각) 의 유형이 바뀐 건수와 방향, 기준 경로·소요 변화 분포 | 보고 |
| R5 | 3-B: 확정 추천 바뀜 수 (d116f ↔ d117g1), 상태 이동, p95 | 보고 |

- K1·K2·K3 통과 → **채택** (D-117b): 스위치 기본값 켬, README·`v2_results.md` 헤드라인을 `_g1` 값으로 바꾸고
  수정 전 값은 "G1 수정 전" 으로 남김, 앱·테스트가 `_g1` 산출을 읽게 함. 기존 보고서·mart 파일은 지우지 않는다.
- 가설 판정이 바뀌면(예: H3 유지 → 기각) 그대로 결과로 적는다. 채택 여부와 무관하다.
- K1~K3 중 하나라도 실패 → 채택 안 함. 원인 기록, 새 D 번호로 다시.

## 5. 한계

- 1~9호선 첫 대기는 배차÷2 기대값이다 (실제 열차 시각이 아님). 코레일 첫 대기는 30분 구간 E 다.
- 시계를 기대값만큼 옮기므로, 실제 승객마다 다른 첫 대기의 분포는 반영하지 않는다.
- 측정은 한 번씩만 한다. 실행 시간은 보고하지 않는다 (병렬 작업자 수가 단계마다 다름).
