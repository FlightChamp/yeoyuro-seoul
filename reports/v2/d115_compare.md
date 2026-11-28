# D-115 비교 — 결과 불변 속도 개선 (d114a ↔ d115)

기준: [docs/v2/preregistration_d115.md](../../docs/v2/preregistration_d115.md) 4절 (구현·측정 전 고정).

## 판정: **채택 안 함**

| 항목 | 값 | 결과 |
|---|---|---|
| S1 결과 동일 | 설정 파일 15개, 행 불일치 0, JSON 판정 값 차이 9 | **실패** |
| S2 D-105 필수 기준 | B1 ✓, B2 ✓, B3 ✓, B7 ✓, B10 ✓, B11 ✓, B13 ✓, errors ✓, blank_stops ✓ | **통과** |
| S3 base p95 ≤ 2.0초 | 2.305 → **1.718초** | **통과** |

## S4 시간 (보고)

| 항목 | d114a | d115 | 비율 |
|---|---|---|---|
| p50 (초) | 0.674 | 0.514 | 0.76 |
| p95 (초) | 2.305 | 1.718 | 0.75 |
| 최대 (초) | 4.828 | 3.831 | 0.79 |
| 53 전체 실행 (초) | 3097 | 2356 | 0.76 |
| 계산기 생성 최대 (초) | 3.860 | 4.321 | — |

## S1 설정 파일별

| 파일 | 행 수 | 열 같음 | 키 같음 | 값 다른 행 |
|---|---|---|---|---|
| B4_3a.parquet | 2472 / 2472 | ✓ | ✓ | 0 |
| B4_3b.parquet | 2472 / 2472 | ✓ | ✓ | 0 |
| b1.00.parquet | 1560 / 1560 | ✓ | ✓ | 0 |
| b1.60.parquet | 1560 / 1560 | ✓ | ✓ | 0 |
| b2.78.parquet | 1560 / 1560 | ✓ | ✓ | 0 |
| base.parquet | 1560 / 1560 | ✓ | ✓ | 0 |
| k20.parquet | 1560 / 1560 | ✓ | ✓ | 0 |
| m0.5.parquet | 1560 / 1560 | ✓ | ✓ | 0 |
| m2.0.parquet | 1560 / 1560 | ✓ | ✓ | 0 |
| maxonly.parquet | 1560 / 1560 | ✓ | ✓ | 0 |
| noGC.parquet | 1560 / 1560 | ✓ | ✓ | 0 |
| nodir.parquet | 1560 / 1560 | ✓ | ✓ | 0 |
| u+1.parquet | 1560 / 1560 | ✓ | ✓ | 0 |
| u-1.parquet | 1560 / 1560 | ✓ | ✓ | 0 |
| x1.0.parquet | 1560 / 1560 | ✓ | ✓ | 0 |

### 다른 곳 (첫 행)

- JSON .B4.a_best_missing_examples
- JSON .B4.examples
- JSON .B5.b1.00.examples
- JSON .B5.b2.78.examples
- JSON .B5.u+1.examples
- JSON .B5.u-1.examples
- JSON .CMP.noGC.a_best_missing_examples
- JSON .CMP.noGC.examples
- JSON .CMP.nodir.examples

## 한계

- 시간은 53 실행 중 작업자 8개가 동시에 잰 값이라 PC 상태에 따라 흔들린다. 같은 코드 반복 실행 간 차이는 재지 않았다.
- 공개 앱(3-B 없음)의 3-A 켬 계산 시간은 따로 재지 않았다.

