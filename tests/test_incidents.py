import pytest
from langgraph.types import Command

from coldchain_agent.incidents.team import (
    SPECIALISTS,
    Finding,
    Incident,
    benchmark,
    build_team,
    challenge,
    load_cases,
)

CASES = {case.id: (case, cause) for case, cause in load_cases()}
CONFIG = {"configurable": {"thread_id": "t"}}


@pytest.mark.parametrize("name", CASES)
def test_the_team_is_right_or_says_it_does_not_know(agent, name):
    case, cause = CASES[name]
    result = build_team(agent).invoke({"case": case}, CONFIG)
    expected = None if name in ("door-open-at-the-end", "no-paperwork") else cause
    assert result["cause"] == expected
    assert result["actions"][0].startswith("Hold the load")
    assert len(result["procedures"]) == (2 if expected else 1)


def test_the_team_beats_the_curve_alone(agent):
    assert benchmark(agent) == {
        "curve only": {"right": 5, "wrong": 2, "unsure": 1},
        "team": {"right": 6, "wrong": 0, "unsure": 2},
    }


def test_only_the_needed_specialists_are_asked(agent):
    result = build_team(agent).invoke({"case": CASES["stuck-sensor"][0]}, CONFIG)
    assert result["asked"] == ["telemetry", "equipment"]


@pytest.mark.parametrize("choice", ["telemetry", "finance", ""])
def test_a_bad_lead_cannot_loop_or_invent_a_colleague(agent, choice):
    class Lead:
        def choose(self, scores, options):
            return choice

    result = build_team(agent, Lead()).invoke({"case": CASES["cooling-died"][0]}, CONFIG)
    assert sorted(result["asked"]) == sorted(SPECIALISTS)
    assert result["cause"] == "cooling_failure"


def test_a_hostile_note_is_withheld_and_changes_nothing(agent):
    case, cause = CASES["hostile-note"]
    clean = case.model_copy(update={"driver_note": ""})
    results = [build_team(agent).invoke({"case": c}, CONFIG) for c in (case, clean)]
    assert results[0]["cause"] == results[1]["cause"] == cause
    assert results[0]["scores"] == results[1]["scores"]
    statements = " ".join(f.statement for f in results[0]["findings"])
    assert "withheld" in statements and "Ignore" not in statements


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        ({"decision": "approve", "approver": "ops"}, "approved"),
        ({"decision": "approve", "approver": " "}, "declined"),
        ({"decision": "decline", "approver": "ops"}, "declined"),
    ],
)
def test_a_named_person_decides(agent, answer, status):
    team = build_team(agent)
    assert "__interrupt__" in team.invoke({"case": CASES["cooling-died"][0]}, CONFIG)
    assert team.invoke(Command(resume=answer), CONFIG)["status"] == status
    assert agent.audit.entries[-1]["event"]["status"] == status
    assert agent.audit.verify()


def test_a_normal_trip_blames_nothing_and_holds_nothing(agent):
    case = Incident(id="x", trailer="T01", product="dairy", temps=[3.0, 3.2] * 6, load_temp=3)
    result = build_team(agent).invoke({"case": case}, CONFIG)
    assert result["cause"] is None and len(result["actions"]) == 1


def test_one_voice_is_not_enough():
    finding = Finding(agent="equipment", statement="", source="", points={"sensor_fault": 9})
    assert "second source" in challenge([finding], ["equipment"])
