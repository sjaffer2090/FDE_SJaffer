"""Compare plain retrieval with retrieve-then-rerank on labelled questions."""

from __future__ import annotations

from importlib.resources import files
from typing import Any

import yaml

from ..tokens import estimate
from .retriever import Chunk, Retriever, load_corpus


def load_questions() -> list[dict[str, Any]]:
    text = files("coldchain_agent.rag").joinpath("questions.yaml").read_text(encoding="utf-8")
    questions: list[dict[str, Any]] = yaml.safe_load(text)
    return questions


def _measure(results: list[tuple[list[str], list[Chunk]]]) -> dict[str, float]:
    answerable = [(gold, chunks) for gold, chunks in results if gold]
    hits = ranks = useful = sent = 0.0
    for gold, chunks in answerable:
        positions = [i for i, c in enumerate(chunks, 1) if c.id in gold]
        hits += bool(positions)
        ranks += 1 / positions[0] if positions else 0
        useful += len(positions)
        sent += len(chunks)
    unanswerable = [chunks for gold, chunks in results if not gold]
    return {
        "hit_rate": hits / len(answerable),
        "mrr": ranks / len(answerable),
        "precision": useful / sent if sent else 0.0,
        "context_tokens": sum(estimate(c.content) for _, cs in answerable for c in cs)
        / len(answerable),
        "correctly_empty": sum(not c for c in unanswerable) / len(unanswerable),
    }


def compare(split: str, retriever: Retriever | None = None) -> dict[str, dict[str, float]]:
    """Score one split. Weights were set on "tuning"; "held_out" is the fair result."""
    retriever = retriever or Retriever(load_corpus())
    questions = [q for q in load_questions() if q["split"] == split]
    audience = {"all"}

    def plain(k: int) -> dict[str, float]:
        return _measure(
            [(q["answers"], retriever.candidates(q["question"], audience, k)) for q in questions]
        )

    return {
        "top 8, no rerank": plain(8),
        "top 3, no rerank": plain(3),
        "top 20, rerank, keep up to 3": _measure(
            [
                (q["answers"], [c for c, _ in retriever.search(q["question"], audience)])
                for q in questions
            ]
        ),
    }
