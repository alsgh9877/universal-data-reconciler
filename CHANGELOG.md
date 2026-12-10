# Changelog

## [0.2.1] - 2026-12-10

첫 공개 릴리스입니다.

### Changed
- 퍼지 매칭 성능 개선: 키별 사전 정규화, 길이·문자 다중집합 상한 필터, 숫자 토큰 사전 계산. 결과는 0.2.0과 동일합니다(README "성능 기록" 참조).

### Added
- `bench/bench_fuzzy.py` 합성 데이터 재현 벤치마크
- GitHub Actions CI (Ubuntu·Windows × Python 3.11·3.12)
