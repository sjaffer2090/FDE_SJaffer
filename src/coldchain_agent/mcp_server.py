"""Offer the governed data to AI assistants over the Model Context Protocol (MCP).

An assistant such as Claude or VS Code can call these tools, but it gets no new powers. Each call
runs through the same agent as everyone else: screening, access rules, approval and audit log.

  * The role is fixed when the server starts, so an assistant can't promote itself.
  * No tool can approve anything. A query on personal data stops and says that a person must act.
  * Every tool only reads.
"""

from __future__ import annotations

import threading
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import ValidationError

from .agent import DataAgent
from .planner import Plan
from .security.policy import ROLES
from .semantic.model import MetricQuery

INSTRUCTIONS = (
    "Governed data on a fictional cold chain company. Call list_metrics first, then query_metric. "
    "Quote figures exactly as returned. If a call is refused, tell the user why and do not retry "
    "it in other words."
)
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)


def build_server(agent: DataAgent, role: str = "analyst") -> MCPServer:
    allowed = ROLES[role]
    server = MCPServer("coldchain", instructions=INSTRUCTIONS, log_level="WARNING")
    lock = threading.Lock()  # Tools may run in parallel, and the audit log is a chain.

    def ask(question: str, plan: Plan) -> dict[str, Any]:
        with lock:
            reply = agent.ask(question, role, plan)
        if reply["status"] == "needs_approval":
            return {
                "status": "needs_approval",
                "answer": "This needs approval by a person, which can't be given here.",
            }
        return {k: reply[k] for k in ("status", "answer", "rows", "evidence") if k in reply}

    @server.tool(annotations=READ_ONLY)
    def list_metrics() -> dict[str, Any]:
        """List the metrics, and the dimensions that they can be broken down or filtered by."""
        model = agent.model
        return {
            "metrics": {n: m.description for n, m in model.metrics.items()},
            "dimensions": {
                n: {"description": d.description, "values": d.values}
                for n, d in model.dimensions.items()
                if allowed.may_see_sensitive or not d.sensitive
            },
            "data_until": f"{agent.as_of:%Y-%m-%d}",
        }

    @server.tool(annotations=READ_ONLY)
    def query_metric(
        metric: str,
        dimensions: list[str] | None = None,
        filters: dict[str, str] | None = None,
        last_days: int | None = None,
    ) -> dict[str, Any]:
        """Get one metric, optionally by up to three dimensions. Names come from list_metrics."""
        try:
            query = MetricQuery(
                metric=metric,
                dimensions=dimensions or [],
                filters=filters or {},
                last_days=last_days,
            )
        except ValidationError as error:
            first = error.errors()[0]
            raise ToolError(f"{first['loc'][0]}: {first['msg']}") from error
        return ask(
            f"{metric} by {', '.join(query.dimensions) or 'total'}", Plan(metric_query=query)
        )

    @server.tool(annotations=READ_ONLY)
    def trace_sensor(sensor_id: str) -> dict[str, Any]:
        """List the shipments, products and carriers that a sensor (such as S10) touched."""
        return ask(f"Impact of sensor {sensor_id}", Plan(sensor_id=sensor_id.strip().upper()))

    @server.tool(annotations=READ_ONLY)
    def search_procedures(question: str) -> dict[str, Any]:
        """Find the handling rules that answer a question, with the id of each passage."""
        return ask(question, Plan(search_documents=True))

    return server
