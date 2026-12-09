"""Settings from environment variables (see .env.example). Tests pass their own."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    # RAGFlow's HTTP API (port 9380). On EC2 RAGFlow runs next to our containers.
    ragflow_url: str = "http://localhost:9380"
    # Created in RAGFlow's UI (avatar → API). Empty → the memory is "not configured".
    ragflow_api_key: str = ""
    # The two datasets, created once in RAGFlow's UI with the Titan embedding model.
    runbooks_dataset: str = "drivetrace-runbooks"
    incidents_dataset: str = "drivetrace-incidents"
    # Retrieval: a chunk needs at least this score; keyword vs. meaning mix (0.7 = default).
    similarity_threshold: float = 0.2
    keyword_weight: float = 0.5
    top_runbooks: int = 3
    top_incidents: int = 3

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            ragflow_url=os.getenv("RAGFLOW_URL", cls.ragflow_url),
            ragflow_api_key=os.getenv("RAGFLOW_API_KEY", ""),
            runbooks_dataset=os.getenv("RAGFLOW_RUNBOOKS_DATASET", cls.runbooks_dataset),
            incidents_dataset=os.getenv("RAGFLOW_INCIDENTS_DATASET", cls.incidents_dataset),
            similarity_threshold=float(
                os.getenv("RAG_SIMILARITY_THRESHOLD", cls.similarity_threshold)
            ),
            keyword_weight=float(os.getenv("RAG_KEYWORD_WEIGHT", cls.keyword_weight)),
        )
