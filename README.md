# Ambient Expense Agent

An event-driven, **graph-based expense approval workflow** built with Google ADK
and FastAPI. It uses predefined nodes and conditional edges, rather than a
reactive (ReAct) agent loop in which the model chooses the next action or tool.
The graph controls routing and human approval; the model only provides advisory
risk assessments.

It accepts Pub/Sub expense events, applies a deterministic threshold, requests
advisory model risk reviews, and records authenticated human decisions in
PostgreSQL. It records approvals; it does not initiate payments.

## Implemented features

| Area | Behavior |
| --- | --- |
| Workflow | ADK graph with validation, routing, risk review, resumable human gate, and final outcome |
| Policy | Clean expenses strictly below the configurable USD threshold auto-approve without an LLM; the threshold defaults to $100 |
| Risk review | Structured LOW/MEDIUM/HIGH assessment with factors and manager summary; no decision tools or authority |
| Model support | Native Gemini or ADK LiteLLM adapter for other providers and compatible local endpoints |
| Input safety | Strict amount validation, bounded text and HTTP bodies, known SSN/card redaction, heuristic injection escalation |
| Human approval | Hashed bearer credentials, exact subscription scopes, request-local manager identity, canonical session ownership checks |
| Persistence | PostgreSQL expense ledger, pending approvals, immutable decision audit rows, shared persistent ADK sessions |
| Retry safety | Durable delivery claims, completed delivery replay, changed-payload conflicts, idempotent identical decisions, competing-decision protection |
| API | Pub/Sub aliases, authenticated expense lookup and decision endpoints, OpenAPI docs, liveness and readiness |
| Development | Local Docker PostgreSQL setup, shared inspection UI, opt-in trusted ADK/A2A interfaces |
| Evaluation | Full chronological traces including actual model requests, synthetic authenticated manager resumes, routing/security LLM judges, saved JSON/HTML grading reports |
| Verification | Deterministic security/regression tests, PostgreSQL concurrency tests, HTTP/ADK/A2A integration tests, lint/format, Semgrep hook, CI and package build |

## Quick start

Requires Python 3.11–3.13, [uv](https://docs.astral.sh/uv/), Docker, and a model
provider account or compatible local server. Provider quotas and charges apply.
No model keys are needed for deterministic tests.

```bash
cp .env.example .env
make install
# Edit .env to set your model credentials and configuration.
make local-setup
make local-up
make playground
```

`make local-setup` preserves existing API keys and model selection, creates local
PostgreSQL/manager credentials, and restricts `.env` to its owner. For native
Gemini it selects AI Studio; for LiteLLM it preserves provider settings. It
refuses to overwrite a non-study database configuration. No credentials are
printed. The generated EXPENSE_LOCAL_MANAGER_TOKEN has `expenses` and `test-sub`
scopes; use it as the bearer token for local manager requests.

The inspection UI is at `http://127.0.0.1:8080/dev-ui/`. PostgreSQL listens on
loopback port 5433 and retains its named Docker volume. `make local-down` stops
it without deleting data. Keep the matching ignored `.env` password: changing
the file does not rotate the password inside an existing PostgreSQL volume.

For an existing PostgreSQL database, set EXPENSE_DATABASE_URL, run `make init-db`,
then `make run`. This starts the production API with development routes hidden.
Initialization creates missing tables and audit triggers; it is not a versioned
migration system. See [operations](docs/operations.md) before deployment.

## Select a model

The compatibility default remains `gemini-3.1-flash-lite` with native Gemini.
Set GEMINI_API_KEY for AI Studio, or configure the Google Cloud backend and ADC.
The repository never changes an existing secret or model ID automatically.

Other providers use [ADK's LiteLLM adapter](https://adk.dev/agents/models/litellm/):

```dotenv
EXPENSE_MODEL_BACKEND=litellm
EXPENSE_MODEL=openai/YOUR_MODEL_ID
OPENAI_API_KEY=your-provider-key
```

Use the provider's model prefix and standard credential variables, such as
ANTHROPIC_API_KEY for an `anthropic/` model. A compatible local server can use an
`openai/` model ID and EXPENSE_MODEL_API_BASE, for example
`http://127.0.0.1:11434/v1`. Endpoint configuration is trusted operator input.
Only use endpoints authorized to receive expense data.

The chosen model must support structured JSON/schema output. Provider support,
model availability, credentials and schema behavior must be verified with your
own evaluation run. The adapter path is covered with offline configuration
contracts; that does not certify every provider/model combination.

Set APPROVAL_THRESHOLD to a finite positive USD amount. Values at or above it
require human approval; flagged input requires review at every amount. Models
cannot change the threshold or approve expenses. Restart after configuration
changes. All environment options are illustrated in [.env.example](.env.example).

## Submit and decide an expense

```bash
curl http://localhost:8080/pubsub \
  -H 'Content-Type: application/json' \
  -d '{"subscription":"projects/local/subscriptions/expenses","message":{"messageId":"local-1","data":{"amount":42.5,"submitter":"Synthetic user","category":"Office","description":"Stationery","date":"2026-12-06"}}}'
```

Real Pub/Sub sends base64-encoded JSON in `message.data`; plain JSON objects and
JSON strings are accepted for local testing. The response contains session_id,
expense_id, user_id, message_id, hitl_paused, outcome, and a development UI URL.
The short subscription selects the session user. Repeated deliveries with the
same full subscription/message ID and identical data return the original response.
Use a new message ID for a new expense.

At $100 or above, a clean expense pauses after risk review. Recognized injection
attempts bypass the model and pause for security review. Use the authenticated
decision endpoint to resume; the UI's approval reply box is deliberately blocked.

Configure EXPENSE_MANAGER_CREDENTIALS as server-owned JSON:

```json
[{"identity":"manager@example.com","token_sha256":"<SHA-256 hex digest of a random token>","subscriptions":["expenses"]}]
```

Generate a random bearer token with at least 32 characters, store its hash in
that configuration, and supply the token only to the authorized manager client.
An empty credential list authorizes nobody. Use separate tokens per identity,
TLS, and a secret store in production. This is service-token authentication;
end-user login and SSO are not implemented.

```bash
curl http://localhost:8080/expenses/EXPENSE_ID \
  -H "Authorization: Bearer $MANAGER_TOKEN"

curl http://localhost:8080/expenses/EXPENSE_ID/decision \
  -H "Authorization: Bearer $MANAGER_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"decision":"approved","notes":"Business purpose confirmed"}'
```

Manager scopes match exact short subscription names. Identical decision retries
return the original outcome; conflicting decisions return 409. See the
[API contract](docs/api.md) and `/docs` on your running server.

## Tests and evaluations

```bash
make install
make lint
make test
```

Tests use isolated SQLite by default and model substitutes, including security
attacks, amount boundaries, ownership checks, immutable audit records, concurrent
claims/decisions, and real local HTTP server/ADK/A2A contracts. For production
transaction verification, set EXPENSE_TEST_DATABASE_URL to a disposable
PostgreSQL database. CI runs the full suite against PostgreSQL.

Live evaluations use actual configured model requests and a simulated manager
that approves clean reviews and rejects security escalations. The custom trace
generator establishes trusted expense-specific manager context; the generic
trace generator cannot substitute for this human approval flow.

```bash
# In .env, configure a separate PostgreSQL database:
# EXPENSE_EVAL_DATABASE_URL=postgresql+asyncpg://.../expense_eval
make generate-traces
make grade
```

The generator refuses a missing evaluation URL or one identical to the application
URL. Operators must ensure it points to a dedicated non-production database;
string comparison cannot detect different URLs for the same database. It creates
the evaluation ledger tables. Sessions are in memory for these synthetic runs.
The bundled cases and rubrics require APPROVAL_THRESHOLD=100.

Traces include the actual model input, workflow events, human pause/resume, and
final outcomes. The two configured judges score routing correctness and security
containment on a 1–5 scale with a minimum of 4 for each. Judges inherit the expense
model/backend; EVAL_JUDGE_MODEL, EVAL_JUDGE_MODEL_BACKEND, and
EVAL_JUDGE_MODEL_API_BASE allow independent selection. The local grade adapter
invokes agents-cli 1.16.0 while preventing unused managed evaluation calls from
requiring ADC. `make grade` installs the project's provider dependencies in that
isolated CLI environment.

Outputs go to ignored `artifacts/traces/` and `artifacts/grade_results/`. Review
per-case explanations and compare reports with `agents-cli eval compare`.
LLM scores do not replace deterministic security tests. Raw input may remain in
session events and traces; use synthetic data and restrict retention/access.
Do not run prompt optimization unless explicitly requested.

## Enterprise production readiness

Before enterprise deployment, complete these requirements:

- Add explicit provider retry/backoff policies and safe automatic resumption of
  failed model reviews using the existing expense/session; configure dead-letter
  handling and test crash recovery across inbox, ledger and session transactions.
- Enforce authenticated ingress, source-project restrictions, enterprise SSO/RBAC,
  secret rotation, least-privilege database roles and private networking.
- Add versioned migrations, tested backup/restore procedures, retention policies
  for raw events and traces, and provider/data-residency approval.
- Establish rate and spending limits, telemetry, alerts, SLOs and incident runbooks;
  keep development interfaces disabled.
- Validate target models with live evaluations, review dependencies and container
  vulnerabilities, perform independent security testing, and establish deployment
  promotion/rollback gates. Choose a distribution license before public release.

See [operations](docs/operations.md) for deployment and recovery details. Current
tests and security controls do not establish enterprise production readiness.

## Repository and operational guidance

| Path | Purpose |
| --- | --- |
| expense_agent/agent.py | Workflow graph, sanitization, routing, human gate |
| expense_agent/config.py | Validated threshold and provider adapter selection |
| expense_agent/schemas.py | Expense, advisory risk, decision and outcome contracts |
| expense_agent/security.py | Credential validation and request-local manager context |
| expense_agent/tools.py | Decision tool and runtime argument/authorization validation |
| expense_agent/database.py | Durable inbox, canonical expenses, transactional decision ledger |
| app/ | ADK entry point, HTTP API, shared services, trusted A2A integration |
| tests/ | Deterministic contracts, HTTP integration, live full-trace evaluations |
| .agents/ | Coding guidance, shell-call development hook, STRIDE skill |
| .github/workflows/ci.yml | PostgreSQL regression, lint, security rule and build checks |

Read [the spec](.agents-cli-spec.md), [API](docs/api.md),
[operations and release gates](docs/operations.md), [threat model](threat_model.md),
[security policy](SECURITY.md), and
[contributing guide](CONTRIBUTING.md).
The shell hook depends on client support and is not a runtime sandbox. Runtime
validation is enforced independently in Python.

No cloud deployment or CI/CD infrastructure is configured by the manifest.
Deployment needs explicit human approval. A public release also needs the
repository owner's license choice; existing source headers remain in place.
