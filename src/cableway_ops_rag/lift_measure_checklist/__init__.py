"""Clause excerpt + field-measurement checklist with exact unit and correction semantics."""

from .contracts import (
    ChecklistRow,
    LimitSpec,
    MeasurementCheck,
    MeasurementChecklistReport,
    MeasurementReading,
    reading_from_mapping,
)
from .excerpts import ClauseExcerpt, build_excerpt, split_sentences
from .limits import METRIC_ALIASES, canonical_metric, extract_limits
from .service import (
    MeasurementChecklistBuilder,
    resolve_active_readings,
)
from .units import canonical_unit, convert_exact, convert_value, exact_to_decimal, units_compatible

__all__ = [
    "ChecklistRow",
    "ClauseExcerpt",
    "LimitSpec",
    "METRIC_ALIASES",
    "MeasurementCheck",
    "MeasurementChecklistBuilder",
    "MeasurementChecklistReport",
    "MeasurementReading",
    "build_excerpt",
    "canonical_metric",
    "canonical_unit",
    "convert_exact",
    "convert_value",
    "exact_to_decimal",
    "extract_limits",
    "reading_from_mapping",
    "resolve_active_readings",
    "split_sentences",
    "units_compatible",
]
