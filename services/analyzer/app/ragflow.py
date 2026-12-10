"""HTTP client for RAGFlow, the incident memory (storage, chunking, embedding, search).

RAGFlow does the embedding itself, with the model chosen for each dataset in its UI
(Bedrock Titan). We send documents and questions as text and get chunks back.

RAGFlow answers HTTP 200 with {"code": 0, "data": ...} on success and a non-zero
"code" on failure, so both the HTTP status and "code" are checked.
"""

import httpx

from shared.errors import AppError, DependencyUnavailableError
from shared.request_id import outgoing_headers

TIMEOUT_SECONDS = 10


class KnowledgeNotConfiguredError(AppError):
    """No API key, or a dataset was not created yet. Retrying won't help until someone fixes it."""

    status_code = 503
    code = "KNOWLEDGE_NOT_CONFIGURED"


# RAGFlow's largest page. A bigger page_size is not an error: it silently returns 10.
PAGE_SIZE = 100


class RagflowClient:
    def __init__(self, base_url: str, api_key: str, transport: httpx.BaseTransport | None = None):
        self.api_key = api_key
        self.http = httpx.Client(
            base_url=base_url,
            timeout=TIMEOUT_SECONDS,
            transport=transport,
            headers={"Authorization": f"Bearer {api_key}"},
        )

    def close(self) -> None:
        self.http.close()

    def _call(self, method: str, path: str, **kwargs):
        if not self.api_key:
            raise KnowledgeNotConfiguredError("RAGFLOW_API_KEY is not set")
        try:
            response = self.http.request(method, path, headers=outgoing_headers(), **kwargs)
        except httpx.HTTPError as exc:
            raise DependencyUnavailableError(
                f"ragflow unavailable: {type(exc).__name__}", code="KNOWLEDGE_UNAVAILABLE"
            ) from exc
        if response.status_code in (401, 403):
            raise KnowledgeNotConfiguredError("RAGFlow refused the API key")
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code >= 400 or body.get("code", 0) != 0:
            message = body.get("message") or f"HTTP {response.status_code}"
            raise DependencyUnavailableError(f"ragflow: {message}", code="KNOWLEDGE_UNAVAILABLE")
        return body.get("data")

    # --- datasets and documents ---------------------------------------------------

    def dataset_id(self, name: str) -> str:
        """The id of a dataset created in RAGFlow's UI. Missing → not configured."""
        datasets = self._call("GET", "/api/v1/datasets", params={"name": name}) or []
        for dataset in datasets:
            if dataset.get("name") == name:
                return dataset["id"]
        raise KnowledgeNotConfiguredError(f"create the dataset {name!r} in RAGFlow first")

    def documents(self, dataset_id: str, keywords: str | None = None) -> list[dict]:
        """Every document in the dataset, page by page."""
        docs: list[dict] = []
        page = 1
        while True:
            params = {"page": page, "page_size": PAGE_SIZE}
            if keywords:
                params["keywords"] = keywords
            data = self._call("GET", f"/api/v1/datasets/{dataset_id}/documents", params=params)
            # The list comes either as {"docs": [...], "total": n} or as a plain list.
            batch = data.get("docs", []) if isinstance(data, dict) else (data or [])
            docs.extend(batch)
            total = data.get("total") if isinstance(data, dict) else None
            if len(batch) < PAGE_SIZE or (total is not None and len(docs) >= total):
                return docs
            page += 1

    def upload(self, dataset_id: str, filename: str, text: str) -> str:
        """Upload one text document; returns its id. Parsing is a separate call."""
        files = {"file": (filename, text.encode(), "text/markdown")}
        data = self._call("POST", f"/api/v1/datasets/{dataset_id}/documents", files=files)
        return data[0]["id"]

    def set_metadata(self, dataset_id: str, document_id: str, meta: dict) -> None:
        path = f"/api/v1/datasets/{dataset_id}/documents/{document_id}"
        self._call("PATCH", path, json={"meta_fields": meta})

    def parse(self, dataset_id: str, document_ids: list[str]) -> None:
        """Start chunking + embedding. RAGFlow does it in the background."""
        path = f"/api/v1/datasets/{dataset_id}/chunks"
        self._call("POST", path, json={"document_ids": document_ids})

    # --- search -------------------------------------------------------------------

    def retrieve(
        self,
        question: str,
        dataset_ids: list[str],
        *,
        top: int,
        similarity_threshold: float,
        keyword_weight: float,
    ) -> list[dict]:
        """Chunks most similar to the question: keyword score and meaning score, mixed."""
        body = {
            "question": question,
            "dataset_ids": dataset_ids,
            "page": 1,
            "page_size": top,
            "similarity_threshold": similarity_threshold,
            "keywords_similarity_weight": keyword_weight,
        }
        data = self._call("POST", "/api/v1/retrieval", json=body) or {}
        return data.get("chunks", [])
