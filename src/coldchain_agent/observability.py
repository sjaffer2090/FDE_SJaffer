"""OpenTelemetry tracing, and a one-page dashboard built from the same spans.

Spans carry sizes, times and outcomes. They never carry the question, the answer or any row, so
the tracing backend does not become a second place that holds personal data.
"""

from __future__ import annotations

import html
import os
from collections import defaultdict
from collections.abc import Callable, Sequence
from pathlib import Path
from statistics import median, quantiles
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from .cost.pricing import Rates, Usage


def tracer() -> trace.Tracer:
    return trace.get_tracer("coldchain_agent")


def configure(*, keep_in_memory: bool = False) -> InMemorySpanExporter:
    """Turn tracing on. Call it once per process.

    `keep_in_memory` is for the dashboard and for tests. A long-running service leaves it off,
    or memory would grow without limit. If OTEL_EXPORTER_OTLP_ENDPOINT is set, spans go to that
    collector, which Dynatrace, Instana, Datadog, LangSmith and Grafana can all sit
    behind. The exporter needs `uv sync --extra otlp`.
    """
    provider = TracerProvider(resource=Resource.create({"service.name": "coldchain-agent"}))
    memory = InMemorySpanExporter()
    if keep_in_memory:
        provider.add_span_processor(SimpleSpanProcessor(memory))
    if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    return memory


def traced(step: str, node: Callable[[Any], Any]) -> Callable[[Any], Any]:
    """Wrap a LangGraph node in a span."""

    def run(state: Any) -> Any:
        with tracer().start_as_current_span(f"agent.{step}") as span:
            update = node(state)
            span.set_attribute("coldchain.refused", update.get("status") == "refused")
            return update

    return run


def record_usage(model_id: str, usage: Usage, *, estimated: bool = False) -> None:
    """Add token counts to the current span, using the OpenTelemetry GenAI attribute names."""
    total_input = usage.input + usage.cache_read + usage.cache_write
    trace.get_current_span().set_attributes(
        {
            "gen_ai.request.model": model_id,
            "gen_ai.usage.input_tokens": total_input,
            "gen_ai.usage.output_tokens": usage.output,
            "gen_ai.usage.cache_read.input_tokens": usage.cache_read,
            "gen_ai.usage.cache_creation.input_tokens": usage.cache_write,
            "coldchain.usage_estimated": estimated,
        }
    )


def _milliseconds(span: ReadableSpan) -> float:
    return ((span.end_time or 0) - (span.start_time or 0)) / 1e6


def summarise(spans: Sequence[ReadableSpan], rates: Rates | None = None) -> dict[str, Any]:
    """Reduce spans to the few numbers someone would act on."""
    rates = rates or Rates()
    runs = [s for s in spans if s.name == "invoke_agent"]
    steps: dict[str, list[float]] = defaultdict(list)
    usage = Usage()
    for span in spans:
        if span.name.startswith("agent."):
            steps[span.name.removeprefix("agent.")].append(_milliseconds(span))
        a = dict(span.attributes or {})
        if "gen_ai.usage.input_tokens" in a:
            read = int(a["gen_ai.usage.cache_read.input_tokens"])  # type: ignore[arg-type]
            write = int(a["gen_ai.usage.cache_creation.input_tokens"])  # type: ignore[arg-type]
            total = int(a["gen_ai.usage.input_tokens"])  # type: ignore[arg-type]
            output = int(a["gen_ai.usage.output_tokens"])  # type: ignore[arg-type]
            usage += Usage(total - read - write, write, read, output)
    outcomes: dict[str, int] = defaultdict(int)
    for run in runs:
        outcomes[str((run.attributes or {}).get("coldchain.status"))] += 1
    times = [_milliseconds(r) for r in runs]
    all_input = usage.input + usage.cache_read + usage.cache_write
    return {
        "runs": len(runs),
        "outcomes": dict(outcomes),
        "p50_ms": median(times) if times else 0.0,
        "p95_ms": quantiles(times, n=20)[-1] if len(times) > 1 else sum(times),
        "step_ms": {name: median(values) for name, values in steps.items()},
        "cost_per_1000": 1000 * usage.cost(rates) / len(runs) if runs else 0.0,
        "cached_input": usage.cache_read / all_input if all_input else 0.0,
    }


STYLE = """
:root{--page:#f9f9f9;--card:#fff;--ink:#191919;--soft:#666;--line:#e7e7e7;--bar:#257de0}
@media(prefers-color-scheme:dark){:root{--page:#0b0b0b;--card:#191919;--ink:#efefef;
--soft:#9c9c9c;--line:#303030;--bar:#338ced}}
body{margin:0;padding:24px 16px;background:var(--page);color:var(--ink);font:15px/1.5 system-ui}
main{max-width:860px;margin:auto}h1{font-size:22px;margin:0}h2{font-size:16px;margin:0 0 12px}
p{color:var(--soft);margin:4px 0 20px}
.tiles{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:16px}
.card b{display:block;font-size:26px;font-weight:600}.card span{color:var(--soft)}
section.card{margin-top:12px}
table{width:100%;border-collapse:collapse}
td,th{padding:6px 0;text-align:left;font-weight:400}
th{color:var(--soft)}.n{text-align:right;font-variant-numeric:tabular-nums}
.plot{width:60%;padding:6px 12px}
.bar{height:14px;background:var(--bar);border-radius:0 4px 4px 0;min-width:2px}
tr:hover .bar{opacity:.8}
"""


def render_dashboard(summary: dict[str, Any], quality: dict[str, Any], path: Path) -> None:
    """Write a self-contained HTML page. It has no scripts and loads nothing from the network."""
    longest = max(summary["step_ms"].values(), default=1) or 1
    answered = summary["outcomes"].get("answered", 0) / max(summary["runs"], 1)
    tiles = [
        (f"{summary['runs']:,}", "questions"),
        (f"{answered:.0%}", "answered"),
        (f"{summary['p50_ms']:.0f} ms", "typical time"),
        (f"{summary['p95_ms']:.0f} ms", "slowest 5% start at"),
        (f"${summary['cost_per_1000']:.2f}", "model cost per 1,000 (estimated)"),
        (f"{summary['cached_input']:.0%}", "input tokens from cache"),
    ]
    tile_html = "".join(
        f'<div class="card"><b>{html.escape(v)}</b><span>{html.escape(n)}</span></div>'
        for v, n in tiles
    )
    step_html = "".join(
        f'<tr title="{html.escape(name)}: {ms:.2f} ms"><td>{html.escape(name)}</td>'
        f'<td class="plot"><div class="bar" style="width:{100 * ms / longest:.1f}%"></div></td>'
        f'<td class="n">{ms:.2f} ms</td></tr>'
        for name, ms in summary["step_ms"].items()
    )
    quality_html = "".join(
        f'<tr><td>{html.escape(kind)}</td><td class="n">{quality["counts"][kind]}</td>'
        f'<td class="n">{value:.0%}</td><td class="n">{quality["gates"][kind]:.0%}</td>'
        f'<td class="n">{"✓ met" if value >= quality["gates"][kind] else "✗ missed"}</td></tr>'
        for kind, value in quality["scores"].items()
    )
    page = f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Agent health</title><style>{STYLE}</style><main>
<h1>Agent health</h1><p>Built from OpenTelemetry spans of a local run on synthetic data.</p>
<div class="tiles">{tile_html}</div>
<section class="card"><h2>Typical time per step</h2><table>{step_html}</table></section>
<section class="card"><h2>Quality on the fixed test questions</h2><table>
<tr><th>Kind</th><th class="n">Questions</th><th class="n">Correct</th>
<th class="n">Required</th><th class="n">Result</th></tr>{quality_html}</table></section>
</main></html>"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(page, encoding="utf-8")
