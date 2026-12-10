# Universal Data Reconciler — 범용 데이터 대조 및 검증기

**Excel(다중 시트)**, **CSV(UTF-8/CP949/EUC-KR)**, **JSON/JSONL(중첩 경로)**, **SQLite(`mode=ro`)** 파일을 원본 수정 없이 읽기 전용으로 대조하고 변경 전후를 검증하는 독립형 Python 모듈 및 오프라인 결과 UI입니다.

> **English Documentation**: [`README.md`](./README.md)

## 핵심 기능

- **읽기 전용 다중 포맷 입력**:
  - Excel 다중 시트(`sheet_names="__all__"`) 및 `A1` 셀 좌표(`파일명!시트명:C3(열명)`) 추적
  - 한글 인코딩 자동 폴백(`utf-8-sig` → `utf-8` → `cp949` → `euc-kr`) 및 한글 파일/폴더 경로 지원
  - 중첩 JSON dot-path 매핑(`meta.id`, `pay.amt`) 및 사용자 지정 열 매핑
  - SQLite 읽기 전용 URI(`mode=ro`) 및 순수 `SELECT` 쿼리 제한
- **정밀 대조 및 모호성 분리**:
  - 기본키·복합키·사용자 지정 매칭(`custom_matcher`)
  - 유사 문자열 매칭을 **확정 결과(`fuzzy_confirmed`)**와 **검토 후보(`FUZZY_CANDIDATE`)**로 분리
  - **다대다(`AMBIGUOUS_MANY_TO_MANY`)** 매칭 모호성 명시적 표시
  - **실제 0(`ACTUAL_ZERO`), 빈 문자열(`EMPTY_STRING`), NULL(`NULL`), 미수집(`UNCOLLECTED`)** 구분
  - 수치 허용 오차, 단위 환산, KST 날짜 정규화, 그룹별 건수·합계 대조
- **오프라인 결과 UI 및 별도 파일 출력**:
  - 별도 서버 없는 정적 HTML UI(`ui/reconciler_ui.html`): 데이터셋 선택, 기준 설정, 일치율·불일치·누락·중복 카드, 검색·필터, 원문 보기 모달 제공
  - 기존 UWCW v2.1.1 Excel 출력 엔진(`uwcw.excel_output`) 재사용 + 수식 주입 중화(`=`, `+`, `-`, `@` 앞 `'` 이스케이프) 적용 Excel/JSON/HTML 별도 파일 내보내기

## 성능 기록 (v0.2.1 이후)

기존 측정을 재사용했습니다(이번 릴리스에서 대량 재측정하지 않음). Windows, Python 3.12.0, 2026-12-10, 합성 데이터.

| 시나리오 (`bench/bench_fuzzy.py`) | 입력 규모 | 개선 전(v0.2.0) | 개선 후(v0.2.1) |
|---|---|---|---|
| 퍼지 키, 날짜 1개 버킷 (`bucketed_same_date`) | 좌우 각 1,000행 | 5.2~6.5초 | 1.47초 |
| 퍼지 키, 12개월 분산 (`bucketed_spread`) | 좌우 각 3,000행 | 4.4~5.9초 | 2.4초 |
| 숫자 없는 현실적 명칭 | 좌우 각 500행 | 3.6~4.6초 | 0.86초 |

- **개선 내용**: 퍼지 정규화를 키마다 한 번만 계산하고, 길이·문자 다중집합 상한 필터를 통과한 쌍만 유사도(`SequenceMatcher.ratio`)를 계산합니다. 숫자 토큰 가드도 키별로 미리 계산합니다.
- **동등성**: 개선 전후 요약(summary)과 불일치 목록이 완전히 같음을 확인했습니다. 테스트 22/22 통과.
- **메모리**: 22~98MB(Peak RSS, psutil 10ms 폴링 근사치).
- **재현**: `PYTHONPATH=src python bench/bench_fuzzy.py bucketed_same_date 1000` / `... bucketed_spread 3000`
- **한계**: 한 버킷 안에서 전부 불일치하는 대규모 입력은 상한 필터로도 수십 초가 걸릴 수 있습니다(구조적 한계, 후보 블록킹은 의미 변경 위험으로 미도입). 개인 PC 1대에서 잰 값이라 다른 환경의 절대 시간은 다릅니다.

## 실행 및 테스트

```bash
PYTHONPATH=src python3 -m pytest -v
```
