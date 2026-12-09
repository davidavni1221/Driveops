import sys
from pathlib import Path

import pytest

# The simulator's generator is used as test data: the extraction must find the faults
# the scenarios inject. It is test-only (requirements-dev.txt), never used by the service.
SIMULATOR = Path(__file__).resolve().parents[3] / "simulator"
sys.path.append(str(SIMULATOR))  # last: its "app" must not shadow ours


@pytest.fixture(scope="session")
def scenarios():
    from generator.models import load_all

    return load_all()


@pytest.fixture(scope="session")
def generated(scenarios):
    """name → seed → GeneratedRun, built once (3,000 lines per stage, like production)."""
    from generator.build import generate

    cache: dict[tuple[str, int], object] = {}

    def get(name: str, seed: int = 1):
        if (name, seed) not in cache:
            cache[(name, seed)] = generate(scenarios[name], seed)
        return cache[(name, seed)]

    return get


@pytest.fixture(autouse=True)
def _in_tmp_dir(tmp_path, monkeypatch):
    """Run every test in an empty folder: the default "analyzer.db" lands there."""
    monkeypatch.chdir(tmp_path)
