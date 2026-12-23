"""Flag sensors whose correctly signed readings still look wrong.

Signatures prove who sent a reading, not that it is true. A tampered or failing sensor
signs bad values perfectly well, so this second check looks at how the values behave.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median


@dataclass(frozen=True)
class Finding:
    kind: str
    index: int


def detect(
    temps: Sequence[float], *, z_limit: float = 6.0, frozen_run: int = 8, drift_limit: float = 2.0
) -> list[Finding]:
    """Look for spikes, frozen values and slow drift.

    Median and MAD are used instead of mean and standard deviation because one extreme
    reading would otherwise hide itself by inflating the spread.
    """
    if len(temps) < 12:
        return []
    findings: list[Finding] = []
    centre = median(temps)
    spread = max(1.4826 * median(abs(t - centre) for t in temps), 0.1)
    findings += [
        Finding("spike", i) for i, t in enumerate(temps) if abs(t - centre) / spread > z_limit
    ]

    run = 1
    for i in range(1, len(temps)):
        run = run + 1 if temps[i] == temps[i - 1] else 1
        if run == frozen_run:
            findings.append(Finding("frozen", i))

    third = len(temps) // 3
    if abs(median(temps[-third:]) - median(temps[:third])) > drift_limit:
        findings.append(Finding("drift", len(temps) - third))
    return findings


def simulate(kind: str, rng: random.Random, length: int = 72) -> list[float]:
    """One sensor's readings: "normal", or with a "spike", "frozen" or "drift" fault."""
    temps = [round(rng.gauss(4.0, 0.4), 2) for _ in range(length)]
    start = rng.randrange(12, length - 24)
    if kind == "spike":
        temps[start] += rng.choice([-1, 1]) * rng.uniform(1.5, 12)
    elif kind == "frozen":
        run = rng.randrange(5, 20)
        temps[start : start + run] = [temps[start]] * run
    elif kind == "drift":
        slope = rng.uniform(0.02, 0.10)
        temps = [round(t + slope * i, 2) for i, t in enumerate(temps)]
    elif kind != "normal":
        raise ValueError(f"unknown kind '{kind}'")
    return temps


def benchmark(runs_per_kind: int = 500, seed: int = 11) -> dict[str, float]:
    """Detection rate per fault, plus the false alarm rate on healthy sensors.

    Fault sizes start small enough that some are missed, so the numbers stay informative.
    """
    rng = random.Random(seed)  # noqa: S311 - simulation
    result = {}
    for kind in ("normal", "spike", "frozen", "drift"):
        flagged = 0
        for _ in range(runs_per_kind):
            kinds = {f.kind for f in detect(simulate(kind, rng))}
            flagged += bool(kinds) if kind == "normal" else kind in kinds
        result["false_alarm" if kind == "normal" else kind] = flagged / runs_per_kind
    return result
