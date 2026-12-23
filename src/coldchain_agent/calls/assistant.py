"""Help a support agent during a live call: facts so far, a suggestion, and a dispatch decision.

The suggestion updates after every sentence. Extraction may be done by a model, but the dispatch
decision is a short list of rules in code, because it sends people and moves medicine. The human
agent always has the last word.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from importlib.resources import files
from typing import Any, Literal, Protocol

import yaml
from pydantic import BaseModel, ConfigDict

from ..data import PRODUCTS
from ..rag.retriever import Retriever
from ..security.pii import redact

Decision = Literal[
    "emergency",
    "quarantine_load",
    "send_replacement_trailer",
    "send_engineer",
    "guide_by_phone",
    "ask_more",
]
HOLD_MINUTES = 90  # How long a closed trailer keeps its temperature (trailer-breakdown.md).
ENGINEER_MINUTES = 45  # Typical time for an engineer to arrive and fix the unit.
NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "half an": 0.5, "an": 1}


class Facts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    danger: bool = False
    product: str | None = None
    cooling: Literal["running", "stopped"] | None = None
    temperature: float | None = None
    minutes_stopped: int | None = None


class Suggestion(BaseModel):
    decision: Decision
    reason: str
    next_question: str | None = None
    guidance: str = ""
    sources: list[str] = []
    facts: Facts


class Extractor(Protocol):
    def extract(self, transcript: str) -> Facts: ...


class RuleExtractor:
    """Offline extractor. A model-backed one would return the same validated `Facts`."""

    PRODUCT_WORDS = {  # noqa: RUF012 - constant
        "vaccines": r"\bvaccines?\b",
        "seafood": r"\b(seafood|fish|prawns)\b",
        "dairy": r"\b(dairy|milk|cheese|yoghurt)\b",
    }

    def extract(self, transcript: str) -> Facts:
        text = transcript.lower()
        temperatures = re.findall(r"\b(minus |-)?(\d{1,2}(?:\.\d)?) degrees", text)
        temperature = None
        if temperatures:
            sign, value = temperatures[-1]  # The latest reading is the one that counts.
            temperature = -float(value) if sign else float(value)
        cooling: Literal["running", "stopped"] | None = None
        if re.search(
            r"\b(stopped|died|dead|went off|broken down|won't start)\b"
            r"|\b(not|isn't|no longer|quit) (cooling|working|running)\b",
            text,
        ):
            cooling = "stopped"
        elif re.search(r"\b(running|working|cooling normally)\b", text):
            cooling = "running"
        minutes = None
        if match := re.search(r"\b(\d{1,3}|one|two|three|half an|an) (minutes?|hours?) ago", text):
            amount = float(NUMBER_WORDS.get(match.group(1)) or match.group(1))
            minutes = round(amount * (60 if match.group(2).startswith("hour") else 1))
        # "No smoke" also counts as danger. A needless safety question costs far less than a miss.
        return Facts(
            danger=bool(re.search(r"\b(smoke|fire|flames|burning|crash|accident|injured)\b", text)),
            product=next((p for p, w in self.PRODUCT_WORDS.items() if re.search(w, text)), None),
            cooling=cooling,
            temperature=temperature,
            minutes_stopped=minutes,
        )


def decide(facts: Facts) -> tuple[Decision, str, str | None]:
    """Return (decision, reason, next question). The first rule that fits wins."""
    if facts.danger:
        reason = "Possible danger to people. Get the driver to safety and call emergency services."
        return "emergency", reason, None
    if facts.product is None:
        return "ask_more", "The load is not known yet.", "What are you carrying?"
    if facts.temperature is None:
        question = "What temperature does the display show right now?"
        return "ask_more", "The temperature is not known yet.", question
    _, limit = PRODUCTS[facts.product]
    if facts.temperature > limit:
        reason = f"{facts.temperature:g} degrees is above the {limit:g} degree limit."
        return "quarantine_load", reason, None
    if facts.cooling is None:
        question = "Is the cooling unit still running?"
        return "ask_more", "The state of the cooling unit is not known yet.", question
    if facts.cooling == "running":
        return "guide_by_phone", "The load is in range and the unit is running.", None
    if facts.minutes_stopped is None:
        question = "How long ago did the unit stop?"
        return "ask_more", "The time left is not known yet.", question
    left = HOLD_MINUTES - facts.minutes_stopped
    if left <= ENGINEER_MINUTES:
        reason = f"About {max(left, 0)} minutes of cold left, too short for a repair."
        return "send_replacement_trailer", reason, None
    return "send_engineer", f"About {left} minutes of cold left, enough for a repair.", None


class CallAssistant:
    def __init__(self, retriever: Retriever, extractor: Extractor | None = None) -> None:
        self._retriever = retriever
        self._extractor = extractor or RuleExtractor()
        self.lines: list[str] = []

    def hear(self, line: str) -> Suggestion:
        """Take the next finished sentence and return the current suggestion."""
        self.lines.append(redact(line))  # Personal data goes before anything is stored or sent.
        facts = self._extractor.extract("\n".join(self.lines))
        decision, reason, question = decide(facts)
        search = {
            "quarantine_load": f"{facts.product} above range, quarantine or discard the load",
            "send_replacement_trailer": "moving the load to a replacement trailer",
            "send_engineer": "cooling unit stopped on the road",
            "guide_by_phone": self.lines[-1] + " " + self.lines[0],
        }.get(decision)
        found = self._retriever.search(search, {"all"}, keep=1) if search else []
        return Suggestion(
            decision=decision,
            reason=reason,
            next_question=question,
            guidance=found[0][0].text if found else "",
            sources=[c.id for c, _ in found],
            facts=facts,
        )


def finished_lines(results: Iterable[dict[str, Any]]) -> list[str]:
    """Pick finished sentences from Amazon Transcribe streaming results.

    Transcribe sends the same sentence many times while it is being spoken. Acting on those
    partial results would run the whole pipeline, and pay for it, several times per sentence.
    """
    return [r["Alternatives"][0]["Transcript"] for r in results if not r["IsPartial"]]


def load_calls() -> list[dict[str, Any]]:
    text = files("coldchain_agent.calls").joinpath("transcripts.yaml").read_text(encoding="utf-8")
    calls: list[dict[str, Any]] = yaml.safe_load(text)
    return calls
