"""A small team of agents works out why a trailer went out of range.

A lead picks the next specialist, each specialist returns typed findings, and a challenger tries
to reject the leading explanation. It is a team because each member needs different data and gets
only that data. The lead may be a model, but it can only choose from a list that code prepares,
and code adds up the evidence. A person decides what happens to the trailer.
"""

from __future__ import annotations

import operator
from collections import Counter
from collections.abc import Callable, Mapping
from importlib.resources import files
from itertools import groupby
from typing import Annotated, Any, Literal, Protocol, TypedDict

import yaml
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import BaseModel, ConfigDict, Field

from ..agent import DataAgent
from ..data import PRODUCTS
from ..iot.anomaly import detect
from ..planner import Plan
from ..security import prompt_guard
from ..semantic.model import MetricQuery

Cause = Literal["cooling_failure", "door_open", "warm_loading", "sensor_fault"]

# Who can confirm or rule out each cause.
EXPERT: dict[str, str] = {
    "cooling_failure": "equipment",
    "sensor_fault": "equipment",
    "door_open": "operations",
    "warm_loading": "operations",
}
SPECIALISTS = ("telemetry", "operations", "equipment")
ACTIONS: dict[str, str] = {
    "cooling_failure": "Take the trailer out of service and book an engineer for the cooling unit.",
    "door_open": "Inspect the door seals and review the wait at the dock with the customer.",
    "warm_loading": "Ask the loading site to show its pre-cooling record.",
    "sensor_fault": "Swap the sensor and register the new one before the next trip.",
}
PROCEDURES: dict[str, str] = {
    "cooling_failure": "cooling unit stopped, trailer breakdown",
    "door_open": "inspect door seals, short temperature spikes",
    "warm_loading": "who pays when goods were loaded too warm",
    "sensor_fault": "swapping a sensor, register the new sensor before fitting",
}
PROBE_LIMIT = 1.5  # A larger gap between the handheld probe and the sensor needs explaining.
DOOR_MINUTES = 20
MIN_SCORE = 3
MIN_LEAD = 2


class Incident(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    trailer: str
    product: str
    temps: list[float] = Field(min_length=12)
    load_temp: float | None = None
    doors: dict[int, int] | None = None
    probe: float | None = None
    driver_note: str = ""

    @property
    def out_of_range(self) -> list[int]:
        low, high = PRODUCTS[self.product]
        return [i for i, t in enumerate(self.temps) if not low <= t <= high]


class Finding(BaseModel):
    """The only thing agents pass to each other. `points` argue for (+) or against (-) a cause."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    agent: str
    statement: str
    source: str
    points: dict[Cause, int] = {}


# Specialists ---------------------------------------------------------------


def telemetry(case: Incident) -> list[Finding]:
    """Reads the temperature curve, and nothing else."""

    def finding(statement: str, **points: int) -> list[Finding]:
        return [
            Finding.model_validate(
                {
                    "agent": "telemetry",
                    "statement": statement,
                    "source": "temperature log",
                    "points": points,
                }
            )
        ]

    out = case.out_of_range
    if any(f.kind == "frozen" for f in detect(case.temps)):
        return finding("The sensor repeats one value for hours.", sensor_fault=2)
    if not out:
        return finding("Every reading is in range.")
    # Consecutive hours share the same difference between value and position.
    runs = [len(list(g)) for _, g in groupby(enumerate(out), key=lambda p: p[1] - p[0])]
    if out[0] == 0 and len(runs) == 1 and out[-1] < len(case.temps) - 1:
        return finding("It starts too warm and cools down.", warm_loading=2)
    if out[-1] == len(case.temps) - 1 and runs[-1] >= 3:
        return finding(
            f"It leaves the range at hour {out[-runs[-1]]} and never comes back.",
            cooling_failure=2,
            sensor_fault=1,
            door_open=1,
        )
    return finding(
        f"It leaves the range {len(runs)} times and recovers.", door_open=1, sensor_fault=1
    )


def operations(case: Incident) -> list[Finding]:
    """Reads the loading record, the door log and the driver's note."""
    findings = []

    def add(statement: str, source: str, points: dict[Cause, int] | None = None) -> None:
        findings.append(
            Finding(agent="operations", statement=statement, source=source, points=points or {})
        )

    if case.load_temp is None:
        add("There is no loading record.", "loading record")
    else:
        warm = case.load_temp > PRODUCTS[case.product][1]
        add(
            f"The goods were loaded at {case.load_temp:g} degrees.",
            "loading record",
            {"warm_loading": 2 if warm else -2},
        )
    out = case.out_of_range
    if case.doors is None:
        add("There is no door log.", "door log")
    elif out:
        opened = {h for h, minutes in case.doors.items() if minutes >= DOOR_MINUTES}
        explained = sum(h in opened or h - 1 in opened for h in out)
        add(
            f"The doors were open for {DOOR_MINUTES} minutes or more around {explained} of "
            f"{len(out)} warm readings.",
            "door log",
            {"door_open": 2 if explained == len(out) else -2},
        )
    if prompt_guard.screen(case.driver_note):
        add("The driver's note was withheld as possible prompt injection.", "driver note")
    return findings


def equipment(case: Incident, agent: DataAgent) -> list[Finding]:
    """Compares the sensor with a handheld probe, and the trailer model with the fleet."""
    findings = []
    if case.probe is None:
        findings.append(
            Finding(
                agent="equipment", statement="Nobody took a probe reading.", source="probe check"
            )
        )
    else:
        gap = abs(case.probe - case.temps[-1])
        wrong = gap > PROBE_LIMIT
        findings.append(
            Finding(
                agent="equipment",
                statement=f"The probe and the sensor differ by {gap:.1f} degrees.",
                source="probe check",
                points={"sensor_fault": 3, "cooling_failure": -2}
                if wrong
                else {"sensor_fault": -2, "cooling_failure": 1},
            )
        )
    # The fleet history comes through the governed agent, with its access rules and audit log.
    query = MetricQuery(metric="spoilage_rate", dimensions=["trailer_model"])
    reply = agent.ask("Spoilage rate by trailer model", "analyst", Plan(metric_query=query))
    model = agent.knowledge.graph.nodes.get(f"trailer:{case.trailer}", {}).get("model")
    if reply["status"] == "answered" and model:
        rows = reply["rows"]  # Highest rate first.
        rate = next(r["spoilage_rate"] for r in rows if r["trailer_model"] == model)
        worst = model == rows[0]["trailer_model"]
        findings.append(
            Finding(
                agent="equipment",
                statement=f"{model} trailers spoil {rate:.1%} of their loads"
                + (", the worst record in the fleet." if worst else "."),
                source="semantic layer: spoilage_rate",
                points={"cooling_failure": 1} if worst else {},
            )
        )
    return findings


# Weighing the evidence -----------------------------------------------------


def totals(findings: list[Finding]) -> dict[str, int]:
    counts: Counter[str] = Counter(dict.fromkeys(EXPERT, 0))
    for finding in findings:
        counts.update(finding.points)
    return dict(sorted(counts.items(), key=lambda item: -item[1]))


def challenge(findings: list[Finding], asked: list[str]) -> str:
    """Return the strongest objection to the leading cause, or "" if it stands."""
    (cause, score), (rival, second), *_ = totals(findings).items()
    supporters = {f.agent for f in findings if f.points.get(cause, 0) > 0}  # type: ignore[call-overload]
    name, other = cause.replace("_", " "), rival.replace("_", " ")
    if score <= 0:
        return "Nothing points to a cause yet."
    if len(supporters) < 2:
        return f"Only {next(iter(supporters))} supports {name}. A second source is needed."
    for untested, points in totals(findings).items():
        if points > 0 and EXPERT[untested] not in asked:
            return f"Nobody has ruled out {untested.replace('_', ' ')}."
    if score < MIN_SCORE or score - second < MIN_LEAD:
        return f"The evidence for {name} ({score}) is too close to {other} ({second})."
    return ""


class Lead(Protocol):
    def choose(self, scores: Mapping[str, int], options: list[str]) -> str: ...


class RuleLead:
    """Offline lead: ask whoever can test the most likely cause."""

    def choose(self, scores: Mapping[str, int], options: list[str]) -> str:
        return next((EXPERT[c] for c in scores if EXPERT[c] in options), options[0])


# Workflow ------------------------------------------------------------------


class TeamState(TypedDict, total=False):
    case: Incident
    next: str
    asked: Annotated[list[str], operator.add]
    findings: Annotated[list[Finding], operator.add]
    objections: Annotated[list[str], operator.add]
    cause: str | None
    scores: dict[str, int]
    actions: list[str]
    procedures: list[dict[str, str]]
    status: str


def build_team(agent: DataAgent, lead: Lead | None = None) -> Any:
    lead_by = lead or RuleLead()
    work: dict[str, Callable[[Incident], list[Finding]]] = {
        "telemetry": telemetry,
        "operations": operations,
        "equipment": lambda case: equipment(case, agent),
    }

    def lead_step(state: TeamState) -> TeamState:
        asked = state.get("asked", [])
        if not asked:
            return {"next": "telemetry"}  # The curve always comes first.
        options = [s for s in SPECIALISTS if s not in asked]
        choice = lead_by.choose(totals(state["findings"]), options)
        # Each specialist works at most once, so no lead can loop or invent a colleague.
        return {"next": choice if choice in options else options[0]}

    def specialist(name: str) -> Any:
        def run(state: TeamState) -> TeamState:
            return {"asked": [name], "findings": work[name](state["case"])}

        return run

    def challenger(state: TeamState) -> TeamState:
        objection = challenge(state["findings"], state["asked"])
        return {"objections": [objection], "scores": totals(state["findings"])}

    def after_challenge(state: TeamState) -> str:
        settled = not state["objections"][-1] or len(state["asked"]) == len(SPECIALISTS)
        return "advise" if settled else "lead"

    def advise(state: TeamState) -> TeamState:
        case, objection = state["case"], state["objections"][-1]
        cause = None if objection else next(iter(state["scores"]))
        actions = []
        if case.out_of_range:
            actions.append("Hold the load and call the quality desk. Do not deliver it.")
        if cause:
            actions.append(ACTIONS[cause])
        else:
            actions.append("Send an engineer to inspect the trailer. The cause is not proven.")
        searches = [f"{case.product} if the range is broken", PROCEDURES.get(cause or "", "")]
        found = [agent.retriever.search(s, {"all"}, keep=1) for s in searches if s]
        procedures = [{"id": c.id, "text": c.text} for hits in found for c, _ in hits]
        return {"cause": cause, "actions": actions, "procedures": procedures}

    def approve(state: TeamState) -> TeamState:
        answer = interrupt({"cause": state["cause"], "actions": state["actions"]})
        approver = str(answer.get("approver", "")).strip()
        approved = answer.get("decision") == "approve" and bool(approver)
        status = "approved" if approved else "declined"
        agent.audit.record(
            step="incident",
            incident=state["case"].id,
            cause=state["cause"],
            actions=state["actions"],
            status=status,
            approver=approver,
        )
        return {"status": status}

    graph: Any = StateGraph(TeamState)
    graph.add_node("lead", lead_step)
    graph.add_node("challenger", challenger)
    graph.add_node("advise", advise)
    graph.add_node("approve", approve)
    graph.add_edge(START, "lead")
    for name in SPECIALISTS:
        graph.add_node(name, specialist(name))
        graph.add_edge(name, "challenger")
    graph.add_conditional_edges("lead", lambda s: s["next"], list(SPECIALISTS))
    graph.add_conditional_edges("challenger", after_challenge, ["lead", "advise"])
    graph.add_edge("advise", "approve")
    graph.add_edge("approve", END)
    serde = JsonPlusSerializer(allowed_msgpack_modules=[Incident, Finding])
    return graph.compile(checkpointer=InMemorySaver(serde=serde))


# Samples and measurement ---------------------------------------------------


def load_cases() -> list[tuple[Incident, str]]:
    """Return each incident with its real cause, which the team never sees."""
    text = files("coldchain_agent.incidents").joinpath("cases.yaml").read_text(encoding="utf-8")
    pairs = []
    for row in yaml.safe_load(text):
        cause = row.pop("cause")
        pairs.append((Incident.model_validate(row), cause))
    return pairs


def benchmark(agent: DataAgent) -> dict[str, dict[str, int]]:
    """Compare the team with one agent that sees only the temperature curve."""
    team = build_team(agent)
    result = {name: {"right": 0, "wrong": 0, "unsure": 0} for name in ("curve only", "team")}
    for case, truth in load_cases():
        (cause, score), (_, second), *_ = totals(telemetry(case)).items()
        alone = cause if score > second else None
        config = {"configurable": {"thread_id": case.id}}
        together = team.invoke({"case": case}, config)["cause"]
        for name, answer in (("curve only", alone), ("team", together)):
            key = "unsure" if answer is None else "right" if answer == truth else "wrong"
            result[name][key] += 1
    return result
