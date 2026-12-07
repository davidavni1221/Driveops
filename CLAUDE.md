# CLAUDE.md — DriveTrace

Context for Claude Code working in this repo. The full design is in `docs/spec.md`; read it before any task. If code and spec disagree, stop and ask.

## How to talk to me
- Reply in Hebrew. Wrap every English term, file name, command or code identifier in backticks so right-to-left text stays readable.
- Keep explanations short. I'm learning; explain *why* when you introduce a new concept.

## What the project is (in one paragraph)
Course mid-project (services, REST, Git/PRs, CI/CD, tests, AWS, AI). DriveTrace helps an operations engineer investigate failures in drive-data ingestion: a disk is copied at a station (COPY), uploaded (UPLOAD) and processed (PIPELINE). Problems arrive as **alerts** (a stage failed / upload stalled) or **tickets** from data teams in plain words ("rear camera missing", "video jumps", "gibberish"). The core feature is an AI investigation that reads the three stage logs of that disk, cites the exact log lines that explain the problem, rules out healthy stages, suggests an owner team and drafts a reply. Everything is synthetic; never add real company data, names of internal systems, or real log formats.

## Hard rules
- **Never commit to `main`.** One branch per task (`feat/...`, `fix/...`, `docs/...`), then a PR. CI must pass before merge.
- If the design changes, update `docs/spec.md` in the same PR.
- Every feature ships with tests. External dependencies (SQS, LLM, Langfuse, S3) are always mocked in CI.
- No secrets in Git. Use `.env` (gitignored) and `.env.example`.
- Don't add services, frameworks or features beyond the spec without asking. "If time allows" items (spec §11) only after all "Must" items work deployed.
- Implementation starts only after the spec PR is approved by the course staff.

## Stack
- Python 3.12, FastAPI, Pydantic v2, SQLite (one DB file per service), `httpx` for service-to-service calls.
- UI: plain HTML + vanilla JS served by the Cases service (no build step).
- AWS: EC2 (Docker Compose), SQS + DLQ, IAM Role on EC2. `boto3`.
- AI: LLM via API (provider configurable by env), BM25 via `rank_bm25`, tracing with Langfuse SDK.
- Tests: `pytest`, `pytest-asyncio`; lint with `ruff`.
- CI/CD: GitHub Actions.

## Repo layout
```
docs/spec.md
services/
  telemetry/    app/ (api, models, db, detector, outbox_publisher) tests/ Dockerfile
  cases/        app/ (api, models, db, sqs_consumer, static/ ui) tests/ Dockerfile
  analyzer/     app/ (api, extraction, retrieval, llm, validation, tracing) runbooks/*.md tests/ Dockerfile
simulator/      generator/ (log noise + injected root cause) scenarios/*.yaml app/ Dockerfile
shared/         errors.py, request_id middleware, logging config (copied or installed into each service)
docker-compose.yml
.github/workflows/ci.yml, cd.yml
```

## Services (summary of spec §4)
| Service | Owns | Key endpoints |
|---|---|---|
| Telemetry | stations, runs, events, log_lines, outbox | `POST /runs`, `POST /runs/{id}/events`, `POST /runs/{id}/logs`, `GET /runs?disk_id=`, `GET /runs/{id}/context`, `GET /runs/{id}/logs?stage=&from=&to=` |
| Cases | cases, case_actions, UI | `POST /cases`, `GET /cases`, `GET /cases/{id}`, `PATCH /cases/{id}`, `POST /cases/{id}/investigate` |
| Analyzer | runbooks, analyses | `POST /analyses`, `GET /analyses/{id}` |
| Simulator | scenario files | `POST /scenarios/{name}/start` |

- No service reads another service's DB. Only HTTP (and SQS for alerts Telemetry → Cases).
- Every service: `GET /health`.
- Error body everywhere: `{"error": {"code", "message", "request_id", "retryable"}}`. 422 / 404 / 409 / 503 as in spec §5.
- `X-Request-ID` header: generate if missing, log it, forward it on every outgoing call.

## Domain details
**Event:** `event_id, run_id, station_id, seq, stage (COPY|UPLOAD|PIPELINE), status (STARTED|IN_PROGRESS|COMPLETED|FAILED), progress {bytes_done, bytes_total}, error_code, message, ts`.

**Log line:** `<ISO ts> <LEVEL> [<component>] <message> key=value ...`
e.g. `2026-12-12T10:15:02.123Z WARN [upload] connection reset by peer chunk=1832/9000`
- COPY log ends with a manifest: `INFO [copy] MANIFEST sensor=rear_cam files=0 bytes=0` (one line per sensor: front_cam, rear_cam, left_cam, right_cam, radar, gps, can) and `checksum=...`.
- Each stage log ends with `... completed` on success. A missing completion line means the stage did not finish.
- Logs are long (thousands of lines) and noisy (chunk ok, heartbeat, throughput). The root cause is a few lines buried inside.

**Case statuses:** `OPEN → INVESTIGATING → ASSIGNED | RESOLVED`, `ASSIGNED → RESOLVED`, `RESOLVED → OPEN` (alert recurs). Resolve requires a note. Cases open unassigned; `owner_team` is set only by the operator.

**Scenarios** (each = one YAML in `simulator/scenarios/`, with the injected lines and the expected AI conclusion):
1. ticket `rear_cam_missing` — manifest rear_cam files=0 + earlier `rear_cam: device not responding` → VEHICLE
2. ticket `video_jumps` — COPY `read retry` bad sector + `frame gap` → COPY (disk)
3. ticket `gibberish` — UPLOAD `connection reset` + bad `resume from offset`, checksum mismatch → UPLOAD
4. alert `UPLOAD_NO_PROGRESS` — upload log stops, last lines are timeouts → UPLOAD
5. alert `COPY_DEVICE_REMOVED` — `device removed` mid-copy → COPY
6. alert `PIPELINE_SCHEMA_UNSUPPORTED` — `unsupported schema version 4.2`, COPY header shows new firmware → VEHICLE/firmware
7–9. eval only: `no_space_on_station`, `gps_sync_lost`, `upload_403`
Plus `healthy` (used for 10 background runs). Generation must be deterministic with a seed.

**AI investigation (Analyzer):**
1. Extraction (pure code): fact sheet (manifest per sensor, checksums per stage, time gaps, completed yes/no) + excerpts (WARN/ERROR ±3 lines, last 20 lines of incomplete logs), max ~200 numbered lines.
2. Retrieval: BM25 over runbook sections, top 3.
3. Generation: JSON with `summary, failed_stage, evidence[{stage,line,quote}], ruled_out[{stage,reason}], hypotheses[], missing_evidence[], next_checks[], suggested_owner{team,reason}, reply_draft, runbook_refs[]`.
4. Validation: every cited line exists and contains `quote`; every runbook ref was retrieved. Invalid → retry once → reject.
- Logs go inside clear delimiters and are treated as data, never instructions.
- LLM timeout 20 s; any failure → `AI_UNAVAILABLE`.
- Langfuse trace per analysis with spans: fetch, extract, retrieve, generate, validate.

## Reliability patterns to implement
Transactional outbox (Telemetry), idempotent consumer (Cases), `seq` ordering, stall timer bound to `last_seq`, SQS DLQ after 5 receives, HTTP timeouts (3 s / 30 s / 20 s). Details in spec §5.

## Build order (milestones — one or more PRs each)
1. **Skeleton:** repo layout, 3 FastAPI apps with `/health`, shared errors + request_id, docker-compose, CI running ruff + pytest.
2. **Simulator + log generator:** scenario YAMLs, deterministic noisy logs, unit tests that each scenario contains its injected lines.
3. **Telemetry:** runs, events (idempotent), log ingestion, context and log query endpoints, stall detector, outbox + publisher (SQS mocked in tests).
4. **Cases:** SQS consumer (idempotent), ticket API, case transitions, UI (queue, case page, log viewer, simulator panel).
5. **Analyzer:** extraction, runbooks + BM25, LLM call with fake model in tests, validation, Langfuse.
6. **AWS:** EC2 + SQS/DLQ + IAM role, CD workflow, smoke test.
7. **Eval + polish:** eval script over all scenarios, demo rehearsal, spec update.

Before starting a milestone: propose the plan and the branch name, wait for my OK. After finishing: run tests, show me what changed, and open a PR with a short description.
