"""Build per-clause excerpts that never drop trailing safety limits or shutdown conditions.

During a breakdown a full clause body slows down locating the actionable bound, but
a purely first-sentence excerpt hides the shutdown conditions that often sit in the
second half of the body.  The excerpt policy therefore keeps the leading procedure
sentence *and* every sentence carrying an extracted bound, then only spends the
remaining budget on context sentences in original order.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

from .contracts import LimitSpec

SENTENCE_SPLIT_RE = re.compile(r"[。；;\n]+")
_ACTION_HINTS = ("拆解", "检查", "核查", "测量", "复测", "复装", "加注", "标定", "紧固", "拆检", "确认")
_BOUND_HINTS = (
    "超过",
    "超",
    "低于",
    "不低于",
    "大于",
    "小于",
    "高于",
    "不得",
    "禁止",
    "严禁",
    "停线",
    "停运",
    "停机",
    "更换",
    "区间",
    "标准",
    "维持在",
)


@dataclass(frozen=True)
class ClauseExcerpt:
    """Clause excerpt plus explicit coverage flags for audit and UI badges."""

    text: str
    sentences: tuple[str, ...]
    omitted_sentence_count: int
    safety_limit_included: bool
    shutdown_condition_included: bool
    truncated: bool


def split_sentences(body: str) -> list[str]:
    """Split a clause body on Chinese sentence separators, preserving meaningful segments."""
    return [seg.strip() for seg in SENTENCE_SPLIT_RE.split(body or "") if seg.strip()]


def _is_action(sentence: str) -> bool:
    return any(hint in sentence for hint in _ACTION_HINTS)


def _has_bound(sentence: str) -> bool:
    return any(hint in sentence for hint in _BOUND_HINTS)


def build_excerpt(
    body: str,
    limits: Sequence[LimitSpec],
    *,
    char_budget: int = 220,
    min_sentences: int = 1,
) -> ClauseExcerpt:
    """Compose an excerpt whose mandatory sentences are all bound-bearing sentences.

    Mandatory coverage: at least one leading action sentence, and every sentence
    that produced a safety limit or shutdown condition.  If the budget is too small
    to hold even the mandatory set, the mandatory set wins and ``truncated`` stays
    False — dropping a bound would be worse than an over-long excerpt.
    """
    sentences = split_sentences(body)
    if not sentences:
        return ClauseExcerpt(
            text="",
            sentences=(),
            omitted_sentence_count=0,
            safety_limit_included=False,
            shutdown_condition_included=False,
            truncated=False,
        )

    bound_sentences = {item.source_sentence.strip() for item in limits if item.source_sentence.strip()}
    mandatory_idx: set[int] = {idx for idx, sent in enumerate(sentences) if sent in bound_sentences}
    if not mandatory_idx:
        # Fall back to lexical detection so a missed regex still cannot hide a bound.
        mandatory_idx = {
            idx for idx, sent in enumerate(sentences) if _has_bound(sent) and not _is_action(sent)
        }

    leading_idx = next((idx for idx, sent in enumerate(sentences) if _is_action(sent)), 0)
    mandatory_idx.add(leading_idx)

    selected: list[int] = sorted(mandatory_idx)
    used = sum(len(sentences[idx]) for idx in selected)
    remaining = max(0, char_budget - used)

    # Spend leftover budget on optional context sentences in original order, but
    # never at the price of a mandatory bound.
    for idx, sent in enumerate(sentences):
        if idx in mandatory_idx:
            continue
        if len(sent) <= remaining:
            selected.append(idx)
            remaining -= len(sent)
    selected.sort()

    text = "".join(sentences[idx] + "。" for idx in selected)
    omitted = len(sentences) - len(selected)
    limit_sentences = {item.source_sentence.strip() for item in limits}
    stop_sentences = {item.source_sentence.strip() for item in limits if item.kind == "STOP_CONDITION"}
    non_stop_sentences = {
        item.source_sentence.strip() for item in limits if item.kind != "STOP_CONDITION"
    }
    kept = {sentences[idx] for idx in selected}
    return ClauseExcerpt(
        text=text,
        sentences=tuple(sentences[idx] for idx in selected),
        omitted_sentence_count=omitted,
        safety_limit_included=bool(non_stop_sentences) and non_stop_sentences <= kept,
        shutdown_condition_included=bool(stop_sentences) and stop_sentences <= kept,
        truncated=omitted > 0,
    )


def build_excerpt_with_limits(body: str, limits: Sequence[LimitSpec], **kwargs: object) -> ClauseExcerpt:
    """Convenience wrapper used by the service layer."""
    return build_excerpt(body, limits, **kwargs)  # type: ignore[arg-type]
