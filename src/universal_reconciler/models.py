"""Core data models for Universal Data Reconciler (strictly read-only)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Callable


class ValueState(str, Enum):
    VALUE = "VALUE"
    ACTUAL_ZERO = "ACTUAL_ZERO"
    EMPTY_STRING = "EMPTY_STRING"
    NULL = "NULL"
    UNCOLLECTED = "UNCOLLECTED"


class DiscrepancyType(str, Enum):
    MISSING_IN_RIGHT = "MISSING_IN_RIGHT"
    MISSING_IN_LEFT = "MISSING_IN_LEFT"
    DUPLICATE_KEY_LEFT = "DUPLICATE_KEY_LEFT"
    DUPLICATE_KEY_RIGHT = "DUPLICATE_KEY_RIGHT"
    AMBIGUOUS_MANY_TO_MANY = "AMBIGUOUS_MANY_TO_MANY"
    FUZZY_CANDIDATE = "FUZZY_CANDIDATE"
    NUMERIC_MISMATCH = "NUMERIC_MISMATCH"
    CURRENCY_MISMATCH = "CURRENCY_MISMATCH"
    DATE_MISMATCH = "DATE_MISMATCH"
    STRING_MISMATCH = "STRING_MISMATCH"
    STATE_MISMATCH = "STATE_MISMATCH"
    NULL_VS_EMPTY_MISMATCH = "NULL_VS_EMPTY_MISMATCH"
    ZERO_VS_MISSING_MISMATCH = "ZERO_VS_MISSING_MISMATCH"
    COLLECTION_FAILURE_MISMATCH = "COLLECTION_FAILURE_MISMATCH"
    ONE_TO_MANY_AMBIGUITY = "ONE_TO_MANY_AMBIGUITY"
    MANY_TO_ONE_AMBIGUITY = "MANY_TO_ONE_AMBIGUITY"
    MANY_TO_MANY_AMBIGUITY = "MANY_TO_MANY_AMBIGUITY"
    FUZZY_MATCH_AMBIGUOUS = "FUZZY_MATCH_AMBIGUOUS"
    GROUP_SUMMARY_MISMATCH = "GROUP_SUMMARY_MISMATCH"
    ADDED = "ADDED"
    REMOVED = "REMOVED"
    MODIFIED = "MODIFIED"


@dataclass(frozen=True)
class SourceLocation:
    side: str               # "left" | "right" | "before" | "after"
    source_type: str        # "csv" | "excel" | "json" | "sqlite" | "memory"
    source_path: str
    container: str = ""     # sheet name, table name, or JSON path
    row_ref: str = ""       # 1-based row, rowid, or array index
    column: str = ""        # original column/field name
    cell_ref: str = ""      # Excel A1 coordinate (e.g., C3) when applicable

    def format_pointer(self) -> str:
        loc = self.source_path
        if self.container:
            loc += f"!{self.container}"
        if self.cell_ref:
            loc += f":{self.cell_ref}"
        elif self.row_ref:
            loc += f":{self.row_ref}"
        if self.column:
            loc += f"({self.column})"
        return loc

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["pointer"] = self.format_pointer()
        return d


@dataclass(frozen=True)
class FieldTolerance:
    abs_tol: float = 0.0
    rel_tol_pct: float = 0.0
    date_tol_seconds: float = 0.0
    fuzzy_string_threshold: float = 0.85
    case_sensitive: bool = False
    strip_whitespace: bool = True


@dataclass(frozen=True)
class UnitRule:
    left_unit: str
    right_unit: str
    target_unit: str


CustomMatcherFn = Callable[[dict[str, Any], dict[str, Any]], tuple[bool, float, str]]


@dataclass(frozen=True)
class ReconcileConfig:
    key_fields: list[str]
    compare_fields: list[str] | None = None
    left_mapping: dict[str, str] = field(default_factory=dict)
    right_mapping: dict[str, str] = field(default_factory=dict)
    tolerances: dict[str, FieldTolerance] = field(default_factory=dict)
    default_tolerance: FieldTolerance = field(default_factory=FieldTolerance)
    unit_rules: dict[str, UnitRule] = field(default_factory=dict)
    fuzzy_key_fields: list[str] = field(default_factory=list)
    fuzzy_confirm_threshold: float = 0.92
    fuzzy_candidate_threshold: float = 0.78
    fuzzy_ambiguity_margin: float = 0.03
    # Neon counter-example merge: single-threshold alias (explicit value wins over confirm threshold)
    fuzzy_key_threshold: float = 0.88
    distinguish_null_and_empty: bool = True
    custom_matcher: CustomMatcherFn | None = None
    field_types: dict[str, str] = field(default_factory=dict)  # "numeric" | "date" | "string"
    group_by_fields: list[str] = field(default_factory=list)
    sum_fields: list[str] = field(default_factory=list)
    uncollected_tokens: tuple[str, ...] = ("UNCOLLECTED", "__UNCOLLECTED__", "미수집", "N/A_UNCOLLECTED")
    default_timezone: str = "+09:00"
    require_key_columns: bool = True
    chunk_size: int = 5000

    def __post_init__(self) -> None:
        # Neon-style single threshold: an explicitly changed fuzzy_key_threshold
        # (away from its 0.88 default) drives the confirm threshold.
        if self.fuzzy_key_threshold != 0.88:
            object.__setattr__(self, "fuzzy_confirm_threshold", self.fuzzy_key_threshold)


@dataclass(frozen=True)
class Discrepancy:
    discrepancy_id: str
    discrepancy_type: DiscrepancyType
    key: dict[str, Any]
    field_name: str | None
    left_value: Any
    right_value: Any
    normalized_left: Any
    normalized_right: Any
    left_state: str | None
    right_state: str | None
    delta: float | None
    match_status: str       # "exact_confirmed" | "fuzzy_confirmed" | "fuzzy_candidate" | "custom_confirmed" | "ambiguous" | "unmatched" | "aggregate"
    match_score: float
    left_location: SourceLocation | None
    right_location: SourceLocation | None
    rationale: str
    raw_left_row: dict[str, Any] | None = None
    raw_right_row: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["discrepancy_type"] = self.discrepancy_type.value
        if self.left_location is not None:
            d["left_location"] = self.left_location.to_dict()
        if self.right_location is not None:
            d["right_location"] = self.right_location.to_dict()
        return d


@dataclass(frozen=True)
class PatchPreviewItem:
    preview_id: str
    target_side: str        # "left" | "right" (advisory only, never auto-applied)
    key: dict[str, Any]
    field_name: str
    current_value: Any
    proposed_value: Any
    target_location: str
    reason: str
    approved: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
