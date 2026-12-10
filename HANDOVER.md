# HANDOVER — Universal Data Reconciler v0.2.0 (Public-Ready Candidate)

## 1. Deliverables & Boundaries
- **Public-Ready Candidate ZIP**: `universal-data-reconciler.zip` (MIT License, bilingual `README.md` / `README.ko.md`, `LICENSE_REVIEW.md`, `ARCHITECTURE.md`, `TEST_REPORT.md`, `HANDOVER.md`, `specs/reconciler_ui_contract.json`, `ui/reconciler_ui.html`, full source & 14 tests).
- **Private Personal Engine**: Kept strictly separate in `personal-data-quality-engine.zip` (no personal life rules or private links inside the universal package).
- **Operational Guardrails**: No original file mutation (`originals_modified=False`), no new server, no paid APIs, GitHub publishing was performed later as v0.2.1.

## 2. Reuse & Integration Points
1. **UWCW v2.1.1 Excel Export**: Pass `uwcw_src_dir` to `export_excel(..., uwcw_src_dir=...)` (or place `uwcw` on `PYTHONPATH`) to directly invoke `uwcw.excel_output.cell_value` and `_format`; standalone runs automatically use the matching built-in `neutralize_cell` fallback.
2. **Toolbox Document Auditor & UI**: Use `ToolboxAuditAdapter.compare_snapshots()` and `ToolboxAuditAdapter.to_toolbox_envelope()` matching `specs/reconciler_ui_contract.json`.
3. **LifeAnalytics & Unified Dashboard v2**: Use `LifeAnalyticsReconcilerAdapter.reconcile_daily_metric()` and `UnifiedDashboardReconcilerCardAdapter.to_status_card()` (`unified_dashboard.reconciler_card.v1`).
4. **Offline Browser UI**: Open `ui/reconciler_ui.html` directly in a local browser to run CSV/JSON comparisons or inspect JSON reports produced by the Python CLI.
