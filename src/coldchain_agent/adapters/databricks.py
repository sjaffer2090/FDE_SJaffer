"""Ask a Databricks Genie space through the Conversation API.

Genie runs its own SQL, so checking the statement here would be too late to matter. Access is
enforced by Unity Catalog (grants, row filters, column masks) on the identity that calls Genie.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any


@dataclass(frozen=True)
class GenieReply:
    text: str = ""
    sql: str | None = None
    rows: list[dict[str, Any]] = field(default_factory=list)


class GenieSpace:
    """`workspace` is a databricks.sdk.WorkspaceClient, best created on behalf of the user."""

    def __init__(self, workspace: Any, space_id: str) -> None:
        self._genie = workspace.genie
        self._space_id = space_id

    def ask(self, question: str) -> GenieReply:
        message = self._genie.start_conversation_and_wait(
            self._space_id, question, timeout=timedelta(minutes=2)
        )
        text, sql, rows = [], None, []
        for attachment in message.attachments or []:
            if attachment.text and attachment.text.content:
                text.append(attachment.text.content)
            if attachment.query:
                sql = attachment.query.query
                result = self._genie.get_message_attachment_query_result(
                    self._space_id,
                    message.conversation_id,
                    message.message_id,
                    attachment.attachment_id,
                )
                rows = self._rows(result.statement_response)
        return GenieReply("\n".join(text), sql, rows)

    @staticmethod
    def _rows(response: Any) -> list[dict[str, Any]]:
        if not (response and response.result and response.result.data_array):
            return []
        names = [c.name for c in response.manifest.schema.columns]
        return [dict(zip(names, row, strict=True)) for row in response.result.data_array]
