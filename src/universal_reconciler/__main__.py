"""CLI entrypoint for Universal Data Reconciler."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

from .engine import UniversalReconciler
from .exporters import assert_not_overwriting_source, export_excel, export_html, export_json
from .models import FieldTolerance, ReconcileConfig


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Universal Data Reconciler (Read-Only)")
    ap.add_argument("left", type=Path, help="좌측 또는 변경 전 파일 (.csv/.xlsx/.json/.sqlite)")
    ap.add_argument("right", type=Path, help="우측 또는 변경 후 파일 (.csv/.xlsx/.json/.sqlite)")
    ap.add_argument("--keys", required=True, help="쉼표로 구분된 복합키 열 이름 (예: date,merchant)")
    ap.add_argument("--compare", help="비교할 열 이름 (쉼표 구분, 생략 시 키 외 전체)")
    ap.add_argument("--mode", choices=("reconcile", "before_after"), default="reconcile")
    ap.add_argument("--abs-tol", type=float, default=0.0, help="기본 수치 절대 허용 오차")
    ap.add_argument("--format", choices=("json", "html", "xlsx"), default="json")
    ap.add_argument("--output", type=Path, required=True, help="별도 결과 파일 경로")
    args = ap.parse_args(argv)

    try:
        assert_not_overwriting_source(args.output, protected_paths=[args.left, args.right])
    except ValueError as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 2

    cfg = ReconcileConfig(
        key_fields=[k.strip() for k in args.keys.split(",") if k.strip()],
        compare_fields=[c.strip() for c in args.compare.split(",") if c.strip()] if args.compare else None,
        default_tolerance=FieldTolerance(abs_tol=args.abs_tol),
    )
    report = UniversalReconciler().reconcile(args.left, args.right, cfg, mode=args.mode)

    if args.format == "html":
        export_html(report, args.output)
    elif args.format == "xlsx":
        export_excel(report, args.output)
    else:
        export_json(report, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
