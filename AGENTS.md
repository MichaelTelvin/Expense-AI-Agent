# Coding Agent Guide

These instructions apply to any coding assistant working in this repository,
regardless of editor, model provider, or agent runtime.

Read `.agents/CONTEXT.md` before making changes. Follow its secure coding
standards and TDD planning gate, including a dedicated **Security Boundaries &
Assertions** section in implementation plans.

## Project Architecture

- `expense_agent/agent.py`: expense workflow, routing and human approval gate.
- `expense_agent/schemas.py`: expense, risk and approval schemas.
- `expense_agent/tools.py`: decision tool and runtime tool validation.
- `expense_agent/security.py`: authenticated manager identity and scope.
- `expense_agent/database.py`: durable delivery inbox and transactional PostgreSQL decision ledger.
- `expense_agent/config.py`: validated threshold and server-owned provider selection.
- `app/agent.py`: ADK entry point re-exporting the expense workflow.
- `app/fast_api_app.py`: Pub/Sub and authenticated manager HTTP endpoints.
- `app/app_utils/services.py`: shared persistent ADK session service.
- `tests/`: outcome-based security tests and full-trace evaluations.
- `threat_model.md`: STRIDE assessment and remaining deployment boundaries.

## Prerequisites

Install the CLI (one-time):
```bash
uv tool install google-agents-cli
```

---

## Development Phases

### Phase 1: Understand Requirements
Before writing any code, understand the project's requirements, constraints, and success criteria.

### Phase 2: Build and Implement
Implement workflow logic in `expense_agent/` and HTTP serving logic in `app/`.
Use `make playground` to run triggers and the inspection UI together on port 8080.
Preserve deterministic authorization: the risk-review LLM must not gain decision
authority or database credentials.

### Phase 3: The Evaluation Loop (Main Iteration Phase)
Use `make generate-traces` followed by `make grade`. The custom generator handles
the authenticated human approval gate; the generic generator does not establish
that trusted manager context. Inspect per-case explanations, fix demonstrated
failures, and compare saved reports with `agents-cli eval compare`. Use LLM judges
for generated response quality and pytest for deterministic application contracts.
Run prompt optimization only when the user requests it.

### Phase 4: Pre-Deployment Tests
Run `make lint` and the complete `make test` suite. Use a disposable PostgreSQL database through
`EXPENSE_TEST_DATABASE_URL` when changing persistence or transaction behavior.
Fix findings rather than weakening tests or security rules.

### Phase 5: Deploy to Dev
**Requires explicit human approval.** Run `agents-cli deploy` only after user confirms. See the **Deployment Guide** for details.

### Phase 6: Production Deployment
Ask the user: Option A (simple single-project) or Option B (full CI/CD pipeline with `agents-cli infra cicd`).

## Development Commands

| Command | Purpose |
|---------|---------|
| `make install` | Synchronize project dependencies using uv |
| `make init-db` | Initialize configured PostgreSQL ledger and session schemas |
| `make run` | Serve the ambient endpoints on port 8080 |
| `make playground` | Serve triggers and inspection UI together on port 8080 |
| `make test` | Run security and regression tests |
| `make generate-traces` | Generate workflow traces with simulated authenticated manager decisions |
| `make grade` | Grade saved full traces through agents-cli |
| `agents-cli eval dataset synthesize` | Synthesize multi-turn eval scenarios for your agent |
| `agents-cli eval compare` | Compare two grade-results files (regression check) |
| `agents-cli eval analyze` | Cluster failure modes from grade results |
| `agents-cli eval metric list` | List built-in metrics available in the SDK |
| `agents-cli eval optimize` | Auto-tune agent prompts using eval data |
| `agents-cli lint` | Check code quality |
| `agents-cli infra single-project` | Set up project infrastructure (Terraform) |
| `agents-cli deploy` | Deploy to dev |
| `agents-cli scaffold enhance` | Add deployment target or CI/CD to project |
| `agents-cli scaffold upgrade` | Upgrade project to latest version |

---

## Operational Guidelines for Coding Agents

- **Code preservation**: Only modify code directly targeted by the user's request. Preserve all surrounding code, config values (e.g., `model`), comments, and formatting.
- **NEVER change the model** unless explicitly asked.
- **Model 404 errors**: Fix `GOOGLE_CLOUD_LOCATION` (e.g., `global` instead of `us-east1`), not the model name.
- **ADK tool imports**: Import the tool instance, not the module: `from google.adk.tools.load_web_page import load_web_page`
- **Run Python with `uv`**: `uv run python script.py`. Run `agents-cli install` first.
- **Stop on repeated errors**: If the same error appears 3+ times, fix the root cause instead of retrying.
- **Terraform conflicts** (Error 409): Use `terraform import` instead of retrying creation.
- **Strict runtime boundaries**: Validate tool arguments with Pydantic; derive
  manager identity from authenticated context, never model arguments or mutable
  session state. Preserve ownership checks, pending approvals and delivery/decision idempotency.
  Keep generic ADK/A2A/session interfaces disabled in production.
- **Development hooks versus runtime validation**: `.agents/hooks.json` protects
  supported development tool calls; hook support depends on the coding client.
  Runtime expense-tool validation is enforced independently in Python.
- **Commit checks**: Fix pre-commit findings, run relevant tests, and retry the
  commit. Do not bypass hooks or weaken security rules.
- **Secrets**: Preserve existing `.env` secrets without displaying them. Keep
  credentials out of source, logs and commits; use Secret Manager for deployment.
- **Persistence**: The server requires `EXPENSE_DATABASE_URL`; sessions and
  decisions persist in PostgreSQL. SQLite is isolated to tests. Set `EXPENSE_EVAL_DATABASE_URL` to a dedicated
  evaluation database, never production data, for synthetic evaluations.
- **Locations**: `global` is the generative-model endpoint location. Select a
  supported regional location separately for Cloud Run and Cloud SQL.
