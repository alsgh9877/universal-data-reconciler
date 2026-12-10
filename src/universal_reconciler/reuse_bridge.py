"""Read-only optional reuse bridge for UWCW Excel Export and Toolbox Document Automation.

Preserves standalone public-ready execution: if UWCW or Toolbox modules are present
on sys.path or via UWCW_SRC_DIR / TOOLBOX_DOC_SRC_DIR, they are imported read-only
and reused directly; otherwise safe built-in fallbacks with identical security
guarantees (formula neutralization, illegal XML char stripping) are used.
"""
from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

_ILLEGAL_XML_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _discover_module(module_name: str, env_var: str, extra_dirs: list[Path] | None = None) -> tuple[Any | None, str]:
    try:
        mod = importlib.import_module(module_name)
        return mod, f"reused:{getattr(mod, '__file__', module_name)}"
    except ImportError:
        pass

    candidates: list[Path] = []
    env_val = os.environ.get(env_var, "").strip()
    if env_val:
        candidates.append(Path(env_val))
    if extra_dirs:
        candidates.extend(extra_dirs)

    for c in candidates:
        resolved = c.resolve()
        if resolved.is_dir():
            s = str(resolved)
            if s not in sys.path:
                sys.path.insert(0, s)
            try:
                mod = importlib.import_module(module_name)
                return mod, f"reused:{getattr(mod, '__file__', module_name)}"
            except ImportError:
                continue
    return None, "fallback_standalone"


def get_uwcw_excel_module(uwcw_src_dir: Path | str | None = None) -> tuple[Any | None, str]:
    extra = [Path(uwcw_src_dir)] if uwcw_src_dir else []
    return _discover_module("uwcw.excel_output", "UWCW_SRC_DIR", extra)


def get_toolbox_doc_module(toolbox_src_dir: Path | str | None = None) -> tuple[Any | None, str]:
    extra = [Path(toolbox_src_dir)] if toolbox_src_dir else []
    return _discover_module("toolbox_doc_automation.excel_export", "TOOLBOX_DOC_SRC_DIR", extra)


def _fallback_neutralize_cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (list, dict)):
        value = json.dumps(value, ensure_ascii=False)
    if isinstance(value, str):
        value = _ILLEGAL_XML_RE.sub("", value)
        if value.startswith(_FORMULA_PREFIXES) or value.lstrip().startswith(("=", "+", "-", "@")):
            value = "'" + value
        return value[:32767]
    return value


def neutralize_excel_cell(value: Any, *, uwcw_src_dir: Path | str | None = None) -> tuple[Any, str]:
    """Neutralize a spreadsheet cell using uwcw.excel_output.cell_value when available."""
    uwcw_mod, status = get_uwcw_excel_module(uwcw_src_dir)
    if uwcw_mod is not None and hasattr(uwcw_mod, "cell_value"):
        val = uwcw_mod.cell_value(value)
        # Ensure leading tab/CR formula triggers are always neutralized too
        if isinstance(val, str) and val.startswith(("\t", "\r")):
            val = "'" + val
        return val, status
    return _fallback_neutralize_cell(value), status


def get_reuse_status(
    *,
    uwcw_src_dir: Path | str | None = None,
    toolbox_src_dir: Path | str | None = None,
) -> dict[str, str]:
    _, uwcw_status = get_uwcw_excel_module(uwcw_src_dir)
    _, tb_status = get_toolbox_doc_module(toolbox_src_dir)
    return {
        "uwcw_excel_output": uwcw_status,
        "toolbox_doc_automation": tb_status,
    }
