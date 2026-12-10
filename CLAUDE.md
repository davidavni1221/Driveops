# CLAUDE.md — DriveTrace

Context for Claude Code working in this repo. The full design is in `docs/spec.md`; read it before any task. If code and spec disagree, stop and ask.

## How to talk to me
- Reply in Hebrew. Wrap every English term, file name, command or code identifier in backticks so right-to-left text stays readable.
- Keep explanations short. I'm learning; explain *why* when you introduce a new concept.

## What the project is (in one paragraph)
Course mid-project (services, REST, Git/PRs, CI/CD, tests, AWS, AI). DriveTrace helps an operations engineer investigate failures in drive-data ingestion: a disk with 1–3 sessions (drives) is uploaded at a station (UPLOAD; reading the disk is part of it) and processed in the cloud (PIPELINE). Problems arrive as **alerts** (a stage failed / upload stalled) or **tickets** from data teams in plain words ("rear camera missing", "video cut in session 2 around 12:04", "gibberish"). The core feature is an AI investigation that compares the two stage logs of that disk, cites the exact log lines that explain the problem, rules out healthy stages, suggests an owner team and drafts a reply. Everything is synthetic; never add real company data, names of internal systems, or real log formats.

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
- AI: LLM via API (provider configurable by env), retrieval in RAGFlow (runbooks + past cases), tracing with Langfuse SDK.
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
**Event:** `event_id, run_id, station_id, seq, stage (UPLOAD|PIPELINE), status (STARTED|IN_PROGRESS|COMPLETED|FAILED), progress {bytes_done, bytes_total}, error_code, message, ts`.

**Log line:** `<ISO ts> <LEVEL> [<component>] <message> key=value ...`
- Both logs have one line per second of driving, keyed by session and drive time, so they can be compared second by second:
  `WARN [upload] session=2 t=12:04:10 sensors=6/7 kb=41230 missing=front_cam:unreadable`
  `WARN [pipeline] session=2 t=12:04:10 out=6/7 frames=90 empty=front_cam:input_missing`
  Seconds lost in the upload show as `input_missing` in the pipeline. `not_on_disk` = never recorded (vehicle).
- UPLOAD log starts with `disk header firmware=... schema=... sessions=N`, has `session=N started ...` / `done` lines, and ends with a manifest (`INFO [upload] MANIFEST sensor=rear_cam files=0 bytes=0`, one line per sensor: front_cam, rear_cam, left_cam, right_cam, radar, gps, can), `checksum=...` and `upload completed`. PIPELINE starts with `input checksum=...`.
- Each stage log ends with `... completed` on success. A missing completion line means the stage did not finish.
- Logs are long (thousands of lines) and noisy (heartbeat, throughput, harmless warnings). The root cause is a few lines buried inside.

**Case statuses:** `OPEN → INVESTIGATING → ASSIGNED | RESOLVED`, `ASSIGNED → RESOLVED`, `RESOLVED → OPEN` (alert recurs). Resolve requires a note. Cases open unassigned; `owner_team` is set only by the operator.

**Scenarios** (each = one YAML in `simulator/scenarios/`, with the injected lines and the expected AI conclusion):
- tickets: `rear_cam_missing` (`not_on_disk` + `device not responding` → VEHICLE), `video_jumps` (bad sector, `missing=front_cam:unreadable` → UPLOAD, Station Support), `video_cut_pipeline` (upload complete, `empty=front_cam:decode_failed` → PIPELINE, Data Engineering), `gibberish` (bad `resume from offset`, checksum mismatch → UPLOAD), `radar_missing`, `can_bus_errors` (VEHICLE), `gps_hole` (PIPELINE), `upload_slow` (UPLOAD)
- alerts: `UPLOAD_NO_PROGRESS` (timeouts, stall), `UPLOAD_DISK_REMOVED` (driver/worker pulled the disk), `UPLOAD_DNS_FAILED`, `PIPELINE_SCHEMA_UNSUPPORTED` (new firmware in the disk header → VEHICLE), `PIPELINE_OOM`, `PIPELINE_WRITE_FAILED`
- eval only: `no_space_on_station`, `station_reboot`, `gps_sync_lost`, `upload_403`, `station_clock_skew`
Plus `healthy` (used for 10 background runs). Generation must be deterministic with a seed.

**AI investigation (Analyzer):**
1. Extraction (pure code): fact sheet (sessions, manifest per sensor, checksums per stage, time gaps, completed yes/no, missing-seconds ranges per log, cross-check `lost_in` UPLOAD/PIPELINE) + excerpts (WARN/ERROR ±3 lines, edges of missing ranges, last 20 lines of incomplete logs), max ~200 numbered lines.
2. Retrieval: RAGFlow over runbook sections (top 3) and past resolved cases (re-ranked by fingerprint overlap); if RAGFlow is off, continue without it.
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
5. **Analyzer:** extraction, runbooks + RAGFlow retrieval, LLM call with fake model in tests, validation, Langfuse.
6. **AWS:** EC2 + SQS/DLQ + IAM role, CD workflow, smoke test.
7. **Eval + polish:** eval script over all scenarios, demo rehearsal, spec update.

Before starting a milestone: propose the plan and the branch name, wait for my OK. After finishing: run tests, show me what changed, and open a PR with a short description.
