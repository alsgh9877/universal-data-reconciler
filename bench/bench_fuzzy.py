"""Fuzzy-key reconciliation benchmark (synthetic data only).

Usage:
    PYTHONPATH=src python bench/bench_fuzzy.py bucketed_same_date 1000
    PYTHONPATH=src python bench/bench_fuzzy.py bucketed_spread 3000

Left rows use merchant names like "가맹점상호000001본점", right rows drop the
"본점" suffix, so every pair must be resolved by fuzzy matching.
- bucketed_same_date: every row shares one date (one large candidate bucket)
- bucketed_spread:    dates spread over 12 months (12 smaller buckets)
"""
import sys
import time

from universal_reconciler import ReconcileConfig, UniversalReconciler


def main() -> None:
    scenario = sys.argv[1] if len(sys.argv) > 1 else "bucketed_same_date"
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 1000
    left = [{"date": f"2026-{(i % 12) + 1:02d}-15", "merchant": f"가맹점상호{i:06d}본점", "amount": 1000 + i} for i in range(n)]
    right = [{"date": f"2026-{(i % 12) + 1:02d}-15", "merchant": f"가맹점상호{i:06d}", "amount": 1000 + i} for i in range(n)]
    if scenario == "bucketed_same_date":
        for r in left + right:
            r["date"] = "2026-12-01"
    elif scenario != "bucketed_spread":
        raise SystemExit(f"unknown scenario: {scenario}")
    cfg = ReconcileConfig(key_fields=["date", "merchant"], fuzzy_key_fields=["merchant"],
                          compare_fields=["amount"], field_types={"date": "date", "amount": "numeric"})
    t0 = time.perf_counter()
    s = UniversalReconciler().reconcile(left, right, cfg)["summary"]
    dt = time.perf_counter() - t0
    print(f"{scenario} n={n} elapsed={dt:.2f}s exact={s['exact_matched_rows']} "
          f"fuzzy_confirmed={s['fuzzy_confirmed_rows']} fuzzy_candidate={s['fuzzy_candidate_rows']} "
          f"discrepancies={s['total_discrepancies']}")


if __name__ == "__main__":
    main()
