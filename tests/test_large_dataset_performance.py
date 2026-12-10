import csv
from pathlib import Path
import sqlite3
import time

from universal_reconciler import ReconcileConfig, UniversalReconciler


def test_large_dataset_50k_rows_streaming(tmp_path: Path):
    n = 50_000
    csv_path = tmp_path / "large_left.csv"
    db_path = tmp_path / "large_right.sqlite"

    with csv_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "category", "amount"])
        for i in range(n):
            w.writerow([f"ID-{i:06d}", f"CAT-{i % 10}", i * 100])

    con = sqlite3.connect(db_path)
    con.execute("CREATE TABLE items (id TEXT, category TEXT, amount INTEGER)")
    rows = []
    for i in range(n):
        amt = i * 100 + (50 if i in (100, 25000, 49999) else 0)
        rows.append((f"ID-{i:06d}", f"CAT-{i % 10}", amt))
    con.executemany("INSERT INTO items VALUES (?, ?, ?)", rows)
    con.commit()
    con.close()

    t0 = time.perf_counter()
    cfg = ReconcileConfig(key_fields=["id"], compare_fields=["category", "amount"], chunk_size=5000)
    report = UniversalReconciler().reconcile(csv_path, db_path, cfg)
    elapsed = time.perf_counter() - t0

    assert report["summary"]["left_rows"] == n
    assert report["summary"]["right_rows"] == n
    assert report["summary"]["total_discrepancies"] == 3
    assert report["summary"]["unchanged_rows"] == n - 3
    assert elapsed < 10.0, f"50k 대조가 너무 느립니다: {elapsed:.2f}s"
