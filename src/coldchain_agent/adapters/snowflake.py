"""Ask Snowflake Cortex Analyst, then check the SQL it wrote before anyone runs it."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any

from ..security import sql_guard


@dataclass(frozen=True)
class AnalystReply:
    text: str = ""
    sql: str | None = None
    suggestions: list[str] = field(default_factory=list)


class CortexAnalyst:
    """Client for POST /api/v2/cortex/analyst/message.

    `session` is a requests.Session, or anything with the same `post` method.
    """

    def __init__(
        self,
        session: Any,
        account_url: str,
        token: str,
        semantic_view: str,
        allowed_tables: Collection[str],
        token_type: str = "OAUTH",  # noqa: S107 - a token type, not a secret
    ) -> None:
        if not account_url.startswith("https://"):
            raise ValueError("account_url must use https")
        self._session = session
        self._url = account_url.rstrip("/") + "/api/v2/cortex/analyst/message"
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "X-Snowflake-Authorization-Token-Type": token_type,
        }
        self._semantic_view = semantic_view
        self._allowed = allowed_tables

    def ask(self, question: str) -> AnalystReply:
        response = self._session.post(
            self._url,
            headers=self._headers,
            json={
                "messages": [{"role": "user", "content": [{"type": "text", "text": question}]}],
                "semantic_view": self._semantic_view,
            },
            timeout=60,
        )
        response.raise_for_status()
        text, sql, suggestions = "", None, []
        for item in response.json()["message"]["content"]:
            if item["type"] == "text":
                text += item["text"]
            elif item["type"] == "sql":
                sql = item["statement"]
                sql_guard.check(sql, self._allowed, dialect="snowflake")
            elif item["type"].startswith("suggestion"):
                suggestions = item["suggestions"]
        return AnalystReply(text, sql, suggestions)
