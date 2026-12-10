"""An in-memory stand-in for RAGFlow's HTTP API, plugged into httpx via MockTransport.

Covers what the Analyzer uses: list datasets, list/upload documents, set metadata,
parse, and retrieval. Retrieval scores by shared words only (no embeddings), which is
enough to test our query, parsing and re-ranking code without a real server.
"""

import json
import re

import httpx

from app.ragflow import RagflowClient

API_KEY = "test-key"
INGESTION = {"UNSTART": "PENDING", "DONE": "COMPLETED", "FAIL": "FAILED"}


def words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


class FakeRagflow:
    def __init__(self, datasets=("drivetrace-runbooks", "drivetrace-incidents")):
        self.datasets = {f"ds-{i}": name for i, name in enumerate(datasets)}
        self.docs: dict[str, dict] = {}  # doc id → {dataset, name, text, meta, run}
        self.down = False  # True: every call fails to connect
        self.error_code = 0  # non-zero: HTTP 200 with {"code": error_code}, like RAGFlow
        self.requests: list[httpx.Request] = []

    def client(self, api_key: str = API_KEY) -> RagflowClient:
        return RagflowClient("http://ragflow", api_key, transport=httpx.MockTransport(self.handle))

    def in_dataset(self, name: str) -> list[dict]:
        ids = [i for i, n in self.datasets.items() if n == name]
        return [d for d in self.docs.values() if d["dataset"] in ids]

    # --- the HTTP side ---------------------------------------------------------------

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            raise httpx.ConnectError("connection refused", request=request)
        if request.headers.get("Authorization") != f"Bearer {API_KEY}":
            return httpx.Response(401, json={"code": 401, "message": "invalid key"})
        if self.error_code:
            return httpx.Response(200, json={"code": self.error_code, "message": "boom"})

        path, method = request.url.path, request.method
        if path == "/api/v1/datasets" and method == "GET":
            name = request.url.params.get("name")
            data = [{"id": i, "name": n} for i, n in self.datasets.items() if n == name or not name]
            return self.ok(data)
        if path == "/api/v1/retrieval":
            return self.ok({"chunks": self.retrieve(json.loads(request.content))})
        match = re.fullmatch(r"/api/v1/datasets/([^/]+)/(documents|chunks)(?:/([^/]+))?", path)
        if not match or match.group(1) not in self.datasets:
            return httpx.Response(200, json={"code": 102, "message": "no such dataset"})
        dataset, kind, doc_id = match.groups()
        if kind == "documents" and method == "GET":
            docs = [
                {"id": i, "name": d["name"], "ingestion_status": INGESTION[d["run"]]}
                for i, d in self.docs.items()
                if d["dataset"] == dataset
            ]
            # Like RAGFlow 1.0: pages of at most 100; a bigger page_size gives 10.
            size = int(request.url.params.get("page_size", 30))
            size = size if size <= 100 else 10
            start = (int(request.url.params.get("page", 1)) - 1) * size
            return self.ok({"docs": docs[start : start + size], "total": len(docs)})
        if kind == "documents" and method == "POST":
            name, text = self.parse_upload(request)
            doc_id = f"doc-{len(self.docs)}"
            self.docs[doc_id] = {
                "dataset": dataset,
                "name": name,
                "text": text,
                "meta": {},
                "run": "UNSTART",
            }
            return self.ok([{"id": doc_id, "name": name, "run": "UNSTART"}])
        if kind == "documents" and method == "PATCH":
            self.docs[doc_id]["meta"] = json.loads(request.content)["meta_fields"]
            return self.ok(None)
        if kind == "chunks" and method == "POST":
            for i in json.loads(request.content)["document_ids"]:
                self.docs[i]["run"] = "DONE"  # a real server takes a few seconds
            return self.ok(None)
        return httpx.Response(404, json={"code": 404, "message": "not found"})

    @staticmethod
    def ok(data) -> httpx.Response:
        return httpx.Response(200, json={"code": 0, "data": data})

    @staticmethod
    def parse_upload(request: httpx.Request) -> tuple[str, str]:
        body = request.content.decode()
        name = re.search(r'filename="([^"]+)"', body).group(1)
        text = body.split("\r\n\r\n", 1)[1].rsplit("\r\n--", 1)[0]
        return name, text

    def retrieve(self, body: dict) -> list[dict]:
        question = words(body["question"])
        chunks = []
        for doc_id, doc in self.docs.items():
            if doc["dataset"] not in body["dataset_ids"] or doc["run"] != "DONE":
                continue
            score = len(question & words(doc["text"])) / max(len(question), 1)
            if score >= body["similarity_threshold"]:
                chunks.append({"content": doc["text"], "document_id": doc_id, "similarity": score})
        chunks.sort(key=lambda c: c["similarity"], reverse=True)
        return chunks[: body["page_size"]]
