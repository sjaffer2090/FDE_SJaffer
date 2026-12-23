import random
from dataclasses import replace

import pytest

from coldchain_agent.iot.anomaly import benchmark, detect, simulate
from coldchain_agent.iot.gateway import Gateway, Reading, device_key, sign

MASTER, NOW = b"m" * 32, 1_770_000_000
READING = Reading("S01", 1, NOW, 4.0)


def signed(reading, sensor=None):
    return sign(reading, device_key(MASTER, sensor or reading.sensor_id))


def test_gateway_accepts_once_then_rejects_the_replay():
    gateway = Gateway(MASTER, {"S01"})
    assert gateway.accept(READING, signed(READING), NOW) == "accepted"
    assert gateway.accept(READING, signed(READING), NOW) == "replay"


@pytest.mark.parametrize(
    ("reading", "signature", "now", "reason"),
    [
        (replace(READING, sensor_id="S99"), signed(READING), NOW, "unknown_device"),
        (replace(READING, temp_c=1.0), signed(READING), NOW, "bad_signature"),
        (READING, signed(READING, "S02"), NOW, "bad_signature"),
        (READING, signed(READING), NOW + 301, "stale"),
        (READING, signed(READING), NOW - 301, "stale"),
    ],
)
def test_gateway_rejects(reading, signature, now, reason):
    assert Gateway(MASTER, {"S01", "S02"}).accept(reading, signature, now) == reason


def test_a_rejected_reading_does_not_use_up_its_sequence_number():
    gateway = Gateway(MASTER, {"S01"})
    gateway.accept(replace(READING, sequence=50), "forged", NOW)
    assert gateway.accept(READING, signed(READING), NOW) == "accepted"


def test_short_master_key_is_refused():
    with pytest.raises(ValueError, match="32 bytes"):
        Gateway(b"short", set())


def test_detector_quality_on_simulated_faults():
    rates = benchmark(runs_per_kind=300)
    assert rates["false_alarm"] <= 0.02
    assert min(rates["spike"], rates["frozen"], rates["drift"]) >= 0.65


def test_detector_edge_cases():
    assert detect([4.0] * 5) == []
    assert "frozen" in {f.kind for f in detect([4.0] * 24)}
    with pytest.raises(ValueError, match="unknown kind"):
        simulate("melted", random.Random(0))
