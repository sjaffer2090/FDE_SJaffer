"""Rough offline token estimate."""

from __future__ import annotations


def estimate(text: str) -> int:
    """About four characters per token for English prose.

    Good enough to compare two prompts. For billing, read the usage block that the model API
    returns, because real counts depend on the model's tokenizer.
    """
    return max(1, round(len(text) / 4)) if text else 0
