# Expense agent STRIDE assessment

Assessed 2026-12-06. Scope: persistent decision tool, ADK workflow, manager API,
and deployment boundaries. This is a source-level assessment, not a cloud audit.

## System and trust boundaries

1. Pub/Sub-shaped HTTP input enters `app/fast_api_app.py`. The durable inbox claims
   the full-subscription/message key before workflow execution. The short
   subscription name selects the session user; it is an identifier, not proof of identity.
2. `expense_agent/agent.py` validates the expense, scrubs known SSN/card patterns
   in every model-visible field, and stores a canonical expense record.
3. Clean expenses below the configured threshold ($100 by default) are recorded automatically. Flagged expenses at any
   value skip the LLM. Other expenses at or above the threshold receive an LLM risk assessment.
4. The human gate persists a pending approval and pauses. A manager request is
   authenticated against hashed service tokens and exact subscription scopes.
5. The decision endpoint creates request-local identity context and resumes the
   workflow. The registered ADK decision tool validates input and identity again.
6. PostgreSQL compares the pending state and writes a unique immutable decision
   in one transaction. ADK session events use persistent database storage too.

External services: configured model provider (native Gemini or LiteLLM), PostgreSQL/Cloud SQL, and future deployment IAM/Secret
Manager. The model has no database credentials or decision tools. A trusted
Python caller can establish manager context; arbitrary Python execution is outside
this runtime boundary. The developer shell hook is a separate defense.

## Assets and enforcement

| Asset | Enforcement point |
| --- | --- |
| Manager identity and scope | `security.authenticate_manager`, `require_manager` |
| Tool argument contract | `tools.RecordDecisionInput`, `DecisionTool.run_async` |
| Runtime tool allowlist | `tools.RuntimeToolValidator` |
| App/user/session ownership | `tools.validate_decision_call`, `Store.record` |
| Pending-state transition and duplicate protection | Transactional compare-and-set and unique audit expense key |
| Audit immutability | PostgreSQL update/delete/truncate triggers; separate runtime DB grants required |
| Approval vocabulary | Strict `ApprovalDecision` literal values |
| Known PII / injection controls | `parse_and_route`, `security_checkpoint` |
| Persistence across workers | PostgreSQL ledger and ADK `DatabaseSessionService` |

## STRIDE findings

| Category | Attack | Implemented control | Residual / deployment work |
| --- | --- | --- | --- |
| Spoofing | Forged manager ID in model arguments or session state | Identity is taken only from authenticated server context; body identity fields are rejected | Service tokens are bearer credentials, not end-user SSO. Configure individual identities, secret rotation and dashboard authentication |
| Spoofing | Forged Pub/Sub source or colliding short subscription names | Manager scope is checked independently of expense arguments | Trigger provenance and project identity need authenticated push/Cloud Run IAM; do not expose this backend publicly without those controls |
| Tampering | Changing expense amount after review or finalizing another session | Tool reads canonical DB expense and checks app/user/session; DB is authoritative for final amount | Generic ADK/session/A2A APIs are hidden by default; explicit development/trusted-interface opt-in still requires separate access controls |
| Tampering | Competing approvals or changed replay | Conditional pending transition and unique audit key allow only one decision; identical retries are idempotent | Durable inbox claims deduplicate full-subscription/message IDs and conflict on changed data. Crashes/failed deliveries require manual reconciliation; inbox, ledger and session writes are separate transactions |
| Repudiation | Erasing or changing a recorded decision | Audit includes actor, outcome and timestamp; mutation triggers prevent update/delete/truncate | Migration owner can alter schema; use a least-privilege runtime login, backups and restricted Cloud Logging access |
| Information disclosure | PII reaches the risk model or final outcome | Known SSN/card patterns are scrubbed from all model-visible input fields and manager notes | Original ADK input events and eval traces can retain raw input. Apply access restrictions and retention. Regex scrubbing is not comprehensive DLP |
| Information disclosure | DB errors expose credentials or SQL values | SQLAlchemy hides ledger parameters; trigger errors return generic HTTP detail | Infrastructure logs and framework debugging must remain access-restricted |
| Denial of service | LLM spending or DB connection exhaustion | Bounded ledger/session pools; ledger connection and statement timeouts; injection bypasses LLM | HTTP bodies are bounded to 256 KiB and expense text is bounded. Per-source quotas, spending limits and Cloud Run max-instance/concurrency limits remain deployment requirements |
| Elevation of privilege | Model calls a decision tool or spoofs a human reply | Model has no decision tools; global tool allowlist plus independent tool authentication; generic HTTP approval resumes blocked | Keep A2A/dev APIs service-private; direct execution of arbitrary Python is outside the threat boundary |

## Transaction and recovery semantics

- The decision audit and expense status are committed atomically in PostgreSQL.
- ADK event persistence is a separate transaction. If a worker stops after the
  audit commit, a matching manager retry returns the authoritative saved outcome.
- The restart test recreates the ADK session service and resumes the pending
  workflow against the same database, demonstrating no in-memory session reliance.
- No payment executor exists. Adding payment dispatch will require its own
  transactional outbox/idempotency boundary and reconciliation tests.

## Verification

Outcome tests cover thresholds, malformed amounts/input, redaction, injection,
approval vocabulary, authenticated decisions, ownership, replay, concurrent
conflicting decisions through independent database clients, audit mutation denial,
and pending-workflow resumption after session-service recreation. These contracts
run against isolated SQLite and real disposable PostgreSQL databases. LLM quality
is assessed separately with the project's five-case full-trace evaluation.

## Cloud release conditions

Before deployment, provision the managed database and runtime/migration identities,
inject secrets, run initial schema setup, configure authenticated Pub/Sub ingress,
restrict generic ADK endpoints, and set database/LLM capacity limits. Infrastructure
provisioning and cloud IAM verification are not performed by this implementation.

## Provider and serving changes

Model/backend/endpoint configuration is server-owned. Native Gemini uses JSON
Schema transport for strict Pydantic risk output; LiteLLM retains its provider
schema conversion. Unexpected fields are rejected locally, and provider failure
cannot fall back to automatic approval. Models cannot select endpoints or access
the decision tool. Operators must approve each provider's data handling and
verify schema support; offline adapter tests do not certify all providers.

Generic ADK inspection/session/run and A2A routes are blocked by default. Explicit
ENABLE_DEV_UI/ENABLE_TRUSTED_INTERFACES enables them only for trusted use. The
manager decision API retains independent authentication. Public business triggers
still rely on authenticated ingress for source provenance. Health probes reveal
only process/readiness status; readiness is not a provider health check.

The durable inbox stores original trigger responses, not current decision state.
A completed replay may report an old pause; authenticated expense lookup is the
source for the current decision. Operator repair must never remove audit decisions.
The container runs as a non-root user. Original session events may retain raw PII.

## Verification evidence

The full deterministic suite was run against a disposable PostgreSQL database,
including concurrent decisions/claims and real local HTTP, ADK and A2A tests.
Lint/format, the repository Semgrep rule, package builds and synthetic live model
traces are release checks; see docs/operations.md for release gates and limits.
Cloud IAM, network policy, production database grants, backup restore, cost limits
and operational monitoring have not been validated by this source assessment.
