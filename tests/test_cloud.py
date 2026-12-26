"""Check the cloud clients against the vendors' own SDK definitions, without an account."""

import importlib.util
from pathlib import Path

import pytest

from coldchain_agent.adapters.aws import S3AuditSink
from coldchain_agent.adapters.databricks import GenieSpace
from coldchain_agent.adapters.snowflake import CortexAnalyst
from coldchain_agent.cost.batch import submit
from coldchain_agent.cost.prompt import BedrockAnswerer
from coldchain_agent.data import AS_OF
from coldchain_agent.documents.intake import BedrockReader, Reading
from coldchain_agent.planner import BedrockPlanner
from coldchain_agent.rag.retriever import BedrockReranker, load_corpus
from coldchain_agent.security.audit import AuditLog
from coldchain_agent.security.sql_guard import UnsafeSQL

ROOT = Path(__file__).parent.parent


@pytest.fixture
def aws():
    """Real boto3 clients that validate every request, with canned responses."""
    boto3 = pytest.importorskip("boto3")
    stub = pytest.importorskip("botocore.stub")

    def make(service, method, response):
        client = boto3.client(
            service, region_name="us-west-2", aws_access_key_id="x", aws_secret_access_key="x"
        )
        stubber = stub.Stubber(client)
        stubber.add_response(method, response)
        stubber.activate()
        return client

    return make


def converse_response(content):
    return {
        "output": {"message": {"role": "assistant", "content": content}},
        "stopReason": "end_turn",
        "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
        "metrics": {"latencyMs": 1},
    }


def test_converse_requests_match_the_aws_api(aws, model):
    tool = {"toolUseId": "1", "name": "submit_plan", "input": {"search_documents": True}}
    client = aws("bedrock-runtime", "converse", converse_response([{"toolUse": tool}]))
    assert BedrockPlanner(model, client, "m").plan("q").search_documents
    text = '{"found":false,"answer":"","sources":[]}'
    client = aws("bedrock-runtime", "converse", converse_response([{"text": text}]))
    assert not BedrockAnswerer(client, "m").answer("q", load_corpus()[:1], AS_OF).found
    reading = '{"value":"18","quote":"Pallets: 18"}'
    client = aws(
        "bedrock-runtime",
        "converse",
        converse_response([{"text": f'{{"pallets":{reading},"carrier":null}}'}]),
    )
    read = BedrockReader(client, "m").read("Pallets: 18")
    assert read == {"pallets": Reading(value="18", quote="Pallets: 18")}


def test_rerank_request_matches_the_aws_api(aws):
    client = aws(
        "bedrock-agent-runtime", "rerank", {"results": [{"index": 0, "relevanceScore": 0.7}]}
    )
    arn = "arn:aws:bedrock:us-west-2::foundation-model/cohere.rerank-v3-5:0"
    assert BedrockReranker(client, arn).score("q", load_corpus()[:1]) == [pytest.approx(0.7)]


def test_batch_request_matches_the_aws_api(aws):
    arn = "arn:aws:bedrock:us-west-2:123456789012:model-invocation-job/abcdefghijkl"
    client = aws("bedrock", "create_model_invocation_job", {"jobArn": arn})
    job = submit(
        client,
        model_id="model",
        role_arn="arn:aws:iam::123456789012:role/batch",
        job_name="weekly-report",
        input_uri="s3://bucket/in.jsonl",
        output_uri="s3://bucket/out/",
    )
    assert job == arn


def test_audit_entries_go_to_s3_before_the_answer_is_returned(aws):
    client = aws("s3", "put_object", {})
    log = AuditLog(b"k" * 32, S3AuditSink(client, "bucket"))
    log.record(step="one")
    assert log.verify()
    # The stub has no second reply, so this write fails, and the entry must not be kept.
    with pytest.raises(Exception, match="PutObject"):
        log.record(step="two")
    assert len(log.entries) == 1


def test_agentcore_app_over_http(monkeypatch):
    pytest.importorskip("bedrock_agentcore")
    from starlette.testclient import TestClient

    monkeypatch.setenv("AUDIT_KEY", "k" * 32)
    for name in ("BEDROCK_MODEL_ID", "AUDIT_BUCKET", "OTEL_EXPORTER_OTLP_ENDPOINT"):
        monkeypatch.delenv(name, raising=False)
    spec = importlib.util.spec_from_file_location("main", ROOT / "deploy/agentcore/main.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    http = TestClient(module.app)
    assert http.get("/ping").json()["status"].lower() == "healthy"
    ask = lambda body: http.post("/invocations", json=body).json()  # noqa: E731
    assert ask({"prompt": "How many shipments last month?"})["status"] == "answered"
    # Claiming a stronger role in the request must not work.
    assert ask({"prompt": "Spoilage rate by driver", "role": "ops_lead"})["status"] == "refused"
    assert ask({"prompt": 5})["status"] == "refused"
    monkeypatch.setenv("AUDIT_KEY", "short")
    with pytest.raises(ValueError, match="32 bytes"):
        module.build_agent()


class Session:
    def __init__(self, content):
        self.content, self.call = content, None

    def post(self, url, **kwargs):
        self.call = (url, kwargs)
        return self

    def raise_for_status(self):
        pass

    def json(self):
        return {"message": {"content": self.content}}


def analyst(content):
    session = Session(content)
    tables = {"coldchain.core.shipments"}
    return session, CortexAnalyst(session, "https://x.example", "t", "A.B.C", tables)


def test_cortex_analyst_returns_checked_sql():
    sql = "SELECT COUNT(*) FROM COLDCHAIN.CORE.SHIPMENTS"
    session, client = analyst([{"type": "text", "text": "Hi"}, {"type": "sql", "statement": sql}])
    assert client.ask("How many?").sql == sql
    url, kwargs = session.call
    assert url.endswith("/api/v2/cortex/analyst/message")
    assert kwargs["json"]["semantic_view"] == "A.B.C"
    _, client = analyst([{"type": "suggestions", "suggestions": ["Try this"]}])
    assert client.ask("?").suggestions == ["Try this"]


def test_cortex_analyst_sql_outside_the_allowed_tables_is_refused():
    _, client = analyst([{"type": "sql", "statement": "SELECT * FROM HR.PUBLIC.SALARIES"}])
    with pytest.raises(UnsafeSQL):
        client.ask("Salaries?")
    with pytest.raises(ValueError, match="https"):
        CortexAnalyst(None, "http://x.example", "t", "v", set())


def test_genie_reply_uses_the_real_sdk_types():
    pytest.importorskip("databricks.sdk")
    from unittest.mock import create_autospec

    from databricks.sdk.service import dashboards as d
    from databricks.sdk.service import sql as s

    genie = create_autospec(d.GenieAPI, instance=True)
    genie.start_conversation_and_wait.return_value = d.GenieMessage(
        space_id="sp",
        conversation_id="c",
        content="q",
        message_id="m",
        attachments=[
            d.GenieAttachment(attachment_id="a1", text=d.TextAttachment(content="Here you go")),
            d.GenieAttachment(attachment_id="a2", query=d.GenieQueryAttachment(query="SELECT 1")),
        ],
    )
    genie.get_message_attachment_query_result.return_value = d.GenieGetMessageQueryResultResponse(
        statement_response=s.StatementResponse(
            manifest=s.ResultManifest(schema=s.ResultSchema(columns=[s.ColumnInfo(name="n")])),
            result=s.ResultData(data_array=[["240"]]),
        )
    )
    workspace = type("Workspace", (), {"genie": genie})()
    reply = GenieSpace(workspace, "sp").ask("How many shipments?")
    assert (reply.text, reply.sql, reply.rows) == ("Here you go", "SELECT 1", [{"n": "240"}])
    genie.get_message_attachment_query_result.return_value.statement_response = None
    assert GenieSpace(workspace, "sp").ask("x").rows == []
