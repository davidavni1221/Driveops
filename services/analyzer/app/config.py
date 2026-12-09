"""Settings from environment variables (see .env.example). Tests pass their own."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    # In Docker this is /data/analyzer.db (a volume); locally a file in the current folder.
    db_path: str = "analyzer.db"
    # Telemetry's internal address: the run and its logs come from there.
    telemetry_url: str = "http://localhost:8001"
    # Claude on Amazon Bedrock. On EC2 the credentials come from the IAM role.
    aws_region: str = "us-east-1"
    llm_model: str = "anthropic.claude-opus-5-5"
    # How hard the model thinks: low | medium | high. Higher = slower and more expensive.
    llm_effort: str = "medium"
    # Spec §5: the LLM call gives up after 20 s → AI_UNAVAILABLE.
    llm_timeout_seconds: float = 20
    # If the model declines a request, the SDK retries it on this model. Empty = off.
    llm_fallback_model: str = "anthropic.claude-opus-4-8"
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
            db_path=os.getenv("ANALYZER_DB_PATH", cls.db_path),
            telemetry_url=os.getenv("TELEMETRY_URL", cls.telemetry_url),
            aws_region=os.getenv("AWS_REGION", cls.aws_region),
            llm_model=os.getenv("LLM_MODEL", cls.llm_model),
            llm_effort=os.getenv("LLM_EFFORT", cls.llm_effort),
            llm_timeout_seconds=float(os.getenv("LLM_TIMEOUT_SECONDS", cls.llm_timeout_seconds)),
            llm_fallback_model=os.getenv("LLM_FALLBACK_MODEL", cls.llm_fallback_model),
            ragflow_url=os.getenv("RAGFLOW_URL", cls.ragflow_url),
            ragflow_api_key=os.getenv("RAGFLOW_API_KEY", ""),
            runbooks_dataset=os.getenv("RAGFLOW_RUNBOOKS_DATASET", cls.runbooks_dataset),
            incidents_dataset=os.getenv("RAGFLOW_INCIDENTS_DATASET", cls.incidents_dataset),
            similarity_threshold=float(
                os.getenv("RAG_SIMILARITY_THRESHOLD", cls.similarity_threshold)
            ),
            keyword_weight=float(os.getenv("RAG_KEYWORD_WEIGHT", cls.keyword_weight)),
        )
