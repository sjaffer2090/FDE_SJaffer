"""Retrieve wide, rerank, then keep only the chunks worth paying for.

Stage 1 aims for recall: two cheap searches, merged, return about 20 candidates.
Stage 2 aims for precision: a reranker reads each candidate next to the question.
Stage 3 controls cost: weak and duplicate chunks are dropped, within a token budget.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from importlib.resources import files
from typing import Any, Protocol

import yaml

from ..security import prompt_guard
from ..tokens import estimate

# fmt: off
STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for", "from", "how",
    "i", "if", "in", "is", "it", "its", "long", "much", "my", "of", "on", "or", "our", "should",
    "that", "the", "to", "up", "was", "we", "what", "when", "where", "which", "who", "why",
    "will", "with", "you", "your",
})
# fmt: on


@dataclass(frozen=True)
class Chunk:
    id: str  # document#heading
    title: str
    text: str
    audience: str

    @property
    def content(self) -> str:
        return f"{self.title}\n{self.text}"


def load_corpus() -> list[Chunk]:
    """Split each document at its headings, so a chunk is one complete rule."""
    chunks = []
    folder = files("coldchain_agent.rag").joinpath("corpus")
    for path in sorted(folder.iterdir(), key=lambda p: p.name):
        _, header, body = path.read_text(encoding="utf-8").split("---\n", 2)
        audience = yaml.safe_load(header)["audience"]
        title, *sections = re.split(r"^## ", body, flags=re.MULTILINE)
        document = title.strip().removeprefix("# ")
        for section in sections:
            heading, _, text = section.partition("\n")
            slug = re.sub(r"\W+", "-", heading.lower()).strip("-")
            name = path.name.removesuffix(".md")
            # The document title goes into every chunk. Without it, the "Temperature range"
            # chunks for vaccines, seafood and dairy are close to identical.
            chunks.append(Chunk(f"{name}#{slug}", f"{document}: {heading}", text.strip(), audience))
    return chunks


def terms(text: str) -> list[str]:
    """Lowercase words without stopwords, with common English endings removed."""
    words = [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOPWORDS]
    return [re.sub(r"(ies|ing|ed|es|s|e)$", "", w) if len(w) > 4 else w for w in words]


class Reranker(Protocol):
    # Scores run from 0 to 1, but each model uses that range differently, so every reranker
    # carries its own "not relevant" floor.
    min_score: float

    def score(self, question: str, chunks: Sequence[Chunk]) -> list[float]: ...


class LexicalReranker:
    """Offline reranker: how much of the question does the chunk cover?

    BM25 adds up term matches, so a chunk that repeats one word can beat a chunk that mentions
    everything. This score rewards coverage, weights rare words, and counts title matches double.
    """

    min_score = 0.15

    def __init__(self, corpus: Sequence[Chunk]) -> None:
        self._documents = Counter(t for c in corpus for t in set(terms(c.content)))
        self._size = len(corpus)

    def _weight(self, term: str) -> float:
        return math.log(1 + self._size / (1 + self._documents[term]))

    def score(self, question: str, chunks: Sequence[Chunk]) -> list[float]:
        wanted = set(terms(question))
        total = sum(self._weight(t) for t in wanted) or 1.0
        scores = []
        for chunk in chunks:
            body, title = set(terms(chunk.text)), set(terms(chunk.title))
            covered = sum(self._weight(t) for t in wanted & (body | title))
            in_title = sum(self._weight(t) for t in wanted & title)
            scores.append((covered + in_title) / (2 * total))
        return scores


class BedrockReranker:
    """Cross-encoder reranking through the Amazon Bedrock Rerank API.

    `client` is boto3.client("bedrock-agent-runtime"). Set `min_score` from your own labelled
    questions; the default is only a starting point.
    """

    def __init__(self, client: Any, model_arn: str, min_score: float = 0.1) -> None:
        self.min_score = min_score
        self._client = client
        self._model_arn = model_arn

    def score(self, question: str, chunks: Sequence[Chunk]) -> list[float]:
        response = self._client.rerank(
            queries=[{"type": "TEXT", "textQuery": {"text": question}}],
            sources=[
                {
                    "type": "INLINE",
                    "inlineDocumentSource": {"type": "TEXT", "textDocument": {"text": c.content}},
                }
                for c in chunks
            ],
            rerankingConfiguration={
                "type": "BEDROCK_RERANKING_MODEL",
                "bedrockRerankingConfiguration": {
                    "modelConfiguration": {"modelArn": self._model_arn},
                    "numberOfResults": len(chunks),
                },
            },
        )
        scores = [0.0] * len(chunks)
        for result in response["results"]:
            scores[result["index"]] = float(result["relevanceScore"])
        return scores


class CrossEncoderReranker:
    """Small open cross-encoder that runs on a laptop CPU (`uv sync --extra rerank`).

    The first use downloads about 80 MB from Hugging Face. The model is Apache-2.0 licensed.
    """

    def __init__(
        self, model: str = "Xenova/ms-marco-MiniLM-L-6-v2", min_score: float = 0.02
    ) -> None:
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self.min_score = min_score
        self._encoder = TextCrossEncoder(model_name=model)

    def score(self, question: str, chunks: Sequence[Chunk]) -> list[float]:
        logits = self._encoder.rerank(question, [c.content for c in chunks])
        return [1 / (1 + math.exp(-x)) for x in logits]


class Retriever:
    def __init__(self, corpus: Sequence[Chunk], reranker: Reranker | None = None) -> None:
        self.corpus = [c for c in corpus if not prompt_guard.screen(c.content)]
        self.reranker = reranker or LexicalReranker(self.corpus)
        self._terms = [Counter(terms(c.content)) for c in self.corpus]
        self._grams = [self._trigrams(c.content) for c in self.corpus]
        self._frequency = Counter(t for doc in self._terms for t in doc)
        self._mean_length = sum(d.total() for d in self._terms) / max(len(self._terms), 1)

    @staticmethod
    def _trigrams(text: str) -> Counter[str]:
        clean = f" {' '.join(re.findall(r'[a-z0-9]+', text.lower()))} "
        return Counter(clean[i : i + 3] for i in range(len(clean) - 2))

    def _bm25(self, question: str, i: int, k1: float = 1.5, b: float = 0.75) -> float:
        document, score = self._terms[i], 0.0
        for term in set(terms(question)):
            count = document[term]
            if count:
                n = self._frequency[term]
                idf = math.log(1 + (len(self.corpus) - n + 0.5) / (n + 0.5))
                norm = k1 * (1 - b + b * document.total() / self._mean_length)
                score += idf * count * (k1 + 1) / (count + norm)
        return score

    def _similarity(self, question: Counter[str], i: int) -> float:
        document = self._grams[i]
        dot = sum(n * document[g] for g, n in question.items())
        sizes = math.sqrt(
            sum(n * n for n in question.values()) * sum(n * n for n in document.values())
        )
        return dot / sizes if sizes else 0.0

    def candidates(self, question: str, audiences: set[str], k: int = 20) -> list[Chunk]:
        """Merge keyword and character-level search with reciprocal rank fusion.

        The audience filter runs first. Filtering afterwards would let restricted chunks push
        permitted ones out of the list, and would leak that they exist.
        """
        visible = [i for i, c in enumerate(self.corpus) if c.audience in audiences]
        grams = self._trigrams(question)
        keyword = {i: self._bm25(question, i) for i in visible}
        fuzzy = {i: self._similarity(grams, i) for i in visible}
        fused: Counter[int] = Counter()
        for scores in (keyword, fuzzy):
            for rank, i in enumerate(sorted(visible, key=lambda i, s=scores: -s[i])):  # type: ignore[misc]
                if scores[i] > 0:
                    fused[i] += 1 / (60 + rank)  # type: ignore[assignment]
        return [self.corpus[i] for i, _ in fused.most_common(k)]

    def search(
        self,
        question: str,
        audiences: set[str],
        *,
        keep: int = 3,
        relative_cutoff: float = 0.6,
        prior_weight: float = 0.1,
        token_budget: int = 400,
    ) -> list[tuple[Chunk, float]]:
        """Return the few chunks worth sending to a model, best first.

        An empty list means "we have no document on this", which is better than sending the
        least bad chunk and inviting a made-up answer.
        """
        pool = self.candidates(question, audiences)
        # Keep a little of the first-stage order. It breaks ties, and it rescues chunks that the
        # reranker underrates because the question is wordy.
        scored = [
            (chunk, score + prior_weight / rank)
            for rank, (chunk, score) in enumerate(
                zip(pool, self.reranker.score(question, pool), strict=True), 1
            )
            if score >= self.reranker.min_score
        ]
        ranked = sorted(scored, key=lambda pair: -pair[1])
        chosen: list[tuple[Chunk, float]] = []
        spent = 0
        for chunk, score in ranked:
            if len(chosen) == keep or score < relative_cutoff * ranked[0][1]:
                break
            size = estimate(chunk.content)
            words = set(terms(chunk.text))
            duplicate = any(len(words & set(terms(c.text))) > 0.8 * len(words) for c, _ in chosen)
            if not duplicate and spent + size <= token_budget:
                chosen.append((chunk, score))
                spent += size
        return chosen
