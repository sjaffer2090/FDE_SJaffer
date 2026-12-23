"""Turn token usage into money."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Rates:
    """US dollars per million tokens.

    Defaults are the Claude Sonnet 5.6 list prices published at
    https://platform.claude.com/docs/en/about-claude/pricing, read on 2026-12-23.
    Bedrock sets its own prices, so replace these with the ones on your bill.
    """

    input: float = 2.00
    cache_write: float = 2.50  # 5-minute cache
    cache_read: float = 0.10
    output: float = 10.00
    batch_multiplier: float = 0.5


@dataclass(frozen=True)
class Usage:
    input: int = 0
    cache_write: int = 0
    cache_read: int = 0
    output: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input + other.input,
            self.cache_write + other.cache_write,
            self.cache_read + other.cache_read,
            self.output + other.output,
        )

    @classmethod
    def from_converse(cls, usage: dict[str, int]) -> Usage:
        """Read the usage block of a Bedrock Converse response.

        `inputTokens` leaves out cached tokens, so a dashboard that only reads that field
        shows a saving that is too good to be true.
        """
        return cls(
            input=usage["inputTokens"],
            cache_write=usage.get("cacheWriteInputTokens", 0),
            cache_read=usage.get("cacheReadInputTokens", 0),
            output=usage["outputTokens"],
        )

    def cost(self, rates: Rates, *, batch: bool = False) -> float:
        dollars = (
            self.input * rates.input
            + self.cache_write * rates.cache_write
            + self.cache_read * rates.cache_read
            + self.output * rates.output
        ) / 1_000_000
        return dollars * (rates.batch_multiplier if batch else 1)
