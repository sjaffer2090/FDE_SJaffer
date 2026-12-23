"""Two caches: a model of the provider's prompt cache, and our own answer cache."""

from __future__ import annotations

import hashlib
import re
from collections import OrderedDict
from typing import Any

from ..tokens import estimate
from .pricing import Usage


class PromptCacheModel:
    """Predict cache reads and writes for Converse requests, without calling a provider.

    It follows the documented behaviour: exact prefix match up to the cache point, a minimum
    prefix length that depends on the model, and a 5-minute life that each hit renews.
    """

    def __init__(self, min_tokens: int = 512, ttl_seconds: float = 300) -> None:
        self._min_tokens = min_tokens
        self._ttl = ttl_seconds
        self._expiry: dict[str, float] = {}

    def usage(self, request: dict[str, Any], output_tokens: int, now: float) -> Usage:
        prefix, rest, seen_point = "", "", False
        for block in request["system"]:
            if "cachePoint" in block:
                seen_point = True
            elif seen_point:
                rest += block["text"]
            else:
                prefix += block["text"]
        rest += "".join(b["text"] for m in request["messages"] for b in m["content"])
        size = estimate(prefix)
        if not seen_point or size < self._min_tokens:
            # Below the minimum, caching does nothing and reports no error.
            return Usage(input=size + estimate(rest), output=output_tokens)
        key = hashlib.sha256(prefix.encode()).hexdigest()
        hit = self._expiry.get(key, -1.0) >= now
        self._expiry[key] = now + self._ttl
        return Usage(
            input=estimate(rest),
            cache_read=size if hit else 0,
            cache_write=0 if hit else size,
            output=output_tokens,
        )


class AnswerCache:
    """Reuse the answer when the same question comes back.

    Use it only for documents, never for live metrics. The key holds the audience, so one role
    can't be served another role's answer, and the corpus version, so an edited rule is not
    answered from an old copy. Matching is exact after tidying: a "similar enough" match can
    swap vaccines for dairy.
    """

    def __init__(self, corpus_version: str, ttl_seconds: float = 3600, size: int = 1000) -> None:
        self._version = corpus_version
        self._ttl = ttl_seconds
        self._size = size
        self._items: OrderedDict[tuple[str, frozenset[str], str], tuple[float, Any]] = OrderedDict()

    def _key(self, question: str, audiences: set[str]) -> tuple[str, frozenset[str], str]:
        tidy = " ".join(re.findall(r"\w+", question.lower()))
        return self._version, frozenset(audiences), tidy

    def get(self, question: str, audiences: set[str], now: float) -> Any | None:
        item = self._items.get(self._key(question, audiences))
        return item[1] if item and now - item[0] <= self._ttl else None

    def put(self, question: str, audiences: set[str], value: Any, now: float) -> None:
        self._items[self._key(question, audiences)] = (now, value)
        while len(self._items) > self._size:
            self._items.popitem(last=False)
