# DriveOps — Incident Monitoring for Drive-Data Ingestion

Draft for approval · 02.12.2026 · Course project. All data, logs and runbooks are synthetic; the system does not document or reproduce any company's internal system.

## 1. Business and problem
Autonomous-driving companies such as Mobileye collect large amounts of drive data from test vehicles. A driver hands over a disk at a copy station, and the data is copied, uploaded to the cloud and processed by a pipeline.
When the process gets stuck (a disk can't be read, an upload stops progressing, data validation fails), the drive never reaches its data consumers. An operations engineer has to notice it, collect evidence from several places, and route it to the right team.
**Primary user:** operations engineer. **Secondary:** support teams (stations, infrastructure, data engineering). The driver does not use the system.

## 2. Solution and scope
DriveOps ingests station reports, detects failures (including stalls nobody reported), opens an incident and assigns it to a team, and offers an AI analysis grounded in runbooks.

| In scope | Out of scope |
|---|---|
| 3 simulated stations; stages COPY → UPLOAD → PIPELINE → READY | Real hardware, disks and data transfer |
| 3 failure types, server-side stall detection | Driver and drive management |
| Dashboard, incident handling (assign, acknowledge, notes, resolve) | Automatic fixes or pipeline re-runs |
| AI incident analysis (RAG over runbooks) | Jira, email/SMS notifications |

**The simulator** replaces only the stations and the pipeline. It is controlled from a panel in the UI, so reviewers can trigger scenarios themselves. It sends events through the same API a real station would use. One disk per run; a retry is a new Run.

## 3. User flow (demo scenario)
1. In the simulator panel: station S2, a disk ID, scenario "upload stalls" → Start.
2. The simulator reports: COPY progresses and finishes, UPLOAD starts and then stops progressing.
3. After 60 seconds with no growth in `bytes_uploaded`, the detector raises `UPLOAD_NO_PROGRESS`.
4. An OPEN incident appears on the dashboard, assigned to Infrastructure, showing "last progress" and "last report".
5. The operator opens the incident: timeline and logs, then "Analyze incident".
6. The result shows facts, hypotheses, missing evidence and next checks, with references to events and runbook sections.
7. Acknowledge → reassign if needed → add a note → Resolve (a note is required to resolve).

| Failure | Detection | Default team |
|---|---|---|
| `COPY_READ_ERROR` | Read-error event from the station | Station Support |
| `UPLOAD_NO_PROGRESS` | 60 s (configurable) with no growth in `bytes_uploaded` during an active UPLOAD | Infrastructure |
| `PIPELINE_VALIDATION_FAILED` | Failure event from the validation stage | Data Engineering |

```mermaid
stateDiagram-v2
  [*] --> OPEN
  OPEN --> ACKNOWLEDGED
  ACKNOWLEDGED --> RESOLVED
  OPEN --> RESOLVED
  RESOLVED --> OPEN: recurrence
```

**Rules:**
- Run status (`IN_PROGRESS / FAILED / READY`) is separate from incident status. Resolving an incident does not change the run.
- No progress is a **suspected** stall, not proof of a network failure. The UI therefore shows both the last progress time and the last report time.
- If progress resumes, a "progress resumed" entry is added to the timeline, but the incident is not closed automatically.
- Opening incidents and the initial team assignment are rule-based, not AI, so they keep working when the model is unavailable.

## 4. Service architecture

```mermaid
flowchart LR
  SIM[Simulator] -->|POST events| T[Telemetry Service]
  UI[Web UI] --> O[Operations Service]
  O -->|HTTP: runs, run context| T
  T -->|Outbox → SQS| O
  O --> LLM[LLM API]
  O --> LF[Langfuse]
```

| Service | Responsibility | Owns | Main REST |
|---|---|---|---|
| **Telemetry** | Event ingestion, run state, stall detection, event publishing | stations, runs, events, outbox | `POST /runs` · `POST /runs/{id}/events` · `GET /runs` · `GET /runs/{id}/context` |
| **Operations** | Incidents, assignment, handling history, runbooks, AI analysis, serves the UI | incidents, actions, runbooks, analyses | `GET /incidents` · `GET /incidents/{id}` · `PATCH /incidents/{id}` · `POST /incidents/{id}/analysis` |
| Simulator (tool, outside the system) | Runs scenarios and sends events to Telemetry | none | `POST /scenarios` |

Operations never reads Telemetry's database; all run data comes over HTTP. Workers (detector, publisher, consumer) belong to their service.

**Example event:**
```json
{"event_id": "e-9f1", "run_id": "r-42", "station_id": "S2", "seq": 17,
 "stage": "UPLOAD", "status": "IN_PROGRESS",
 "progress": {"bytes_uploaded": 5368709120}, "error_code": null,
 "message": "", "ts": "2026-12-12T10:15:02Z"}
```

## 5. Functional requirements, reliability and errors
- **FR1:** Idempotent event ingestion by `event_id`; current state per run.
- **FR2:** Server-side detection of `UPLOAD_NO_PROGRESS`.
- **FR3:** One incident per `run_id + stage + error_code`; a recurrence after resolution reopens the same incident.
- **FR4:** Dashboard filtered by station, team and status; incident page with timeline, logs and notes.
- **FR5:** Acknowledge, reassign, add note, Resolve (with note). Every action is recorded with user and time.
- **FR6:** "Analyze incident" returns an evidence-based analysis. It never triggers any action.
- **FR7:** Simulator panel: healthy run, the three failures, and re-sending a duplicate event.

**Reliability (system design patterns):**
- **Transactional Outbox:** storing the event, updating the run and writing the outbox record happen in one transaction. The publisher marks a record as sent only after SQS succeeds [1].
- **Idempotent consumer:** SQS Standard may deliver a message more than once or out of order [2]. The consumer stores the processed `event_id` and the incident change in one transaction, and only then deletes the message.
- **Ordering:** an event with an old `seq` is kept in history but does not overwrite newer state.
- **Timer:** a stall alert is bound to the `last_seq` it was computed on. If progress arrived meanwhile, no incident is opened. It fires once until progress resumes.
- **DLQ:** after 5 failed receives, a message moves to the DLQ for inspection [3].
- **HTTP between services:** 3-second timeout. When Telemetry is down, the dashboard shows "run data unavailable", not an empty list.

**API errors:** `{"error": {"code", "message", "request_id", "retryable"}}`
422 invalid input · 404 not found · 409 illegal state transition, or existing `event_id` with different content · 503 dependency unavailable · identical duplicate event → 200 with no change.

## 6. AI inside the operations work
**Small RAG:** 6 synthetic runbooks (Markdown), split into sections. On "Analyze incident":
1. Operations fetches the run context from Telemetry (`GET /runs/{id}/context`): events and logs.
2. It retrieves the 3 most relevant runbook sections (BM25 text search; embeddings as an upgrade if time allows).
3. It sends the incident, the evidence and the sections to the model and asks for JSON output:
   `facts[]`, `hypotheses[]`, `missing_evidence[]`, `next_checks[]`, `sources[]` (event IDs and runbook sections).

**Keeping the output trustworthy:**
- No root-cause claim without evidence. Without a suitable basis, the UI shows "not enough information".
- Logs are passed as delimited data, not as instructions (protection against prompt injection inside a log).
- The server checks that every ID in `sources` was actually sent to the model. An unknown ID → output rejected.
- Model failure, invalid JSON or a 20-second timeout → `AI_UNAVAILABLE`; manual handling continues.
- Every analysis is traced in Langfuse: input, retrieved sections, prompt version, output, latency, tokens and cost [4].

## 7. Data model

| Entity | Main fields | Relations |
|---|---|---|
| Station | id, name | 1:N Run |
| Run | id, station_id, disk_id, stage, status, last_seq, last_progress_at, last_report_at | 1:N Event |
| Event / Outbox | event_id, run_id, seq, payload, received_at · published_at | — |
| Incident | id, run_id, stage, error_code, status, team, opened_at | 1:N IncidentAction, 1:N Analysis |
| IncidentAction | incident_id, type, user, note, at | — |
| Analysis | incident_id, output, sources, prompt_version, trace_id | — |

Station/Run/Event live in Telemetry's DB; Incident/Action/Analysis live in Operations' DB.

## 8. Non-functional requirements (demo targets)

| Area | Target |
|---|---|
| Performance | Dashboard p95 < 2 s (excluding AI time) |
| Freshness | Incident updated within 10 s of receiving an event, when dependencies are up |
| Detection | Stall detected within 70 s of the last progress |
| Scale | 3 stations, up to 100 runs |
| Security | UI login with a demo user; station API protected by a token; service ports not exposed; secrets outside Git; EC2 accesses SQS via an IAM Role, no keys |
| Availability | Single server, no HA. DBs persist on EBS across deployments |
| Observability | Structured logs with `request_id`, propagated across service calls |

## 9. Cloud architecture

```mermaid
flowchart LR
  U[Browser] -->|HTTPS| NG
  subgraph EC2["EC2 — Docker Compose"]
    NG[nginx] --> O[Operations]
    NG --> S[Simulator]
    S --> T[Telemetry]
    O -->|HTTP| T
    T --> DBT[(SQLite / EBS)]
    O --> DBO[(SQLite / EBS)]
  end
  T -->|publish| Q[SQS]
  Q -->|poll| O
  Q -->|5 failures| DLQ[SQS DLQ]
  O --> LLM[LLM API]
  O --> LF[Langfuse Cloud]
  GH[GitHub Actions] -->|SSH deploy| EC2
```

**CI/CD:** On PR: lint + unit + integration tests. On merge to main: build images → SSH to EC2 → `docker compose up -d` → smoke test (health + a short scenario).

## 10. Test plan

| Layer | What is tested | Tools |
|---|---|---|
| Unit | State transitions, timer with a fake clock, assignment, duplicates, old `seq`, reopening | pytest |
| Integration (CI) | HTTP between services; Outbox replay; consumer transaction; timeout and 503 | pytest + temp SQLite; SQS/LLM/Langfuse mocked |
| AI (CI) | Output schema and source-ID validation, with a fake model | pytest |
| AI (manual) | 10 synthetic scenarios with a real model, including missing info and a malicious instruction inside a log | eval script + Langfuse |
| Smoke | After every deploy: health check and a short healthy scenario | GitHub Actions |

## 11. Priorities
**Must:** everything above.
**If time allows:** log upload to S3 via presigned URL; OpenAPI contracts in `contracts/openapi/`; embeddings for RAG; SNS notification to the assigned team.

Work in branches and PRs from day one. Design changes update this document in the same PR. Implementation: 12.12.2026 · Review: 15.12.2026.

### Sources
[1] Transactional outbox — https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html
[2] SQS standard queues — https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/standard-queues.html
[3] SQS DLQ — https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-dead-letter-queues.html
[4] Langfuse tracing — https://langfuse.com/docs/observability/overview
