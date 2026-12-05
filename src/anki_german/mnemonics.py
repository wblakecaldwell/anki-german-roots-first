"""Shared deterministic QA helpers for three-lane Memory Hooks (ADR-0004)."""

from __future__ import annotations

import re
from collections.abc import Mapping

from anki_german.store import Card
from anki_german.wiktionary import _ARTICLELESS_PROPER_NOUNS

_SINGULAR_GENDER_TO_ARTICLE: dict[str, str] = {
    "m": "der",
    "f": "die",
    "n": "das",
}

_ARTICLE_TOKEN_RE = re.compile(r"\b(der|die|das)\b", re.IGNORECASE)

_FABRICATED_ETYMOLOGY_RE = re.compile(
    r"\b(?:"
    r"comes?\s+from|came\s+from|"
    r"derived\s+from|derives?\s+from|"
    r"stems?\s+from|stemmed\s+from|"
    r"originates?\s+from|originated\s+from|"
    r"originally\s+meant|historically\s+meant|"
    r"cognate\s+with|shares?\s+a\s+root\s+with|"
    r"old\s+high\s+german|middle\s+high\s+german|old\s+english|"
    r"proto-germanic|proto-indo-european|"
    r"(?:latin|greek|french)\s+root|"
    r"from\s+(?:the\s+)?(?:latin|greek|french|old\s+german)|"
    r"etymologically"
    r")\b",
    re.IGNORECASE,
)


def check_no_fabricated_etymology(text: str) -> tuple[bool, str]:
    """Reject ungrounded or invented etymology phrasing in Memory Hook prose."""
    raw = (text or "").strip()
    if not raw:
        return True, "ok"
    m = _FABRICATED_ETYMOLOGY_RE.search(raw)
    if m:
        return False, f"fabricated_etymology:{m.group(0).lower()}"
    return True, "ok"


def check_gender_article_consistency(
    text: str,
    card: Card,
    *,
    is_multi_gender_homograph: bool = False,
) -> tuple[bool, str]:
    """Verify Gender Anchor noun scope and exact der/die/das consistency."""
    raw = (text or "").strip()
    if not raw:
        return True, "ok"

    if card.pos != "noun":
        return False, f"gender_anchor_non_noun:{card.pos}"
    if card.lemma in _ARTICLELESS_PROPER_NOUNS:
        return False, "gender_anchor_articleless_proper_noun"

    morph = card.morphology if isinstance(card.morphology, Mapping) else {}
    gender = str(morph.get("gender") or "").strip()
    expected_article = _SINGULAR_GENDER_TO_ARTICLE.get(gender)
    if expected_article is None:
        return False, f"gender_anchor_invalid_gender:{gender or 'missing'}"

    found_articles = {m.group(1).lower() for m in _ARTICLE_TOKEN_RE.finditer(raw)}
    if expected_article not in found_articles:
        return False, f"missing_article:{expected_article}"

    if not is_multi_gender_homograph:
        conflicting = sorted(found_articles - {expected_article})
        if conflicting:
            return False, f"conflicting_article:{','.join(conflicting)}"

    return True, "ok"
