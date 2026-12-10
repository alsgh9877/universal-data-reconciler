"""Read-only streaming loaders for Excel (multi-sheet), CSV (Korean encodings), JSON/JSONL, and SQLite."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Iterator
from urllib.parse import quote

from .models import SourceLocation

KOREAN_ENCODINGS = ("utf-8-sig", "utf-8", "cp949", "euc-kr")


class SchemaValidationError(ValueError):
    """Raised when input file syntax, schema, or read-only constraints are violated."""


_FORBIDDEN_SQL_RE = re.compile(
    r"\b(?:INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|ATTACH|DETACH|PRAGMA|VACUUM|REINDEX|REPLACE|TRIGGER)\b",
    re.IGNORECASE,
)


def _validate_readonly_sql(query: str) -> str:
    sql = query.strip()
    if not sql:
        raise SchemaValidationError("빈 SQL 쿼리는 허용되지 않습니다.")
    if sql.endswith(";"):
        sql = sql[:-1].strip()
    if ";" in sql or "--" in sql or "/*" in sql:
        raise SchemaValidationError("다중 SQL 문장 또는 SQL 주석은 읽기 전용 비교에서 허용되지 않습니다.")
    if not re.match(r"^(?:SELECT|WITH)\b", sql, re.IGNORECASE):
        raise SchemaValidationError("읽기 전용 비교에서는 단일 SELECT 쿼리만 허용됩니다.")
    if _FORBIDDEN_SQL_RE.search(sql):
        raise SchemaValidationError("읽기 전용 비교에서는 쓰기/DDL/PRAGMA/ATTACH 구문이 허용되지 않습니다.")
    return sql


def _col_letter(idx_1based: int) -> str:
    letters = []
    n = idx_1based
    while n > 0:
        n, rem = divmod(n - 1, 26)
        letters.append(chr(65 + rem))
    return "".join(reversed(letters))


def _read_text_auto_encoding(path: Path, preferred: str | None = None) -> tuple[str, str]:
    encodings = [preferred] if preferred else []
    for enc in KOREAN_ENCODINGS:
        if enc not in encodings:
            encodings.append(enc)
    last_err: Exception | None = None
    for enc in encodings:
        try:
            return path.read_text(encoding=enc), enc
        except UnicodeDecodeError as exc:
            last_err = exc
    raise SchemaValidationError(f"지원하는 인코딩({encodings})으로 파일을 읽을 수 없습니다: {path.name} ({last_err})")


def _dig_path(obj: Any, path: str) -> Any:
    if isinstance(obj, dict) and path in obj:
        return obj[path]
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None
    return cur


def apply_column_mapping(
    raw_row: dict[str, Any],
    mapping: dict[str, str],
) -> tuple[dict[str, Any], dict[str, str]]:
    """Map source columns or nested dot-paths to canonical names without mutating raw_row.

    Identity mapping returns raw_row itself with col_map=None (callers must not
    mutate the canonical row; the engine only reads it). This avoids a per-row
    copy + identity col_map on large inputs.
    """
    if not mapping:
        return raw_row, None

    out: dict[str, Any] = {}
    col_map: dict[str, str] = {}
    mapped_sources: set[str] = set()

    for src_col, canonical_col in mapping.items():
        mapped_sources.add(src_col)
        out[canonical_col] = _dig_path(raw_row, src_col)
        col_map[canonical_col] = src_col

    for k, v in raw_row.items():
        if k not in mapped_sources and k not in out:
            out[k] = v
            col_map[k] = k
    return out, col_map


def iter_csv_rows(
    path: str | Path,
    *,
    side: str,
    encoding: str | None = None,
) -> Iterator[tuple[dict[str, Any], SourceLocation, dict[str, str]]]:
    p = Path(path)
    text, used_enc = _read_text_auto_encoding(p, encoding)
    lines = text.splitlines()
    if not lines:
        return
    reader = csv.DictReader(lines)
    if not reader.fieldnames:
        raise SchemaValidationError(f"CSV 헤더가 비어 있습니다: {p.name}")
    col_idx = {name: _col_letter(i + 1) for i, name in enumerate(reader.fieldnames) if name is not None}
    for idx, row in enumerate(reader, start=2):
        cell_map = {col: f"{letter}{idx}" for col, letter in col_idx.items()}
        yield dict(row), SourceLocation(
            side=side,
            source_type="csv",
            source_path=p.name,
            container=f"encoding={used_enc}",
            row_ref=f"row={idx}",
        ), cell_map


def iter_json_rows(
    path: str | Path,
    *,
    side: str,
    records_path: str | None = None,
    encoding: str | None = None,
) -> Iterator[tuple[dict[str, Any], SourceLocation, dict[str, str]]]:
    p = Path(path)
    text, _ = _read_text_auto_encoding(p, encoding)
    text = text.strip()
    if not text:
        return
    if p.suffix.lower() == ".jsonl" or ("\n" in text and not text.startswith(("[", "{"))):
        for idx, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                raise SchemaValidationError(f"JSONL {idx}행 파싱 오류 ({p.name}): {exc}") from exc
            if not isinstance(obj, dict):
                raise SchemaValidationError(f"JSONL {idx}행은 JSON 객체여야 합니다: {p.name}")
            yield obj, SourceLocation(
                side=side,
                source_type="json",
                source_path=p.name,
                container="jsonl",
                row_ref=f"line={idx}",
            ), {}
        return

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SchemaValidationError(f"JSON 파싱 오류 ({p.name}): {exc}") from exc

    if records_path:
        data = _dig_path(data, records_path)
    elif isinstance(data, dict):
        for k, v in data.items():
            if isinstance(v, list):
                records_path = k
                data = v
                break
    if not isinstance(data, list):
        raise SchemaValidationError(f"JSON에서 레코드 배열을 찾을 수 없습니다: {p.name}")
    for idx, item in enumerate(data):
        if not isinstance(item, dict):
            raise SchemaValidationError(f"JSON 레코드 [{idx}]는 객체여야 합니다: {p.name}")
        yield item, SourceLocation(
            side=side,
            source_type="json",
            source_path=p.name,
            container=records_path or "$",
            row_ref=f"[{idx}]",
        ), {}


def iter_excel_rows(
    path: str | Path,
    *,
    side: str,
    sheet_name: str | None = None,
    sheet_names: list[str] | str | None = None,
) -> Iterator[tuple[dict[str, Any], SourceLocation, dict[str, str]]]:
    import openpyxl

    p = Path(path)
    wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
    try:
        if sheet_names == "__all__":
            targets = list(wb.sheetnames)
        elif isinstance(sheet_names, list) and sheet_names:
            missing = [s for s in sheet_names if s not in wb.sheetnames]
            if missing:
                raise SchemaValidationError(f"Excel 시트를 찾을 수 없습니다: {missing}")
            targets = sheet_names
        elif sheet_name:
            if sheet_name not in wb.sheetnames:
                raise SchemaValidationError(f"Excel 시트를 찾을 수 없습니다: {sheet_name}")
            targets = [sheet_name]
        else:
            targets = [wb.active.title]

        for sname in targets:
            ws = wb[sname]
            rows_iter = ws.iter_rows(values_only=True)
            try:
                header_raw = next(rows_iter)
            except StopIteration:
                continue
            headers = [str(h).strip() if h is not None else f"col_{i}" for i, h in enumerate(header_raw)]
            col_letters = {headers[i]: _col_letter(i + 1) for i in range(len(headers))}
            for r_idx, values in enumerate(rows_iter, start=2):
                if not any(v is not None and str(v).strip() != "" for v in values):
                    continue
                row = {headers[i]: (values[i] if i < len(values) else None) for i in range(len(headers))}
                cell_map = {col: f"{letter}{r_idx}" for col, letter in col_letters.items()}
                yield row, SourceLocation(
                    side=side,
                    source_type="excel",
                    source_path=p.name,
                    container=sname,
                    row_ref=f"row={r_idx}",
                ), cell_map
    finally:
        wb.close()


def iter_sqlite_rows(
    path: str | Path,
    *,
    side: str,
    table: str | None = None,
    query: str | None = None,
    chunk_size: int = 5000,
) -> Iterator[tuple[dict[str, Any], SourceLocation, dict[str, str]]]:
    p = Path(path).resolve()
    if not p.exists() or not p.is_file():
        raise ValueError(f"SQLite 파일을 찾을 수 없습니다: {p}")
    if p.stat().st_size == 0:
        raise ValueError(f"빈 SQLite 파일입니다(유효한 데이터베이스가 아님): {p}")
    # Percent-encode path so Korean/Unicode directory & file names work safely in SQLite URI mode=ro
    encoded_path = quote(p.as_posix(), safe="/:")
    uri = f"file:{encoded_path}?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as exc:
        raise ValueError(f"SQLite 읽기 전용 연결 실패({p.name}): {exc}") from exc
    try:
        cur = con.cursor()
        try:
            cur.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view') LIMIT 1").fetchall()
        except sqlite3.DatabaseError as exc:
            raise ValueError(f"손상되었거나 유효하지 않은 SQLite 파일입니다({p.name}): {exc}") from exc

        if query is not None:
            sql = _validate_readonly_sql(query)
            target_label = "query"
        else:
            available = [
                r[0]
                for r in cur.execute(
                    "SELECT name FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            ]
            if not table:
                if not available:
                    return
                table = available[0]
            if not all(ch.isalnum() or ch == "_" for ch in table):
                raise SchemaValidationError(f"유효하지 않은 테이블명: {table!r}")
            if table not in available:
                raise SchemaValidationError(f"존재하지 않는 테이블/뷰입니다: {table!r}")

            has_rowid_col = True
            try:
                cur.execute(f'SELECT rowid FROM "{table}" LIMIT 0')
            except sqlite3.OperationalError:
                has_rowid_col = False
            sql = f'SELECT rowid AS _rowid_, * FROM "{table}"' if has_rowid_col else f'SELECT * FROM "{table}"'
            target_label = table

        try:
            cur.execute(sql)
        except sqlite3.Error as exc:
            raise ValueError(f"SQLite 쿼리 실행 오류({p.name}): {exc}") from exc
        cols = [d[0] for d in cur.description]
        has_rowid = "_rowid_" in cols
        row_counter = 0
        while True:
            batch = cur.fetchmany(chunk_size)
            if not batch:
                break
            for tup in batch:
                row_counter += 1
                raw = dict(zip(cols, tup))
                rowid = raw.pop("_rowid_", row_counter) if has_rowid else row_counter
                yield raw, SourceLocation(
                    side=side,
                    source_type="sqlite",
                    source_path=p.name,
                    container=target_label,
                    row_ref=f"rowid={rowid}",
                ), {}
    finally:
        con.close()


def iter_source_rows(
    source: str | Path | list[dict[str, Any]],
    *,
    side: str,
    sheet_name: str | None = None,
    sheet_names: list[str] | str | None = None,
    records_path: str | None = None,
    table: str | None = None,
    query: str | None = None,
    encoding: str | None = None,
    chunk_size: int = 5000,
) -> Iterator[tuple[dict[str, Any], SourceLocation, dict[str, str]]]:
    if isinstance(source, list):
        for idx, item in enumerate(source):
            if not isinstance(item, dict):
                raise SchemaValidationError(f"메모리 입력 [{idx}]은 dict여야 합니다.")
            yield dict(item), SourceLocation(
                side=side,
                source_type="memory",
                source_path="in_memory",
                row_ref=f"[{idx}]",
            ), {}
        return

    p = Path(source)
    ext = p.suffix.lower()
    if ext == ".csv":
        yield from iter_csv_rows(p, side=side, encoding=encoding)
    elif ext in (".json", ".jsonl"):
        yield from iter_json_rows(p, side=side, records_path=records_path, encoding=encoding)
    elif ext in (".xlsx", ".xlsm"):
        yield from iter_excel_rows(p, side=side, sheet_name=sheet_name, sheet_names=sheet_names)
    elif ext in (".sqlite", ".sqlite3", ".db"):
        yield from iter_sqlite_rows(p, side=side, table=table, query=query, chunk_size=chunk_size)
    else:
        raise SchemaValidationError(f"지원하지 않는 파일 형식입니다: {p.suffix}")
