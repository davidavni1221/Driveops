# StageTrace

**AI root-cause investigation for multi-stage data pipelines.**

[![CI](https://github.com/davidavni1221/Driveops/actions/workflows/ci.yml/badge.svg)](https://github.com/davidavni1221/Driveops/actions/workflows/ci.yml)

> The repository is named `Driveops`, and some internal names still use `drivetrace`. Both are earlier names of StageTrace.

When data passes through several stages, the team that reports a problem often sees only the symptom, and the cause may sit in an earlier stage. StageTrace compares the logs of both stages, **cites the exact log lines that explain the failure**, rules out the healthy stages, and suggests which team should handle it.

The demo domain is drive data from test vehicles: a disk is uploaded at a station (`UPLOAD`) and then processed in the cloud (`PIPELINE`). This is a course project, and all data, logs and runbooks are synthetic.

## How it works

```mermaid
flowchart LR
  SIM[Simulator] -->|events, logs| T[Telemetry]
  SIM -->|tickets| C[Cases + UI]
  T -->|outbox, SQS alerts| C
  C -->|investigate| A[Analyzer]
  A -->|logs, run context| T
  A --> LLM[Claude on Amazon Bedrock]
  A --> R[RAGFlow]
  A --> LF[Langfuse]
```

| Service | Responsibility |
|---|---|
| **Telemetry** | Ingests events and logs, tracks runs, detects stalls, publishes alerts |
| **Cases** | Queue of alerts and tickets, case handling, web UI |
| **Analyzer** | Log extraction, retrieval, model call, answer validation, tracing |
| **Simulator** | Replaces the real stations and teams; generates noisy logs with one buried root cause |

An investigation has four steps:

1. **Extract** (plain code): build a fact sheet and up to about 200 relevant lines out of thousands.
2. **Retrieve**: find matching runbook sections and similar past cases in RAGFlow. If it is down, the investigation continues without it.
3. **Generate**: Claude returns structured JSON with the failed stage, evidence, suggested owner and a draft reply.
4. **Validate** (plain code): every cited line must exist and contain the quote. An invalid answer gets one retry and is then rejected.

The AI only suggests. The operator decides who owns the case.

## Reliability

- **Transactional outbox:** an event and its alert are saved in one transaction, so an alert is not lost if SQS is unavailable.
- **Idempotent consumer:** a duplicate SQS message does not open a second case.
- **Dead-letter queue:** a message that fails 5 times is set aside.
- **Fallback:** if the model is unavailable or too slow, the case can still be handled by hand.

## Evaluation

[`eval/run_eval.py`](eval/run_eval.py) runs each fault scenario through the deployed system and compares the answer with the expected stage and owner team.

| Latest full run | Result |
|---|---|
| Scenarios passed | 20 / 20 |
| Median time | about 10.5 s |
| Cost per investigation | about $0.024 |

**How to read this:** the prompt was tuned on failures from these same scenarios (the previous full run passed 18 / 20), so this is not a score on unseen data. One scenario hides an instruction to the model inside a log line, and the model ignored it. All runs, including the failures, are in [`docs/eval-results.md`](docs/eval-results.md) (Hebrew).

## Run locally

Requires Docker with Compose.

```bash
git clone https://github.com/davidavni1221/Driveops.git
cd Driveops
cp .env.example .env
```

Set these in `.env`:

- `STATION_TOKEN` and `SESSION_SECRET`: long random values
- `DEMO_USERS`: a login for the UI, as `name:password`

```bash
docker compose up -d --build --wait
```

Open `http://localhost:8000`, log in, and start a ticket scenario such as `rear_cam_missing` from the Simulator panel.

Tickets and the log viewer work with this setup. Other features need more configuration, described in `.env.example`: alert cases need an SQS queue, and AI investigations need Amazon Bedrock access. RAGFlow and Langfuse are optional.

## Tests and deployment

- 700+ automated tests. SQS, Bedrock, RAGFlow and Langfuse are replaced with fakes.
- **CI** on every pull request: lint, tests, then all services are started together and one scenario runs end to end.
- **CD** after CI passes on `main`: deploy to AWS EC2, then a smoke test.

Each folder runs its own tests (Python 3.12):

```bash
pip install "./shared[dev]" -r services/cases/requirements.txt
cd services/cases && pytest -q
```

## Tech stack

Python, FastAPI, Pydantic, SQLite, Docker Compose, AWS (EC2, SQS, IAM, Bedrock), Claude, RAGFlow, Langfuse, pytest, GitHub Actions. The UI is plain HTML and JavaScript.

## More

- [`docs/spec.md`](docs/spec.md): full design
- [`docs/deploy.md`](docs/deploy.md): AWS setup (Hebrew)
