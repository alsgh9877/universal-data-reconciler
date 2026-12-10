import hashlib
import json
import sqlite3
from pathlib import Path

import openpyxl

from universal_reconciler import ReconcileConfig, UnitRule, UniversalReconciler


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_cross_format_excel_csv_json_sqlite_readonly_and_mapping(tmp_path: Path):
    xlsx_path = tmp_path / "left_ledger.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Transactions"
    ws.append(["거래일자", "가맹점명", "금액_천원", "비고"])
    ws.append(["2026-12-01", "스타벅스 강남점", 12.5, "커피"])
    ws.append(["2026-12-02", "교보문고", 25.0, "도서"])
    ws.append(["2026-12-03", "올리브영", 18.0, "생활용품"])
    wb.save(xlsx_path)

    db_path = tmp_path / "right_db.sqlite"
    con = sqlite3.connect(db_path)
    con.execute("CREATE TABLE ledger (tx_date TEXT, store TEXT, amount_krw REAL, note TEXT)")
    con.executemany(
        "INSERT INTO ledger VALUES (?, ?, ?, ?)",
        [
            ("2026-12-01", "스타벅스 강남점", 12500, "커피"),
            ("2026-12-02", "교보문고", 26000, "도서 할인 미반영"),
            ("2026-12-04", "GS25", 4500, "간식"),
        ],
    )
    con.commit()
    con.close()

    h_xlsx_before = _sha256(xlsx_path)
    h_db_before = _sha256(db_path)

    cfg = ReconcileConfig(
        key_fields=["date", "merchant"],
        compare_fields=["amount", "memo"],
        left_mapping={"거래일자": "date", "가맹점명": "merchant", "금액_천원": "amount", "비고": "memo"},
        right_mapping={"tx_date": "date", "store": "merchant", "amount_krw": "amount", "note": "memo"},
        unit_rules={"amount": UnitRule(left_unit="thousand_krw", right_unit="krw", target_unit="krw")},
        field_types={"date": "date", "amount": "numeric", "memo": "string"},
    )
    report = UniversalReconciler().reconcile(xlsx_path, db_path, cfg)

    assert report["read_only"] is True
    assert report["originals_modified"] is False
    assert _sha256(xlsx_path) == h_xlsx_before
    assert _sha256(db_path) == h_db_before

    s = report["summary"]
    assert s["left_rows"] == 3
    assert s["right_rows"] == 3
    assert s["exact_matched_rows"] == 2
    assert s["unchanged_rows"] == 1
    assert s["missing_in_right"] == 1
    assert s["missing_in_left"] == 1

    num_diffs = [d for d in report["discrepancies"] if d["discrepancy_type"] == "NUMERIC_MISMATCH"]
    assert len(num_diffs) == 1
    assert num_diffs[0]["left_location"]["pointer"] == "left_ledger.xlsx!Transactions:C3(금액_천원)"
    assert num_diffs[0]["right_location"]["pointer"] == "right_db.sqlite!ledger:rowid=2(amount_krw)"


def test_csv_and_nested_json_dot_path_mapping(tmp_path: Path):
    csv_path = tmp_path / "left.csv"
    csv_path.write_text("id,date,total\n1,2026-12-01,10000\n2,2026-12-02,20000\n", encoding="utf-8")

    json_path = tmp_path / "right.json"
    json_path.write_text(
        json.dumps({
            "items": [
                {"meta": {"id": "1"}, "ts": "2026-12-01T00:00:00+09:00", "pay": {"amt": 10000}},
                {"meta": {"id": "2"}, "ts": "2026-12-02T00:00:00+09:00", "pay": {"amt": 20500}},
            ]
        }),
        encoding="utf-8",
    )

    cfg = ReconcileConfig(
        key_fields=["id"],
        compare_fields=["amount"],
        left_mapping={"id": "id", "total": "amount"},
        right_mapping={"meta.id": "id", "pay.amt": "amount"},
        field_types={"amount": "numeric"},
    )
    report = UniversalReconciler().reconcile(csv_path, json_path, cfg, right_options={"records_path": "items"})
    assert report["summary"]["exact_matched_rows"] == 2
    assert report["summary"]["total_discrepancies"] == 1
    assert report["discrepancies"][0]["delta"] == 500.0
