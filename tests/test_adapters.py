from universal_reconciler import DiscrepancyType
from universal_reconciler.adapters import LifeAnalyticsReconcilerAdapter, ToolboxAuditAdapter


def test_toolbox_audit_adapter():
    before = [
        {"doc_id": "DOC-1", "section_id": "S1", "title": "개요", "status": "DRAFT", "content_hash": "aaa", "char_count": 120, "updated_at": "2026-12-09T10:00:00+09:00"},
    ]
    after = [
        {"doc_id": "DOC-1", "section_id": "S1", "title": "개요", "status": "FINAL", "content_hash": "bbb", "char_count": 145, "updated_at": "2026-12-09T11:00:00+09:00"},
    ]
    res = ToolboxAuditAdapter.compare_snapshots(before, after)
    assert res["mode"] == "before_after"
    assert res["summary"]["total_discrepancies"] == 4


def test_life_analytics_reconciler_adapter():
    life_daily = [
        {"date": "2026-12-01", "spending_krw": 12000},
        {"date": "2026-12-02", "spending_krw": 15000},
    ]
    raw_map = {"2026-12-01": 12000, "2026-12-02": 10000}
    res = LifeAnalyticsReconcilerAdapter.reconcile_daily_metric(
        life_daily, raw_map, metric_field="spending_krw", abs_tol=1.0
    )
    by_type = res["summary"]["discrepancies_by_type"]
    assert by_type[DiscrepancyType.NUMERIC_MISMATCH.value] == 1
    assert by_type[DiscrepancyType.GROUP_SUMMARY_MISMATCH.value] == 1
    num_diff = next(d for d in res["discrepancies"] if d["discrepancy_type"] == DiscrepancyType.NUMERIC_MISMATCH.value)
    assert num_diff["delta"] == -5000.0
