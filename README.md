# PharmaFlow

Order approval for pharmaceutical distributors. Agents check stock, licence and credit and prepare a
recommendation. A person with the right role approves it. Deterministic services reserve the stock.

What is built against the PRD, and what is not, is in [docs/STATUS.md](docs/STATUS.md).

## Run it

You need Docker.

```sh
cp .env.example .env      # fill in the two passwords and three secrets: openssl rand -hex 32
docker compose up --build -d
docker compose run --rm migrate python -m app.cli seed-demo
```

Open http://localhost:3000 and sign in to workspace `demo` as `owner@demo.example`, `ops@`, `finance@`,
`warehouse@` or `admin@`. The password is `pharmaflow-demo`. The data is invented. Never seed the demo
into a deployment other people can reach, because its password is public.

To see the PRD's example, sign in as `ops@`, order 300 of PCM-500 for CUST-01, then open the order as `owner@`.

For a real workspace:

```sh
docker compose run --rm migrate python -m app.cli create-tenant \
  --slug acme --name "Acme Pharma" --admin-email admin@acme.example --admin-name "A. Rao"
```

## How it fits together

| Part | Where | What it does |
| --- | --- | --- |
| Web | `frontend/` | Next.js. Forwards `/api` to the API and nothing else. |
| API | `backend/app/` | FastAPI. Rules, approvals, stock and receivables. The only part that can write. |
| Agents | `backend/agents/` | LangGraph worker in its own process. No database access. |
| Database | `backend/migrations/` | PostgreSQL with row-level security on every business table. |

1. An order is saved as pending and a job is queued.
2. The worker claims the job and gets one short-lived token per agent. Each token opens one tool, for one order.
3. The Order, Inventory and Finance agents read their results in parallel. The Supervisor drafts the packet.
4. The API works everything out again and refuses a packet that differs from its own result.
5. A person approves, reduces or rejects. The API locks the stock and the customer, checks again, and either
   reserves or says what changed.

The rules live in one function, `assess()` in `backend/app/services/rules.py`. Both the agents and the approval use it.

### What the language model does

It words the summary, and nothing else. It sees codes and numbers, never names or notes. If its text holds a
number that is not in the records, the standard wording is shown instead. `LLM_PROVIDER=none` is the default
and everything works without a model. For Azure OpenAI, set `LLM_PROVIDER=azure_openai` and the four `AZURE_OPENAI_*` values.

## Develop

You need PostgreSQL 16, [uv](https://docs.astral.sh/uv/) and Node 22. Create a role `pharmaflow_owner` with
`LOGIN CREATEROLE CREATEDB` and a database it owns, then put the settings from `backend/app/config.py` in `backend/.env`.

```sh
cd backend && uv sync
uv run python -m app.cli migrate
uv run uvicorn app.main:app --reload      # API on port 8000
uv run python -m agents.worker            # agents, in another terminal
cd ../frontend && npm ci && npm run dev   # web on port 3000
```

Tests need a real PostgreSQL. `run-tests.sh` drops and recreates databases named `pharmaflow_test_*`.

```sh
cd backend
./run-tests.sh                     # all tests, one database per file
uv run python -m evals.run         # agent evaluation; uses the database pharmaflow_test
uv run python -m evals.run --live  # the same, with the model set in .env
```
