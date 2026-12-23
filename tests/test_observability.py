from html.parser import HTMLParser

import pytest
from opentelemetry import trace
from opentelemetry.util._once import Once

from coldchain_agent.agent import demo_agent
from coldchain_agent.evals.runner import run as run_evals
from coldchain_agent.observability import configure, render_dashboard, summarise
from coldchain_agent.planner import EstimatingPlanner


@pytest.fixture
def spans(monkeypatch):
    # OpenTelemetry allows one provider per process, so each test starts from a clean slate.
    monkeypatch.setattr(trace, "_TRACER_PROVIDER", None)
    monkeypatch.setattr(trace, "_TRACER_PROVIDER_SET_ONCE", Once())
    return configure(keep_in_memory=True)


def test_one_trace_per_question_with_a_span_per_step(spans, model):
    demo_agent(b"k" * 32, EstimatingPlanner(model)).ask("Shipment count by region", "analyst")
    finished = spans.get_finished_spans()
    root = next(s for s in finished if s.name == "invoke_agent")
    steps = [s.name for s in finished if s.name.startswith("agent.")]
    assert steps == [f"agent.{n}" for n in ("screen", "plan", "authorise", "approve", "execute")]
    assert {s.context.trace_id for s in finished} == {root.context.trace_id}
    assert root.attributes["coldchain.status"] == "answered"


def test_spans_never_hold_the_question_or_the_answer(spans, model):
    demo_agent(b"k" * 32, EstimatingPlanner(model)).ask("Spoilage for dairy, says Jo", "analyst")
    text = " ".join(s.to_json() for s in spans.get_finished_spans())
    assert "dairy" not in text and "Jo" not in text


def test_summary_and_dashboard(spans, model, tmp_path):
    agent = demo_agent(b"k" * 32, EstimatingPlanner(model))
    quality = run_evals(agent)
    summary = summarise(spans.get_finished_spans())
    assert summary["runs"] == sum(quality["counts"].values())
    assert sum(summary["outcomes"].values()) == summary["runs"]
    assert summary["p50_ms"] <= summary["p95_ms"]
    assert summary["cost_per_1000"] > 0 and summary["cached_input"] > 0.5
    path = tmp_path / "d.html"
    render_dashboard(summary, quality, path)
    page = path.read_text(encoding="utf-8")
    HTMLParser().feed(page)
    assert "Agent health" in page and "<script" not in page and "http" not in page


def test_empty_summary_does_not_crash():
    assert summarise([])["runs"] == 0


def test_a_service_does_not_keep_spans(monkeypatch):
    monkeypatch.setattr(trace, "_TRACER_PROVIDER", None)
    monkeypatch.setattr(trace, "_TRACER_PROVIDER_SET_ONCE", Once())
    pytest.importorskip("opentelemetry.exporter.otlp.proto.http")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:9")
    memory = configure()
    with trace.get_tracer("t").start_as_current_span("x"):
        pass
    assert memory.get_finished_spans() == ()
