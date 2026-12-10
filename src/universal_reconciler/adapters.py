"""Reusable read-only adapters for Toolbox Document Auditor, LifeAnalytics, and Unified Dashboard v2."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .engine import UniversalReconciler
from .models import FieldTolerance, ReconcileConfig
from .reuse_bridge import get_reuse_status, get_toolbox_doc_module

KST = timezone(timedelta(hours=9))


class ToolboxAuditAdapter:
    """Reuses UniversalReconciler for Toolbox Document Automation change-tracker & auditor snapshots."""

    DEFAULT_CONFIG = ReconcileConfig(
        key_fields=["doc_id", "section_id"],
        compare_fields=["title", "status", "content_hash", "char_count", "updated_at"],
        field_types={
            "char_count": "numeric",
            "updated_at": "date",
            "title": "string",
            "status": "string",
            "content_hash": "string",
        },
        tolerances={
            "char_count": FieldTolerance(abs_tol=0.0),
            "updated_at": FieldTolerance(date_tol_seconds=1.0),
        },
    )

    @classmethod
    def reuse_status(cls, *, toolbox_src_dir: str | Path | None = None, uwcw_src_dir: str | Path | None = None) -> dict[str, str]:
        return get_reuse_status(uwcw_src_dir=uwcw_src_dir, toolbox_src_dir=toolbox_src_dir)

    @classmethod
    def compare_snapshots(
        cls,
        before_records: list[dict[str, Any]],
        after_records: list[dict[str, Any]],
        *,
        config: ReconcileConfig | None = None,
        toolbox_src_dir: str | Path | None = None,
    ) -> dict[str, Any]:
        report = UniversalReconciler().diff_before_after(
            before_records,
            after_records,
            config or cls.DEFAULT_CONFIG,
        )
        _, tb_status = get_toolbox_doc_module(toolbox_src_dir)
        report["toolbox_reuse_status"] = tb_status
        return report

    @staticmethod
    def to_toolbox_envelope(report: dict[str, Any], *, action: str = "reconcile") -> dict[str, Any]:
        """Wrap report in Personal Toolbox extension response envelope (toolbox_ui_contract.json)."""
        total = report["summary"]["total_discrepancies"]
        return {
            "ok": True,
            "module_id": "universal_data_reconciler",
            "action": action,
            "status": "SUCCESS" if total == 0 else "WARN",
            "generated_at": datetime.now(KST).isoformat(timespec="seconds"),
            "data": report,
            "error": None,
            "reused_components": [
                "universal_data_reconciler",
                "uwcw.excel_output (or formula-safe fallback)",
                "toolbox_doc_automation.contract.v1",
            ],
        }


class LifeAnalyticsReconcilerAdapter:
    """Bridges LifeAnalytics daily summaries and raw aggregates through UniversalReconciler."""

    @staticmethod
    def reconcile_daily_metric(
        life_daily: list[dict[str, Any]],
        raw_daily_map: dict[str, float],
        *,
        metric_field: str,
        abs_tol: float = 0.0,
    ) -> dict[str, Any]:
        right_rows = [{"date": d, metric_field: v} for d, v in sorted(raw_daily_map.items())]
        left_rows = [
            {"date": r["date"], metric_field: r.get(metric_field)}
            for r in life_daily
            if isinstance(r, dict) and r.get("date")
        ]
        cfg = ReconcileConfig(
            key_fields=["date"],
            compare_fields=[metric_field],
            field_types={"date": "date", metric_field: "numeric"},
            tolerances={metric_field: FieldTolerance(abs_tol=abs_tol)},
            sum_fields=[metric_field],
        )
        return UniversalReconciler().reconcile(left_rows, right_rows, cfg)


class UnifiedDashboardReconcilerCardAdapter:
    """Produces a Unified Dashboard v2 status card from any UniversalReconciler report."""

    @staticmethod
    def to_status_card(report: dict[str, Any], *, title: str = "범용 데이터 대조") -> dict[str, Any]:
        s = report["summary"]
        badge = (
            "fail" if (s.get("ambiguous_m2n_keys", 0) > 0 or s.get("total_discrepancies", 0) > 0)
            else "ok"
        )
        return {
            "schema_version": "unified_dashboard.reconciler_card.v1",
            "card_id": "universal_data_reconciler_status",
            "page": "WORKSPACE",
            "title": title,
            "read_only": True,
            "originals_modified": False,
            "generated_at_kst": datetime.now(KST).isoformat(timespec="seconds"),
            "badge": badge,
            "match_rate_pct": s.get("match_rate_pct", 0.0),
            "headline": f"일치율 {s.get('match_rate_pct', 0.0)}% · 불일치 {s.get('total_discrepancies', 0)}건",
            "subline": (
                f"누락 {s.get('missing_in_left', 0) + s.get('missing_in_right', 0)} · "
                f"중복 {s.get('left_duplicates', 0) + s.get('right_duplicates', 0)} · "
                f"유사후보 {s.get('fuzzy_candidate_rows', 0)}"
            ),
            "metrics": s,
        }
