"""Neon independent verification regression tests for Universal Data Reconciler."""
from __future__ import annotations

import csv
import hashlib
from pathlib import Path
import sqlite3
import time
import tracemalloc

import openpyxl
import pytest

from universal_reconciler import (
    DiscrepancyType,
    ReconcileConfig,
    UniversalReconciler,
    export_excel,
    export_html,
    export_json,
)
from universal_reconciler.__main__ import main as cli_main
from universal_reconciler.adapters import ToolboxAuditAdapter
from universal_reconciler.reuse_bridge import get_reuse_status


def test_currency_decimal_precision_and_timezone_boundaries():
    rec = UniversalReconciler()

    # 1. Currency mismatch: ₩1000 vs $1000 must NOT be judged equal
    r_cur = rec.reconcile(
        [{"id": "1", "amt": "₩1000"}],
        [{"id": "1", "amt": "$1000"}],
        ReconcileConfig(key_fields=["id"]),
    )
    assert r_cur["summary"]["total_discrepancies"] == 1
    assert r_cur["discrepancies"][0]["discrepancy_type"] == DiscrepancyType.CURRENCY_MISMATCH.value

    # 2. Decimal precision: 0.30 == 0.3, and 18-digit ints 100000000000000001 != 100000000000000002
    r_dec = rec.reconcile(
        [
            {"id": "A", "v": "0.30"},
            {"id": "B", "v": "100000000000000001"},
        ],
        [
            {"id": "A", "v": "0.3"},
            {"id": "B", "v": "100000000000000002"},
        ],
        ReconcileConfig(key_fields=["id"], field_types={"v": "numeric"}),
    )
    assert r_dec["summary"]["unchanged_rows"] == 1
    assert r_dec["summary"]["total_discrepancies"] == 1
    assert r_dec["discrepancies"][0]["key"]["id"] == "B"

    # 3. Custom default_timezone (-05:00) properly converted to KST
    r_tz = rec.reconcile(
        [{"id": "1", "ts": "2026-12-09 10:00:00"}],
        [{"id": "1", "ts": "2026-12-10T00:00:00+09:00"}],
        ReconcileConfig(key_fields=["id"], field_types={"ts": "date"}, default_timezone="-05:00"),
    )
    assert r_tz["summary"]["total_discrepancies"] == 0


def test_null_empty_zero_and_collection_failure_distinction():
    rec = UniversalReconciler()
    r = rec.reconcile(
        [
            {"id": "1", "v": None},
            {"id": "2", "v": 0},
            {"id": "3", "v": 0},
            {"id": "4", "v": "COLLECTION_FAILED"},
        ],
        [
            {"id": "1", "v": ""},
            {"id": "2", "v": None},
            {"id": "3", "v": ""},
            {"id": "4", "v": "COLLECTION_FAILED"},
        ],
        ReconcileConfig(key_fields=["id"]),
    )
    types = {d["key"]["id"]: d["discrepancy_type"] for d in r["discrepancies"]}
    assert types["1"] == DiscrepancyType.NULL_VS_EMPTY_MISMATCH.value
    assert types["2"] == DiscrepancyType.ZERO_VS_MISSING_MISMATCH.value
    assert types["3"] == DiscrepancyType.ZERO_VS_MISSING_MISMATCH.value
    assert types["4"] == DiscrepancyType.COLLECTION_FAILURE_MISMATCH.value


def test_one_to_many_many_to_one_and_many_to_many_cardinality():
    rec = UniversalReconciler()
    left = [
        {"k": "1N", "v": 10},
        {"k": "N1", "v": 20},
        {"k": "N1", "v": 21},
        {"k": "MN", "v": 30},
        {"k": "MN", "v": 31},
    ]
    right = [
        {"k": "1N", "v": 10},
        {"k": "1N", "v": 11},
        {"k": "N1", "v": 20},
        {"k": "MN", "v": 30},
        {"k": "MN", "v": 32},
    ]
    r = rec.reconcile(left, right, ReconcileConfig(key_fields=["k"]))
    by_type = r["summary"]["discrepancies_by_type"]
    assert by_type.get(DiscrepancyType.ONE_TO_MANY_AMBIGUITY.value) == 1
    assert by_type.get(DiscrepancyType.MANY_TO_ONE_AMBIGUITY.value) == 1
    assert by_type.get(DiscrepancyType.MANY_TO_MANY_AMBIGUITY.value) == 1
    assert r["summary"]["ambiguous_cardinality_keys"] == 3


def test_fuzzy_false_positive_numeric_conflict_and_ambiguity_reporting():
    rec = UniversalReconciler()

    # 1. Numeric token conflict: 강남1호점 vs 강남2호점 must NOT falsely fuzzy-match
    r_fp = rec.reconcile(
        [{"date": "2026-12-09", "merchant": "스타벅스 강남1호점", "amt": 5000}],
        [{"date": "2026-12-09", "merchant": "스타벅스 강남2호점", "amt": 5000}],
        ReconcileConfig(key_fields=["date", "merchant"], fuzzy_key_fields=["merchant"], fuzzy_key_threshold=0.80),
    )
    assert r_fp["summary"]["fuzzy_matched_rows"] == 0
    assert r_fp["summary"]["missing_in_right"] == 1
    assert r_fp["summary"]["missing_in_left"] == 1

    # 2. Ambiguous tie: 2 candidates with equal similarity -> FUZZY_MATCH_AMBIGUOUS, NOT silently matched
    r_amb = rec.reconcile(
        [
            {"date": "2026-12-09", "merchant": "스타벅스 강남1호점", "amt": 5000},
            {"date": "2026-12-09", "merchant": "스타벅스 강남2호점", "amt": 5000},
        ],
        [{"date": "2026-12-09", "merchant": "스타벅스 강남점", "amt": 5000}],
        ReconcileConfig(key_fields=["date", "merchant"], fuzzy_key_fields=["merchant"], fuzzy_key_threshold=0.80),
    )
    assert r_amb["summary"]["fuzzy_matched_rows"] == 0
    assert r_amb["summary"]["ambiguous_fuzzy_matches"] == 1
    assert any(d["discrepancy_type"] == DiscrepancyType.FUZZY_MATCH_AMBIGUOUS.value for d in r_amb["discrepancies"])


def test_excel_formula_injection_html_xss_and_malformed_sqlite(tmp_path: Path):
    rec = UniversalReconciler()
    r = rec.reconcile(
        [{"id": "1", "v": "=CMD|' /C calc'!A0"}, {"id": "2", "v": "\t+1+1"}, {"id": "3", "v": " @SUM(A1:A2)"}],
        [{"id": "1", "v": "<script>alert('xss')</script>"}, {"id": "2", "v": "-2+3"}, {"id": "3", "v": "safe"}],
        ReconcileConfig(key_fields=["id"]),
    )

    # Excel formula injection neutralized
    xp = export_excel(r, tmp_path / "safe.xlsx")
    wb = openpyxl.load_workbook(xp, read_only=True)
    rows = list(wb["Discrepancies"].iter_rows(min_row=2, values_only=True))
    wb.close()
    for row in rows:
        for cell in (row[4], row[5]):
            if isinstance(cell, str) and cell:
                assert not cell.startswith(("=", "+", "-", "@", "\t", "\r")), f"Unneutralized cell: {cell!r}"

    # HTML XSS escaped + CSP header present
    hp = export_html(r, tmp_path / "safe.html")
    htxt = hp.read_text(encoding="utf-8")
    assert "<script>alert" not in htxt
    assert "&lt;script&gt;alert(&#x27;xss&#x27;)&lt;/script&gt;" in htxt
    assert "Content-Security-Policy" in htxt

    # Malformed SQLite inputs cleanly rejected with ValueError
    empty_db = tmp_path / "empty.sqlite"
    empty_db.write_bytes(b"")
    with pytest.raises(ValueError, match="빈 SQLite"):
        rec.reconcile(empty_db, [{"id": "1"}], ReconcileConfig(key_fields=["id"]))

    corrupt_db = tmp_path / "corrupt.sqlite"
    corrupt_db.write_text("not a sqlite database at all", encoding="utf-8")
    with pytest.raises(ValueError, match="유효하지 않은 SQLite"):
        rec.reconcile(corrupt_db, [{"id": "1"}], ReconcileConfig(key_fields=["id"]))

    # Valid SQLite with WITHOUT ROWID table & special char in filename
    wr_db = tmp_path / "data#1.sqlite"
    con = sqlite3.connect(wr_db)
    con.execute("CREATE TABLE kv (k TEXT PRIMARY KEY, v INT) WITHOUT ROWID")
    con.execute("INSERT INTO kv VALUES ('a', 1)")
    con.commit()
    con.close()

    r_wr = rec.reconcile(wr_db, [{"k": "a", "v": 1}], ReconcileConfig(key_fields=["k"]))
    assert r_wr["summary"]["unchanged_rows"] == 1

    # Multi-statement & PRAGMA SQL rejected cleanly with ValueError
    with pytest.raises(ValueError, match="다중 SQL"):
        rec.reconcile(wr_db, [{"k": "a"}], ReconcileConfig(key_fields=["k"]), left_options={"query": "SELECT 1; DROP TABLE kv;"})
    with pytest.raises(ValueError, match="단일 SELECT"):
        rec.reconcile(wr_db, [{"k": "a"}], ReconcileConfig(key_fields=["k"]), left_options={"query": "PRAGMA table_info(kv)"})


def test_overwrite_protection_cli_and_exporters(tmp_path: Path):
    left = tmp_path / "orig_left.json"
    right = tmp_path / "orig_right.json"
    left.write_text('[{"id": "1", "v": 10}]', encoding="utf-8")
    right.write_text('[{"id": "1", "v": 20}]', encoding="utf-8")
    h_left = hashlib.sha256(left.read_bytes()).hexdigest()
    h_right = hashlib.sha256(right.read_bytes()).hexdigest()

    # CLI refuses to overwrite left or right
    assert cli_main([str(left), str(right), "--keys", "id", "--format", "json", "--output", str(left)]) == 2
    assert cli_main([str(left), str(right), "--keys", "id", "--format", "json", "--output", str(right)]) == 2
    assert hashlib.sha256(left.read_bytes()).hexdigest() == h_left
    assert hashlib.sha256(right.read_bytes()).hexdigest() == h_right

    # Python exporters also refuse to overwrite source_paths recorded in report
    report = UniversalReconciler().reconcile(left, right, ReconcileConfig(key_fields=["id"]))
    with pytest.raises(ValueError, match="덮어쓰기가 차단"):
        export_json(report, left)
    with pytest.raises(ValueError, match="덮어쓰기가 차단"):
        export_html(report, right)
    with pytest.raises(ValueError, match="덮어쓰기가 차단"):
        export_excel(report, left)


def test_55k_rows_time_and_peak_memory(tmp_path: Path):
    n = 55_000
    csv_path = tmp_path / "l55k.csv"
    db_path = tmp_path / "r55k.sqlite"
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "category", "amount"])
        for i in range(n):
            w.writerow([f"ID-{i:06d}", f"CAT-{i % 10}", i * 10])

    con = sqlite3.connect(db_path)
    con.execute("CREATE TABLE items (id TEXT, category TEXT, amount INTEGER)")
    con.executemany(
        "INSERT INTO items VALUES (?, ?, ?)",
        [(f"ID-{i:06d}", f"CAT-{i % 10}", i * 10 + (1 if i in (0, 27500, 54999) else 0)) for i in range(n)],
    )
    con.commit()
    con.close()

    # Clean wall time without tracemalloc overhead
    t0 = time.perf_counter()
    rep = UniversalReconciler().reconcile(
        csv_path,
        db_path,
        ReconcileConfig(key_fields=["id"], compare_fields=["category", "amount"], chunk_size=5000),
    )
    clean_elapsed = time.perf_counter() - t0

    # Peak Python heap memory with tracemalloc
    tracemalloc.start()
    rep_mem = UniversalReconciler().reconcile(
        csv_path,
        db_path,
        ReconcileConfig(key_fields=["id"], compare_fields=["category", "amount"], chunk_size=5000),
    )
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert rep["summary"]["left_rows"] == n
    assert rep["summary"]["right_rows"] == n
    assert rep["summary"]["total_discrepancies"] == 3
    assert rep_mem["summary"]["total_discrepancies"] == 3
    assert clean_elapsed < 10.0, f"55k clean comparison too slow: {clean_elapsed:.2f}s"
    assert peak_bytes < 120 * 1024 * 1024, f"Peak memory too high: {peak_bytes / 1024 / 1024:.2f} MB"


def test_uwcw_and_toolbox_reuse_status_and_standalone_fallback(tmp_path: Path):
    status = get_reuse_status()
    assert "uwcw_excel_output" in status
    assert "toolbox_doc_automation" in status
    res = ToolboxAuditAdapter.compare_snapshots(
        [{"doc_id": "D1", "section_id": "S1", "title": "A", "status": "DRAFT", "content_hash": "1", "char_count": 10, "updated_at": "2026-12-09T10:00:00+09:00"}],
        [{"doc_id": "D1", "section_id": "S1", "title": "A", "status": "FINAL", "content_hash": "2", "char_count": 12, "updated_at": "2026-12-09T10:00:00+09:00"}],
    )
    assert "toolbox_reuse_status" in res
    assert res["summary"]["total_discrepancies"] == 3
