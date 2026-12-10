"""Routine lines between the per-second lines: more haystack around the root cause.

Includes harmless WARN lines on purpose (about 1 in 60 seconds), so "find the first
WARN" is not enough to find the cause, as in real logs. They repeat often enough
that the Analyzer sees them as routine, even in a short log.
"""

import random

from generator.models import Stage


def noise_line(stage: Stage, rng: random.Random) -> str:
    """One routine line without timestamp."""
    roll = rng.random()

    if stage == "UPLOAD":
        if roll < 0.4:
            return "INFO [upload] heartbeat"
        if roll < 0.8:
            return f"INFO [upload] throughput mbps={rng.uniform(80, 120):.1f}"
        return f"WARN [upload] slow ack ms={rng.randint(700, 1500)}"

    if roll < 0.4:
        return "INFO [pipeline] heartbeat"
    if roll < 0.8:
        return f"INFO [pipeline] segment written segment={rng.randint(1, 9999)}"
    return f"WARN [pipeline] queue depth high depth={rng.randint(50, 90)}"
