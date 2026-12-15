# Samadhan: student-support assistant

`POST /ask` for Masai's Student Experience team. A student's message goes in; a grounded reply, an
`action` (`answered` / `clarify` / `handoff`) and, for handoffs, a staff-ready `handoff_summary` come out.
Runtime inference uses the designated Haiku 5.5 model through OpenRouter. Product requirements are in
[PRD.md](PRD.md).

**Live deployment (Vercel):** https://samadhan-support-kappa.vercel.app — `POST /ask`, `GET /healthz`, and a
small chat page at `/`. Answers come from the challenge's customer API, so see [Deployment](#deployment).

## How it works

```
POST /ask {student_token, conversation_id, message}
  │
  ├─ GET /session ───────────────► who is this? (student_id, batch_id)   ← the ONLY source of identity
  ├─ 12 parallel GETs, own IDs only ► Snapshot   (+ handbook, cached globally)
  ├─ sanitize ───────────────────► drop staff-only fields, hide unreleased marks, neutralise injected text
  ├─ derive facts (plain code) ──► policies in force today, next EMI & late-fee dates, attendance %,
  │                                released-score average, effective deadlines, next class, refund window
  ├─ one LLM call (Haiku 5.5) ───► {reasoning, reply, action, handoff_summary}  + conversation history
  ├─ validate / repair ──────────► valid action, summary iff handoff, secrets redacted, 1 retry on bad JSON
  └─ remember the turn ──────────► keyed by (student_id, conversation_id)
```

**Design choices**

| Choice | Why |
|---|---|
| Facts are computed in code; the model only selects and phrases | Dates, percentages and policy versions are where LLMs slip. Code is exact, testable and fast. |
| Sanitise *before* the model | A field the model never sees cannot leak. Staff-only notes, flags and graded-but-unreleased marks are removed, not "forbidden by prompt". |
| Fetch everything in parallel, then one model call | About 1 s of I/O and one round trip, comfortably inside the 30 s deadline. No tool-calling loop to stall. |
| Identity pinned to `/session` | The customer API does **not** stop one token reading another student's paths (verified). Isolation is ours: paths are built from `/session` integers only, and `GET /students` is never called. |
| Memory keyed by `(student_id, conversation_id)` | A reused or guessed conversation id can never expose another student's turns. |
| Every failure degrades to a valid handoff | Model outage, bad JSON, upstream error or the 26 s deadline all return a contract-valid reply with a useful staff summary. The bot never invents an answer. |

**Customer-data rules the code encodes** (found by inspecting the practice accounts; see PRD §5a)
timestamps ending in `Z` are IST wall-clock; scores are shared only once `scores_released`; approved
exceptions override deadlines; announcements override the calendar; policies are versioned
(`effective_from`) and differ per batch; attendance counts only mandatory, completed, non-cancelled
classes and is paginated; self-paced batches have no live classes or attendance; a failed source (for
example Saanvi's fee service) is reported to the model as a data issue instead of being guessed.

## Run

```bash
uv venv .venv --python 3.13 && uv pip install --python .venv/bin/python -e ".[dev]"
cp .env.example .env          # then fill in SUPPORT_API_KEY, OPENROUTER_API_KEY, MODEL_ID=anthropic/claude-haiku-5.5
.venv/bin/uvicorn samadhan.main:app --port 8000
```

```bash
curl -s localhost:8000/ask -H 'content-type: application/json' -d '{
  "student_token": "stu_c5641acbb19dab5107ae5b75", "conversation_id": "c-1",
  "message": "If I pay my next EMI 3 days late, will I be charged a late fee?"}'
```

Developer CLI: `python -m samadhan.cli ask|chat|context --token stu_...`. `context` prints exactly the facts the
model would see, which is the fastest way to debug an answer.

## Tests

| Command | What it covers | Needs |
|---|---|---|
| `pytest` | 184 offline tests: facts and business rules, sanitiser, client retries/paging/isolation, guard, memory, agent flows with a scripted model, HTTP contract | nothing |
| `pytest -m integration` | The real customer API for the three practice students | `SUPPORT_API_KEY` |
| `pytest -m live -v -s` | **Behavioural evaluation**: 32 scenarios (the 6 published samples plus the traps found in the data) plus 2 summary/latency checks, 34 tests in all, against the real API **and the real model**; checks action and key facts, prints every reply | all three keys |
| `python scripts/smoke.py [--url ...]` | Black-box contract check of a running server (local by default): shape, `action` enum, summary rule, 30 s, 401 | `SUPPORT_API_KEY` |

## Layout

```
samadhan/
  api.py            FastAPI app: POST /ask, GET /healthz, 401 handler
  support_api.py    customer-API client: retries, pagination, caching, identity pinning
  sanitize.py       staff-only field removal, unreleased-mark redaction, injection neutralising
  facts/            deterministic business logic: policies, fees, attendance, assessments, schedule, progress
  agent/            prompt.py (rules), llm.py (OpenRouter), guard.py (validate/fallback), memory.py, service.py
tests/              unit/ (offline), integration/, live/, fixtures/ (recorded practice data)
scripts/smoke.py
```

## Deployment

Hosted on Vercel (Python runtime). `app.py` is the entrypoint (it re-exports `samadhan.main:app`) and
`vercel.json` raises the function limit to 60 s; the service itself enforces the 30 s contract deadline.
Set `SUPPORT_API_KEY`, `OPENROUTER_API_KEY` and `MODEL_ID=anthropic/claude-haiku-5.5` as Production
environment variables, then `vercel deploy --prod`.

* The service has no data of its own: every answer is built from the customer API (`SUPPORT_API_BASE`).
  If that API is unreachable, `POST /ask` still returns a contract-valid `handoff` with a staff summary
  instead of guessing, and `/healthz` stays green because it only checks configuration.
* Serverless instances do not share memory, so multi-turn context is only reliable while requests land on
  the same warm instance; add a shared store (for example Redis) before relying on it in production.

## Known limits

* Conversation memory is in-process: run **one** instance (or add a shared store before scaling out).
* Live and integration tests need the customer API to be reachable; they cannot run when it is offline.
* Model behaviour is validated by `pytest -m live` on the 3 practice students only. The hidden acceptance
  tests use other students and questions, so review the printed replies after any prompt change.
* `student_token` is cached for 60 s and snapshots for 30 s; a revoked token can therefore be honoured
  for up to a minute.
