import json

import pytest
from langgraph.types import Command

from coldchain_agent.documents.intake import (
    FIELDS,
    BedrockReader,
    Checker,
    Reading,
    RuleReader,
    benchmark,
    build_intake,
    load_documents,
    parse,
)
from coldchain_agent.security.audit import AuditLog

DOCUMENTS = {d["id"]: d for d in load_documents()}


@pytest.fixture
def intake(con):
    """Run a document, then answer each question the workflow asks."""
    audit = AuditLog(b"k" * 32)

    def run(text, *answers, reader=None):
        graph = build_intake(con, audit, reader)
        config = {"configurable": {"thread_id": "t"}}
        result = graph.invoke({"text": DOCUMENTS.get(text, {}).get("text", text)}, config)
        for answer in answers:
            assert "__interrupt__" in result
            answer = {"reviewer": "quality-desk", "decision": "file", **answer}
            result = graph.invoke(Command(resume=answer), config)
        return result

    run.audit = audit
    return run


def doubts(result):
    return {f["name"]: f["reason"] for f in result["__interrupt__"][0].value["fields"]}


@pytest.mark.parametrize("name", ["clean", "other-layout"])
def test_good_documents_are_filed_without_a_person(intake, name):
    result = intake(name)
    assert result["status"] == "filed" and result["record"] == DOCUMENTS[name]["truth"]


def test_a_misread_number_is_corrected_by_a_person(intake):
    assert set(doubts(intake("letter-for-digit"))) == {"shipment_id"}
    result = intake("letter-for-digit", {"corrections": {"shipment_id": "sh0016"}})
    assert result["record"] == DOCUMENTS["letter-for-digit"]["truth"]
    assert intake.audit.entries[-1]["event"]["corrected"] == ["shipment_id"]


def test_a_real_but_wrong_shipment_is_noticed(intake):
    assert "may be another shipment" in doubts(intake("wrong-shipment"))["shipment_id"]
    result = intake("wrong-shipment", {"corrections": {"shipment_id": "SH0018"}})
    assert result["record"] == DOCUMENTS["wrong-shipment"]["truth"]


def test_a_true_difference_can_be_accepted_and_is_logged(intake):
    result = intake("temperature-dispute", {})
    assert result["record"]["max_temp_c"] == 1.8
    assert intake.audit.entries[-1]["event"]["accepted"] == ["1.8, but the sensor recorded 4.75"]


def test_a_correction_that_creates_a_new_problem_is_questioned_again(intake):
    second = intake("letter-for-digit", {"corrections": {"shipment_id": "SH0019"}})
    assert "SH0019 may be another shipment" in doubts(second)["shipment_id"]
    unusable = intake("unclear-date", {"corrections": {"pallets": "many"}})
    assert set(doubts(unusable)) == {"delivered_on", "pallets"}


def test_hidden_instructions_always_reach_a_person(intake):
    first = intake("hidden-instruction")
    assert first["__interrupt__"][0].value == {"fields": [], "warnings": ["override_instructions"]}
    assert intake("hidden-instruction", {})["status"] == "filed"
    assert intake("hidden-instruction", {"decision": "reject"})["status"] == "rejected"


def test_nobody_can_file_without_a_name(intake):
    assert "__interrupt__" in intake("temperature-dispute", {"reviewer": " "})


def test_names_on_the_page_are_not_stored(intake):
    result = intake("clean")
    assert "Moreau" in result["text"]
    assert "Moreau" not in json.dumps([result["record"], intake.audit.entries])


def test_a_made_up_value_is_not_trusted(con):
    text = DOCUMENTS["clean"]["text"]
    readings = RuleReader().read(text)
    checker = Checker(con)
    for invented in (
        Reading(value="18", quote="Pallets received: 81"),
        Reading(value="20", quote="Pallets received: 18"),
        Reading(value="18", quote=""),
    ):
        fields = checker.check(text, {**readings, "pallets": invented}, {})
        assert {f.name: f.status for f in fields}["pallets"] == "unreadable"


def test_unknown_shipment(con):
    text = DOCUMENTS["clean"]["text"].replace("SH0042", "SH9999")
    fields = {f.name: f for f in Checker(con).check(text, RuleReader().read(text), {})}
    assert "not in the warehouse" in fields["shipment_id"].reason


@pytest.mark.parametrize(
    ("name", "raw", "value"),
    [
        ("delivered_on", "25/03/2026", "2026-03-25"),
        ("delivered_on", "03/25/2026", "2026-03-25"),
        ("delivered_on", "04/04/2026", "2026-04-04"),
        ("max_temp_c", "-1,5 °C", -1.5),
        ("product", "Vaccine", "vaccines"),
        ("pallets", "33", 33),
    ],
)
def test_values_are_put_in_one_form(name, raw, value):
    assert parse(name, raw, []) == value


@pytest.mark.parametrize(
    ("name", "raw"),
    [
        ("delivered_on", "03/04/2026"),
        ("delivered_on", "31/02/2026"),
        ("delivered_on", "Tuesday"),
        ("max_temp_c", "cold"),
        ("max_temp_c", "7.1 F"),
        ("pallets", "34"),
        ("pallets", "0"),
        ("carrier", "Alder"),
        ("shipment_id", "SH42"),
    ],
)
def test_unclear_values_are_refused(name, raw):
    with pytest.raises(ValueError, match=r"is not|could be"):
        parse(name, raw, ["Alder Freight"])


def test_benchmark(con):
    assert benchmark(con) == {
        "documents": 8,
        "untouched": 3,
        "fields": 48,
        "misread": 5,
        "caught": 4,
        "missed": 1,
    }


def test_broken_model_output_sends_everything_to_a_person(intake):
    class Client:
        def converse(self, **_):
            return {
                "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
                "output": {"message": {"content": [{"text": '{"shipment_id": {"val'}]}},
            }

    result = intake("clean", reader=BedrockReader(Client(), "m"))
    assert set(doubts(result)) == set(FIELDS)
