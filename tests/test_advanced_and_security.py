"""Comprehensive security, edge-case, and advanced reconciliation tests."""
from pathlib import Path
import sqlite3

import openpyxl
import pytest

from universal_reconciler import (
    DiscrepancyType,
    ReconcileConfig,
    SchemaValidationError,
    UniversalReconciler,
    ValueState,
    export_excel,
    neutralize_cell,
)
from universal_reconciler.adapters import ToolboxAuditAdapter, UnifiedDashboardReconcilerCardAdapter


def test_value_state_distinction_zero_empty_null_uncollected():
    left = [
        {"id": "1", "val": 0},
        {"id": "2", "val": 0},
        {"id": "3", "val": ""},
        {"id": "4", "val": None},
    ]
    right = [
        {"id": "1", "val": None},
        {"id": "2", "val": "미수집"},
        {"id": "3", "val": None},
        {"id": "4", "val": None},
    ]
    cfg = ReconcileConfig(key_fields=["id"], compare_fields=["val"])
    rep = UniversalReconciler().reconcile(left, right, cfg)
    assert rep["summary"]["unchanged_rows"] == 1  # id=4 NULL vs NULL

    by_id = {d["key"]["id"]: d for d in rep["discrepancies"]}
    # Neon merge: ACTUAL_ZERO vs NULL is now the granular ZERO_VS_MISSING type (states preserved below)
    assert by_id["1"]["discrepancy_type"] == DiscrepancyType.ZERO_VS_MISSING_MISMATCH.value
    assert by_id["1"]["left_state"] == ValueState.ACTUAL_ZERO.value
    assert by_id["1"]["right_state"] == ValueState.NULL.value

    assert by_id["2"]["left_state"] == ValueState.ACTUAL_ZERO.value
    assert by_id["2"]["right_state"] == ValueState.UNCOLLECTED.value

    assert by_id["3"]["left_state"] == ValueState.EMPTY_STRING.value
    assert by_id["3"]["right_state"] == ValueState.NULL.value


def test_many_to_many_ambiguity_and_group_summary_reconciliation():
    left = [
        {"date": "2026-12-01", "dept": "A", "amount": 1000},
        {"date": "2026-12-01", "dept": "A", "amount": 2000},
        {"date": "2026-12-02", "dept": "B", "amount": 5000},
    ]
    right = [
        {"date": "2026-12-01", "dept": "A", "amount": 1000},
        {"date": "2026-12-01", "dept": "A", "amount": 2500},
        {"date": "2026-12-02", "dept": "B", "amount": 5000},
    ]
    cfg = ReconcileConfig(
        key_fields=["date", "dept"],
        compare_fields=["amount"],
        group_by_fields=["dept"],
        sum_fields=["amount"],
    )
    rep = UniversalReconciler().reconcile(left, right, cfg)
    assert rep["summary"]["ambiguous_m2n_keys"] == 1
    types = [d["discrepancy_type"] for d in rep["discrepancies"]]
    # Neon merge: M:N ambiguity type renamed to MANY_TO_MANY_AMBIGUITY (ambiguous_m2n_keys preserved)
    assert DiscrepancyType.MANY_TO_MANY_AMBIGUITY.value in types
    assert DiscrepancyType.GROUP_SUMMARY_MISMATCH.value in types

    grp_map = {g["group"]["dept"]: g for g in rep["group_summary"]}
    assert grp_map["A"]["sums"]["amount"]["diff"] == 500.0
    assert grp_map["A"]["matched"] is False
    assert grp_map["B"]["matched"] is True


def test_multi_sheet_excel_korean_encoding_and_korean_paths(tmp_path: Path):
    ko_dir = tmp_path / "한글_경로_검증"
    ko_dir.mkdir()

    # Multi-sheet Excel in Korean path
    xlsx = ko_dir / "다중시트_원본.xlsx"
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "1월"
    ws1.append(["코드", "금액"])
    ws1.append(["A1", 1000])
    ws2 = wb.create_sheet("2월")
    ws2.append(["코드", "금액"])
    ws2.append(["A2", 2000])
    wb.save(xlsx)

    # CP949-encoded Korean CSV in Korean path
    csv_cp949 = ko_dir / "비교대상_cp949.csv"
    csv_cp949.write_bytes("코드,금액\nA1,1000\nA2,2500\n".encode("cp949"))

    # SQLite in Korean path
    db_ko = ko_dir / "한글_디비.sqlite"
    con = sqlite3.connect(db_ko)
    con.execute("CREATE TABLE items (코드 TEXT, 금액 INTEGER)")
    con.executemany("INSERT INTO items VALUES (?, ?)", [("A1", 1000), ("A2", 2000)])
    con.commit()
    con.close()

    cfg = ReconcileConfig(key_fields=["코드"], compare_fields=["금액"])
    rep_csv = UniversalReconciler().reconcile(
        xlsx, csv_cp949, cfg, left_options={"sheet_names": "__all__"}
    )
    assert rep_csv["summary"]["left_rows"] == 2
    assert rep_csv["summary"]["total_discrepancies"] == 1
    assert "다중시트_원본.xlsx!2월:B2(금액)" == rep_csv["discrepancies"][0]["left_location"]["pointer"]

    rep_db = UniversalReconciler().reconcile(
        xlsx, db_ko, cfg, left_options={"sheet_names": "__all__"}
    )
    assert rep_db["summary"]["total_discrepancies"] == 0
    assert rep_db["summary"]["match_rate_pct"] == 100.0


def test_formula_injection_neutralization_in_excel_export(tmp_path: Path):
    assert neutralize_cell("=CMD|' /C calc'!A0") == "'=CMD|' /C calc'!A0"
    assert neutralize_cell("+1+1") == "'+1+1"
    assert neutralize_cell("@SUM(A1:A2)") == "'@SUM(A1:A2)"
    assert neutralize_cell(12345) == 12345

    left = [{"id": "1", "note": "=HYPERLINK(\"http://evil\",\"click\")"}]
    right = [{"id": "1", "note": "+2+3"}]
    cfg = ReconcileConfig(key_fields=["id"], compare_fields=["note"])
    rep = UniversalReconciler().reconcile(left, right, cfg)
    out_xlsx = tmp_path / "안전출력.xlsx"
    export_excel(rep, out_xlsx)

    wb = openpyxl.load_workbook(out_xlsx, read_only=True)
    ws = wb["Discrepancies"]
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    # left_value is column index 6, right_value is column index 7
    assert str(rows[1][6]).startswith("'=")
    assert str(rows[1][7]).startswith("'+")


def test_invalid_schema_and_unsafe_sqlite_query_rejected(tmp_path: Path):
    bad_json = tmp_path / "broken.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    cfg = ReconcileConfig(key_fields=["id"])
    with pytest.raises(SchemaValidationError):
        UniversalReconciler().reconcile(bad_json, [], cfg)

    # Missing key column
    with pytest.raises(SchemaValidationError):
        UniversalReconciler().reconcile([{"other": 1}], [{"id": 1}], cfg)

    # Unsafe SQLite query (DROP/DELETE)
    db = tmp_path / "ro.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE t (id TEXT)")
    con.commit()
    con.close()
    with pytest.raises(SchemaValidationError):
        UniversalReconciler().reconcile(db, [], cfg, left_options={"query": "DELETE FROM t"})


def test_custom_matcher_and_dashboard_toolbox_contracts():
    left = [{"id": "L1", "code": "ORD-100", "amt": 5000}]
    right = [{"id": "R9", "code": "ORD-100", "amt": 5000}]

    def match_by_code(l_row, r_row):
        if l_row.get("code") == r_row.get("code"):
            return True, 1.0, "주문번호 일치"
        return False, 0.0, ""

    cfg = ReconcileConfig(key_fields=["id"], compare_fields=["amt"], custom_matcher=match_by_code)
    rep = UniversalReconciler().reconcile(left, right, cfg)
    assert rep["summary"]["custom_matched_rows"] == 1
    assert rep["summary"]["unchanged_rows"] == 1

    env = ToolboxAuditAdapter.to_toolbox_envelope(rep)
    assert env["ok"] is True
    assert env["status"] == "SUCCESS"
    card = UnifiedDashboardReconcilerCardAdapter.to_status_card(rep)
    assert card["schema_version"] == "unified_dashboard.reconciler_card.v1"
    assert card["badge"] == "ok"
