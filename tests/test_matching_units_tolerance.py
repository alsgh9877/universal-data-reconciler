from universal_reconciler import (
    DiscrepancyType,
    FieldTolerance,
    ReconcileConfig,
    UnitRule,
    UniversalReconciler,
)


def test_fuzzy_confirmed_vs_candidate_duplicates_and_tolerances():
    left = [
        {"date": "2026-12-01", "merchant": "스타벅스 강남역점", "amount": 5500, "duration": 1.5, "updated": "2026-12-01T15:00:00Z"},
        {"date": "2026-12-01", "merchant": "스타벅스 강남역점", "amount": 5500, "duration": 1.5, "updated": "2026-12-01T15:00:00Z"},
        {"date": "2026-12-02", "merchant": "교보문고광화문본점", "amount": 18000, "duration": 0.5, "updated": "2026-12-02T10:00:00+09:00"},
    ]
    right = [
        # Very high similarity (>= 0.90) -> fuzzy_confirmed
        {"date": "2026-12-01", "merchant": "스타벅스 강남역", "amount": 5505, "duration": 90, "updated": "2026-12-02T00:00:00+09:00"},
        # Moderate similarity (between 0.70 and 0.90) -> fuzzy_candidate (separated from confirmed!)
        {"date": "2026-12-02", "merchant": "교보문고 광화문", "amount": 19500, "duration": 30, "updated": "2026-12-02T10:00:00+09:00"},
    ]

    cfg = ReconcileConfig(
        key_fields=["date", "merchant"],
        fuzzy_key_fields=["merchant"],
        fuzzy_confirm_threshold=0.90,
        fuzzy_candidate_threshold=0.70,
        compare_fields=["amount", "duration", "updated"],
        field_types={"date": "date", "amount": "numeric", "duration": "numeric", "updated": "date"},
        tolerances={
            "amount": FieldTolerance(abs_tol=10.0),
            "duration": FieldTolerance(abs_tol=0.1),
            "updated": FieldTolerance(date_tol_seconds=0.0),
        },
        unit_rules={
            "duration": UnitRule(left_unit="hours", right_unit="minutes", target_unit="minutes"),
        },
    )

    report = UniversalReconciler().reconcile(left, right, cfg)
    s = report["summary"]
    assert s["left_duplicates"] == 1
    assert s["fuzzy_confirmed_rows"] == 1
    assert s["fuzzy_candidate_rows"] == 1

    types = [d["discrepancy_type"] for d in report["discrepancies"]]
    assert DiscrepancyType.DUPLICATE_KEY_LEFT.value in types
    assert DiscrepancyType.FUZZY_CANDIDATE.value in types
    # Confirmed fuzzy match had 5500 vs 5505 (within tol=10), 1.5h == 90m, 15:00Z == 00:00+09:00 -> 0 numeric diffs!
    assert DiscrepancyType.NUMERIC_MISMATCH.value not in types
