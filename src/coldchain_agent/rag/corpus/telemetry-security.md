---
audience: all
---
# Telemetry security

## Device keys

Each sensor signs its readings with its own key. If a sensor is stolen, revoke that one key. Other sensors are not affected.

## Rejected readings

The gateway rejects readings with a bad signature, an old timestamp or a repeated sequence number. More than ten rejections in an hour from one sensor opens a security incident.

## Key rotation

Rotate device keys every twelve months and after any depot break-in. Rotation needs the sensor to be at a depot and online.
