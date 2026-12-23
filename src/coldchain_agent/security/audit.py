"""Append-only audit log in which each entry seals the one before it."""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Callable
from typing import Any

AuditSink = Callable[[int, dict[str, Any]], None]


class AuditLog:
    """HMAC-chained log.

    Editing, removing or reordering an entry breaks verification. Cutting entries off the end
    is only visible if the latest seal is also stored elsewhere, so ship `head` to separate
    write-once storage in production.
    """

    def __init__(self, key: bytes, sink: AuditSink | None = None) -> None:
        self._key = key
        self._sink = sink
        self.entries: list[dict[str, Any]] = []

    @property
    def head(self) -> str:
        return str(self.entries[-1]["seal"]) if self.entries else ""

    def _seal(self, previous: str, event: dict[str, Any]) -> str:
        body = json.dumps([previous, event], sort_keys=True, default=str)
        return hmac.new(self._key, body.encode(), hashlib.sha256).hexdigest()

    def record(self, **event: Any) -> None:
        event = json.loads(json.dumps(event, default=str))
        entry = {"event": event, "seal": self._seal(self.head, event)}
        if self._sink:
            # Store first. If that fails the caller gets an error, not an unlogged answer.
            self._sink(len(self.entries), entry)
        self.entries.append(entry)

    def verify(self, expected_head: str | None = None) -> bool:
        previous = ""
        for entry in self.entries:
            if not hmac.compare_digest(entry["seal"], self._seal(previous, entry["event"])):
                return False
            previous = entry["seal"]
        return expected_head is None or hmac.compare_digest(previous, expected_head)
