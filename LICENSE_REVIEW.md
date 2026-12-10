# LICENSE REVIEW — Universal Data Reconciler (Public-Ready Candidate)

## 1. Project License
- **Selected License**: MIT License (`LICENSE`).
- **Scope**: Applies solely to `universal-data-reconciler` (generic, domain-agnostic reconciliation engine, offline static UI, and adapter contracts). Private personal life-data rules remain isolated in `personal-data-quality-engine` and are excluded from this package.

## 2. Dependency License Audit

| Dependency | Version | License | Compatibility with MIT | Usage |
| :--- | :--- | :--- | :--- | :--- |
| Python Standard Library (`csv`, `json`, `sqlite3`, `difflib`, `datetime`, `urllib`, `html`) | Python >= 3.12 | PSF License 2.0 | Compatible | Core loaders, matching, HTML/JSON export |
| `openpyxl` | `>= 3.1` (tested `3.1.5`) | MIT License | Compatible | Read-only Excel input & formula-safe Excel export |
| `pytest` (dev/test only) | `9.2.0` | MIT License | Compatible | Automated test suite |
| Optional `uwcw.excel_output` (runtime hook) | v2.1.1 (local optional) | Internal/Local | Optional dynamic import with standalone fallback | Reused if present on `PYTHONPATH`; not bundled |

## 3. Privacy, Security & Publishing Checklist
- **PII / Personal Data**: 0 personal records, 0 account/card numbers, 0 private Drive/Sheets URLs in code, tests, fixtures, or UI samples.
- **External Network / Paid APIs**: 0 outbound network calls, 0 paid API dependencies, 0 extra servers.
- **GitHub Publication Status**: Published (v0.2.1, 2026-12-10; v0.2.2 Python 3.12+ correction).
