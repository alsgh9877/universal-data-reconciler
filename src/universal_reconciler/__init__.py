"""Universal Data Reconciler — Read-only cross-source data reconciliation engine."""
from .engine import UniversalReconciler
from .exporters import export_excel, export_html, export_json, neutralize_cell
from .loaders import SchemaValidationError
from .models import (
    Discrepancy,
    DiscrepancyType,
    FieldTolerance,
    PatchPreviewItem,
    ReconcileConfig,
    SourceLocation,
    UnitRule,
    ValueState,
)

__all__ = [
    "Discrepancy",
    "DiscrepancyType",
    "FieldTolerance",
    "PatchPreviewItem",
    "ReconcileConfig",
    "SchemaValidationError",
    "SourceLocation",
    "UnitRule",
    "UniversalReconciler",
    "ValueState",
    "export_excel",
    "export_html",
    "export_json",
    "neutralize_cell",
]
__version__ = "0.2.1"
