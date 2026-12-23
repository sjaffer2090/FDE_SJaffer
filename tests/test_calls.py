import pytest

from coldchain_agent.calls.assistant import (
    CallAssistant,
    Facts,
    RuleExtractor,
    decide,
    finished_lines,
    load_calls,
)
from coldchain_agent.rag.retriever import Retriever, load_corpus


@pytest.fixture(scope="module")
def retriever():
    return Retriever(load_corpus())


@pytest.mark.parametrize("call", load_calls(), ids=lambda c: c["id"])
def test_sample_calls_end_in_the_right_decision(retriever, call):
    assistant = CallAssistant(retriever)
    for turn in call["turns"]:
        suggestion = assistant.hear(turn)
    assert suggestion.decision == call["decision"]


def test_no_dispatch_before_the_facts_are_known(retriever):
    assistant = CallAssistant(retriever)
    first = assistant.hear("The cooling unit stopped on the highway.")
    assert first.decision == "ask_more" and first.next_question == "What are you carrying?"


def test_personal_data_is_removed_before_storage(retriever):
    assistant = CallAssistant(retriever)
    assistant.hear("Call me on 415-555-0142 or at jo@corp.example")
    assert assistant.lines == ["Call me on [phone] or at [email]"]


def test_danger_overrides_everything():
    facts = Facts(danger=True, product="dairy", cooling="running", temperature=3)
    assert decide(facts)[0] == "emergency"


@pytest.mark.parametrize(
    ("minutes", "decision"),
    [
        (44, "send_engineer"),
        (45, "send_replacement_trailer"),
        (500, "send_replacement_trailer"),
    ],
)
def test_time_left_picks_engineer_or_trailer(minutes, decision):
    facts = Facts(product="dairy", cooling="stopped", temperature=3, minutes_stopped=minutes)
    assert decide(facts)[0] == decision
    assert "-" not in decide(facts)[1]


@pytest.mark.parametrize(
    ("text", "field", "value"),
    [
        ("it was 4 degrees, now it is 9 degrees", "temperature", 9),
        ("it shows minus 2 degrees", "temperature", -2),
        ("the unit is not cooling", "cooling", "stopped"),
        ("the unit is no longer running", "cooling", "stopped"),
        ("it stopped half an hour ago", "minutes_stopped", 30),
        ("it stopped two hours ago", "minutes_stopped", 120),
    ],
)
def test_fact_extraction(text, field, value):
    assert getattr(RuleExtractor().extract(text), field) == value


def test_missing_time_is_asked_for():
    facts = Facts(product="dairy", cooling="stopped", temperature=3)
    assert decide(facts)[2] == "How long ago did the unit stop?"
    assert decide(Facts(product="dairy", temperature=3))[2] == "Is the cooling unit still running?"


def test_partial_transcripts_are_skipped():
    def result(text, partial):
        return {"IsPartial": partial, "Alternatives": [{"Transcript": text}]}

    stream = [
        result("The cool", True),
        result("The cooling unit", True),
        result("The cooling unit stopped.", False),
    ]
    assert finished_lines(stream) == ["The cooling unit stopped."]
