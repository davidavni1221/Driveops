"""Normal, boring log lines: the haystack the root cause hides in.

Includes rare harmless WARN lines on purpose, so "find the first WARN" is not
enough to find the cause, as in real logs.
"""

import random

from generator.models import Stage


def noise_line(stage: Stage, rng: random.Random, index: int, total: int) -> str:
    """One noise line without timestamp. index/total drive the chunk counter."""
    roll = rng.random()
    chunk = f"chunk={index + 1}/{total}"

    if stage == "COPY":
        if roll < 0.70:
            sensor = rng.choice(("front_cam", "rear_cam", "left_cam", "right_cam", "radar"))
            return f"DEBUG [copy] chunk ok {chunk} sensor={sensor}"
        if roll < 0.85:
            return "INFO [copy] heartbeat"
        if roll < 0.995:
            return f"INFO [copy] throughput mbps={rng.uniform(300, 480):.1f}"
        return f"WARN [copy] temperature high celsius={rng.randint(58, 64)}"

    if stage == "UPLOAD":
        if roll < 0.70:
            return f"DEBUG [upload] chunk ok {chunk}"
        if roll < 0.85:
            return "INFO [upload] heartbeat"
        if roll < 0.995:
            return f"INFO [upload] throughput mbps={rng.uniform(80, 120):.1f}"
        return f"WARN [upload] slow ack ms={rng.randint(700, 1500)}"

    # PIPELINE
    if roll < 0.60:
        return f"INFO [pipeline] segment processed segment={index + 1}"
    if roll < 0.85:
        return f"DEBUG [pipeline] frames decoded count={rng.randint(280, 320)}"
    if roll < 0.995:
        return "INFO [pipeline] heartbeat"
    return f"WARN [pipeline] queue depth high depth={rng.randint(50, 90)}"
