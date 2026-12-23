"""LangGraph workflow that scores an AI system against public NIST controls.

The rule that matters: code rates, the model only explains. An explanation is stored beside the
rating and can't change it. A control with no evidence is "not assessed", which lowers coverage
and never the score, so a gap in the evidence can't be mistaken for a pass or a failure.
"""

from __future__ import annotations

import hashlib
import json
import operator
from collections.abc import Mapping
from importlib.resources import files
from typing import Annotated, Any, Literal, Protocol, TypedDict

import yaml
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import BaseModel, ConfigDict

from ..agent import DataAgent
from ..metadata.review import Catalog
from .checks import CHECKS, Check, Evidence

Rating = Literal["pass", "partial", "fail", "not assessed"]
POINTS: dict[Rating, float] = {"pass": 1.0, "partial": 0.5, "fail": 0.0}


class Control(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    title: str
    team: str
    weight: int
    question: str


class Result(BaseModel):
    model_config = ConfigDict(frozen=True)

    control: Control
    rating: Rating
    tested: int = 0
    failures: list[str] = []
    reason: str = ""
    evidence_hash: str = ""


class Explainer(Protocol):
    def explain(self, result: Result) -> str: ...


class TemplateExplainer:
    """Offline explainer. A model-backed one has the same method and the same lack of power."""

    def explain(self, result: Result) -> str:
        if result.rating == "not assessed":
            return f"Not assessed: {result.reason}."
        passed = result.tested - len(result.failures)
        text = f"{passed} of {result.tested} tests passed."
        return text + (f" First problem: {result.failures[0]}." if result.failures else "")


class ReviewState(TypedDict, total=False):
    requested_by: str
    results: Annotated[list[Result], operator.add]
    explanations: dict[str, str]
    score: float | None
    coverage: float
    status: str
    reviewer: str


def load_controls() -> list[Control]:
    text = files("coldchain_agent.controls").joinpath("controls.yaml").read_text(encoding="utf-8")
    return [Control.model_validate(row) for row in yaml.safe_load(text)]


def rate(evidence: Evidence) -> Rating:
    """No failures is a pass. Up to one in ten is partial. Anything more is a fail."""
    if evidence.tested == 0:
        return "not assessed"
    share = len(evidence.failures) / evidence.tested
    return "pass" if share == 0 else "partial" if share <= 0.1 else "fail"


def assess(
    control: Control, agent: DataAgent, catalog: Catalog, checks: Mapping[str, Check]
) -> Result:
    check = checks.get(control.id)
    if check is None:
        return Result(control=control, rating="not assessed", reason="no evidence source")
    try:
        evidence = check(agent, catalog)
    except Exception as error:
        # A crashed check says nothing about the control, so it must not count either way.
        reason = f"the check could not run ({type(error).__name__})"
        return Result(control=control, rating="not assessed", reason=reason)
    body = json.dumps([control.id, evidence.tested, evidence.failures])
    return Result(
        control=control,
        rating=rate(evidence),
        tested=evidence.tested,
        failures=evidence.failures,
        reason="" if evidence.tested else "the check found nothing to test",
        evidence_hash=hashlib.sha256(body.encode()).hexdigest(),
    )


def score(results: list[Result]) -> tuple[float | None, float]:
    """Return (score over assessed controls, share of control weight that was assessed)."""
    total = sum(r.control.weight for r in results)
    assessed = [r for r in results if r.rating != "not assessed"]
    weight = sum(r.control.weight for r in assessed)
    if not weight:
        return None, 0.0
    return sum(POINTS[r.rating] * r.control.weight for r in assessed) / weight, weight / total


def build_scoring(
    agent: DataAgent,
    catalog: Catalog,
    explainer: Explainer | None = None,
    checks: Mapping[str, Check] = CHECKS,
) -> Any:
    """Compile the graph: specialists in sequence, then score, explain and human sign-off."""
    explain_with = explainer or TemplateExplainer()
    controls = load_controls()

    def specialist(team: str) -> Any:
        def run(state: ReviewState) -> ReviewState:
            mine = [c for c in controls if c.team == team]
            return {"results": [assess(c, agent, catalog, checks) for c in mine]}

        return run

    def total(state: ReviewState) -> ReviewState:
        value, coverage = score(state["results"])
        return {"score": value, "coverage": coverage}

    def explain(state: ReviewState) -> ReviewState:
        return {"explanations": {r.control.id: explain_with.explain(r) for r in state["results"]}}

    def sign_off(state: ReviewState) -> ReviewState:
        answer = interrupt({"score": state["score"], "coverage": state["coverage"]})
        reviewer = str(answer.get("reviewer", ""))
        if not reviewer or reviewer == state["requested_by"]:
            # Maker-checker: nobody signs off a review that they asked for.
            status = "rejected: the reviewer must be a different person"
        else:
            status = "approved" if answer.get("decision") == "approve" else "rejected"
        agent.audit.record(
            step="control_review",
            status=status,
            requested_by=state["requested_by"],
            reviewer=reviewer,
            score=state["score"],
            coverage=state["coverage"],
            evidence={r.control.id: [r.rating, r.evidence_hash] for r in state["results"]},
        )
        return {"status": status, "reviewer": reviewer}

    graph: Any = StateGraph(ReviewState)
    # In sequence, because the logging checks count entries that the other checks also write.
    teams = list(dict.fromkeys(c.team for c in controls))
    order = [*teams, "score_controls", "explain", "sign_off"]
    for team in teams:
        graph.add_node(team, specialist(team))
    graph.add_node("score_controls", total)
    graph.add_node("explain", explain)
    graph.add_node("sign_off", sign_off)
    for left, right in zip([START, *order], [*order, END], strict=True):
        graph.add_edge(left, right)
    serde = JsonPlusSerializer(allowed_msgpack_modules=[Control, Result])
    return graph.compile(checkpointer=InMemorySaver(serde=serde))
