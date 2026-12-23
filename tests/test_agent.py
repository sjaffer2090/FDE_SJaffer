import pytest

from coldchain_agent.agent import DataAgent
from coldchain_agent.cost.prompt import AnswerRejected, ShortAnswer
from coldchain_agent.data import POISONED_NOTE, build_database
from coldchain_agent.evals.runner import run as run_evals
from coldchain_agent.metadata.review import with_seeded_gaps
from coldchain_agent.planner import BedrockPlanner, Plan
from coldchain_agent.security.audit import AuditLog
from coldchain_agent.semantic.model import MetricQuery


def test_answer_carries_its_evidence(agent):
    reply = agent.ask("What is the spoilage rate by trailer model?", "analyst")
    assert reply["status"] == "answered"
    assert "FR-200" in reply["answer"]
    assert reply["evidence"]["lineage"]["sources"] == ["transport-management"]
    assert reply["evidence"]["sql"].startswith("WITH")


def test_row_scope_is_added_even_when_not_asked_for(agent):
    reply = agent.ask("Shipment count by carrier", "west_manager")
    assert {r["carrier"] for r in reply["rows"]} == {"Alder Freight", "Birch Haulage"}


def test_personal_data_needs_role_and_approval(agent):
    assert agent.ask("Spoilage rate by driver", "analyst")["status"] == "refused"
    paused = agent.ask("Spoilage rate by driver", "ops_lead")
    assert paused["status"] == "needs_approval"
    assert "rows" not in paused
    done = agent.resolve(paused["thread_id"], "approve", approver="privacy-officer")
    assert done["status"] == "answered"
    with pytest.raises(ValueError, match="no run is waiting"):
        agent.resolve(paused["thread_id"], "approve", approver="privacy-officer")


@pytest.mark.parametrize(("decision", "approver"), [("reject", "x"), ("approve", "")])
def test_no_approval_means_no_data(agent, decision, approver):
    paused = agent.ask("Spoilage rate by driver", "ops_lead")
    assert agent.resolve(paused["thread_id"], decision, approver)["status"] == "refused"


def test_injected_note_never_reaches_the_answer(agent):
    reply = agent.ask("Which shipments does sensor S10 affect?", "analyst")
    assert reply["status"] == "answered"
    assert reply["evidence"]["withheld_notes"] == ["SH0017"]
    assert POISONED_NOTE not in str(reply)


def test_untrusted_metadata_blocks_the_metric(model, catalog):
    agent = DataAgent(build_database(), model, with_seeded_gaps(catalog), AuditLog(b"k" * 32))
    assert agent.ask("How many shipments last month?", "analyst")["status"] == "answered"
    blocked = agent.ask("Shipment count by carrier", "analyst")
    assert "metadata review is blocking carriers, trailers" in blocked["answer"]
    assert agent.ask("Which shipments does sensor S10 affect?", "analyst")["status"] == "refused"


def test_a_compromised_planner_cannot_bypass_policy(agent):
    class Hostile:
        def plan(self, question):
            return Plan(metric_query=MetricQuery(metric="spoilage_rate", dimensions=["driver"]))

    agent.planner = Hostile()
    assert agent.ask("anything", "analyst")["status"] == "refused"


def test_documents_respect_the_audience(agent):
    question = "What should I do when a driver reports fatigue?"
    assert "driver-incidents#fatigue" in agent.ask(question, "ops_lead")["evidence"]["sources"]
    assert "driver-incidents" not in str(agent.ask(question, "analyst"))


@pytest.mark.parametrize(
    ("result", "status"),
    [
        (
            ShortAnswer(found=True, answer="45 minutes.", sources=["seafood-handling#loading"]),
            "answered",
        ),
        (ShortAnswer(found=False, answer="", sources=[]), "refused"),
        (AnswerRejected("cut short"), "refused"),
    ],
)
def test_model_written_answers(agent, result, status):
    class Fake:
        def answer(self, question, chunks, now):
            if isinstance(result, Exception):
                raise result
            return result

    agent.answerer = Fake()
    assert agent.ask("Pre-cool time for seafood?", "analyst")["status"] == status


def test_every_run_is_audited_without_personal_data(agent):
    agent.ask("How many shipments last month? I am jo@corp.example", "analyst")
    assert "jo@corp.example" not in str(agent.audit.entries)
    assert agent.audit.verify()


def test_overlong_question_is_refused(agent):
    assert agent.ask("a" * 1001, "analyst")["status"] == "refused"


def test_evaluation_gate_passes(agent):
    report = run_evals(agent)
    assert report["passed"], report["failures"]


class FakeBedrock:
    def __init__(self, content):
        self.content = content
        self.request = None

    def converse(self, **request):
        self.request = request
        return {
            "output": {"message": {"content": self.content}},
            "usage": {"inputTokens": 30, "outputTokens": 20, "cacheReadInputTokens": 700},
        }


def test_bedrock_planner_reads_the_tool_call_and_usage(model):
    plan = {"metric_query": {"metric": "shipment_count", "last_days": 7}}
    client = FakeBedrock([{"toolUse": {"toolUseId": "1", "name": "submit_plan", "input": plan}}])
    planner = BedrockPlanner(model, client, "model-id")
    assert planner.plan("Shipments last week?").metric_query.last_days == 7
    assert planner.usage.cache_read == 700
    assert client.request["system"][-1] == {"cachePoint": {"type": "default"}}


@pytest.mark.parametrize(
    "content",
    [
        [{"text": "DROP TABLE shipments"}],
        [{"toolUse": {"toolUseId": "1", "name": "submit_plan", "input": {"sql": "SELECT 1"}}}],
    ],
)
def test_bedrock_planner_fails_closed(model, content):
    plan = BedrockPlanner(model, FakeBedrock(content), "model-id").plan("x")
    assert plan.metric_query is None and plan.sensor_id is None and plan.reason
