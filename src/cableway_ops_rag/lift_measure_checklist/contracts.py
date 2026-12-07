"""Data contracts for clause excerpts joined with field measurements in one checklist."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Mapping


def _decimal_text(value: Decimal | None) -> str | None:
    if value is None:
        return None
    # Never quantize: keep the exact canonical value used for the comparison.
    return format(value, "f")


@dataclass(frozen=True)
class MeasurementReading:
    """Single field reading reported by a technician, bound to one SOP clause metric."""

    reading_id: str
    clause_id: str
    metric_key: str
    value: Decimal
    unit: str
    slot_id: str = ""
    turn_index: int = 0
    supersedes_reading_id: str = ""
    note: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "reading_id": self.reading_id,
            "clause_id": self.clause_id,
            "metric_key": self.metric_key,
            "value": _decimal_text(self.value),
            "unit": self.unit,
            "slot_id": self.slot_id,
            "turn_index": self.turn_index,
            "supersedes_reading_id": self.supersedes_reading_id,
            "note": self.note,
        }


@dataclass(frozen=True)
class LimitSpec:
    """One safety limit or shutdown threshold extracted from a clause sentence."""

    clause_id: str
    metric_key: str
    label: str
    kind: str
    unit: str
    lower: Decimal | None = None
    upper: Decimal | None = None
    nominal: Decimal | None = None
    upper_alarm_inclusive: bool = False
    lower_alarm_inclusive: bool = False
    source_sentence: str = ""
    bound_text: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "clause_id": self.clause_id,
            "metric_key": self.metric_key,
            "label": self.label,
            "kind": self.kind,
            "unit": self.unit,
            "lower": _decimal_text(self.lower),
            "upper": _decimal_text(self.upper),
            "nominal": _decimal_text(self.nominal),
            "upper_alarm_inclusive": self.upper_alarm_inclusive,
            "lower_alarm_inclusive": self.lower_alarm_inclusive,
            "source_sentence": self.source_sentence,
            "bound_text": self.bound_text,
        }


@dataclass(frozen=True)
class MeasurementCheck:
    """Comparison of one active reading against the matched clause limit."""

    reading_id: str
    clause_id: str
    metric_key: str
    measured_value: Decimal
    measured_unit: str
    canonical_value: Decimal | None
    canonical_unit: str
    status: str
    alarm: bool
    limit_label: str = ""
    limit_lower: Decimal | None = None
    limit_upper: Decimal | None = None
    limit_unit: str = ""
    detail: str = ""
    candidate_clause_ids: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, object]:
        return {
            "reading_id": self.reading_id,
            "clause_id": self.clause_id,
            "metric_key": self.metric_key,
            "measured_value": _decimal_text(self.measured_value),
            "measured_unit": self.measured_unit,
            "canonical_value": _decimal_text(self.canonical_value),
            "canonical_unit": self.canonical_unit,
            "status": self.status,
            "alarm": self.alarm,
            "limit_label": self.limit_label,
            "limit_lower": _decimal_text(self.limit_lower),
            "limit_upper": _decimal_text(self.limit_upper),
            "limit_unit": self.limit_unit,
            "detail": self.detail,
            "candidate_clause_ids": list(self.candidate_clause_ids),
        }


@dataclass(frozen=True)
class ChecklistRow:
    """One retrieved clause excerpt plus all measurements tied to that clause."""

    clause_id: str
    title: str
    excerpt: str
    edition_id: str
    citation: str
    safety_limit_included: bool
    shutdown_condition_included: bool
    excerpt_truncated: bool
    omitted_sentence_count: int
    limits: tuple[LimitSpec, ...] = field(default_factory=tuple)
    checks: tuple[MeasurementCheck, ...] = field(default_factory=tuple)
    alarm: bool = False
    alarm_reasons: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, object]:
        return {
            "clause_id": self.clause_id,
            "title": self.title,
            "excerpt": self.excerpt,
            "edition_id": self.edition_id,
            "citation": self.citation,
            "safety_limit_included": self.safety_limit_included,
            "shutdown_condition_included": self.shutdown_condition_included,
            "excerpt_truncated": self.excerpt_truncated,
            "omitted_sentence_count": self.omitted_sentence_count,
            "limits": [item.to_dict() for item in self.limits],
            "checks": [item.to_dict() for item in self.checks],
            "alarm": self.alarm,
            "alarm_reasons": list(self.alarm_reasons),
        }


@dataclass(frozen=True)
class MeasurementChecklistReport:
    """Combined SOP excerpts, active readings, correction history, and alarm summary."""

    edition_id: str
    status_code: str
    context_policy: str
    rows: tuple[ChecklistRow, ...]
    active_readings: tuple[MeasurementReading, ...]
    superseded_readings: tuple[MeasurementReading, ...]
    unmatched_readings: tuple[MeasurementReading, ...]
    alarm_count: int
    alarm_clause_ids: tuple[str, ...]
    has_alarm: bool
    ambiguous_readings: tuple[MeasurementReading, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, object]:
        return {
            "edition_id": self.edition_id,
            "status_code": self.status_code,
            "context_policy": self.context_policy,
            "rows": [row.to_dict() for row in self.rows],
            "active_readings": [r.to_dict() for r in self.active_readings],
            "superseded_readings": [r.to_dict() for r in self.superseded_readings],
            "unmatched_readings": [r.to_dict() for r in self.unmatched_readings],
            "ambiguous_readings": [r.to_dict() for r in self.ambiguous_readings],
            "alarm_count": self.alarm_count,
            "alarm_clause_ids": list(self.alarm_clause_ids),
            "has_alarm": self.has_alarm,
        }


def _read_value(raw: Any) -> Decimal:
    if isinstance(raw, Decimal):
        return raw
    if isinstance(raw, int):
        return Decimal(raw)
    if isinstance(raw, float):
        # str(float) is the shortest round-tripping decimal, avoiding binary noise
        # such as 2.675 * 10 -> 26.750000000000004 before unit conversion.
        return Decimal(str(raw))
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise ValueError("Measurement value is empty")
        return Decimal(text)
    raise ValueError(f"Unsupported measurement value type: {type(raw)!r}")


def reading_from_mapping(raw: Mapping[str, Any], default_id: str = "") -> MeasurementReading:
    """Parse a JSON measurement reading without applying any lossy float conversion."""
    reading_id = str(raw.get("reading_id") or raw.get("id") or default_id)
    if not reading_id:
        raise ValueError("Measurement reading requires reading_id")
    value = _read_value(raw.get("value"))
    if not value.is_finite():
        raise ValueError("Measurement value must be finite")
    return MeasurementReading(
        reading_id=reading_id,
        clause_id=str(raw.get("clause_id", "")).strip(),
        metric_key=str(raw.get("metric_key") or raw.get("metric") or raw.get("label") or "").strip(),
        value=value,
        unit=str(raw.get("unit", "")).strip(),
        slot_id=str(raw.get("slot_id", "")).strip(),
        turn_index=int(raw.get("turn_index", 0)),
        supersedes_reading_id=str(
            raw.get("supersedes_reading_id") or raw.get("corrects_reading_id") or ""
        ).strip(),
        note=str(raw.get("note", "")),
    )
