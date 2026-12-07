"""Extract safety limits, nominal targets, and shutdown conditions from SOP clauses.

The parser is deliberately exhaustive rather than terse: a clause that states its
operating range in the first sentence and its shutdown threshold in the last
sentence must yield *both*.  Missing a trailing bound is a safety defect, so the
supporting sentence is retained on every extracted spec for audit.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from .contracts import LimitSpec

# Canonical metric keys shared by clause limits and technician readings.
METRIC_ALIASES: dict[str, tuple[str, ...]] = {
    "GRIP_STATIC_FORCE": ("静抱索力", "抱索力", "夹紧力"),
    "SPRING_HEIGHT_DEVIATION": ("单组高度偏差", "自由高度衰减", "高度偏差", "自由高度"),
    "JAW_GAP": ("活动钳口与防滑块配合间隙", "钳口与防滑块配合间隙", "钳口间隙", "配合间隙", "间隙"),
    "BRAKE_PAD_GAP": ("闸瓦与制动盘单侧间隙", "制动盘单侧间隙", "闸瓦间隙", "单侧间隙"),
    "BROKEN_WIRE_PER_STRAND": ("同一股内连续断丝", "连续断丝", "断丝数量", "断丝数"),
    "BROKEN_WIRE_TOTAL": ("单捻距总断丝", "总断丝"),
    "ROPE_DIAMETER_SHRINK": (
        "绳径相对公称直径减缩",
        "相对公称直径减缩",
        "直径减缩",
        "绳径减缩",
        "绳径",
    ),
    "SPLICE_SLIP": ("编接头滑移量", "接头滑移量", "滑移量"),
    "ACCUMULATOR_PRESSURE": ("氮气预充压力", "蓄能器压力", "预充压力", "系统压力", "压力"),
    "BRAKE_DECELERATION": ("制动减速度", "减速度"),
    "WIND_SPEED": ("瞬时风速", "阵风风速", "风速"),
    "PAD_ECCENTRIC_WEAR": ("单边偏磨差", "偏磨差", "偏磨量"),
    "PAD_REMAIN_THICKNESS": ("槽底剩余厚度", "衬垫剩余厚度", "衬垫厚度", "剩余厚度"),
    "RPD_CLEARANCE": (
        "脱索检测开关断裂片距钢丝绳中心线距离",
        "断裂片距钢丝绳中心线距离",
        "脱索开关距离",
        "断裂片距离",
        "中心线距离",
        "rpd距离",
        "rpd",
    ),
}

_STOP_KEYWORDS = (
    "停线",
    "停运",
    "停机",
    "禁止",
    "严禁",
    "不得",
    "立即更换",
    "报修更换",
    "整组更换",
    "整组成对更换",
    "须报修",
    "须停线",
    "门限",
    "清线",
    "清客",
)
_STANDARD_KEYWORDS = ("标准", "正常范围", "额定", "规定值", "区间")
_SEGMENT_SPLIT_RE = re.compile(r"[，,；;。\n]+|或")

# Longer units first; the negative lookahead stops "18m/s" being read as "18m".
_UNIT = (
    r"(?:m/s\^2|m/s²|m/s|N·m|N\.m|kN|MPa|kPa|km/h|mm|cm|℃|%|根|片|处|次|min|h|s|m|t|kg|g|n)"
)
_NUM = r"\d+(?:\.\d+)?"
_UNIT_TAIL = r"(?![A-Za-z0-9/²·℃%])"

_RANGE_RE = re.compile(
    rf"(?P<label>[^，,。；;：:或]{{0,28}}?)(?:维持在|应保持在|应维持在|应位于|应控制在|应在|控制在|保持为|为)"
    rf"\s*(?P<n1>{_NUM})\s*(?P<u1>{_UNIT}){_UNIT_TAIL}\s*(?:至|到|~|～|-)\s*"
    rf"(?P<n2>{_NUM})\s*(?P<u2>{_UNIT}){_UNIT_TAIL}",
    re.IGNORECASE,
)
_PLUS_MINUS_RE = re.compile(
    rf"(?P<label>[^，,。；;：:或]{{0,28}}?)(?:为|控制在|应位于)"
    rf"\s*(?P<n1>{_NUM})\s*(?P<u1>{_UNIT}){_UNIT_TAIL}\s*±\s*(?P<n2>{_NUM})\s*(?P<u2>{_UNIT}){_UNIT_TAIL}",
    re.IGNORECASE,
)
# Direction keywords are matched per bound so that one sentence containing both
# "超3mm" and "低于8mm" cannot flip the meaning of either.
_UPPER_RE = re.compile(
    rf"(?P<label>[^，,。；;：:或]{{0,28}}?)(?P<kw>持续超过|超过|超|大于|高于|达)\s*"
    rf"(?P<n1>{_NUM})\s*(?P<u1>{_UNIT}){_UNIT_TAIL}",
    re.IGNORECASE,
)
_LOWER_RE = re.compile(
    rf"(?P<label>[^，,。；;：:或]{{0,28}}?)(?P<kw>不低于|不小于|不得低于|低于|小于|不足)\s*"
    rf"(?P<n1>{_NUM})\s*(?P<u1>{_UNIT}){_UNIT_TAIL}",
    re.IGNORECASE,
)
# "闸瓦与制动盘单侧间隙控制在0.8mm" states a nominal target with no tolerance.
_NOMINAL_RE = re.compile(
    rf"(?P<label>[^，,。；;：:或]{{0,28}}?)(?:控制在|保持在|维持为|规定为|为)\s*"
    rf"(?P<n1>{_NUM})\s*(?P<u1>{_UNIT}){_UNIT_TAIL}(?!\s*(?:至|到|~|～|±))",
    re.IGNORECASE,
)

_TRIM_PREFIXES = ("实测", "测量", "复测", "标准", "规定", "单组", "单边", "同一股内", "相对", "的", "为", "并在")
_TRIM_SUFFIXES = ("须", "应", "须先", "时", "时须")


@dataclass(frozen=True)
class _RawBound:
    n1: Decimal
    u1: str
    n2: Decimal | None
    u2: str
    label_raw: str
    kind: str
    position: int
    bound_text: str
    direction: str
    alarm_inclusive: bool


def canonical_metric(text: str) -> str:
    """Map a free-form metric mention to the shared canonical metric key."""
    if not text:
        return ""
    if text in METRIC_ALIASES:
        return text
    low = unicodedata.normalize("NFKC", text).lower()
    best_key = ""
    best_end = -1
    for key, aliases in METRIC_ALIASES.items():
        for alias in aliases:
            pos = low.rfind(alias)
            if pos >= 0 and pos + len(alias) > best_end:
                best_key = key
                best_end = pos + len(alias)
    return best_key


def _decimal(token: str) -> Decimal | None:
    try:
        value = Decimal(token)
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def _metric_for_label(window: str) -> tuple[str, str]:
    """Return (canonical metric key, display label) for text preceding a bound."""
    low = unicodedata.normalize("NFKC", window).lower()
    best_key = ""
    best_end = -1
    best_alias = ""
    for key, aliases in METRIC_ALIASES.items():
        for alias in aliases:
            pos = low.rfind(alias)
            if pos < 0:
                continue
            end = pos + len(alias)
            if end > best_end or (end == best_end and len(alias) > len(best_alias)):
                best_key = key
                best_end = end
                best_alias = alias
    label = window[best_end:] if best_end >= 0 else window
    label = label.strip(" 　,，、:：的")
    for prefix in _TRIM_PREFIXES:
        if label.startswith(prefix):
            label = label[len(prefix):]
    for suffix in _TRIM_SUFFIXES:
        if label.endswith(suffix):
            label = label[: -len(suffix)]
    label = label.strip(" 　,，、:：的")
    if not label:
        label = best_alias or "测量项"
    return best_key, label


def _segment_kind(segment: str) -> str:
    lowered = segment.lower()
    if any(kw in lowered for kw in _STOP_KEYWORDS):
        return "STOP_CONDITION"
    if any(kw in lowered for kw in _STANDARD_KEYWORDS):
        return "OPERATING_RANGE"
    return "SAFETY_LIMIT"


def _same_dimension(unit_a: str, unit_b: str) -> bool:
    from .units import units_compatible

    return units_compatible(unit_a, unit_b)


def _collect_segment_bounds(segment: str, kind: str, offset: int) -> list[_RawBound]:
    text = segment
    found: list[_RawBound] = []
    covered: list[tuple[int, int]] = []

    def _overlaps(span: tuple[int, int]) -> bool:
        return any(not (span[1] <= a or span[0] >= b) for a, b in covered)

    def _add(match: re.Match[str], *, n1: Decimal, u1: str, n2: Decimal | None, u2: str, direction: str) -> None:
        span = match.span()
        if _overlaps(span):
            return
        covered.append(span)
        kw = (match.groupdict().get("kw") or "").lower()
        found.append(
            _RawBound(
                n1=n1,
                u1=u1,
                n2=n2,
                u2=u2,
                label_raw=match.group("label"),
                kind=kind,
                position=offset + match.start(),
                bound_text=match.group(0).strip(),
                direction=direction,
                # "达3根" is an inclusive shutdown trigger; "超6根" is exclusive.
                alarm_inclusive=kw.startswith("达"),
            )
        )

    for match in _RANGE_RE.finditer(text):
        n1 = _decimal(match.group("n1"))
        n2 = _decimal(match.group("n2"))
        if n1 is None or n2 is None or not _same_dimension(match.group("u1"), match.group("u2")):
            continue
        _add(match, n1=n1, u1=match.group("u1"), n2=n2, u2=match.group("u2"), direction="RANGE")

    for match in _PLUS_MINUS_RE.finditer(text):
        n1 = _decimal(match.group("n1"))
        tol = _decimal(match.group("n2"))
        if n1 is None or tol is None or not _same_dimension(match.group("u1"), match.group("u2")):
            continue
        _add(match, n1=n1 - tol, u1=match.group("u1"), n2=n1 + tol, u2=match.group("u1"), direction="RANGE")

    for match in _UPPER_RE.finditer(text):
        n1 = _decimal(match.group("n1"))
        if n1 is None:
            continue
        _add(match, n1=n1, u1=match.group("u1"), n2=None, u2="", direction="UPPER")

    for match in _LOWER_RE.finditer(text):
        n1 = _decimal(match.group("n1"))
        if n1 is None:
            continue
        _add(match, n1=n1, u1=match.group("u1"), n2=None, u2="", direction="LOWER")

    for match in _NOMINAL_RE.finditer(text):
        n1 = _decimal(match.group("n1"))
        if n1 is None:
            continue
        _add(match, n1=n1, u1=match.group("u1"), n2=None, u2="", direction="NOMINAL")

    found.sort(key=lambda item: item.position)
    return found


def extract_limits(clause_id: str, body: str, sentence_splitter: re.Pattern[str]) -> tuple[LimitSpec, ...]:
    """Extract every bound in a clause body, inheriting a subject when one is elided."""
    limits: list[LimitSpec] = []
    last_metric = ""
    last_label = ""
    last_unit = ""

    for sentence in sentence_splitter.split(body):
        sentence = sentence.strip()
        if not sentence:
            continue
        sentence_stop = any(kw in sentence.lower() for kw in _STOP_KEYWORDS)
        offset = 0
        for segment in _SEGMENT_SPLIT_RE.split(sentence):
            seg_text = segment.strip()
            if not seg_text:
                offset += len(segment) + 1
                continue
            kind = _segment_kind(seg_text)
            if (
                kind == "SAFETY_LIMIT"
                and sentence_stop
                and not any(kw in seg_text for kw in _STANDARD_KEYWORDS)
            ):
                # The shutdown verb lives at the end of the sentence, after the
                # "或"-separated alternative; both alternatives are shutdown
                # triggers even though only the last segment carries the verb.
                kind = "STOP_CONDITION"
            for raw in _collect_segment_bounds(seg_text, kind, offset):
                metric_key, label = _metric_for_label(raw.label_raw)
                if not metric_key and last_metric:
                    # "超过1.5mm立即更换耐磨衬套" elides its subject; reuse the
                    # nearest preceding metric from the same clause so the trailing
                    # shutdown threshold is never dropped.
                    metric_key, label = last_metric, (label if label != "测量项" else last_label)
                if not metric_key and not label:
                    continue
                if raw.direction == "NOMINAL":
                    kind_for_item = "NOMINAL_TARGET"
                    lower = upper = None
                    nominal: Decimal | None = raw.n1
                else:
                    kind_for_item = kind
                    nominal = None
                    if raw.direction == "RANGE":
                        lower, upper = raw.n1, raw.n2
                    elif raw.direction == "UPPER":
                        lower, upper = None, raw.n1
                    else:
                        lower, upper = raw.n1, None
                limits.append(
                    LimitSpec(
                        clause_id=clause_id,
                        metric_key=metric_key,
                        label=label,
                        kind=kind_for_item,
                        unit=raw.u1,
                        lower=lower,
                        upper=upper,
                        nominal=nominal,
                        upper_alarm_inclusive=raw.alarm_inclusive and raw.direction == "UPPER",
                        lower_alarm_inclusive=False,
                        source_sentence=sentence,
                        bound_text=raw.bound_text,
                    )
                )
                last_metric, last_label, last_unit = metric_key, label, raw.u1
            offset += len(segment) + 1

    deduped: list[LimitSpec] = []
    seen: set[tuple[str, str, str, str, str, str]] = set()
    for item in limits:
        token = (
            item.metric_key,
            item.kind,
            str(item.lower),
            str(item.upper),
            str(item.nominal),
            item.unit,
        )
        if token in seen:
            continue
        seen.add(token)
        deduped.append(item)
    return tuple(deduped)
