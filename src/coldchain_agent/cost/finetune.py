"""Fine-tuning as a cost lever: teach the format once instead of sending it every time.

A tuned model no longer needs the long rules and worked examples. The catch is that training and
storing a custom model cost money, and prompt caching already makes a long prefix cheap. So
`break_even` compares tuning with a cached prompt, not with a naive one.

Which models can be tuned changes. When this was written (December 2026) the Bedrock guide listed
Amazon Nova, Meta Llama and Claude 3 Haiku, not the current Claude models. Tuning may therefore
mean changing model, which is why it comes last on the list of levers.
"""

from __future__ import annotations

import itertools
import json
import math
import random
from pathlib import Path
from typing import Any

from ..planner import Plan
from ..security.pii import find
from ..semantic.model import MetricQuery, SemanticModel

SHORT_SYSTEM = "Turn the question into a cold-chain query plan. Reply with JSON only."
WINDOWS = [("", None), (" in the last 7 days", 7), (" over the last 30 days", 30)]
TEMPLATES = ["Give me the {m}{by}{f}{w}", "What was the {m}{by}{f}{w}?", "{m}{by}{f}{w}, please"]


def training_examples(model: SemanticModel, count: int = 300, seed: int = 3) -> list[Any]:
    """Generate question and plan pairs from the semantic model.

    These are templates, enough to test the pipeline. For a real run, use questions that people
    asked and plans that a reviewer approved.
    """
    dimensions = {n: d for n, d in model.dimensions.items() if not d.sensitive}
    filters: list[tuple[str, str] | None] = [None]
    filters += [(n, v) for n, d in dimensions.items() for v in d.values]
    options = [
        (template, name, phrase, by, only, window)
        for template, (name, metric), by, only, window in itertools.product(
            TEMPLATES, model.metrics.items(), [None, *dimensions], filters, WINDOWS
        )
        for phrase in metric.synonyms[:2]
        if not (by and only and by == only[0])
    ]
    random.Random(seed).shuffle(options)  # noqa: S311 - sampling, not cryptography
    examples = []
    for template, name, phrase, by, only, (window, days) in options[:count]:
        question = template.format(
            m=phrase,
            by=f" by {dimensions[by].synonyms[0]}" if by else "",
            f=f" for {only[1]}" if only else "",
            w=window,
        )
        query = MetricQuery(
            metric=name,
            dimensions=[by] if by else [],
            filters={only[0]: only[1]} if only else {},
            last_days=days,
        )
        examples.append((question, Plan(metric_query=query)))
    return examples


def write_dataset(examples: list[Any], path: Path, held_out_questions: set[str]) -> int:
    """Write Bedrock's conversation JSONL. Refuses evaluation questions and personal data."""
    lines = []
    for question, plan in examples:
        if question.lower() in {q.lower() for q in held_out_questions}:
            raise ValueError("an evaluation question is in the training data")
        if find(question):
            raise ValueError("personal data is in the training data")
        reply = json.dumps(plan.model_dump(exclude_defaults=True), separators=(",", ":"))
        lines.append(
            json.dumps(
                {
                    "schemaVersion": "bedrock-conversation-2024",
                    "system": [{"text": SHORT_SYSTEM}],
                    "messages": [
                        {"role": "user", "content": [{"text": question}]},
                        {"role": "assistant", "content": [{"text": reply}]},
                    ],
                }
            )
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return len(lines)


def break_even(
    *, prompted_cost: float, tuned_cost: float, monthly_fixed: float, training: float, months: int
) -> float:
    """Requests per month at which tuning pays for itself within `months`.

    `prompted_cost` and `tuned_cost` are dollars per request. Returns infinity if the tuned
    model is not cheaper per request.
    """
    saving = prompted_cost - tuned_cost
    if saving <= 0:
        return math.inf
    return (monthly_fixed + training / months) / saving
