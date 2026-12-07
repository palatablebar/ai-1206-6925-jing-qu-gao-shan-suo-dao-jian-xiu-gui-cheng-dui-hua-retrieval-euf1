"""Service joining SOP excerpts, extracted safety limits, and corrected field readings."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
from typing import Any, Mapping, Sequence

from .contracts import (
    ChecklistRow,
    LimitSpec,
    MeasurementCheck,
    MeasurementChecklistReport,
    MeasurementReading,
    reading_from_mapping,
)
from .excerpts import SENTENCE_SPLIT_RE, build_excerpt
from .limits import canonical_metric, extract_limits
from .units import convert_exact
# Statuses for a measured value against one clause bound.
STATUS_WITHIN = "WITHIN_LIMIT"
STATUS_ALARM = "LIMIT_EXCEEDED"
STATUS_NOMINAL_OK = "WITHIN_NOMINAL_TOLERANCE"
STATUS_NO_LIMIT = "NO_LIMIT_FOR_METRIC"
STATUS_UNIT_MISMATCH = "UNIT_MISMATCH"
STATUS_AMBIGUOUS = "AMBIGUOUS_METRIC"


@dataclass(frozen=True)
class _Attachment:
    reading: MeasurementReading
    clause_ids: tuple[str, ...]


def resolve_active_readings(
    readings: Sequence[MeasurementReading],
) -> tuple[tuple[MeasurementReading, ...], tuple[MeasurementReading, ...]]:
    """Return (active, superseded) readings after applying explicit and slot corrections.

    A correction in a follow-up turn must retire the earlier value so it can never
    alarm again.  Two deterministic correction paths are honored:

    * explicit ``supersedes_reading_id`` edges, including multi-hop chains;
    * reuse of a non-empty ``slot_id`` — the newest ``(turn_index, reading_id)`` wins.
    """
    by_id = {item.reading_id: item for item in readings}
    superseded: set[str] = set()

    # Explicit correction chains; walk them defensively against cycles.
    for item in readings:
        target = item.supersedes_reading_id
        seen: set[str] = set()
        while target and target in by_id and target not in seen:
            seen.add(target)
            superseded.add(target)
            target = by_id[target].supersedes_reading_id

    # Slot reuse: keep only the newest reading per slot.
    by_slot: dict[str, MeasurementReading] = {}
    for item in readings:
        if not item.slot_id:
            continue
        current = by_slot.get(item.slot_id)
        if current is None or _recency_key(item) > _recency_key(current):
            by_slot[item.slot_id] = item
    slot_winners = {item.reading_id for item in by_slot.values()}
    for item in readings:
        if item.slot_id and item.reading_id not in slot_winners:
            superseded.add(item.reading_id)

    active = tuple(item for item in readings if item.reading_id not in superseded)
    retired = tuple(item for item in readings if item.reading_id in superseded)
    return active, retired


def _recency_key(item: MeasurementReading) -> tuple[int, str]:
    return (item.turn_index, item.reading_id)


def _display(value: Fraction) -> Decimal:
    """Render an exact rational for humans; the verdict already used the Fraction."""
    with localcontext() as ctx:
        ctx.prec = 24
        dec = Decimal(value.numerator) / Decimal(value.denominator)
    dec = dec.quantize(Decimal("0.000001"), rounding=ROUND_HALF_EVEN)
    return dec.normalize() if dec != dec.to_integral_value() else dec.quantize(Decimal("1"))


def _compare(value: Fraction, limit: LimitSpec) -> tuple[bool, str]:
    """Compare an already-converted Fraction against a limit; True means alarm."""
    lower = Fraction(limit.lower) if limit.lower is not None else None
    upper = Fraction(limit.upper) if limit.upper is not None else None
    if lower is not None and upper is not None:
        if value < lower:
            return True, f"低于下限 {_fmt(limit.lower)}{limit.unit}"
        if value > upper:
            return True, f"超过上限 {_fmt(limit.upper)}{limit.unit}"
        return False, f"落在 [{_fmt(limit.lower)}, {_fmt(limit.upper)}]{limit.unit} 内"
    if lower is not None:
        if value < lower:
            return True, f"低于下限 {_fmt(limit.lower)}{limit.unit}"
        return False, f"不低于 {_fmt(limit.lower)}{limit.unit}"
    if upper is not None:
        inclusive = limit.upper_alarm_inclusive
        if value > upper or (inclusive and value == upper):
            op = "≥" if inclusive else ">"
            return True, f"触及停机阈值 {op}{_fmt(limit.upper)}{limit.unit}"
        return False, f"未超过 {_fmt(limit.upper)}{limit.unit}"
    if limit.nominal is not None:
        # A nominal target without a stated tolerance is informational, never an alarm.
        return False, f"目标值 {_fmt(limit.nominal)}{limit.unit}（未规定容差，仅提示）"
    return False, ""


def _fmt(value: Decimal | None) -> str:
    if value is None:
        return "—"
    return format(value, "f")


def _convert_reading(value: Decimal, reading_unit: str, limit_unit: str) -> Fraction:
    """Exact conversion; a bare number is taken as already in the clause unit."""
    if not reading_unit:
        return Fraction(value)
    return convert_exact(value, reading_unit, limit_unit)


def _metric_for_reading(reading: MeasurementReading, clauses_by_id: Mapping[str, Mapping[str, Any]]) -> str:
    if reading.metric_key:
        return canonical_metric(reading.metric_key) or reading.metric_key.upper()
    clause = clauses_by_id.get(reading.clause_id)
    if clause:
        for spec in extract_limits(reading.clause_id, str(clause.get("body", "")), SENTENCE_SPLIT_RE):
            label_tokens = _normalize_terms(spec.label)
            if label_tokens and label_tokens in _normalize_terms(reading.note):
                return spec.metric_key
    return ""


def _normalize_terms(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def _attach_readings(
    readings: Sequence[MeasurementReading],
    clauses_by_id: Mapping[str, Mapping[str, Any]],
    limits_by_clause: Mapping[str, tuple[LimitSpec, ...]],
) -> tuple[list[_Attachment], list[MeasurementReading], list[MeasurementReading]]:
    """Bind readings to the clauses whose limits they actually test."""
    attached: list[_Attachment] = []
    unmatched_due_to_metric: list[MeasurementReading] = []
    ambiguous: list[MeasurementReading] = []

    for reading in readings:
        if reading.clause_id:
            if reading.clause_id in clauses_by_id:
                attached.append(_Attachment(reading=reading, clause_ids=(reading.clause_id,)))
            else:
                unmatched_due_to_metric.append(reading)
            continue

        metric = _metric_for_reading(reading, clauses_by_id)
        if not metric:
            unmatched_due_to_metric.append(reading)
            continue
        owners = [
            cid
            for cid, limits in limits_by_clause.items()
            if any(spec.metric_key == metric for spec in limits)
        ]
        if len(owners) == 1:
            attached.append(_Attachment(reading=reading, clause_ids=(owners[0],)))
        elif len(owners) > 1:
            # Several clauses genuinely apply: keep the reading visible under each,
            # but surface it as ambiguous rather than silently picking one.
            attached.append(_Attachment(reading=reading, clause_ids=tuple(sorted(owners))))
            ambiguous.append(reading)
        else:
            unmatched_due_to_metric.append(reading)

    return attached, unmatched_due_to_metric, ambiguous


def _check_reading(
    reading: MeasurementReading,
    limits: Sequence[LimitSpec],
) -> MeasurementCheck:
    """Evaluate one reading against the clause limits and return the dominating check."""
    metric = canonical_metric(reading.metric_key) or (reading.metric_key or "").upper()
    matching = [spec for spec in limits if spec.metric_key == metric]
    if not matching:
        return MeasurementCheck(
            reading_id=reading.reading_id,
            clause_id=reading.clause_id,
            metric_key=metric,
            measured_value=reading.value,
            measured_unit=reading.unit,
            canonical_value=None,
            canonical_unit="",
            status=STATUS_NO_LIMIT,
            alarm=False,
            detail="该条文未给出该测量项的限值，需人工复核",
        )

    # Choose the limit whose dimension matches the reading; fall back to the first.
    usable: list[tuple[LimitSpec, Fraction]] = []
    for spec in matching:
        try:
            canonical_value = _convert_reading(reading.value, reading.unit, spec.unit)
        except ValueError:
            continue
        usable.append((spec, canonical_value))

    if not usable:
        first = matching[0]
        return MeasurementCheck(
            reading_id=reading.reading_id,
            clause_id=reading.clause_id,
            metric_key=metric,
            measured_value=reading.value,
            measured_unit=reading.unit,
            canonical_value=None,
            canonical_unit=first.unit,
            status=STATUS_UNIT_MISMATCH,
            alarm=False,
            limit_label=first.label,
            limit_lower=first.lower,
            limit_upper=first.upper,
            limit_unit=first.unit,
            detail=f"实测单位 {reading.unit or '未标注'} 与条文单位 {first.unit} 不同量纲",
        )

    # Evaluate every applicable bound; an alarm on any bound dominates the row.
    results = [(spec, value, *_compare(value, spec)) for spec, value in usable]
    alarm_results = [item for item in results if item[2]]
    primary = alarm_results[0] if alarm_results else results[0]
    spec, canonical_value, is_alarm, detail = primary
    if not alarm_results and any(item[0].kind == "STOP_CONDITION" for item in results):
        spec = next(item[0] for item in results if item[0].kind == "STOP_CONDITION")
        canonical_value = next(item[1] for item in results if item[0] is spec)
        detail = next(item[3] for item in results if item[0] is spec)

    return MeasurementCheck(
        reading_id=reading.reading_id,
        clause_id=reading.clause_id,
        metric_key=metric,
        measured_value=reading.value,
        measured_unit=reading.unit,
        # Display-only rendering of the exact rational used for the verdict.
        canonical_value=_display(canonical_value),
        canonical_unit=spec.unit,
        status=STATUS_ALARM if is_alarm else STATUS_WITHIN,
        alarm=is_alarm,
        limit_label=spec.label,
        limit_lower=spec.lower,
        limit_upper=spec.upper,
        limit_unit=spec.unit,
        detail=detail,
    )


class MeasurementChecklistBuilder:
    """Join authorized clause excerpts with measurements into one verified checklist."""

    def __init__(self, excerpt_char_budget: int = 220) -> None:
        self.excerpt_char_budget = max(40, int(excerpt_char_budget))

    def build(
        self,
        clauses: Sequence[Mapping[str, Any]],
        readings: Sequence[MeasurementReading | Mapping[str, Any]],
        edition_id: str,
        *,
        matched_clause_ids: Sequence[str] | None = None,
    ) -> MeasurementChecklistReport:
        """Build a single checklist where each row pairs a clause excerpt with its tests.

        ``matched_clause_ids`` narrows the rows to the clauses actually returned by
        retrieval.  A clause outside that set is still included when a reading is
        bound to it, so an applicable-but-lower-ranked clause keeps its own row
        instead of being dropped or silently folded into another clause.
        """
        parsed_readings = [
            item if isinstance(item, MeasurementReading) else reading_from_mapping(item, default_id=f"RD-{idx}")
            for idx, item in enumerate(readings)
        ]
        active, retired = resolve_active_readings(parsed_readings)
        clauses_by_id = {str(clause.get("clause_id")): clause for clause in clauses}

        limits_by_clause: dict[str, tuple[LimitSpec, ...]] = {}
        for clause in clauses:
            cid = str(clause.get("clause_id"))
            limits_by_clause[cid] = extract_limits(
                cid,
                str(clause.get("body", "")),
                SENTENCE_SPLIT_RE,
            )

        attachments, unmatched, ambiguous = _attach_readings(active, clauses_by_id, limits_by_clause)

        # Resolve the clause each reading is tested against.  A metric shared by
        # several applicable clauses stays ambiguous: it is reported, never
        # silently attached to whichever clause happened to sort first.
        clause_of: dict[str, tuple[str, ...]] = {
            attachment.reading.reading_id: attachment.clause_ids for attachment in attachments
        }
        ambiguous_ids = {item.reading_id for item in ambiguous}

        if matched_clause_ids is None:
            row_clause_ids = [str(clause.get("clause_id")) for clause in clauses]
        else:
            wanted = {str(cid) for cid in matched_clause_ids}
            for reading_id, clause_ids in clause_of.items():
                if reading_id not in ambiguous_ids:
                    wanted.update(clause_ids)
            row_clause_ids = [
                str(clause.get("clause_id"))
                for clause in clauses
                if str(clause.get("clause_id")) in wanted
            ]

        rows: list[ChecklistRow] = []
        for clause in clauses:
            cid = str(clause.get("clause_id"))
            if cid not in row_clause_ids:
                continue
            limits = limits_by_clause[cid]
            excerpt = build_excerpt(
                str(clause.get("body", "")),
                limits,
                char_budget=self.excerpt_char_budget,
            )
            clause_readings = [
                item
                for item in active
                if cid in clause_of.get(item.reading_id, ())
            ]
            checks: list[MeasurementCheck] = []
            for reading in clause_readings:
                check = _check_reading(reading, limits)
                if reading.reading_id in ambiguous_ids:
                    check = _with_ambiguity(check, clause_of[reading.reading_id])
                checks.append(check)
            alarm_reasons = tuple(
                f"{check.limit_label or check.metric_key} {check.detail}".strip()
                for check in checks
                if check.alarm
            )
            rows.append(
                ChecklistRow(
                    clause_id=cid,
                    title=str(clause.get("title", "")),
                    excerpt=excerpt.text,
                    edition_id=edition_id,
                    citation=f"[{cid}@{edition_id}]",
                    safety_limit_included=excerpt.safety_limit_included,
                    shutdown_condition_included=excerpt.shutdown_condition_included,
                    excerpt_truncated=excerpt.truncated,
                    omitted_sentence_count=excerpt.omitted_sentence_count,
                    limits=limits,
                    checks=tuple(checks),
                    alarm=any(check.alarm for check in checks),
                    alarm_reasons=alarm_reasons,
                )
            )

        alarm_checks = [check for row in rows for check in row.checks if check.alarm]
        alarm_ids = tuple(sorted({check.clause_id for check in alarm_checks}))
        return MeasurementChecklistReport(
            edition_id=edition_id,
            status_code="ALARM" if alarm_checks else "CLEAR",
            context_policy=(
                "每条条文保留首句处置动作+全部含限值/停机条件句；"
                "仅当预算仍有余量才补充中间上下文句"
            ),
            rows=tuple(rows),
            active_readings=active,
            superseded_readings=retired,
            unmatched_readings=tuple(unmatched),
            ambiguous_readings=tuple(ambiguous),
            alarm_count=len(alarm_checks),
            alarm_clause_ids=alarm_ids,
            has_alarm=bool(alarm_checks),
        )


def _with_ambiguity(check: MeasurementCheck, clause_ids: Sequence[str]) -> MeasurementCheck:
    note = f"同一测量项在多条适用规程中均有阈值：{', '.join(clause_ids)}，需人工确认"
    return MeasurementCheck(
        reading_id=check.reading_id,
        clause_id=check.clause_id,
        metric_key=check.metric_key,
        measured_value=check.measured_value,
        measured_unit=check.measured_unit,
        canonical_value=check.canonical_value,
        canonical_unit=check.canonical_unit,
        status=check.status if check.alarm else STATUS_AMBIGUOUS,
        alarm=check.alarm,
        limit_label=check.limit_label,
        limit_lower=check.limit_lower,
        limit_upper=check.limit_upper,
        limit_unit=check.limit_unit,
        detail=f"{check.detail}；{note}".strip("；"),
        candidate_clause_ids=tuple(clause_ids),
    )
