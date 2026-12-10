"""Separate result exporters (JSON, HTML, Excel with UWCW v2.1.1 reuse & formula neutralization)."""
from __future__ import annotations

import html
import importlib
import json
import os
from pathlib import Path
import sys
from typing import Any, Iterable

from .reuse_bridge import neutralize_excel_cell as _reuse_neutralize_excel_cell

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def neutralize_cell(value: Any) -> Any:
    """Neutralize Excel/CSV formula injection payloads while preserving real numbers/booleans."""
    if value is None or isinstance(value, (int, float, bool)):
        return value
    val, _status = _reuse_neutralize_excel_cell(value)
    return val


def _is_same_path(a: Path, b: Path) -> bool:
    try:
        if a.exists() and b.exists():
            return os.path.samefile(a, b)
    except OSError:
        pass
    return a.resolve() == b.resolve()


def assert_not_overwriting_source(
    output_path: str | Path,
    report: dict[str, Any] | None = None,
    protected_paths: Iterable[str | Path] | None = None,
) -> Path:
    out = Path(output_path)
    candidates: list[Path] = []
    if report and isinstance(report.get("source_paths"), list):
        candidates.extend(Path(sp) for sp in report["source_paths"] if sp)
    if protected_paths:
        candidates.extend(Path(pp) for pp in protected_paths if pp)
    for src in candidates:
        if _is_same_path(out, src):
            raise ValueError(
                f"출력 경로({out})가 원본 입력 경로({src})와 동일하여 덮어쓰기가 차단되었습니다."
            )
    return out


class ExcelExportResult(Path):
    """Path returned by export_excel that also supports v0.2.0 dict-style access
    (``result["output_path"]`` / ``result["sheets"]`` / ``result["uwcw_reused"]``)."""

    def __new__(cls, target: str | Path, meta: dict[str, Any] | None = None):
        return super().__new__(cls, target)

    def __init__(self, target: str | Path, meta: dict[str, Any] | None = None):
        super().__init__(target)
        self._meta = dict(meta or {})

    def __getitem__(self, key: str) -> Any:
        if key == "output_path":
            return str(self)
        return self._meta[key]

    def get(self, key: str, default: Any = None) -> Any:
        if key == "output_path":
            return str(self)
        return self._meta.get(key, default)

    def keys(self):  # type: ignore[override]
        return ["output_path", *self._meta.keys()]


def _load_uwcw_excel_module(uwcw_src_dir: str | Path | None = None) -> tuple[Any | None, str]:
    """Attempt to reuse existing UWCW v2.1.1 `uwcw.excel_output` if available on path."""
    if uwcw_src_dir:
        p = str(Path(uwcw_src_dir).resolve())
        if p not in sys.path:
            sys.path.insert(0, p)
    try:
        mod = importlib.import_module("uwcw.excel_output")
        return mod, getattr(mod, "__file__", "uwcw.excel_output")
    except Exception:
        return None, "standalone_fallback"


def export_json(
    report: dict[str, Any],
    output_path: str | Path,
    *,
    protected_paths: Iterable[str | Path] | None = None,
) -> Path:
    p = assert_not_overwriting_source(output_path, report, protected_paths)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return p


def export_html(
    report: dict[str, Any],
    output_path: str | Path,
    *,
    max_rows: int = 500,
    protected_paths: Iterable[str | Path] | None = None,
) -> Path:
    """Export interactive standalone HTML report with search, filter, KPI cards, and raw-row inspection."""
    p = assert_not_overwriting_source(output_path, report, protected_paths)
    p.parent.mkdir(parents=True, exist_ok=True)
    s = report["summary"]
    discs = report.get("discrepancies", [])[:max_rows]
    patches = report.get("patch_preview", [])[:max_rows]
    groups = report.get("group_summary", [])

    payload_json = json.dumps(
        {"summary": s, "discrepancies": discs, "patch_preview": patches, "group_summary": groups},
        ensure_ascii=False,
    ).replace("</", "<\\/").replace("<", "\\u003c")

    def _esc(v: Any) -> str:
        return html.escape("" if v is None else str(v), quote=True)

    initial_disc_rows = "\n".join(
        f'<tr><td><span class="badge">{_esc(d.get("discrepancy_type"))}</span></td>'
        f'<td>{_esc(d.get("match_status"))}</td>'
        f'<td>{_esc(json.dumps(d.get("key"), ensure_ascii=False))}</td>'
        f'<td>{_esc(d.get("field_name") or "-")}</td>'
        f'<td>{_esc(d.get("left_value"))}</td>'
        f'<td>{_esc(d.get("right_value"))}</td>'
        f'<td>{_esc((d.get("left_location") or {}).get("pointer", "-"))}</td>'
        f'<td>{_esc((d.get("right_location") or {}).get("pointer", "-"))}</td>'
        f'<td>{_esc(d.get("rationale"))}</td>'
        f'<td><button class="raw-btn" onclick="showRaw({i})">원문</button></td></tr>'
        for i, d in enumerate(discs)
    )
    initial_patch_rows = "\n".join(
        f'<tr><td>{_esc(pt.get("target_side"))}</td><td>{_esc(pt.get("target_location"))}</td>'
        f'<td>{_esc(pt.get("field_name"))}</td><td>{_esc(pt.get("current_value"))}</td>'
        f'<td><strong>{_esc(pt.get("proposed_value"))}</strong></td><td>{_esc(pt.get("reason"))}</td>'
        f'<td>{"APPROVED" if pt.get("approved") else "PENDING"}</td></tr>'
        for pt in patches
    )

    doc = f"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline';">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Universal Data Reconciler Report</title>
<style>
body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 20px; color: #0f172a; background: #f8fafc; }}
h1 {{ font-size: 22px; margin: 0 0 4px; }}
.meta {{ color: #475569; font-size: 13px; margin-bottom: 16px; }}
.kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin-bottom: 20px; }}
.kpi {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px 14px; }}
.kpi .label {{ font-size: 12px; color: #64748b; }}
.kpi .val {{ font-size: 22px; font-weight: 700; margin-top: 4px; }}
.controls {{ display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 14px; }}
.controls input, .controls select {{ padding: 8px 10px; border: 1px solid #cbd5e1; border-radius: 8px; font-size: 13px; background: #fff; }}
table {{ width: 100%; border-collapse: collapse; background: #fff; font-size: 13px; margin-bottom: 24px; }}
th, td {{ border: 1px solid #e2e8f0; padding: 8px 10px; text-align: left; vertical-align: top; }}
th {{ background: #f1f5f9; font-weight: 600; position: sticky; top: 0; }}
.badge {{ display: inline-block; padding: 2px 7px; border-radius: 999px; font-size: 11px; font-weight: 600; background: #e2e8f0; }}
.badge.cand {{ background: #fef3c7; color: #92400e; }}
.badge.err {{ background: #fee2e2; color: #991b1b; }}
.badge.ok {{ background: #dcfce7; color: #166534; }}
button.raw-btn {{ padding: 4px 8px; border: 1px solid #cbd5e1; border-radius: 6px; background: #f8fafc; cursor: pointer; font-size: 12px; }}
dialog {{ max-width: 760px; width: 92%; border: 1px solid #cbd5e1; border-radius: 12px; padding: 16px; }}
pre {{ background: #0f172a; color: #e2e8f0; padding: 12px; border-radius: 8px; overflow: auto; font-size: 12px; }}
</style>
</head>
<body>
<h1>Universal Data Reconciler Report ({html.escape(str(report.get('mode')))})</h1>
<div class="meta">Read-Only: {html.escape(str(report.get('read_only')))} · Originals Modified: {html.escape(str(report.get('originals_modified')))} · Schema {html.escape(str(report.get('schema_version')))}</div>
<div class="kpis">
  <div class="kpi"><div class="label">일치율 (Match Rate)</div><div class="val">{s.get('match_rate_pct', 0)}%</div></div>
  <div class="kpi"><div class="label">불일치 합계</div><div class="val">{s.get('total_discrepancies', 0)}</div></div>
  <div class="kpi"><div class="label">누락 (좌/우)</div><div class="val">{s.get('missing_in_left', 0)} / {s.get('missing_in_right', 0)}</div></div>
  <div class="kpi"><div class="label">중복 (좌/우)</div><div class="val">{s.get('left_duplicates', 0)} / {s.get('right_duplicates', 0)}</div></div>
  <div class="kpi"><div class="label">유사 확정 / 후보</div><div class="val">{s.get('fuzzy_confirmed_rows', 0)} / {s.get('fuzzy_candidate_rows', 0)}</div></div>
  <div class="kpi"><div class="label">다대다 모호성</div><div class="val">{s.get('ambiguous_m2n_keys', 0)}</div></div>
</div>

<div class="controls">
  <input id="q" type="search" placeholder="키·필드·근거 검색...">
  <select id="typeFilter"><option value="">전체 유형</option></select>
  <select id="statusFilter">
    <option value="">전체 매칭 상태</option>
    <option value="exact_confirmed">확정 (Exact)</option>
    <option value="fuzzy_confirmed">유사 확정</option>
    <option value="fuzzy_candidate">유사 후보</option>
    <option value="ambiguous">모호성/중복</option>
    <option value="unmatched">누락/추가/삭제</option>
    <option value="aggregate">그룹 합계</option>
  </select>
</div>

<h2>상세 비교 결과 (최대 {max_rows}건 표시)</h2>
<table id="discTable">
<thead><tr><th>유형</th><th>상태</th><th>키</th><th>필드</th><th>좌측 값</th><th>우측 값</th><th>좌측 위치</th><th>우측 위치</th><th>판단 근거</th><th>원문</th></tr></thead>
<tbody>{initial_disc_rows}</tbody>
</table>

<h2>수정 미리보기 (비파괴 · 별도 승인 필요)</h2>
<table id="patchTable">
<thead><tr><th>대상</th><th>위치</th><th>필드</th><th>현재 값</th><th>제안 값</th><th>사유</th><th>승인</th></tr></thead>
<tbody>{initial_patch_rows}</tbody>
</table>

<dialog id="rawDlg">
  <h3 style="margin-top:0">원문 레코드 비교</h3>
  <pre id="rawPre"></pre>
  <button onclick="document.getElementById('rawDlg').close()">닫기</button>
</dialog>

<script>
const REPORT = {payload_json};
const typeSel = document.getElementById('typeFilter');
[...new Set(REPORT.discrepancies.map(d => d.discrepancy_type))].sort().forEach(t => {{
  const o = document.createElement('option'); o.value = t; o.textContent = t; typeSel.appendChild(o);
}});
function esc(v) {{
  return String(v ?? '').replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
}}
function showRaw(idx) {{
  const d = REPORT.discrepancies[idx];
  document.getElementById('rawPre').textContent = JSON.stringify({{
    left_location: d.left_location, right_location: d.right_location,
    raw_left_row: d.raw_left_row, raw_right_row: d.raw_right_row
  }}, null, 2);
  document.getElementById('rawDlg').showModal();
}}
function render() {{
  const q = document.getElementById('q').value.toLowerCase();
  const tf = typeSel.value;
  const sf = document.getElementById('statusFilter').value;
  const tb = document.querySelector('#discTable tbody');
  tb.innerHTML = '';
  REPORT.discrepancies.forEach((d, idx) => {{
    if (tf && d.discrepancy_type !== tf) return;
    if (sf && d.match_status !== sf) return;
    const blob = JSON.stringify(d).toLowerCase();
    if (q && !blob.includes(q)) return;
    const cls = d.match_status === 'fuzzy_candidate' ? 'cand' : (d.match_status === 'ambiguous' ? 'err' : '');
    const tr = document.createElement('tr');
    tr.innerHTML = `<td><span class="badge ${{cls}}">${{esc(d.discrepancy_type)}}</span></td>`
      + `<td>${{esc(d.match_status)}}</td>`
      + `<td>${{esc(JSON.stringify(d.key))}}</td>`
      + `<td>${{esc(d.field_name || '-')}}</td>`
      + `<td>${{esc(d.left_value)}}</td>`
      + `<td>${{esc(d.right_value)}}</td>`
      + `<td>${{esc((d.left_location||{{}}).pointer || '-')}}</td>`
      + `<td>${{esc((d.right_location||{{}}).pointer || '-')}}</td>`
      + `<td>${{esc(d.rationale)}}</td>`
      + `<td><button class="raw-btn" onclick="showRaw(${{idx}})">원문</button></td>`;
    tb.appendChild(tr);
  }});
  const pb = document.querySelector('#patchTable tbody');
  pb.innerHTML = REPORT.patch_preview.map(p =>
    `<tr><td>${{esc(p.target_side)}}</td><td>${{esc(p.target_location)}}</td><td>${{esc(p.field_name)}}</td>`
    + `<td>${{esc(p.current_value)}}</td><td><strong>${{esc(p.proposed_value)}}</strong></td>`
    + `<td>${{esc(p.reason)}}</td><td>${{p.approved ? 'APPROVED' : 'PENDING'}}</td></tr>`
  ).join('');
}}
document.getElementById('q').addEventListener('input', render);
typeSel.addEventListener('change', render);
document.getElementById('statusFilter').addEventListener('change', render);
render();
</script>
</body>
</html>
"""
    p.write_text(doc, encoding="utf-8")
    return p


def export_excel(
    report: dict[str, Any],
    output_path: str | Path,
    *,
    uwcw_src_dir: str | Path | None = None,
    protected_paths: Iterable[str | Path] | None = None,
) -> ExcelExportResult:
    """Export to a separate .xlsx workbook, reusing UWCW v2.1.1 excel_output if available.

    Returns an ExcelExportResult: a Path (Neon contract) that also supports
    v0.2.0 dict-style access (result["output_path"] etc.).
    """
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    p = assert_not_overwriting_source(output_path, report, protected_paths)
    uwcw_mod, uwcw_source = _load_uwcw_excel_module(uwcw_src_dir)

    def safe(val: Any) -> Any:
        return neutralize_cell(val)

    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()

    header_fill = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    status_fills = {
        "AMBIGUOUS_MANY_TO_MANY": "FDE8E8",
        "MANY_TO_MANY_AMBIGUITY": "FDE8E8",
        "ONE_TO_MANY_AMBIGUITY": "FDE8E8",
        "MANY_TO_ONE_AMBIGUITY": "FDE8E8",
        "FUZZY_MATCH_AMBIGUOUS": "FDE8E8",
        "NUMERIC_MISMATCH": "FDE8E8",
        "CURRENCY_MISMATCH": "FDE8E8",
        "STATE_MISMATCH": "FDE8E8",
        "NULL_VS_EMPTY_MISMATCH": "FDE8E8",
        "ZERO_VS_MISSING_MISMATCH": "FDE8E8",
        "COLLECTION_FAILURE_MISMATCH": "FDE8E8",
        "FUZZY_CANDIDATE": "FEF3C7",
        "MODIFIED": "FEF3C7",
        "ADDED": "DCFCE7",
        "REMOVED": "FDE8E8",
    }

    def style_sheet(ws: Any, status_col: int | None = None) -> None:
        if uwcw_mod is not None and hasattr(uwcw_mod, "_format"):
            uwcw_mod._format(ws)
        for c in ws[1]:
            c.fill = header_fill
            c.font = header_font
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.freeze_panes = "A2"
        if ws.dimensions:
            ws.auto_filter.ref = ws.dimensions
        if status_col is not None:
            for r in range(2, ws.max_row + 1):
                val = str(ws.cell(r, status_col).value or "").strip().upper()
                if val in status_fills:
                    ws.cell(r, status_col).fill = PatternFill(
                        start_color=status_fills[val], end_color=status_fills[val], fill_type="solid"
                    )

    # Sheet 1: Summary
    ws_sum = wb.active
    ws_sum.title = "Summary"
    ws_sum.append([safe("Metric"), safe("Value")])
    ws_sum.append([safe("uwcw_v211_reused"), safe("YES" if uwcw_mod is not None else "FALLBACK")])
    for k, v in report["summary"].items():
        ws_sum.append([safe(k), safe(json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else v)])
    style_sheet(ws_sum)

    # Sheet 2: Discrepancies
    ws_disc = wb.create_sheet("Discrepancies")
    disc_headers = [
        "discrepancy_id", "discrepancy_type", "match_status", "match_score", "key", "field_name",
        "left_value", "right_value", "left_state", "right_state", "delta",
        "left_location", "right_location", "rationale",
    ]
    ws_disc.append([safe(h) for h in disc_headers])
    for d in report.get("discrepancies", []):
        ws_disc.append([
            safe(d["discrepancy_id"]),
            safe(d["discrepancy_type"]),
            safe(d.get("match_status")),
            safe(d.get("match_score")),
            safe(json.dumps(d["key"], ensure_ascii=False)),
            safe(d.get("field_name") or ""),
            safe("" if d.get("left_value") is None else d.get("left_value")),
            safe("" if d.get("right_value") is None else d.get("right_value")),
            safe(d.get("left_state") or ""),
            safe(d.get("right_state") or ""),
            safe(d.get("delta")),
            safe((d.get("left_location") or {}).get("pointer", "")),
            safe((d.get("right_location") or {}).get("pointer", "")),
            safe(d.get("rationale")),
        ])
    style_sheet(ws_disc, status_col=2)

    # Sheet 3: GroupSummary
    ws_grp = wb.create_sheet("GroupSummary")
    ws_grp.append([safe("group"), safe("left_count"), safe("right_count"), safe("count_diff"), safe("sums"), safe("matched")])
    for g in report.get("group_summary", []):
        ws_grp.append([
            safe(json.dumps(g["group"], ensure_ascii=False)),
            safe(g["left_count"]),
            safe(g["right_count"]),
            safe(g["count_diff"]),
            safe(json.dumps(g["sums"], ensure_ascii=False)),
            safe(g["matched"]),
        ])
    style_sheet(ws_grp)

    # Sheet 4: PatchPreview
    ws_patch = wb.create_sheet("PatchPreview")
    patch_headers = [
        "preview_id", "target_side", "target_location", "key",
        "field_name", "current_value", "proposed_value", "reason", "approved",
    ]
    ws_patch.append([safe(h) for h in patch_headers])
    for pt in report.get("patch_preview", []):
        ws_patch.append([
            safe(pt["preview_id"]),
            safe(pt["target_side"]),
            safe(pt["target_location"]),
            safe(json.dumps(pt["key"], ensure_ascii=False)),
            safe(pt["field_name"]),
            safe("" if pt.get("current_value") is None else pt.get("current_value")),
            safe("" if pt.get("proposed_value") is None else pt.get("proposed_value")),
            safe(pt["reason"]),
            safe(pt.get("approved", False)),
        ])
    style_sheet(ws_patch)

    wb.save(str(p))
    return ExcelExportResult(p, {
        "sheets": list(wb.sheetnames),
        "uwcw_reused": uwcw_mod is not None,
        "uwcw_source": uwcw_source,
    })
