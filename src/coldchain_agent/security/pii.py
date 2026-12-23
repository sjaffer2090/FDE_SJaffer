"""Find, mask and tokenise personal data."""

from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Iterable

PATTERNS: dict[str, re.Pattern[str]] = {
    "email": re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b"),
    "phone": re.compile(r"(?<![\w.])\+?\d{0,2}[ .-]?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?!\w)"),
    "us_ssn": re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b"),
    "card": re.compile(r"\b(?:\d[ -]?){13,19}\b"),
}


def _luhn_ok(text: str) -> bool:
    digits = [int(c) for c in text if c.isdigit()]
    total = 0
    for i, d in enumerate(reversed(digits)):
        doubled = d * 2 if i % 2 else d
        total += doubled - 9 if doubled > 9 else doubled
    return total % 10 == 0


def find(text: str) -> list[tuple[str, str]]:
    """Return (kind, match) pairs. Card numbers must also pass the Luhn check."""
    return [
        (kind, match.group())
        for kind, pattern in PATTERNS.items()
        for match in pattern.finditer(text)
        if kind != "card" or _luhn_ok(match.group())
    ]


def redact(text: str) -> str:
    for kind, value in find(text):
        text = text.replace(value, f"[{kind}]")
    return text


def classify_column(values: Iterable[object], threshold: float = 0.2) -> str | None:
    """Name the kind of personal data a column holds, judged from sampled values."""
    sample = [str(v) for v in values if v not in (None, "")]
    if not sample:
        return None
    for kind in PATTERNS:
        hits = sum(any(k == kind for k, _ in find(v)) for v in sample)
        if hits / len(sample) >= threshold:
            return kind
    return None


def tokenise(value: str, key: bytes) -> str:
    """Replace a value with a keyed token.

    The same value and key give the same token, so joins still work. A plain hash would
    let anyone with a list of names rebuild the mapping; the key prevents that.
    """
    if len(key) < 32:
        raise ValueError("tokenisation key must be at least 32 bytes")
    return "tok_" + hmac.new(key, value.encode(), hashlib.sha256).hexdigest()[:24]
