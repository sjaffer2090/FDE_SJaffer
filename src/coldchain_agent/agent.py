"""The data agent: screen, plan, authorise, approve, execute, answer.

Each step is a LangGraph node, so a run can pause for a person and every decision is logged.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from itertools import pairwise
from typing import Any, Literal, Protocol, TypedDict

import duckdb
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from .cost.prompt import AnswerRejected, ShortAnswer
from .data import AS_OF, build_database
from .knowledge_graph import KnowledgeGraph
from .metadata.review import Catalog, load_catalog, trusted_tables
from .observability import traced, tracer
from .planner import Plan, Planner, RulePlanner
from .rag.retriever import Chunk, Retriever, load_corpus
from .security import prompt_guard, sql_guard
from .security.audit import AuditLog, AuditSink
from .security.pii import redact
from .security.policy import ROLES, authorise
from .semantic.model import MetricQuery, SemanticError, SemanticModel, load_model

Status = Literal["answered", "refused", "needs_approval"]


class Answerer(Protocol):
    def answer(self, question: str, chunks: Sequence[Chunk], now: datetime) -> ShortAnswer: ...


class AgentState(TypedDict, total=False):
    question: str
    role: str
    query: dict[str, Any] | None
    sensor_id: str | None
    search_documents: bool
    needs_approval: bool
    status: Status
    answer: str
    rows: list[dict[str, Any]]
    evidence: dict[str, Any]


class DataAgent:
    def __init__(
        self,
        con: duckdb.DuckDBPyConnection,
        model: SemanticModel,
        catalog: Catalog,
        audit: AuditLog,
        planner: Planner | None = None,
        as_of: datetime = AS_OF,
        retriever: Retriever | None = None,
        answerer: Answerer | None = None,
    ) -> None:
        self.con = con
        self.model = model
        self.audit = audit
        self.planner = planner or RulePlanner(model)
        self.as_of = as_of
        self.retriever = retriever or Retriever(load_corpus())
        self.answerer = answerer
        self.trusted = trusted_tables(con, model, catalog, as_of)
        self.knowledge = KnowledgeGraph.build(con, model, catalog)
        self.graph = self._build()

    # Nodes -----------------------------------------------------------------

    def _refuse(self, reason: str) -> AgentState:
        return {"status": "refused", "answer": f"I can't answer that: {reason}."}

    def _screen(self, state: AgentState) -> AgentState:
        if len(state["question"]) > 1000:
            return self._refuse("the question is longer than 1,000 characters")
        if rules := prompt_guard.screen(state["question"]):
            return self._refuse(f"the request tripped a safety rule ({', '.join(rules)})")
        return {}

    def _plan(self, state: AgentState) -> AgentState:
        if any(state.get(k) for k in ("query", "sensor_id", "search_documents")):
            return {}  # The caller sent a finished plan. It is authorised like any other.
        plan = self.planner.plan(state["question"])
        if plan.metric_query:
            return {"query": plan.metric_query.model_dump()}
        if plan.sensor_id:
            return {"sensor_id": plan.sensor_id}
        if plan.search_documents:
            return {"search_documents": True}
        return self._refuse(plan.reason or "no governed metric covers it")

    def _authorise(self, state: AgentState) -> AgentState:
        role = ROLES.get(state["role"])
        if role is None:
            return self._refuse("your role is not recognised")
        if state.get("search_documents"):
            return {}
        if state.get("sensor_id"):
            if role.row_filters:
                return self._refuse(f"role '{role.name}' can't trace sensors across regions")
            return {}
        query = MetricQuery.model_validate(state["query"])
        decision = authorise(role, query, self.model)
        if not decision.allowed or decision.query is None:
            return self._refuse(decision.reason)
        return {"query": decision.query.model_dump(), "needs_approval": decision.needs_approval}

    def _approve(self, state: AgentState) -> AgentState:
        if not state.get("needs_approval"):
            return {}
        answer = interrupt({"reason": "This query returns personal data.", "query": state["query"]})
        approved = isinstance(answer, dict) and answer.get("decision") == "approve"
        approver = answer.get("approver") if isinstance(answer, dict) else None
        self.audit.record(step="approval", approved=approved, approver=approver)
        return {} if approved and approver else self._refuse("the approver declined")

    def _execute(self, state: AgentState) -> AgentState:
        if sensor_id := state.get("sensor_id"):
            return self._trace_sensor(sensor_id)
        if state.get("search_documents"):
            return self._read_documents(state["question"], state["role"])
        query = MetricQuery.model_validate(state["query"])
        try:
            compiled = self.model.compile(query, self.as_of)
            sql_guard.check(compiled.sql, compiled.tables)
        except (SemanticError, sql_guard.UnsafeSQL) as error:
            return self._refuse(str(error))
        if untrusted := sorted(set(compiled.tables) - self.trusted):
            return self._refuse(f"metadata review is blocking {', '.join(untrusted)}")

        cursor = self.con.cursor().execute(compiled.sql, compiled.params)
        names = [d[0] for d in cursor.description or []]
        rows = [dict(zip(names, r, strict=True)) for r in cursor.fetchall()]
        return {
            "status": "answered",
            "rows": rows,
            "answer": self._describe(query, rows),
            "evidence": {
                "definition": self.model.metrics[query.metric].description,
                "sql": compiled.sql,
                "params": compiled.params,
                "lineage": self.knowledge.lineage(query.metric),
            },
        }

    def _read_documents(self, question: str, role: str) -> AgentState:
        found = self.retriever.search(question, set(ROLES[role].audiences))
        if not found:
            return self._refuse("no governed metric or document covers it")
        chunks = [c for c, _ in found]
        if self.answerer is None:
            # Without a model, quote the passages rather than pretend to summarise them.
            text, sources = " / ".join(c.text for c in chunks), [c.id for c in chunks]
        else:
            try:
                reply = self.answerer.answer(question, chunks, self.as_of)
            except AnswerRejected as error:
                return self._refuse(str(error))
            if not reply.found:
                return self._refuse("the documents do not say")
            text, sources = reply.answer, reply.sources
        return {
            "status": "answered",
            "answer": f"{text} [{', '.join(sources)}]",
            "evidence": {"sources": sources, "passages_read": [c.id for c in chunks]},
        }

    def _trace_sensor(self, sensor_id: str) -> AgentState:
        if not {"carriers", "trailers", "shipments"} <= self.trusted:
            return self._refuse("metadata review is blocking a table this needs")
        try:
            impact = self.knowledge.sensor_impact(sensor_id)
        except KeyError:
            return self._refuse(f"sensor {sensor_id} is not in the fleet")
        # Notes are typed by outsiders. Withhold any that read like instructions.
        withheld = [s for s, note in impact["notes"].items() if prompt_guard.screen(note)]
        impact["notes"] = {
            s: redact(note) for s, note in impact["notes"].items() if s not in withheld
        }
        text = (
            f"Sensor {sensor_id} was on {len(impact['shipments'])} shipments for "
            f"{', '.join(impact['carriers'])}, carrying {', '.join(impact['products'])}."
        )
        if withheld:
            text += f" {len(withheld)} shipment note withheld as possible prompt injection."
        return {
            "status": "answered",
            "answer": text,
            "rows": [impact],
            "evidence": {"source": "knowledge graph", "withheld_notes": withheld},
        }

    def _describe(self, query: MetricQuery, rows: list[dict[str, Any]]) -> str:
        """Word the answer in code, so every number comes from a returned row."""
        metric = self.model.metrics[query.metric]

        def show(value: Any) -> str:
            if value is None:
                return "no data"
            if metric.format == "percent":
                return f"{value:.1%}"
            return f"{value:,.2f}" if isinstance(value, float) else f"{value:,}"

        label = query.metric.replace("_", " ")
        scope = "".join(f", {k} = {v}" for k, v in query.filters.items())
        if query.last_days:
            scope += f", last {query.last_days} days to {self.as_of:%Y-%m-%d}"
        if not rows:
            return f"No data for {label}{scope}."
        if not query.dimensions:
            return f"{label}{scope}: {show(rows[0][query.metric])}."
        parts = [
            f"{' / '.join(str(r[d]) for d in query.dimensions)} {show(r[query.metric])}"
            for r in rows
        ]
        return f"{label} by {', '.join(query.dimensions)}{scope}: {'; '.join(parts)}."

    # Wiring ----------------------------------------------------------------

    def _build(self) -> Any:
        graph: Any = StateGraph(AgentState)
        steps = [
            ("screen", self._screen),
            ("plan", self._plan),
            ("authorise", self._authorise),
            ("approve", self._approve),
            ("execute", self._execute),
        ]
        for name, node in steps:
            graph.add_node(name, traced(name, node))
        graph.add_edge(START, "screen")
        for (name, _), (following, _) in pairwise(steps):
            graph.add_conditional_edges(
                name,
                lambda s, nxt=following: END if s.get("status") == "refused" else nxt,
                [following, END],
            )
        graph.add_edge("execute", END)
        return graph.compile(checkpointer=InMemorySaver())

    def _finish(self, result: dict[str, Any], thread_id: str) -> dict[str, Any]:
        if "__interrupt__" in result:
            request = result["__interrupt__"][0].value
            output = {"status": "needs_approval", "answer": request["reason"], "request": request}
        else:
            keys = ("status", "answer", "rows", "evidence")
            output = {k: result[k] for k in keys if k in result}
        self.audit.record(
            step="result",
            thread_id=thread_id,
            role=result.get("role"),
            question=redact(result.get("question", "")),
            query=result.get("query"),
            status=output["status"],
        )
        return {**output, "thread_id": thread_id}

    def ask(self, question: str, role: str, plan: Plan | None = None) -> dict[str, Any]:
        """Answer a question. Another program may send its own typed plan and skip the planner."""
        thread_id = str(uuid.uuid4())
        state: AgentState = {"question": question, "role": role}
        if plan and plan.metric_query:
            state["query"] = plan.metric_query.model_dump()
        elif plan and plan.sensor_id:
            state["sensor_id"] = plan.sensor_id
        elif plan:
            state["search_documents"] = plan.search_documents
        config = {"configurable": {"thread_id": thread_id}}
        with tracer().start_as_current_span("invoke_agent") as span:
            result = self.graph.invoke(state, config)
            reply = self._finish(result, thread_id)
            span.set_attributes(
                {
                    "gen_ai.operation.name": "invoke_agent",
                    "gen_ai.agent.name": "coldchain",
                    "coldchain.role": role,
                    "coldchain.status": reply["status"],
                }
            )
        return reply

    def resolve(self, thread_id: str, decision: str, approver: str) -> dict[str, Any]:
        """Resume a paused run. The caller must have authenticated the approver."""
        config = {"configurable": {"thread_id": thread_id}}
        if not self.graph.get_state(config).next:
            raise ValueError("no run is waiting for approval under this id")
        command: Command[Any] = Command(resume={"decision": decision, "approver": approver})
        return self._finish(self.graph.invoke(command, config), thread_id)


def demo_agent(
    audit_key: bytes, planner: Planner | None = None, sink: AuditSink | None = None
) -> DataAgent:
    """An agent over the synthetic warehouse."""
    audit = AuditLog(audit_key, sink)
    return DataAgent(build_database(), load_model(), load_catalog(), audit, planner)
