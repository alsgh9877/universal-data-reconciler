# ARCHITECTURE — Universal Data Reconciler v0.2.0

## 1. Personal vs. Universal Layer Separation

- **`universal-data-reconciler` (Public-Ready Core)**: Domain-agnostic read-only data reconciliation engine, streaming loaders, value-state/tolerance/unit engine, group reconciliation, formula-safe exporters, offline UI, and Toolbox/Unified Dashboard contracts.
- **`personal-data-quality-engine` (Private Personal Layer)**: Card-bill double-counting, approval/cancel/refund pairing, sleep/steps/ActivityWatch/OwnTracks date-boundary rules, and Personal API Hub / LifeAnalytics freshness rules.

## 2. Component Overview

| Component | Path | Responsibility |
| :--- | :--- | :--- |
| Models | `src/universal_reconciler/models.py` | `ValueState`, `DiscrepancyType`, `SourceLocation` (with Excel `cell_ref`), `ReconcileConfig`, `PatchPreviewItem` |
| Loaders | `src/universal_reconciler/loaders.py` | Read-only multi-sheet Excel, Korean-encoding CSV (`utf-8-sig`/`cp949`/`euc-kr`), nested JSON/JSONL, `mode=ro` SQLite with Unicode/Korean path URI quoting |
| Matching | `src/universal_reconciler/matching.py` | `ACTUAL_ZERO`/`EMPTY_STRING`/`NULL`/`UNCOLLECTED` classification, unit conversion, KST normalization, `SequenceMatcher` fuzzy scoring |
| Engine | `src/universal_reconciler/engine.py` | Hash-indexed O(N+M) reconciliation, M:N ambiguity detection, confirmed vs candidate fuzzy separation, custom matcher, group count/sum reconciliation |
| Exporters | `src/universal_reconciler/exporters.py` | Reuses UWCW v2.1.1 `uwcw.excel_output` when present + formula-injection neutralization (`neutralize_cell`), 4-sheet Excel, JSON, interactive HTML |
| Reuse Adapters | `src/universal_reconciler/adapters.py` | `ToolboxAuditAdapter` (with Toolbox response envelope), `LifeAnalyticsReconcilerAdapter`, `UnifiedDashboardReconcilerCardAdapter` |
| Offline UI & Contract | `ui/reconciler_ui.html`, `specs/reconciler_ui_contract.json` | Server-less local browser UI + Toolbox/Unified Dashboard JSON contract |
