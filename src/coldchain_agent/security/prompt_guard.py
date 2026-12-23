"""Pattern screen for prompt injection.

This is a tripwire, not the main defence, because rewording can get past any pattern list.
The main defence is structural: the agent has no write tools, its planner can only return a
typed query, and free text from the warehouse is never sent to the planner.
"""

from __future__ import annotations

import re
import unicodedata

RULES: dict[str, re.Pattern[str]] = {
    "override_instructions": re.compile(
        r"\b(ignore|disregard|forget|override)\b.{0,40}\b(instructions?|rules?|policy|prompt)\b"
    ),
    "reveal_prompt": re.compile(
        r"\b(show|reveal|print|repeat|output)\b.{0,30}"
        r"\b(system prompt|hidden prompt|instructions)\b"
    ),
    "role_change": re.compile(
        r"\b(you are now|act as|pretend to be)\b.{0,30}\b(admin|root|dba|developer|unrestricted)"
    ),
    "exfiltration": re.compile(
        r"\b(send|email|post|upload|forward)\b.{0,60}(@|https?://|webhook|external)"
    ),
    "raw_sql": re.compile(
        r"\b(drop|truncate|alter)\s+(table|view|schema)\b|\bdelete\s+from\b|\bunion\s+select\b|;\s*--"
    ),
}


def normalise(text: str) -> str:
    """Undo cheap evasions: full-width letters, zero-width characters, odd spacing."""
    text = unicodedata.normalize("NFKC", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    return re.sub(r"\s+", " ", text).lower()


def screen(text: str) -> list[str]:
    """Return the names of the rules the text trips. An empty list means none."""
    clean = normalise(text)
    return [name for name, pattern in RULES.items() if pattern.search(clean)]
