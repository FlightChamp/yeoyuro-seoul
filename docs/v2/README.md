# docs/v2 — 여유로 서울 제품 v2 문서

> **이름 주의**: `docs/PROJECT_PLAN_v2.md`, `docs/HANDOVER_v2.md`, `docs/HANDOVER_v3.md` 는
> **v1 개발 중의 기획 개정본·인수인계 기록**이다. 제품 v2 와 무관하며 소급 수정하지 않는다.
> 제품 v2 문서는 모두 이 폴더(`docs/v2/`)에 둔다.

## 규칙

1. 문서에 적는 수치는 `reports/v2/*.md` 산출물에서만 인용한다. 분석 전 수치는 쓰지 않는다.
2. 임계값·정책을 바꾸면 `decision_log.md` 에 날짜·이유와 함께 먼저 기록한다.
3. "실시간", "예측", "스트레스 지수" 표현을 쓰지 않는다. "과거 패턴 기반 기대 혼잡", "혼잡 노출 시간"을 쓴다.

## 문서 목록

| 문서 | 단계 | 상태 |
|---|---|---|
| **[v2_results.md](v2_results.md)** | 전 단계 | **v2 결과 요약 (1~8호선 / 1~9호선) — 먼저 읽을 문서** |
| [decision_log.md](decision_log.md) | 전 단계 | 작성 중 |
| [time_dependent_routing.md](time_dependent_routing.md) | v2.0 | 초판 |
| [temporal_shift.md](temporal_shift.md) | v2.2 | 초판 |
| [v2_roadmap.md](v2_roadmap.md) | 전 단계 | 2026-11-28 갱신 (D-111b 뒤, 면담 시연 우선순위·로컬/공개 기능 범위) |
| [line9.md](line9.md) | v2.6 | Phase A·B·C(정원 보정) 완료 |
| [counterfactual.md](counterfactual.md) | Release | 초판 |
| [app_ia.md](app_ia.md) | Release | 초판 (앱 IA 리팩토링) |
| [preregistration_v26.md](preregistration_v26.md) | v2.6 | 고정 (Phase B 전) |
| [preregistration_v26c_capacity.md](preregistration_v26c_capacity.md) | v2.6c | 고정 |
| [exposure_metrics.md](exposure_metrics.md) | v2.1 | 초판 |
| [preregistration_v23.md](preregistration_v23.md) | v2.3 | 고정 |
| [od_shiftability.md](od_shiftability.md) | v2.3 | 초판 |
| [preregistration_v23b_robustness.md](preregistration_v23b_robustness.md) | v2.3b | 고정 |
| [robustness.md](robustness.md) | v2.3b | 초판 |
| [v2_evaluation_strategy.md](v2_evaluation_strategy.md) | 전 단계 | 초판 (사전 등록·강건성·코드 검증 체계) |
| [mobility_atlas.md](mobility_atlas.md) | v2.4 | 초판 |
| [preregistration_v25.md](preregistration_v25.md) | v2.5 | 고정 |
| [event_stress_test.md](event_stress_test.md) | v2.5 | 초판 |
| [preregistration_3a2.md](preregistration_3a2.md) | Phase 3A-2 | 고정 (3A-2 계산 전, D-093) |
| [d114_transfer_u.md](d114_transfer_u.md) | Phase 3-B | 사후 교체 기록 (D-114, 결과 전) — C3 환승 5연결 U 교체 |
| [d114_verdict.md](d114_verdict.md) | Phase 3-B | 판정 (D-114b) — R1 통과, 교체 유지 |
| [preregistration_d115.md](preregistration_d115.md) | Phase 3-B | 고정 (D-115, 구현 전) — 결과 불변 속도 개선, p95 ≤ 2.0초 |
| [d115_verdict.md](d115_verdict.md) | Phase 3-B | 판정 (D-115b) — 채택 보류, 원래 평가·사후 원인 분석 분리 |
| [preregistration_d116.md](preregistration_d116.md) | Phase 3-B | 고정 (D-116, 구현 전) — 결정성 고친 53 으로 Yen v1 ↔ fast 재측정 |
| [d116_verdict.md](d116_verdict.md) | Phase 3-B | 판정 (D-116b) — fast 채택, p95 1.672초 |
| [preregistration_d117.md](preregistration_d117.md) | v2 전체 | 고정 (D-117, 구현 전) — G1 시간축 결함 수정 (두 엔진) |
| [d117_verdict.md](d117_verdict.md) | v2 전체 | 판정 (D-117b) — G1 수정 채택, 가설 판정 불변 |

## 공모전 버전 문서 (contest 브랜치 동결, 참고용)

| 문서 | 상태 |
|---|---|
| [preregistration_transfer_car.md](preregistration_transfer_car.md) | 고정 (공모전 P0, 4호선 칸별 샘플 — 샘플 원본은 저장소에 없음) |
