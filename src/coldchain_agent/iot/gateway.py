"""Accept telemetry only from known devices, once, and on time."""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Reading:
    sensor_id: str
    sequence: int
    recorded_at: int  # Unix seconds
    temp_c: float


def device_key(master_key: bytes, sensor_id: str) -> bytes:
    """Derive one key per device, so a stolen sensor exposes only itself."""
    return hmac.new(master_key, b"telemetry-v1:" + sensor_id.encode(), hashlib.sha256).digest()


def sign(reading: Reading, key: bytes) -> str:
    body = json.dumps(asdict(reading), sort_keys=True, separators=(",", ":"))
    return hmac.new(key, body.encode(), hashlib.sha256).hexdigest()


class Gateway:
    def __init__(self, master_key: bytes, sensors: set[str], max_skew_seconds: int = 300) -> None:
        if len(master_key) < 32:
            raise ValueError("master key must be at least 32 bytes")
        self._master_key = master_key
        self._sensors = sensors
        self._max_skew = max_skew_seconds
        self._last_sequence: dict[str, int] = {}

    def accept(self, reading: Reading, signature: str, now: int) -> str:
        """Return "accepted" or the reason for rejection."""
        if reading.sensor_id not in self._sensors:
            return "unknown_device"
        expected = sign(reading, device_key(self._master_key, reading.sensor_id))
        if not hmac.compare_digest(expected, signature):
            return "bad_signature"
        if abs(now - reading.recorded_at) > self._max_skew:
            return "stale"
        if reading.sequence <= self._last_sequence.get(reading.sensor_id, -1):
            return "replay"
        self._last_sequence[reading.sensor_id] = reading.sequence
        return "accepted"
