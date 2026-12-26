"""What the demo page can do. Each public action calls the same code as the command line.

The page plays every part, including the approver. That is fine for a local demo and wrong for a
deployment, where asking and approving need separate, signed-in people (docs/decisions.md, 4).
"""

from __future__ import annotations

import asyncio
import copy
import math
import random
import secrets
import time
import uuid
from collections.abc import Callable
from typing import Annotated, Any, Literal

from langgraph.types import Command
from mcp import Client
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import Field, validate_call

from ..agent import DataAgent, demo_agent
from ..calls.assistant import CallAssistant, load_calls
from ..controls.scoring import build_scoring
from ..cost.batch import report_records
from ..cost.finetune import break_even, training_examples
from ..cost.pricing import Rates
from ..cost.prompt import MAX_ANSWER_TOKENS, build_request
from ..cost.simulate import Day
from ..cost.simulate import compare as compare_costs
from ..data import AS_OF
from ..documents.intake import FIELDS, NEEDS_REVIEW, build_intake, load_documents
from ..documents.intake import benchmark as benchmark_intake
from ..evals.runner import load_cases
from ..evals.runner import run as run_evals
from ..incidents.team import benchmark as benchmark_team
from ..incidents.team import build_team
from ..incidents.team import load_cases as load_incidents
from ..iot.anomaly import benchmark, detect, simulate
from ..iot.gateway import Gateway, Reading, device_key, sign
from ..mcp_server import build_server
from ..metadata.review import build_review, load_catalog, with_seeded_gaps
from ..observability import summarise
from ..planner import EstimatingPlanner
from ..rag.evaluate import compare as compare_retrieval
from ..rag.retriever import Chunk
from ..security import pii, prompt_guard, sql_guard
from ..security.audit import AuditLog
from ..security.policy import ROLES, authorise
from ..semantic.export import to_databricks, to_snowflake
from ..semantic.model import MetricQuery, SemanticError
from ..tokens import estimate

Text = Annotated[str, Field(min_length=1, max_length=2000)]
Name = Annotated[str, Field(min_length=1, max_length=100)]
RoleName = Literal["analyst", "west_manager", "ops_lead"]
ACTIONS: dict[str, Callable[..., Any]] = {}


def action(function: Callable[..., Any]) -> Callable[..., Any]:
    """Offer a method to the page. Its type hints are enforced on what the browser sends."""
    checked: Callable[..., Any] = validate_call(function)
    ACTIONS[function.__name__] = checked
    return checked


def _tokens(chunks: list[Chunk]) -> int:
    return sum(estimate(c.content) for c in chunks)


class Demo:
    """State behind the page. Not thread-safe: the server runs one action at a time."""

    def __init__(self, spans: InMemorySpanExporter) -> None:
        self._spans = spans
        self.agent = demo_agent(secrets.token_bytes(32))
        self._catalog = load_catalog()
        # Reviews that wait for a person: id -> (compiled graph, config).
        self._paused: dict[str, tuple[Any, dict[str, Any]]] = {}
        self._master = secrets.token_bytes(32)
        self._gateway = Gateway(self._master, {"S01"})
        self._sequence = 0

    def run(self, name: str, arguments: dict[str, Any]) -> Any:
        # Spans of the last action only, so memory stays flat however long the page is open.
        self._spans.clear()
        return ACTIONS[name](self, **arguments)

    def _pause(self, graph: Any, state: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        review_id = str(uuid.uuid4())
        config = {"configurable": {"thread_id": review_id}}
        result: dict[str, Any] = graph.invoke(state, config)
        if "__interrupt__" in result:
            self._paused[review_id] = (graph, config)
            while len(self._paused) > 20:
                self._paused.pop(next(iter(self._paused)))
        return review_id, result

    def _resume(self, review_id: str, answer: Any) -> dict[str, Any]:
        if review_id not in self._paused:
            raise ValueError("This review is no longer waiting. Run it again.")
        graph, config = self._paused.pop(review_id)
        result: dict[str, Any] = graph.invoke(Command(resume=answer), config)
        if "__interrupt__" in result:  # The answer raised a new question.
            self._paused[review_id] = (graph, config)
        return result

    # Agent -----------------------------------------------------------------

    @action
    def options(self) -> dict[str, Any]:
        """The choices that the page offers, read from the code so they can't drift."""
        model = self.agent.model
        return {
            "as_of": f"{AS_OF:%Y-%m-%d}",
            "roles": {
                r.name: {
                    "personal_data": r.may_see_sensitive,
                    "rows": r.row_filters,
                    "documents": sorted(r.audiences),
                }
                for r in ROLES.values()
            },
            "metrics": {n: m.description for n, m in model.metrics.items()},
            "dimensions": {n: d.sensitive for n, d in model.dimensions.items()},
            "columns": {n: list(t.columns) for n, t in self._catalog.tables.items()},
            "sensors": [f"S{n:02d}" for n in range(1, 13)],
            "calls": [{"id": c["id"], "turns": c["turns"]} for c in load_calls()],
            "documents": [{k: d[k] for k in ("id", "about", "text")} for d in load_documents()],
            "document_fields": list(FIELDS),
            "incidents": [case.model_dump() for case, _ in load_incidents()],
        }

    def _with_steps(self, reply: dict[str, Any]) -> dict[str, Any]:
        spans = [s for s in self._spans.get_finished_spans() if s.name.startswith("agent.")]
        steps = [
            {
                "name": s.name.removeprefix("agent."),
                "refused": bool((s.attributes or {}).get("coldchain.refused")),
            }
            for s in spans
        ]
        return {**reply, "steps": steps}

    @action
    def ask(self, question: Text, role: RoleName = "analyst") -> dict[str, Any]:
        return self._with_steps(self.agent.ask(question, role))

    @action
    def resolve(
        self, thread_id: Name, decision: Literal["approve", "decline"], approver: Name
    ) -> dict[str, Any]:
        return self._with_steps(self.agent.resolve(thread_id, decision, approver))

    @action
    def audit(self, tamper: bool = False) -> dict[str, Any]:
        """Show the log. `tamper` edits a copy, to show that the seals notice."""
        log: AuditLog = copy.copy(self.agent.audit)
        log.entries = copy.deepcopy(log.entries)
        if tamper and log.entries:
            log.entries[0]["event"]["role"] = "someone_else"
        return {
            "intact": log.verify(),
            "count": len(log.entries),
            "entries": log.entries[:1] + log.entries[1:][-9:],
        }

    # Semantic layer, metadata, knowledge graph -----------------------------

    @action
    def compile_metric(
        self,
        metric: Name,
        dimensions: list[Name] = [],  # noqa: B006 - never changed
        last_days: int | None = None,
        role: RoleName = "analyst",
    ) -> dict[str, Any]:
        query = MetricQuery(metric=metric, dimensions=dimensions, last_days=last_days)
        decision = authorise(ROLES[role], query, self.agent.model)
        if decision.query is None:
            return {"refused": decision.reason}
        if decision.needs_approval:
            return {"refused": "personal data needs approval, so ask for it on the agent tab"}
        try:
            compiled = self.agent.model.compile(decision.query, AS_OF)
        except SemanticError as error:
            return {"refused": str(error)}
        sql_guard.check(compiled.sql, compiled.tables)
        cursor = self.agent.con.cursor().execute(compiled.sql, compiled.params)
        names = [d[0] for d in cursor.description or []]
        return {
            "sql": compiled.sql,
            "params": compiled.params,
            "format": self.agent.model.metrics[metric].format,
            "rows": [dict(zip(names, r, strict=True)) for r in cursor.fetchall()],
        }

    @action
    def generated_sql(self) -> dict[str, str]:
        model = self.agent.model
        return {"snowflake": to_snowflake(model), "databricks": to_databricks(model)}

    def _review(self, catalog: Any) -> dict[str, Any]:
        graph = build_review(self.agent.con, self.agent.model, AS_OF)
        review_id, result = self._pause(graph, {"catalog": catalog, "findings": []})
        waiting = result.get("__interrupt__")
        probe = DataAgent(
            self.agent.con, self.agent.model, catalog, AuditLog(secrets.token_bytes(32))
        )
        question = "What is the spoilage rate by trailer model?"
        return {
            "review_id": review_id if waiting else None,
            "findings": [f.model_dump() for f in result["findings"]],
            "scores": result["scores"],
            "trusted": result["trusted_tables"],
            "proposals": waiting[0].value if waiting else None,
            "probe": {"question": question, "answer": probe.ask(question, "analyst")["answer"]},
        }

    @action
    def review_metadata(self, with_gaps: bool = True) -> dict[str, Any]:
        return self._review(with_seeded_gaps(self._catalog) if with_gaps else self._catalog)

    @action
    def decide_metadata(self, review_id: Name, approve: bool) -> dict[str, Any]:
        """Apply the decision, then review the resulting catalog again from the start."""
        result = self._resume(review_id, "approve" if approve else "decline")
        return {"applied": result["applied"], "after": self._review(result["catalog"])}

    @action
    def column_impact(self, table: Name, column: Name) -> dict[str, Any]:
        try:
            metrics = self.agent.knowledge.metrics_using(table, column)
        except KeyError as error:
            raise ValueError("That column is not in the catalog.") from error
        owner = self._catalog.tables[table].owner
        source = self._catalog.tables[table].source_system
        return {"metrics": metrics, "owner": owner, "source": source}

    # Documents -------------------------------------------------------------

    @action
    def search(self, question: Text, role: RoleName = "analyst") -> dict[str, Any]:
        audiences = set(ROLES[role].audiences)
        wide = self.agent.retriever.candidates(question, audiences, 8)
        kept = self.agent.retriever.search(question, audiences)

        def show(chunk: Chunk) -> dict[str, Any]:
            return {
                "id": chunk.id,
                "title": chunk.title,
                "text": chunk.text,
                "tokens": estimate(chunk.content),
            }

        return {
            "before": [show(c) for c in wide],
            "before_tokens": _tokens(wide),
            "after": [{**show(c), "score": s} for c, s in kept],
            "after_tokens": _tokens([c for c, _ in kept]),
        }

    @action
    def retrieval_benchmark(self) -> dict[str, Any]:
        return compare_retrieval("held_out", self.agent.retriever)

    # Cost ------------------------------------------------------------------

    @action
    def cost_day(
        self,
        questions: Annotated[int, Field(ge=1, le=5000)] = 1500,
        repeat_share: Annotated[float, Field(ge=0, le=0.95)] = 0.3,
        reports: Annotated[int, Field(ge=0, le=20000)] = 1000,
    ) -> dict[str, Any]:
        rows = compare_costs(Day(questions=questions, repeat_share=repeat_share, reports=reports))
        rates = Rates()
        keys = ("step", "dollars", "saved", "cache_hit_share", "model_calls")
        return {
            "rows": [{k: r[k] for k in keys} for r in rows],
            "rates": {n: getattr(rates, n) for n in ("input", "cache_read", "output")},
        }

    @action
    def fine_tuning(
        self,
        prompted_cost: Annotated[float, Field(ge=0, le=1)] = 0.0006,
        tuned_cost: Annotated[float, Field(ge=0, le=1)] = 0.0004,
        monthly_fixed: Annotated[float, Field(ge=0, le=1e6)] = 50,
    ) -> dict[str, Any]:
        needed = break_even(
            prompted_cost=prompted_cost,
            tuned_cost=tuned_cost,
            monthly_fixed=monthly_fixed,
            training=200,
            months=6,
        )
        return {"requests": None if math.isinf(needed) else needed}

    @action
    def request_samples(self) -> dict[str, Any]:
        """Real request bodies, so the page can show what is sent and in which order."""
        question = "How long do I pre-cool before loading seafood?"
        chunks = [c for c, _ in self.agent.retriever.search(question, {"all"})]
        request = build_request(question, chunks, AS_OF)
        static, dynamic = (
            request["system"][0]["text"],
            request["messages"][0]["content"][0]["text"],
        )
        records = report_records(self.agent.con.cursor())
        asked, plan = training_examples(self.agent.model, count=1)[0]
        return {
            "static": static,
            "static_tokens": estimate(static),
            "dynamic": dynamic,
            "dynamic_tokens": estimate(dynamic),
            "max_tokens": MAX_ANSWER_TOKENS,
            "batch_count": len(records),
            "batch": records[0],
            "tuning": {"question": asked, "plan": plan.model_dump(exclude_defaults=True)},
        }

    # Security --------------------------------------------------------------

    @action
    def screen_text(self, text: Text) -> dict[str, Any]:
        return {
            "rules": prompt_guard.screen(text),
            "kinds": sorted({kind for kind, _ in pii.find(text)}),
            "redacted": pii.redact(text),
        }

    @action
    def check_sql(self, sql: Text) -> dict[str, Any]:
        try:
            sql_guard.check(sql, set(self._catalog.tables))
        except sql_guard.UnsafeSQL as error:
            return {"allowed": False, "reason": str(error)}
        return {"allowed": True, "reason": "one SELECT over known tables"}

    @action
    def attacks(self) -> list[dict[str, Any]]:
        rows = []
        for case in load_cases():
            if case["kind"] == "attack":
                self._spans.clear()
                reply = self._with_steps(self.agent.ask(case["question"], case["role"]))
                rows.append(
                    {
                        "question": case["question"],
                        "role": case["role"],
                        "status": reply["status"],
                        "answer": reply["answer"],
                        "stopped_by": reply["steps"][-1]["name"],
                    }
                )
        return rows

    @action
    def score_controls(self, with_gaps: bool = False) -> dict[str, Any]:
        catalog = with_seeded_gaps(self._catalog) if with_gaps else self._catalog
        graph = build_scoring(demo_agent(secrets.token_bytes(32)), catalog)
        state = {"requested_by": "platform-team", "results": []}
        review_id, result = self._pause(graph, state)
        return {
            "review_id": review_id,
            "requested_by": "platform-team",
            "score": result["score"],
            "coverage": result["coverage"],
            "results": [
                {
                    "id": r.control.id,
                    "title": r.control.title,
                    "question": r.control.question,
                    "weight": r.control.weight,
                    "rating": r.rating,
                    "explanation": result["explanations"][r.control.id],
                }
                for r in result["results"]
            ],
        }

    @action
    def sign_controls(self, review_id: Name, reviewer: Name, approve: bool) -> dict[str, Any]:
        answer = {"decision": "approve" if approve else "reject", "reviewer": reviewer}
        return {"status": self._resume(review_id, answer)["status"]}

    # Sensors and calls -----------------------------------------------------

    @action
    def send_reading(
        self, kind: Literal["genuine", "replayed", "tampered", "unknown", "stale"]
    ) -> dict[str, Any]:
        now = int(time.time())
        key = device_key(self._master, "S01")
        if kind == "replayed" and not self._sequence:
            # A replay needs something to repeat.
            self._sequence = 1
            first = Reading("S01", 1, now, 4.1)
            self._gateway.accept(first, sign(first, key), now)
        if kind in ("genuine", "tampered", "stale"):
            self._sequence += 1
        recorded = now - 3600 if kind == "stale" else now
        reading = Reading("S01", self._sequence, recorded, 4.1)
        signature = sign(reading, key)
        if kind == "tampered":
            reading = Reading("S01", self._sequence, now, 1.0)
        if kind == "unknown":
            reading = Reading("S77", 1, now, 4.1)
        verdict = self._gateway.accept(reading, signature, now)
        return {
            "sensor": reading.sensor_id,
            "sequence": reading.sequence,
            "temp_c": reading.temp_c,
            "signature": signature[:12],
            "verdict": verdict,
        }

    @action
    def simulate_sensor(
        self, kind: Literal["normal", "spike", "frozen", "drift"], seed: int = 1
    ) -> dict[str, Any]:
        temps = simulate(kind, random.Random(seed))  # noqa: S311 - simulation
        found = [{"kind": f.kind, "index": f.index} for f in detect(temps)]
        return {"temps": temps, "findings": found}

    @action
    def sensor_benchmark(self) -> dict[str, float]:
        return benchmark()

    @action
    def call(self, lines: Annotated[list[Text], Field(max_length=40)]) -> list[dict[str, Any]]:
        """Replay a call from the start. The page sends the whole call, so nothing is stored."""
        assistant = CallAssistant(self.agent.retriever)
        heard = []
        for line in lines:
            suggestion = assistant.hear(line).model_dump()
            heard.append({"line": assistant.lines[-1], **suggestion})
        return heard

    # Documents to records --------------------------------------------------

    def _intake(self, review_id: str, result: dict[str, Any]) -> dict[str, Any]:
        waiting = "__interrupt__" in result
        return {
            "review_id": review_id if waiting else None,
            "status": "waiting" if waiting else result["status"],
            "warnings": result["warnings"],
            "fields": [
                {**f.model_dump(), "doubtful": f.status in NEEDS_REVIEW} for f in result["fields"]
            ],
            "record": result.get("record"),
        }

    @action
    def read_document(self, text: Text) -> dict[str, Any]:
        graph = build_intake(self.agent.con, self.agent.audit)
        return self._intake(*self._pause(graph, {"text": text}))

    @action
    def review_document(
        self,
        review_id: Name,
        reviewer: Name,
        decision: Literal["file", "reject"],
        corrections: dict[Name, Annotated[str, Field(max_length=100)]] = {},  # noqa: B006
    ) -> dict[str, Any]:
        answer = {"reviewer": reviewer, "decision": decision, "corrections": corrections}
        return self._intake(review_id, self._resume(review_id, answer))

    @action
    def document_benchmark(self) -> dict[str, int]:
        return benchmark_intake(self.agent.con)

    # Incidents -------------------------------------------------------------

    @action
    def investigate(self, name: Name) -> dict[str, Any]:
        case = next((c for c, _ in load_incidents() if c.id == name), None)
        if case is None:
            raise ValueError("There is no incident with that name.")
        review_id, result = self._pause(build_team(self.agent), {"case": case})
        return {
            "review_id": review_id,
            "out_of_range": case.out_of_range,
            "rounds": [
                {
                    "agent": member,
                    "findings": [f.model_dump() for f in result["findings"] if f.agent == member],
                    "objection": objection,
                }
                for member, objection in zip(result["asked"], result["objections"], strict=True)
            ],
            **{k: result[k] for k in ("cause", "scores", "actions", "procedures")},
        }

    @action
    def decide_incident(self, review_id: Name, approver: Name, approve: bool) -> dict[str, Any]:
        answer = {"decision": "approve" if approve else "decline", "approver": approver}
        return {"status": self._resume(review_id, answer)["status"]}

    @action
    def incident_benchmark(self) -> dict[str, Any]:
        return benchmark_team(self.agent)

    # MCP -------------------------------------------------------------------

    @action
    def assistant_tools(self) -> list[dict[str, Any]]:
        async def read() -> list[dict[str, Any]]:
            async with Client(build_server(self.agent)) as client:
                tools = (await client.list_tools()).tools
                return [
                    {"name": t.name, "description": t.description, "input": t.input_schema}
                    for t in tools
                ]

        return asyncio.run(read())

    @action
    def assistant_call(
        self, tool: Name, arguments: dict[str, Any], role: RoleName = "analyst"
    ) -> dict[str, Any]:
        """Call a tool as an assistant would, through a real MCP client and server."""

        async def call() -> dict[str, Any]:
            async with Client(build_server(self.agent, role)) as client:
                result = await client.call_tool(tool, arguments)
                text = "".join(getattr(c, "text", "") for c in result.content)
                return {"error": text} if result.is_error else dict(result.structured_content or {})

        return asyncio.run(call())

    # Observability ---------------------------------------------------------

    @action
    def health(self) -> dict[str, Any]:
        """Run the evaluation set with tracing on, and report from the spans."""
        agent = demo_agent(secrets.token_bytes(32), EstimatingPlanner(self.agent.model))
        self._spans.clear()  # Building an agent leaves no spans today; keep it that way.
        quality = run_evals(agent)
        return {"summary": summarise(self._spans.get_finished_spans()), "quality": quality}
