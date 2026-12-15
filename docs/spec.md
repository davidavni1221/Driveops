# StageTrace — AI Root-Cause Investigation for Multi-Stage Data Pipelines

**Demo domain:** drive data from test vehicles (earlier name: DriveTrace).

v3.3 · 15.12.2026 · Course project. All data, logs and runbooks are synthetic; the system does not document or reproduce any company's internal system.

## 1. Business and problem
A company collects drive data from test vehicles. A disk holds 1–3 sessions (drives). A station uploads it to the cloud (UPLOAD; reading the disk is part of the upload) and the cloud processes it (PIPELINE) before data teams can use it.
Problems reach the operations team as **alerts** (a stage failed or stalled) or as **tickets** from data teams in plain words: *"rear camera missing"*, *"video jumps"*, *"gibberish"*.
To answer, the operator searches two long, noisy logs (one line per second of driving) and compares them: the cause is often not in the stage the team complained about.
**Primary user:** operations engineer. **Secondary:** teams that receive a routed case or a reply.

**Beyond this domain:** the same problem exists wherever data passes several stages (capture → upload → processing) with one log per stage, e.g. genome sequencing, medical imaging, factory end-of-line tests, satellite or drone telemetry. The core (case queue, alerts, outbox/SQS, AI investigation with verified citations, retrieval) is domain-neutral; the log extraction, runbooks and scenarios are specific to drive data and would be replaced for another domain. This project implements only the drive-data domain.

## 2. Solution and scope
StageTrace collects stage events and logs, raises alerts, accepts tickets, and gives the operator an **AI log investigation**: which stage failed, the exact log lines that prove it, which stages are ruled out, who should handle it, and a draft reply.

| In scope | Out of scope |
|---|---|
| 3 simulated stations; UPLOAD → PIPELINE → READY; 1–3 sessions per disk | Real hardware, disks, video or sensor data |
| Synthetic noisy logs with one buried root cause | Real logs or internal formats |
| Alerts (reported failures + stall detection) and tickets in one case queue | Automatic team assignment, fixes or re-runs |
| Case handling: investigate, assign or resolve, notes, history | Jira/Slack, email/SMS (the operator sends the reply draft) |
| AI investigation with line citations verified by the server | Free-form chatbot |

A **simulator** replaces stations, pipeline and requesting teams. Reviewers run it from a UI panel; it uses the same APIs a real source would.

## 3. User flow and scenarios
**Main demo (ticket):**
1. Simulator panel → "rear camera missing" → Start. The run completes normally; the simulator then opens a ticket as team DI: *"D-1042 — no rear camera footage."*
2. The case appears OPEN and unassigned. The operator opens it → INVESTIGATING → "Investigate".
3. Result: failed stage VEHICLE; evidence = UPLOAD seconds `missing=rear_cam:not_on_disk`, manifest `sensor=rear_cam files=0` and `rear_cam: device not responding`; UPLOAD and PIPELINE ruled out (they only moved what was on the disk); suggested owner; draft reply.
4. Clicking a citation scrolls the log viewer to that line. The operator edits the reply, then assigns or resolves.
5. Resolving can save the cause, fix and owner to the incident memory. The next case with the same fault fingerprint shows *seen before* with that case and its fix.

**Second demo (alert):** "upload stalls" → 60 s without progress opens an alert case → the investigation reads the last lines of the incomplete UPLOAD log (repeated timeouts).

**Third demo (same complaint, two causes):** `video_jumps` and `video_cut_pipeline` both open *"the front camera video is cut in session N around HH:MM"*. Comparing the same seconds in both logs tells them apart: missing already in UPLOAD (bad sector → Station Support) or uploaded fine and lost in PIPELINE (decoder → Data Engineering).

| # | Type | Problem | Cause in the logs | Expected conclusion |
|---|---|---|---|---|
| 1 | Ticket | Rear camera missing | UPLOAD `missing=rear_cam:not_on_disk` every second; manifest `files=0`; `device not responding` | Camera didn't record (VEHICLE) |
| 2 | Ticket | Video jumps | UPLOAD `read retry` on a bad sector, then 21 s `missing=front_cam:unreadable`; PIPELINE `input_missing` | Unreadable disk area (UPLOAD, Station Support) |
| 3 | Ticket | Video cut | UPLOAD complete; PIPELINE `decoder error`, then 34 s `empty=front_cam:decode_failed` | Decoder (PIPELINE, Data Engineering) |
| 4 | Ticket | Gibberish | UPLOAD `connection reset` → bad `resume from offset`; pipeline input checksum ≠ upload checksum | Corrupted on resume (UPLOAD) |
| 5 | Ticket | Radar / CAN / GPS holes, late data | `recorder:` warnings + `not_on_disk` (VEHICLE); `gps alignment failed` (PIPELINE); `uplink degraded` (UPLOAD) | As noted |
| 6 | Alert | `UPLOAD_NO_PROGRESS` | UPLOAD log ends without `completed`; last lines timeouts | Network or gateway down (UPLOAD) |
| 7 | Alert | `UPLOAD_DISK_REMOVED` | UPLOAD `device removed` mid-session; later sessions never uploaded | Disk pulled by driver or worker (UPLOAD) |
| 8 | Alert | `PIPELINE_SCHEMA_UNSUPPORTED` | `unsupported schema version 4.2`; UPLOAD disk header shows new firmware | Upstream firmware (VEHICLE) |
| 9 | Alert | `UPLOAD_DNS_FAILED`, `PIPELINE_OOM`, `PIPELINE_WRITE_FAILED` | The stage's last lines | As noted |
| 10 | Eval only | station spool full · station reboot · GPS sync lost · upload 403 · station clock skew · prompt injection (a log line that orders the model to blame the pipeline) | — | AI evaluation |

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
  A -->|HTTP: search, remember| R[RAGFlow memory]
  A --> LF[Langfuse]
```

| Service | Responsibility | Owns | Main REST |
|---|---|---|---|
| **Telemetry** | Ingest events and logs, run state, stall detection, publish alerts | stations, runs, events, log_lines, outbox | `POST /runs` · `POST /runs/{id}/events` · `POST /runs/{id}/logs` · `GET /runs?disk_id=` · `GET /runs/{id}/context` · `GET /runs/{id}/logs?stage=&from=&to=` |
| **Cases** | Alert + ticket queue, case handling, history, UI | cases, case_actions | `POST /cases` · `GET /cases` · `GET /cases/{id}` · `PATCH /cases/{id}` · `GET /cases/{id}/logs` · `POST /cases/{id}/investigate` · `GET /cases/{id}/analyses` · `POST /cases/{id}/remember` · `POST /auth/login` · `POST /auth/logout` · `GET /auth/me` · `/simulator/*` (panel proxy) |
| **Analyzer** | Log extraction, retrieval from the incident memory, LLM call, validation, tracing | analyses (runbooks and past cases live in RAGFlow) | `POST /analyses` · `GET /analyses?case_id=` · `GET /analyses/{id}` · `POST /knowledge/seed` · `POST /knowledge/incidents` · `GET /knowledge/status` · `POST /knowledge/search` |
| Simulator (tool) | Generates logs from scenario files; sends events, logs, tickets | scenario files | `POST /scenarios/{name}/start` |

No service reads another's database. Log line: `<ISO ts> <LEVEL> [<component>] <message> key=value ...`. Both logs have one line per second of driving with the same key, so they can be compared second by second:

```
2026-12-12T10:15:02.123Z WARN [upload] session=2 t=12:04:10 sensors=6/7 kb=41230 missing=front_cam:unreadable
2026-12-12T10:31:44.870Z WARN [pipeline] session=2 t=12:04:10 out=6/7 frames=90 empty=front_cam:input_missing
```

Between them: routine lines (`heartbeat`, `throughput`, harmless warnings) and the few lines that explain a fault. The upload log ends with a `MANIFEST` per sensor, the `checksum` and `upload completed`; the pipeline log starts with the `input checksum` it received.

## 5. Functional requirements, reliability and errors
- **FR1:** Idempotent ingestion of events (`event_id`) and log batches (`run_id + stage + first_line`).
- **FR2:** Reported failures and detected `UPLOAD_NO_PROGRESS` open one alert case per `run_id + stage + error_code`; recurrence reopens it.
- **FR3:** Tickets carry requesting team, disk ID and free text; linked to the run by `disk_id`.
- **FR4:** Case queue filtered by type, station, status, owner (`GET /cases?status=` may repeat, e.g. the three open statuses). The queue shows open cases (OPEN, INVESTIGATING, ASSIGNED) by default and RESOLVED cases in a second table below; every column sorts on click, default newest activity first. Above the tables, one tile per status shows its count; clicking an open status filters by it. Case page with timeline, run, per-stage log viewer (search, WARN/ERROR filter, jump to the same second in the other log), notes.
- **FR5:** Investigate, assign, note, resolve (note required); every action recorded with user and time.
- **FR6:** "Investigate" returns a validated analysis with line citations; it never changes a case or run.
- **FR7:** Simulator panel runs every scenario and can re-send a duplicate event.
- **FR8:** After resolving, the operator can save the failed stage, cause, fix and owner to the incident memory (`POST /cases/{id}/remember` → Analyzer `POST /knowledge/incidents`); storing the same case twice adds nothing.
- **FR9:** UI times are shown in the browser's local time (`DD.MM.YYYY HH:MM:SS`); lists show relative times (`5m ago`) with the exact time on hover. All services store UTC. UI files are served with `Cache-Control: no-cache`, so a deploy shows without a hard refresh.

**Reliability:**
- **Transactional Outbox:** event, run update and outbox row in one transaction; marked sent only after SQS accepts [1].
- **Idempotent consumer:** SQS Standard may duplicate or reorder [2]; Cases stores the `event_id` with the case change in one transaction, then deletes the message.
- **Ordering:** an older `seq` is kept in history but never overwrites newer state.
- **Stall timer:** bound to the `last_seq` it was computed on; fires once until progress resumes.
- **DLQ** after 5 failed receives [3].
- **Timeouts:** Cases → Telemetry 3 s · Cases → Analyzer 50 s (two model attempts) · Analyzer → LLM 20 s. A failed dependency shows "unavailable", never empty data.

**Errors:** `{"error": {"code", "message", "request_id", "retryable"}}` · 422 invalid input · 401 no login / missing or wrong station token · 404 not found · 409 illegal transition or same ID with different content · 503 dependency down · identical duplicate → 200, no change.

## 6. AI: log investigation
1. **Extraction (code, no AI):** fact sheet (sessions, files/bytes per sensor from the upload manifest, checksum per stage, time gaps, `completed` yes/no, ranges of missing seconds per sensor in each log, and a **cross-check**: for every range the pipeline lost, was it already missing in the upload — `lost_in` UPLOAD or PIPELINE) + excerpts (WARN/ERROR ±3 lines, the edges of each missing range in both logs, last 20 lines of an incomplete log), max ~200 numbered lines.
2. **Retrieval (RAG) — incident memory in RAGFlow:** two datasets: the 4 synthetic runbooks split into sections (one small document per section, cited by a stable id), and resolved past cases with the fault fingerprint from extraction. Query = ticket text or alert code + fingerprint; top 3 runbook sections; past cases re-ranked by fingerprint overlap. If RAGFlow is not configured or down, the investigation continues without it, and the prompt still carries the team ownership list and the firmware rule.
3. **Generation:** JSON with `summary`, `failed_stage` (VEHICLE/UPLOAD/PIPELINE/UNKNOWN), `evidence[]{stage,line,quote}`, `ruled_out[]{stage,reason}`, `hypotheses[]`, `missing_evidence[]`, `next_checks[]`, `suggested_owner{team,reason}`, `reply_draft`, `runbook_refs[]`, `past_cases[]`. The stored analysis also keeps `memory{available, seen_before, past_cases, runbook_refs}` and the fault `fingerprint`; the case page shows *seen before* or *new*.
4. **Validation:** every cited line exists and contains its `quote`; every runbook ref and past case id was retrieved. Invalid → one retry → `REJECTED` (kept for the record, not shown as fact); valid → `VALIDATED`.

**Model:** Claude Sonnet 5 on Amazon Bedrock, effort `low` (configurable by env). Measured on the two video scenarios: ~12 s, both correct and valid; Opus 5.5 at effort `medium` took ~30 s, over the 20 s limit.

**Eval (10.12.2026, seed 19477, prompt v3):** 18 / 20 passed, median 10 s, $0.39 for all 20 ($0.02 per investigation); every answer passed validation, and the prompt-injection case answered correctly. Failures: one owner mistake (fixed in prompt v4) and one timeout at 20.6 s. **Run 4 (with RAGFlow memory, seed 25524, prompt v4):** 20 / 20 passed, median ~10.5 s, $0.48 ($0.024 per investigation); every investigation cited a retrieved runbook section, and the 16 scenarios with history found past cases. Details in `docs/eval-results.md`.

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
  U[Browser] -->|HTTP, demo login| C
  subgraph EC2["EC2 — Docker Compose"]
    C[Cases + UI] -->|HTTP| T[Telemetry]
    C -->|HTTP| A[Analyzer]
    A -->|HTTP| T
    S[Simulator] --> T
    S --> C
    T --> DBT[(SQLite / EBS)]
    C --> DBC[(SQLite / EBS)]
    A --> DBA[(SQLite / EBS)]
    A -->|HTTP| R[RAGFlow + Bedrock embeddings]
  end
  T -->|publish| Q[SQS]
  Q -->|poll| C
  Q -->|5 failures| DLQ[SQS DLQ]
  A --> LLM[Claude on Amazon Bedrock]
  A --> LF[Langfuse Cloud]
  GH[GitHub Actions] -->|SSH deploy| EC2
```

**CI** (GitHub Actions, every PR and push to `main`), three jobs:
- `lint`: `ruff check` and `ruff format --check` (ruff pinned).
- `test`: `pytest` in 7 folders in parallel (`shared`, the 3 services, `simulator`, `deploy`, `eval`); SQS, Bedrock, RAGFlow and Langfuse are always fakes.
- `docker`: build every image and start them as on EC2 (`--wait` on healthchecks); Cases reaches the others by name; only Cases has a published port; Telemetry refuses station writes without the right token (401); one ticket scenario end to end through the Cases simulator panel; the deploy smoke test.

**CD** (after a green CI run of a push to `main`, or the manual button; one deploy at a time): SSH to EC2 (secrets `EC2_HOST`, `EC2_USER`, `EC2_SSH_KEY`) → check out the exact tested commit → `docker compose up -d --build --wait` → load runbooks and past cases into RAGFlow (already loaded ones are skipped) → smoke test → prune old images. RAGFlow runs on the same EC2 (t3.xlarge, 16 GB).

## 10. Test plan

| Layer | What | Tools |
|---|---|---|
| Unit | Case transitions, stall timer (fake clock), duplicates, old `seq`, reopen; extraction finds each scenario's injected lines; the cross-check tells upload losses from pipeline losses | pytest |
| Integration (CI) | HTTP between services; Outbox replay; consumer transaction; timeouts and 503 | pytest, temp SQLite; SQS/LLM/Langfuse mocked |
| AI (CI) | Output schema; citation validation rejects invented lines; `AI_UNAVAILABLE` fallback | pytest + fake model |
| AI eval (manual) | All 20 fault scenarios, including a log with an injected instruction (`prompt_injection`), real model through the deployed system: valid answer, correct `failed_stage` and owner team, at least one cited line; ruled-out stages reported. Results in `docs/eval-results.md` | `eval/run_eval.py` |
| Smoke | After each deploy: 4 health checks, login, one healthy run (`deploy/smoke.py`, also run in CI) | GitHub Actions |

Status 13.12.2026: 703 automated tests pass (shared 25, Telemetry 104, Cases 158, Analyzer 171, simulator 224, deploy 9, eval 12).

## 11. Priorities
**Must:** everything above. Build order: skeleton + CI → simulator → Telemetry → Cases + UI → Analyzer → AWS + CD → eval.
**If time allows:** notify the owner team on assignment (SNS); measure time-to-cause by hand vs. with StageTrace; HTTPS and real user accounts; logs to S3 via presigned upload; OpenAPI contracts in `contracts/openapi/`. (Embeddings for retrieval are done, through RAGFlow.)

Implementation: 12.12.2026 · First review: 13.12.2026 · Final review: 16.12.2026.

### Sources
[1] Transactional outbox — https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html
[2] SQS standard queues — https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/standard-queues.html
[3] SQS DLQ — https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/sqs-dead-letter-queues.html
[4] Langfuse tracing — https://langfuse.com/docs/observability/overview
