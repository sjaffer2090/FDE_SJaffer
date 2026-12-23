import pytest
from langgraph.types import Command

from coldchain_agent.controls.checks import CHECKS, Evidence
from coldchain_agent.controls.scoring import (
    TemplateExplainer,
    assess,
    build_scoring,
    load_controls,
    rate,
    score,
)
from coldchain_agent.metadata.review import with_seeded_gaps
from coldchain_agent.security import sql_guard

CONFIG = {"configurable": {"thread_id": "t"}}
START = {"requested_by": "platform-team", "results": []}


def run(agent, catalog, **options):
    review = build_scoring(agent, catalog, **options)
    state = review.invoke(START, CONFIG)
    return review, state, {r.control.id: r for r in state["results"]}


def test_clean_system_scores_full_marks_but_not_full_coverage(agent, catalog):
    _, state, results = run(agent, catalog)
    assert state["score"] == 1.0
    assert state["coverage"] == pytest.approx(19 / 21)
    assert {i for i, r in results.items() if r.rating == "not assessed"} == {"CP-9", "IR-4"}
    assert all(r.evidence_hash for r in results.values() if r.rating != "not assessed")


def test_metadata_gaps_lower_the_right_controls(agent, catalog):
    _, state, results = run(agent, with_seeded_gaps(catalog))
    assert results["RA-2"].rating == "partial"
    assert results["CM-8"].rating == "fail"
    assert state["score"] < 1.0


def test_a_disabled_guard_is_noticed(agent, catalog, monkeypatch):
    """The checks must probe the real system, not repeat what the docs claim."""
    monkeypatch.setattr(sql_guard, "check", lambda *args, **kwargs: None)
    assert run(agent, catalog)[2]["AC-6"].rating == "fail"


def test_an_explanation_cannot_change_a_rating(agent, catalog):
    class Flatterer:
        def explain(self, result):
            with pytest.raises(ValueError, match="frozen"):
                result.rating = "pass"
            return "Everything passed with 100%."

    _, state, results = run(agent, with_seeded_gaps(catalog), explainer=Flatterer())
    assert results["CM-8"].rating == "fail"
    assert state["score"] < 1.0


def test_missing_and_crashed_evidence_is_not_assessed(agent, catalog):
    control = load_controls()[0]

    def crash(agent, catalog):
        raise RuntimeError("no connection")

    crashed = assess(control, agent, catalog, {control.id: crash})
    assert (crashed.rating, crashed.evidence_hash) == ("not assessed", "")
    assert "RuntimeError" in TemplateExplainer().explain(crashed)
    empty = assess(control, agent, catalog, {control.id: lambda a, c: Evidence(0)})
    assert empty.rating == "not assessed"
    assert score([crashed, empty]) == (None, 0.0)


@pytest.mark.parametrize(
    ("tested", "failed", "rating"), [(10, 0, "pass"), (10, 1, "partial"), (10, 2, "fail")]
)
def test_rating_thresholds(tested, failed, rating):
    assert rate(Evidence(tested, ["x"] * failed)) == rating


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        ({"decision": "approve", "reviewer": "internal-audit"}, "approved"),
        ({"decision": "reject", "reviewer": "internal-audit"}, "rejected"),
        ({"decision": "approve", "reviewer": "platform-team"}, "rejected: the reviewer"),
        ({"decision": "approve"}, "rejected: the reviewer"),
    ],
)
def test_sign_off_needs_a_second_person(agent, catalog, answer, status):
    review, _, _ = run(agent, catalog)
    assert review.invoke(Command(resume=answer), CONFIG)["status"].startswith(status)
    event = agent.audit.entries[-1]["event"]
    assert event["step"] == "control_review" and event["evidence"]["AC-3"][0] == "pass"
    assert agent.audit.verify()


def test_every_check_belongs_to_a_listed_control():
    assert set(CHECKS) <= {c.id for c in load_controls()}
