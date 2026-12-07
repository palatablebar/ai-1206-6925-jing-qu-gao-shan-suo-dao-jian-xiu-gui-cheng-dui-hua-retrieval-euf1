"""Exact unit conversion for SOP limit comparisons using rational arithmetic.

Every limit comparison is exact: a reported value is converted to a
:class:`fractions.Fraction`, never through binary floating point, so a reading of
``64.8 km/h`` is exactly ``18 m/s`` and cannot be flipped into a false alarm by
rounding error.
"""

from __future__ import annotations

import unicodedata
from decimal import Decimal, localcontext
from fractions import Fraction

# Factor from unit -> canonical unit of its dimension.
_UNIT_FACTORS: dict[str, tuple[Fraction, str]] = {
    # length -> mm
    "mm": (Fraction(1), "mm"),
    "毫米": (Fraction(1), "mm"),
    "cm": (Fraction(10), "mm"),
    "厘米": (Fraction(10), "mm"),
    "m": (Fraction(1000), "mm"),
    "米": (Fraction(1000), "mm"),
    # force -> kN
    "kn": (Fraction(1), "kN"),
    "千牛": (Fraction(1), "kN"),
    "n": (Fraction(1, 1000), "kN"),
    "牛": (Fraction(1, 1000), "kN"),
    # torque -> N·m
    "n·m": (Fraction(1), "N·m"),
    "n.m": (Fraction(1), "N·m"),
    "nm": (Fraction(1), "N·m"),
    "牛·米": (Fraction(1), "N·m"),
    # pressure -> MPa
    "mpa": (Fraction(1), "MPa"),
    "kpa": (Fraction(1, 1000), "MPa"),
    "bar": (Fraction(1, 10), "MPa"),
    # speed -> m/s
    "m/s": (Fraction(1), "m/s"),
    "米/秒": (Fraction(1), "m/s"),
    "km/h": (Fraction(5, 18), "m/s"),
    "kmh": (Fraction(5, 18), "m/s"),
    # acceleration -> m/s²
    "m/s^2": (Fraction(1), "m/s²"),
    "m/s²": (Fraction(1), "m/s²"),
    # mass -> kg
    "kg": (Fraction(1), "kg"),
    "t": (Fraction(1000), "kg"),
    "g": (Fraction(1, 1000), "kg"),
    # ratio / percent
    "%": (Fraction(1), "%"),
    "percent": (Fraction(1), "%"),
    "百分比": (Fraction(1), "%"),
    # temperature -> °C
    "℃": (Fraction(1), "℃"),
    "°c": (Fraction(1), "℃"),
    "degc": (Fraction(1), "℃"),
    # time -> s
    "s": (Fraction(1), "s"),
    "秒": (Fraction(1), "s"),
    "min": (Fraction(60), "s"),
    # dimensionless counts -> 个 (kept as its own dimension)
    "根": (Fraction(1), "个"),
    "片": (Fraction(1), "个"),
    "处": (Fraction(1), "个"),
    "次": (Fraction(1), "个"),
    "个": (Fraction(1), "个"),
}


def _normalize_unit(unit: str) -> str:
    text = unicodedata.normalize("NFKC", unit or "").strip().lower()
    return text.replace(" ", "")


def canonical_unit(unit: str) -> tuple[str, str]:
    """Return (normalized_input_unit, canonical_unit) or ("", "") when unknown."""
    key = _normalize_unit(unit)
    entry = _UNIT_FACTORS.get(key)
    if entry is None:
        return "", ""
    return key, entry[1]


def _to_fraction(value: Decimal | Fraction | int) -> Fraction:
    if isinstance(value, Fraction):
        return value
    if isinstance(value, Decimal):
        return Fraction(value)
    return Fraction(value)


def convert_exact(value: Decimal | Fraction, from_unit: str, to_unit: str) -> Fraction:
    """Convert exactly within one dimension; raise ValueError across dimensions."""
    from_key = _normalize_unit(from_unit)
    to_key = _normalize_unit(to_unit)
    if from_key == to_key:
        return _to_fraction(value)
    from_entry = _UNIT_FACTORS.get(from_key)
    to_entry = _UNIT_FACTORS.get(to_key)
    if from_entry is None or to_entry is None:
        raise ValueError(f"Unknown unit conversion: {from_unit!r} -> {to_unit!r}")
    if from_entry[1] != to_entry[1]:
        raise ValueError(f"Incompatible dimensions: {from_unit!r} -> {to_unit!r}")
    return _to_fraction(value) * from_entry[0] / to_entry[0]


def convert_value(value: Decimal, from_unit: str, to_unit: str) -> Decimal:
    """Decimal view of :func:`convert_exact` for display purposes only.

    Comparisons must use :func:`convert_exact`; this helper is provided for
    report rendering and deliberately documents its rounding.
    """
    exact = convert_exact(value, from_unit, to_unit)
    return exact_to_decimal(exact)


def exact_to_decimal(value: Fraction, digits: int = 12) -> Decimal:
    """Render an exact rational as a Decimal without changing the underlying verdict."""
    with localcontext() as ctx:
        ctx.prec = max(28, digits + 6)
        return Decimal(value.numerator) / Decimal(value.denominator)


def units_compatible(a: str, b: str) -> bool:
    """True when both units belong to the same dimension."""
    _, canon_a = canonical_unit(a)
    _, canon_b = canonical_unit(b)
    return bool(canon_a) and canon_a == canon_b
