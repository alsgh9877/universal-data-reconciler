import json
from pathlib import Path
import openpyxl

from universal_reconciler import (
    DiscrepancyType,
    ReconcileConfig,
    UniversalReconciler,
    export_excel,
    export_html,
    export_json,
)
from universal_reconciler.__main__ import main as cli_main


def test_before_after_diff_and_exporters(tmp_path: Path):
    before = [
        {"id": "R1", "name": "항목A", "score": 80},
        {"id": "R2", "name": "항목B", "score": 90},
        {"id": "R3", "name": "항목C", "score": 70},
    ]
    after = [
        {"id": "R1", "name": "항목A", "score": 80},
        {"id": "R2", "name": "항목B-수정", "score": 95},
        {"id": "R4", "name": "항목D", "score": 100},
    ]
    cfg = ReconcileConfig(key_fields=["id"], field_types={"score": "numeric"})
    report = UniversalReconciler().diff_before_after(before, after, cfg)

    assert report["mode"] == "before_after"
    s = report["summary"]
    assert s["unchanged_rows"] == 1
    assert s["discrepancies_by_type"][DiscrepancyType.MODIFIED.value] == 2
    assert s["discrepancies_by_type"][DiscrepancyType.REMOVED.value] == 1
    assert s["discrepancies_by_type"][DiscrepancyType.ADDED.value] == 1
    assert len(report["patch_preview"]) == 2
    assert all(p["approved"] is False for p in report["patch_preview"])

    out_json = export_json(report, tmp_path / "out" / "report.json")
    out_html = export_html(report, tmp_path / "out" / "report.html")
    ex_res = export_excel(report, tmp_path / "out" / "report.xlsx")

    assert json.loads(out_json.read_text(encoding="utf-8"))["summary"]["unchanged_rows"] == 1
    assert "수정 미리보기" in out_html.read_text(encoding="utf-8")

    wb = openpyxl.load_workbook(ex_res["output_path"], read_only=True)
    assert set(wb.sheetnames) == {"Summary", "Discrepancies", "GroupSummary", "PatchPreview"}
    wb.close()


def test_cli_outputs_separate_file(tmp_path: Path):
    left = tmp_path / "l.csv"
    right = tmp_path / "r.csv"
    out = tmp_path / "result.html"
    left.write_text("k,v\nA,100\nB,200\n", encoding="utf-8")
    right.write_text("k,v\nA,100\nB,250\n", encoding="utf-8")

    rc = cli_main([str(left), str(right), "--keys", "k", "--format", "html", "--output", str(out)])
    assert rc == 0
    assert out.exists()
    assert "NUMERIC_MISMATCH" in out.read_text(encoding="utf-8")
