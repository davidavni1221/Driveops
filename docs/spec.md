# DriveTrace — Failure Monitoring & Log Investigation for Drive-Data Ingestion

Draft for approval · 03.12.2026 · Course project. All data, logs and runbooks are synthetic; the system does not document or reproduce any company's internal system.

## 1. Business and problem
Mobileye collects drive data from test vehicles. A driver hands over a disk at a copy station; the data is copied (COPY), uploaded to the cloud (UPLOAD) and processed by a pipeline (PIPELINE) before data teams can use it.
An operations team monitors this flow. Problems reach it in two ways: **alerts** (a stage failed or stalled) and **tickets** from data-consumer teams written in plain words: *"the rear camera is missing"*, *"the video freezes and jumps"*, *"I got gibberish"*.
In both cases the operator must open the logs of that disk — thousands of noisy lines per stage — find the line that explains the problem, decide whether to fix it or route it, and explain it back to the team. This is slow, and the answer often isn't in the stage the team complained about.
**Primary user:** operations engineer. **Secondary:** the teams that receive a routed case or a reply.

## 2. Solution and scope
DriveTrace collects stage events and logs from stations, raises alerts, accepts tickets, and gives the operator an **AI log investigation**: which stage failed, the exact log lines that prove it, which stages are ruled out, who should handle it, and a draft reply to the requesting team.

| In scope | Out of scope |
|---|---|
| 3 simulated stations; stages COPY → UPLOAD → PIPELINE → READY | Real hardware, disks, video or sensor data |
| Synthetic log generator with realistic noise and one buried root cause | Real logs or internal formats |
| Alerts (reported failures + server-side stall detection) and tickets in one case queue | Automatic team assignment; automatic fixes or re-runs |
| Case handling: investigate, assign to a team or resolve, notes, history | Jira/Slack integration, email/SMS |
| AI investigation with line-level citations, verified by the server | Free-form chatbot |

The **simulator** replaces stations, pipeline and requesting teams. It is controlled from a panel in the UI so reviewers can trigger scenarios themselves, and it uses the same APIs a real source would use.

## 3. User flow and scenarios
**Main demo (ticket):**
1. Simulator panel → scenario "rear camera missing" → Start. The run completes normally (all stages READY).
2. The simulator, acting as team DI, opens a ticket: *"Drive D-1042 — no rear camera footage."*
3. The ticket appears in the case queue as OPEN, unassigned. The operator opens it → INVESTIGATING.
4. "Investigate" → the result shows: failed stage = VEHICLE; evidence = the COPY manifest line `sensor=rear_cam files=0` and an earlier `rear_cam: device not responding`; ruled out = UPLOAD, PIPELINE (checksums match); suggested owner = vehicle hardware team; a draft reply to DI.
5. Clicking a citation scrolls the log viewer to the highlighted line.
6. The operator edits the reply, adds a note, assigns to the suggested team or resolves.

**Second demo (alert):** scenario "upload stalls" → after 60 s with no progress an alert case opens → the investigation summarizes the last lines of the incomplete UPLOAD log (repeated timeouts) and separates "destination not responding" from "station stopped reporting".

| # | Type | What the requester / system sees | Where the cause is in the logs | Expected conclusion |
|---|---|---|---|---|
| 1 | Ticket | "Rear camera footage missing" | COPY manifest `rear_cam files=0`; earlier `device not responding` | Camera didn't record; ingestion is fine |
| 2 | Ticket | "Video freezes and jumps" | COPY `read retry` on bad sector, then `frame gap 12:04:10–12:04:31` | 21 s unreadable on disk; not a player bug |
| 3 | Ticket | "Data is gibberish" | UPLOAD `connection reset` → `resume from offset` mismatch; final checksum ≠ COPY checksum | Corrupted during upload resume; re-upload |
| 4 | Alert | `UPLOAD_NO_PROGRESS` (detected) | UPLOAD log ends without `completed`; last lines are timeouts | Stall at upload destination |
| 5 | Alert | `COPY_DEVICE_REMOVED` | COPY `device removed` mid-copy | Partial copy; disk pulled early |
| 6 | Alert | `PIPELINE_SCHEMA_UNSUPPORTED` | PIPELINE `unsupported schema version 4.2`; COPY header shows new firmware | Cause is upstream firmware, not the pipeline |
| + | Eval only | no space on station · GPS time sync lost · upload 403 | — | Used in AI evaluation |

Plus 10 healthy runs as background data.

```mermaid
stateDiagram-v2
  [*] --> OPEN
  OPEN --> INVESTIGATING
  INVESTIGATING --> ASSIGNED: route to team
  INVESTIGATING --> RESOLVED: solved by ops (note)
  ASSIGNED --> RESOLVED: note
  RESOLVED --> OPEN: alert recurs
```

**Rules:** cases open **unassigned** — deciding the owner is part of the operator's job; the AI only suggests. Run status (`IN_PROGRESS / FAILED / READY`) is separate from case status. No progress is a *suspected* stall, so the UI shows both last progress and last report time. Case creation is rule-based and works when the model is down.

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
| **Telemetry** | Ingest events and log lines, run state, stall detection, publish alerts | stations, runs, events, log_lines, outbox | `POST /runs` · `POST /runs/{id}/events` · `POST /runs/{id}/logs` · `GET /runs?disk_id=` · `GET /runs/{id}/context` · `GET /runs/{id}/logs?stage=&from=&to=` |
| **Cases** | Alert + ticket queue, case handling, history, serves the UI | cases, case_actions, investigations (copy) | `POST /cases` (ticket) · `GET /cases` · `GET /cases/{id}` · `PATCH /cases/{id}` · `POST /cases/{id}/investigate` |
| **Analyzer** | Log extraction, runbook retrieval, LLM call, output validation, tracing | runbooks, analysis records | `POST /analyses` · `GET /analyses/{id}` |
| Simulator (tool) | Generates logs from scenario files, sends events, logs and tickets | scenario files | `POST /scenarios/{name}/start` |

No service reads another's database. Workers (stall detector, outbox publisher, SQS consumer) belong to their service.

**Log line format:** `2026-12-12T10:15:02.123Z WARN [upload] connection reset by peer chunk=1832/9000`

## 5. Functional requirements, reliability and errors
- **FR1:** Idempotent ingestion of events (by `event_id`) and log batches (by `run_id + stage + first_line`).
- **FR2:** Reported failures and server-side `UPLOAD_NO_PROGRESS` create an alert case; one case per `run_id + stage + error_code`; recurrence after resolution reopens it.
- **FR3:** Tickets are created with requesting team, drive/disk ID and free text; the run is linked by `disk_id`.
- **FR4:** Case queue filtered by type, station, status and owner; case page with timeline, linked run, log viewer per stage, notes.
- **FR5:** Investigate, assign, add note, resolve (note required); every action recorded with user and time.
- **FR6:** "Investigate" returns a validated analysis with line citations; it never changes a case or a run.
- **FR7:** Simulator panel runs every scenario in §3, and can re-send a duplicate event.

**Reliability (design patterns):**
- **Transactional Outbox:** event, run update and outbox row are written in one transaction; the publisher marks a row sent only after SQS accepts it [1].
- **Idempotent consumer:** SQS Standard may deliver twice or out of order [2]; Cases stores the processed `event_id` with the case change in one transaction, then deletes the message.
- **Ordering:** an older `seq` is kept in history but never overwrites newer run state.
- **Stall timer:** bound to the `last_seq` it was computed on; fires once until progress resumes.
- **DLQ:** after 5 failed receives a message moves to the DLQ [3].
- **Timeouts:** Cases → Telemetry 3 s; Cases → Analyzer 30 s; Analyzer → LLM 20 s. A dependency failure is shown as "unavailable", never as empty data.

**API errors:** `{"error": {"code", "message", "request_id", "retryable"}}` · 422 invalid input · 404 not found · 409 illegal transition or same ID with different content · 503 dependency unavailable · identical duplicate → 200, no change.

## 6. AI: log investigation
**Step 1 — Extraction (deterministic, no AI).** Analyzer fetches the three stage logs and builds:
- a fact sheet: files/bytes per sensor from the COPY manifest, checksum per stage, time gaps, whether each log ended with `completed`;
- excerpts: every WARN/ERROR with ±3 lines, and the last 20 lines of an incomplete log; capped at ~200 numbered lines.

**Step 2 — Retrieval (RAG).** BM25 over 8 synthetic runbooks split into sections; the query is the ticket text or alert code plus keywords from the excerpts; top 3 sections.

**Step 3 — Generation.** The model receives the problem, fact sheet, excerpts and sections, and returns JSON:
`summary`, `failed_stage` (VEHICLE / COPY / UPLOAD / PIPELINE / UNKNOWN), `evidence[] {stage, line, quote}`, `ruled_out[] {stage, reason}`, `hypotheses[]`, `missing_evidence[]`, `next_checks[]`, `suggested_owner {team, reason}`, `reply_draft`, `runbook_refs[]`.

**Step 4 — Validation.** The server checks that each cited line exists in that stage's log and that `quote` appears in it, and that each runbook reference was retrieved. Invalid output → one retry → otherwise rejected.

**Guardrails:** no root cause without evidence ("not enough information" is a valid answer); logs are passed as delimited data, never instructions (prompt-injection defense); model failure, invalid JSON or timeout → `AI_UNAVAILABLE`, manual handling continues; every analysis is traced in Langfuse with spans for fetch, extraction, retrieval, generation and validation, plus prompt version, tokens, latency and cost [4].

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

Station 1:N Run 1:N Event/LogLine · Run 1:N Case · Case 1:N CaseAction · Case 1:N Analysis.

## 8. Non-functional requirements (demo targets)

| Area | Target |
|---|---|
| Performance | Case queue p95 < 2 s; investigation p95 < 25 s |
| Freshness | Alert case visible within 10 s of the failure event |
| Detection | Stall detected within 70 s of last progress |
| Scale | 3 stations, ~20 runs, up to 20,000 log lines per stage |
| Security | Demo login for the UI; token for simulator APIs; only Cases is exposed; secrets outside Git; EC2 reaches SQS via an IAM Role |
| Availability | Single server, no HA; databases persist on EBS across deploys |
| Observability | Structured logs with `request_id` propagated across all three services |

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

**CI/CD:** on PR — lint, unit and integration tests for all services. On merge to `main` — build images → SSH to EC2 → `docker compose up -d` → smoke test (health of 3 services + a short healthy scenario).

## 10. Test plan

| Layer | What | Tools |
|---|---|---|
| Unit | Case transitions, stall timer with fake clock, duplicates, old `seq`, reopen; log extraction per scenario (expected lines found) | pytest |
| Integration (CI) | HTTP between all three services; Outbox replay; consumer transaction; timeouts and 503 | pytest, temp SQLite; SQS/LLM/Langfuse mocked |
| AI (CI) | Output schema; citation validation rejects invented lines/quotes; fallback to `AI_UNAVAILABLE` | pytest + fake model |
| AI eval (manual) | All 9 scenarios with a real model: correct `failed_stage`, cited line = injected root cause, ruled-out stages correct; plus a log containing an injected instruction | eval script + Langfuse |
| Smoke | After each deploy: 3 health checks + one healthy run | GitHub Actions |

## 11. Priorities
**Must:** everything above. Build order: Telemetry + simulator → Cases + UI → Analyzer → deploy.
**If time allows:** archive logs to S3 via presigned upload; OpenAPI contracts in `contracts/openapi/`; embeddings for retrieval; SNS notification when a case is assigned.

Branches and PRs from day one; design changes update this document in the same PR. Implementation: 12.12.2026 · Review: 15.12.2026.

### Sources
[1] Transactional outbox — https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html
[2] SQS standard queues — https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/standard-queues.html
[3] SQS DLQ — https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-dead-letter-queues.html
[4] Langfuse tracing — https://langfuse.com/docs/observability/overview
