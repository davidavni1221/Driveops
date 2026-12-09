# DriveTrace — Failure Monitoring & Log Investigation for Drive-Data Ingestion

v2 · 04.12.2026 · Course project. All data, logs and runbooks are synthetic; the system does not document or reproduce any company's internal system.

## 1. Business and problem
Mobileye collects drive data from test vehicles: a disk is copied at a station (COPY), uploaded to the cloud (UPLOAD) and processed (PIPELINE) before data teams can use it.
Problems reach the operations team as **alerts** (a stage failed or stalled) or as **tickets** from data teams in plain words: *"rear camera missing"*, *"video jumps"*, *"gibberish"*.
To answer, the operator searches thousands of noisy log lines across three stages, and the cause is often not in the stage the team complained about.
**Primary user:** operations engineer. **Secondary:** teams that receive a routed case or a reply.

## 2. Solution and scope
DriveTrace collects stage events and logs, raises alerts, accepts tickets, and gives the operator an **AI log investigation**: which stage failed, the exact log lines that prove it, which stages are ruled out, who should handle it, and a draft reply.

| In scope | Out of scope |
|---|---|
| 3 simulated stations; COPY → UPLOAD → PIPELINE → READY | Real hardware, disks, video or sensor data |
| Synthetic noisy logs with one buried root cause | Real logs or internal formats |
| Alerts (reported failures + stall detection) and tickets in one case queue | Automatic team assignment, fixes or re-runs |
| Case handling: investigate, assign or resolve, notes, history | Jira/Slack, email/SMS |
| AI investigation with line citations verified by the server | Free-form chatbot |

A **simulator** replaces stations, pipeline and requesting teams. Reviewers run it from a UI panel; it uses the same APIs a real source would.

## 3. User flow and scenarios
**Main demo (ticket):**
1. Simulator panel → "rear camera missing" → Start. The run completes normally; the simulator then opens a ticket as team DI: *"D-1042 — no rear camera footage."*
2. The case appears OPEN and unassigned. The operator opens it → INVESTIGATING → "Investigate".
3. Result: failed stage VEHICLE; evidence = COPY manifest `sensor=rear_cam files=0` and an earlier `rear_cam: device not responding`; UPLOAD and PIPELINE ruled out (checksums match); suggested owner; draft reply.
4. Clicking a citation scrolls the log viewer to that line. The operator edits the reply, then assigns or resolves.

**Second demo (alert):** "upload stalls" → 60 s without progress opens an alert case → the investigation reads the last lines of the incomplete UPLOAD log (repeated timeouts).

| # | Type | Problem | Cause in the logs | Expected conclusion |
|---|---|---|---|---|
| 1 | Ticket | Rear camera missing | COPY manifest `rear_cam files=0`; earlier `device not responding` | Camera didn't record (VEHICLE) |
| 2 | Ticket | Video jumps | COPY `read retry` on bad sector, then `frame gap` | Unreadable disk area (COPY) |
| 3 | Ticket | Gibberish | UPLOAD `connection reset` → bad `resume from offset`; checksum ≠ COPY | Corrupted on resume (UPLOAD) |
| 4 | Alert | `UPLOAD_NO_PROGRESS` | UPLOAD log ends without `completed`; last lines timeouts | Stall at destination (UPLOAD) |
| 5 | Alert | `COPY_DEVICE_REMOVED` | COPY `device removed` mid-copy | Disk pulled early (COPY) |
| 6 | Alert | `PIPELINE_SCHEMA_UNSUPPORTED` | `unsupported schema version 4.2`; COPY header shows new firmware | Upstream firmware (VEHICLE) |
| 7–9 | Eval only | no space on station · GPS sync lost · upload 403 | — | AI evaluation |

Plus 10 healthy background runs.

```mermaid
stateDiagram-v2
  [*] --> OPEN
  OPEN --> INVESTIGATING
  INVESTIGATING --> ASSIGNED: route to team
  INVESTIGATING --> RESOLVED: note
  ASSIGNED --> RESOLVED: note
  RESOLVED --> OPEN: alert recurs
```

**Rules:**
- Cases open **unassigned**; the operator sets the owner, the AI only suggests.
- Run status (`IN_PROGRESS / FAILED / READY`) is separate from case status.
- No progress is a *suspected* stall: the UI shows both last progress and last report time.
- Case creation is rule-based and works when the model is down.

## 4. Service architecture

```mermaid
flowchart LR
  SIM[Simulator] -->|events, log lines| T[Telemetry]
  SIM -->|tickets| C[Cases + UI]
  T -->|Outbox → SQS: alerts| C
  C -->|HTTP: run status| T
  C -->|HTTP: investigate| A[Analyzer]
  A -->|HTTP: logs, run context| T
  A --> LLM[LLM API]
  A --> LF[Langfuse]
```

| Service | Responsibility | Owns | Main REST |
|---|---|---|---|
| **Telemetry** | Ingest events and logs, run state, stall detection, publish alerts | stations, runs, events, log_lines, outbox | `POST /runs` · `POST /runs/{id}/events` · `POST /runs/{id}/logs` · `GET /runs?disk_id=` · `GET /runs/{id}/context` · `GET /runs/{id}/logs?stage=&from=&to=` |
| **Cases** | Alert + ticket queue, case handling, history, UI | cases, case_actions | `POST /cases` · `GET /cases` · `GET /cases/{id}` · `PATCH /cases/{id}` · `POST /cases/{id}/investigate` · `POST /auth/login` · `/simulator/*` (panel proxy) |
| **Analyzer** | Log extraction, runbook retrieval, LLM call, validation, tracing | runbooks, analyses | `POST /analyses` · `GET /analyses/{id}` |
| Simulator (tool) | Generates logs from scenario files; sends events, logs, tickets | scenario files | `POST /scenarios/{name}/start` |

No service reads another's database. Log line: `2026-12-12T10:15:02.123Z WARN [upload] connection reset by peer chunk=1832/9000`

## 5. Functional requirements, reliability and errors
- **FR1:** Idempotent ingestion of events (`event_id`) and log batches (`run_id + stage + first_line`).
- **FR2:** Reported failures and detected `UPLOAD_NO_PROGRESS` open one alert case per `run_id + stage + error_code`; recurrence reopens it.
- **FR3:** Tickets carry requesting team, disk ID and free text; linked to the run by `disk_id`.
- **FR4:** Case queue filtered by type, station, status, owner; case page with timeline, run, per-stage log viewer, notes.
- **FR5:** Investigate, assign, note, resolve (note required); every action recorded with user and time.
- **FR6:** "Investigate" returns a validated analysis with line citations; it never changes a case or run.
- **FR7:** Simulator panel runs every scenario and can re-send a duplicate event.

**Reliability:**
- **Transactional Outbox:** event, run update and outbox row in one transaction; marked sent only after SQS accepts [1].
- **Idempotent consumer:** SQS Standard may duplicate or reorder [2]; Cases stores the `event_id` with the case change in one transaction, then deletes the message.
- **Ordering:** an older `seq` is kept in history but never overwrites newer state.
- **Stall timer:** bound to the `last_seq` it was computed on; fires once until progress resumes.
- **DLQ** after 5 failed receives [3].
- **Timeouts:** Cases → Telemetry 3 s · Cases → Analyzer 50 s (two model attempts) · Analyzer → LLM 20 s. A failed dependency shows "unavailable", never empty data.

**Errors:** `{"error": {"code", "message", "request_id", "retryable"}}` · 422 invalid input · 401 no login / missing or wrong station token · 404 not found · 409 illegal transition or same ID with different content · 503 dependency down · identical duplicate → 200, no change.

## 6. AI: log investigation
1. **Extraction (code, no AI):** fact sheet (files/bytes per sensor from the COPY manifest, checksum per stage, time gaps, `completed` yes/no) + excerpts (WARN/ERROR ±3 lines, last 20 lines of an incomplete log), max ~200 numbered lines.
2. **Retrieval (RAG):** BM25 over 8 synthetic runbooks split into sections; query = ticket text or alert code + excerpt keywords; top 3.
3. **Generation:** JSON with `summary`, `failed_stage` (VEHICLE/COPY/UPLOAD/PIPELINE/UNKNOWN), `evidence[]{stage,line,quote}`, `ruled_out[]{stage,reason}`, `hypotheses[]`, `missing_evidence[]`, `next_checks[]`, `suggested_owner{team,reason}`, `reply_draft`, `runbook_refs[]`.
4. **Validation:** every cited line exists and contains its `quote`; every runbook ref was retrieved. Invalid → one retry → rejected.

**Guardrails:** no root cause without evidence ("not enough information" is valid) · logs passed as delimited data, never instructions · model failure, bad JSON or timeout → `AI_UNAVAILABLE`, manual handling continues · Langfuse trace per analysis with spans fetch/extract/retrieve/generate/validate, prompt version, tokens, latency, cost [4].

## 7. Data model

| Entity | Main fields | Service |
|---|---|---|
| Station | id, name | Telemetry |
| Run | id, station_id, disk_id, stage, status, last_seq, last_progress_at, last_report_at | Telemetry |
| Event / Outbox | event_id, run_id, seq, stage, status, error_code, payload · published_at | Telemetry |
| LogLine | run_id, stage, line_no, ts, level, component, text | Telemetry |
| Case | id, type (ALERT/TICKET), run_id, stage, error_code, requester_team, description, status, owner_team (nullable), opened_at | Cases |
| CaseAction | case_id, type, user, note, at | Cases |
| Analysis | id, case_id, run_id, output, evidence, prompt_version, trace_id, status | Analyzer |

Station 1:N Run 1:N Event/LogLine · Run 1:N Case 1:N CaseAction · Case 1:N Analysis.

## 8. Non-functional requirements (demo targets)

| Area | Target |
|---|---|
| Performance | Case queue p95 < 2 s; investigation p95 < 25 s |
| Freshness / detection | Alert case visible within 10 s of a failure event; stall detected within 70 s |
| Scale | 3 stations, ~20 runs, up to 20,000 log lines per stage |
| Security | Demo UI login; token for simulator APIs; only Cases exposed; secrets outside Git; EC2 reaches SQS via IAM Role |
| Availability | Single server, no HA; databases persist on EBS |
| Observability | Structured logs with `request_id` propagated across services |

## 9. Cloud architecture

```mermaid
flowchart LR
  U[Browser] -->|HTTPS| C
  subgraph EC2["EC2 — Docker Compose"]
    C[Cases + UI] -->|HTTP| T[Telemetry]
    C -->|HTTP| A[Analyzer]
    A -->|HTTP| T
    S[Simulator] --> T
    S --> C
    T --> DBT[(SQLite / EBS)]
    C --> DBC[(SQLite / EBS)]
    A --> DBA[(SQLite / EBS)]
  end
  T -->|publish| Q[SQS]
  Q -->|poll| C
  Q -->|5 failures| DLQ[SQS DLQ]
  A --> LLM[LLM API]
  A --> LF[Langfuse Cloud]
  GH[GitHub Actions] -->|SSH deploy| EC2
```

**CI/CD:** PR → lint, unit and integration tests. Merge to `main` → build images → SSH to EC2 → `docker compose up -d` → smoke test.

## 10. Test plan

| Layer | What | Tools |
|---|---|---|
| Unit | Case transitions, stall timer (fake clock), duplicates, old `seq`, reopen; extraction finds each scenario's injected lines | pytest |
| Integration (CI) | HTTP between services; Outbox replay; consumer transaction; timeouts and 503 | pytest, temp SQLite; SQS/LLM/Langfuse mocked |
| AI (CI) | Output schema; citation validation rejects invented lines; `AI_UNAVAILABLE` fallback | pytest + fake model |
| AI eval (manual) | 9 scenarios, real model: correct `failed_stage`, cited line = injected cause, ruled-out stages; plus a log with an injected instruction | eval script + Langfuse |
| Smoke | After each deploy: 3 health checks + one healthy run | GitHub Actions |

## 11. Priorities
**Must:** everything above. Build order: skeleton + CI → simulator → Telemetry → Cases + UI → Analyzer → AWS + CD → eval.
**If time allows:** logs to S3 via presigned upload; OpenAPI contracts in `contracts/openapi/`; embeddings for retrieval; SNS notification on assignment.

Implementation: 12.12.2026 · Review: 15.12.2026.

### Sources
[1] Transactional outbox — https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html
[2] SQS standard queues — https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/standard-queues.html
[3] SQS DLQ — https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-dead-letter-queues.html
[4] Langfuse tracing — https://langfuse.com/docs/observability/overview
