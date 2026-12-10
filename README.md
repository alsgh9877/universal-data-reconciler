# Universal Data Reconciler

Read-only, streaming-friendly cross-source data reconciliation and before/after diff engine for **Excel (`.xlsx` multi-sheet)**, **CSV (UTF-8 / CP949 / EUC-KR)**, **JSON / JSONL (nested dot-path)**, and **SQLite (`mode=ro`)**.

> **Korean Documentation**: See [`README.ko.md`](./README.ko.md).

## Features

- **Read-Only Multi-Format Input**: Streams Excel (single or `__all__` multi-sheet with `A1` cell coordinates), CSV with automatic Korean encoding fallback (`utf-8-sig`, `utf-8`, `cp949`, `euc-kr`), JSON/JSONL with nested dot-path mapping, and SQLite (`file:...?mode=ro`, `SELECT`-only) including Korean/Unicode file paths.
- **Matching & Ambiguity Control**:
  - Primary keys, composite keys, and pluggable `custom_matcher`.
  - Fuzzy key matching strictly split into **confirmed** (`>= fuzzy_confirm_threshold`) vs **reviewable candidate** (`FUZZY_CANDIDATE`, `< fuzzy_confirm_threshold` or close ties).
  - Explicit **many-to-many (`AMBIGUOUS_MANY_TO_MANY`)** flagging instead of silent 1:1 pairing.
- **Semantic Value & Aggregate Checks**:
  - Distinguishes `ACTUAL_ZERO`, `EMPTY_STRING`, `NULL`, and `UNCOLLECTED` (`STATE_MISMATCH`).
  - Numeric absolute/relative tolerances, unit conversion (`krw`/`thousand_krw`/`man_krw`, `usd`/`cents`, `s`/`m`/`h`, `meter`/`km`, `g`/`kg`, `pct`/`ratio`), and KST (`+09:00`) date normalization.
  - Group-by count & sum reconciliation (`group_by_fields`, `sum_fields`).
- **Offline Result UI & Separate Exporters**:
  - Static offline viewer (`ui/reconciler_ui.html`, no server required) with match-rate/mismatch/missing/duplicate KPI cards, search/filter, and raw-row inspection modal.
  - Separate **Excel (`.xlsx`)** (reusing UWCW v2.1.1 `uwcw.excel_output` when present, with formula-injection neutralization), **JSON**, and **HTML** outputs plus non-destructive `PatchPreview` (`approved=False`).

## Quick Start

```bash
PYTHONPATH=src python3 -m universal_reconciler left.xlsx right.sqlite \
  --keys date,merchant \
  --abs-tol 10 \
  --format xlsx \
  --output out/reconcile_report.xlsx
```

## Performance (v0.2.1+)

Earlier measurements reused (not re-run for this release). Windows, Python 3.12.0, synthetic data.

| Scenario (`bench/bench_fuzzy.py`) | Input | Before (v0.2.0) | After (v0.2.1) |
|---|---|---|---|
| Fuzzy key, single date bucket (`bucketed_same_date`) | 1,000 rows each side | 5.2–6.5 s | 1.47 s |
| Fuzzy key, spread over 12 months (`bucketed_spread`) | 3,000 rows each side | 4.4–5.9 s | 2.4 s |
| Realistic names without digits | 500 rows each side | 3.6–4.6 s | 0.86 s |

Fuzzy normalisation is computed once per key and the similarity ratio only runs after length / character-multiset upper-bound filters pass; digit-token guards are precomputed. Summaries and discrepancy lists are identical before and after; 22/22 tests pass. Peak RSS 22–98 MB. Known limit: a very large single bucket where every row mismatches can still take tens of seconds. Numbers come from one PC.

## Verification

```bash
PYTHONPATH=src python3 -m pytest -v
```
