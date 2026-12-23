"""One simulated working day, priced before and after each saving. Same model throughout.

This is a calculation, not a bill. Real prompts and the real retriever are used, but token
counts are estimated and traffic is simulated. Change `Day` to match your own traffic.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from ..data import AS_OF, build_database
from ..rag.evaluate import load_questions
from ..rag.retriever import Chunk, Retriever, load_corpus
from ..tokens import estimate
from .batch import report_records
from .cache import AnswerCache, PromptCacheModel
from .pricing import Rates, Usage
from .prompt import build_request

LONG_ANSWER = (
    "Great question! Based on the documentation that was provided to me, I can help with that. "
    "According to the handling guide, the trailer has to be cooled down before the goods are "
    "loaded. The guide says that the recommended time is 45 minutes. It is important to follow "
    "this procedure, because loading goods into a warm trailer can cause the temperature to "
    "rise above the permitted range, which may lead to spoilage and to a claim from the "
    "customer. In summary, please pre-cool the trailer for 45 minutes before you start loading. "
    "If you have any other questions about handling or loading, just let me know!"
)
SHORT_ANSWER = '{"found":true,"answer":"45 minutes.","sources":["seafood-handling#loading"]}'
LONG_REPORT = LONG_ANSWER  # An uncapped report line runs to a similar length.
SHORT_REPORT = '{"headline":"Spoilage above target on 6 shipments","action":"watch"}'


@dataclass(frozen=True)
class Day:
    questions: int = 1500
    hours: float = 10
    reports: int = 1000  # Overnight report lines, one per carrier and lane.
    repeat_share: float = 0.3  # Share of questions someone else has already asked word for word.
    seed: int = 5


@dataclass(frozen=True)
class Levers:
    static_first: bool = False
    rerank: bool = False
    short_json: bool = False
    answer_cache: bool = False
    batch_reports: bool = False


STEPS = [
    ("Baseline: timestamp first, 8 chunks, long answers", Levers()),
    ("+ static first, dynamic last", Levers(True)),
    ("+ rerank, keep up to 3 chunks", Levers(True, True)),
    ("+ short JSON with a token cap", Levers(True, True, True)),
    ("+ reuse answers to repeated questions", Levers(True, True, True, True)),
    ("+ Batch API for overnight reports", Levers(True, True, True, True, True)),
]


def run_day(
    day: Day, levers: Levers, rates: Rates, passages: dict[str, tuple[list[Chunk], list[Chunk]]]
) -> dict[str, Any]:
    rng = random.Random(day.seed)  # noqa: S311 - simulation
    questions = list(passages)
    # A few questions are asked often and most are asked rarely.
    weights = [1 / rank for rank in range(1, len(questions) + 1)]
    prompt_cache, answers = PromptCacheModel(), AnswerCache("demo")
    audience = {"all"}
    clock, calls, live = 0.0, 0, Usage()
    output = estimate(SHORT_ANSWER if levers.short_json else LONG_ANSWER)
    for number in range(day.questions):
        clock += rng.expovariate(day.questions / (day.hours * 3600))
        question = rng.choices(questions, weights)[0]
        wide, reranked = passages[question]
        if rng.random() > day.repeat_share:
            question += f" (case {number})"  # Same topic, but worded for one case.
        if levers.answer_cache and answers.get(question, audience, clock):
            continue
        request = build_request(
            question,
            reranked if levers.rerank else wide,
            AS_OF + timedelta(seconds=clock),
            timestamp_first=not levers.static_first,
        )
        live += prompt_cache.usage(request, output, clock)
        answers.put(question, audience, True, clock)
        calls += 1

    record = report_records(build_database())[0]["modelInput"]
    record_text = record["system"][0]["text"] + record["messages"][0]["content"][0]["text"]
    record_input = estimate(record_text)
    record_output = estimate(SHORT_REPORT if levers.short_json else LONG_REPORT)
    reports = Usage(input=day.reports * record_input, output=day.reports * record_output)
    cost = live.cost(rates) + reports.cost(rates, batch=levers.batch_reports)
    cached = live.cache_read + live.cache_write
    return {
        "dollars": cost,
        "model_calls": calls + day.reports,
        "cache_hit_share": live.cache_read / cached if cached else 0.0,
        "live_usage": live,
    }


def compare(day: Day | None = None, rates: Rates | None = None) -> list[dict[str, Any]]:
    day, rates = day or Day(), rates or Rates()
    retriever, audience = Retriever(load_corpus()), {"all"}
    passages = {
        q["question"]: (
            retriever.candidates(q["question"], audience, 8),
            [c for c, _ in retriever.search(q["question"], audience)],
        )
        for q in load_questions()
    }
    rows: list[dict[str, Any]] = []
    for name, levers in STEPS:
        result = run_day(day, levers, rates, passages)
        first = rows[0]["dollars"] if rows else result["dollars"]
        rows.append({"step": name, **result, "saved": 1 - result["dollars"] / first})
    return rows
