# AI Interview Service

FastAPI service for AI-powered mock technical interviews. It generates five
questions from a resume and a job description, scores the answers and returns a
report. An AI coach chats with users about their results.

- **Live:** https://ai-interview-suite-api.onrender.com ([docs](https://ai-interview-suite-api.onrender.com/docs))
- **Front:** [ai-interview-suite/front](https://github.com/ai-interview-suite/front)
- **Stack:** FastAPI, Python 3.12, PostgreSQL, Redis, LangChain + LangGraph via [OpenRouter](https://openrouter.ai)

## Setup

Requires Python 3.12, PostgreSQL and Redis.

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # then fill it in
alembic upgrade head
uvicorn app.main:app --reload
```

API docs: http://localhost:8000/docs

### Environment

| Variable | Example / default |
| --- | --- |
| `DATABASE_URL` | `postgresql+asyncpg://<user>:<password>@localhost:5432/interview_db` |
| `OPENROUTER_API_KEY` | — |
| `OPENROUTER_BASE_URL` | `https://openrouter.ai/api/v1` |
| `AI_MODEL` | a model that supports tool calling |
| `JWT_SECRET_KEY` | — |
| `SESSION_SECRET_KEY` | — |
| `CORS_ORIGINS` | `http://localhost:3000` (comma-separated) |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | Google OAuth web client |
| `REDIS_URL` | `rediss://default:<password>@<host>.upstash.io:6379` |
| `GOOGLE_REDIRECT_URI` | default `http://localhost:8000/auth/google/callback` |
| `FRONTEND_URL` | default `http://localhost:3000` |
| `COOKIE_SECURE` | default `true` |

For a Neon database, use the `postgresql+asyncpg://` scheme and replace
`sslmode`/`channel_binding` with `?ssl=require`.

`check_openrouter.py`, `check_redis.py` and `check_neon.py` are quick
connectivity checks.

## How it works

1. **Start:** the resume PDF and job description go through the question
   planner graph (`app/agents/planner_graph.py`), which returns five questions.
2. **Answer:** answers are submitted one at a time.
3. **Submit:** each answer is scored 0–10 on technical accuracy (40%),
   relevance (25%), completeness (20%) and communication (15%), then combined
   into an overall score and recommendation.
4. **Retake:** a new attempt with the same or new questions. Earlier attempts
   are kept.
5. **Coach:** a LangGraph tool-calling agent (`app/agents/coach_graph.py`)
   that reads only the signed-in user's interviews and reports.

Auth uses httpOnly cookies: a short-lived JWT `access_token` and a rotating
`refresh_token`. Google sign-in is also supported.

## AI workflow and agent

Both are built with [LangGraph](https://langchain-ai.github.io/langgraph/) on
top of LangChain, in `app/agents/`.

### Question planner (workflow)

A fixed multi-step workflow: each node is one structured-output LLM call, and
the two analysis steps run in parallel.

```
        ┌─> analyze_resume ─┐
  START ┤                   ├─> plan_interview ─> write_questions ─> END
        └─> analyze_job ────┘
```

| Node | Output |
| --- | --- |
| `analyze_resume` | Candidate summary and skills |
| `analyze_job` | Must-have and nice-to-have skills |
| `plan_interview` | Matched and missing skills, five topics with a difficulty each |
| `write_questions` | One question per planned topic |

### Coach (agent)

A tool-calling agent: the LLM decides which tools to call, reads the results
and loops until it can answer.

```
  START ─> agent ──(tool calls)──> tools ─┐
             ▲  └──(final answer)──> END  │
             └────────────────────────────┘
```

| Tool (`app/agents/tools/`) | Returns |
| --- | --- |
| `list_my_interviews` | The user's interviews with latest and best score |
| `get_interview_report` | One attempt's full report with per-question feedback |
| `compare_attempts` | Score and recommendation of each attempt, and the change |

- **User scoping:** tools get the user id from the session, never from the
  LLM, so the coach can only read the signed-in user's data.
- **Memory:** a LangGraph checkpointer keeps each conversation by
  `thread_id`; the LLM sees the last 20 messages.

## Project layout

```
app/
  main.py         FastAPI app and router wiring
  config.py       Settings loaded from .env
  routers/        Endpoints: auth, interview, attempts, coach
  services/       Business logic: AI calls, scoring, sessions, Google OAuth
  repositories/   Database queries
  models/         SQLAlchemy models, one per table
  schemas/        Request and response models
  agents/         LangGraph planner workflow, coach agent and its tools/
migrations/       Alembic migrations
tests/            Pytest suite
```
