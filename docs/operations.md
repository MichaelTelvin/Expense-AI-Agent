# Operations and release readiness

## Runtime configuration

Use PostgreSQL via EXPENSE_DATABASE_URL. ADK sessions use the same URL unless
SESSION_SERVICE_URI explicitly selects another service. Cloud Run rejects SQLite
ledger/session URLs. Local tests use isolated SQLite; it is not a deployment
fallback. LOGS_BUCKET_NAME selects GCS artifacts; otherwise artifacts are in memory.
Current workflows do not depend on persistent artifacts. A2A task state is in
memory and is not suitable for durable public task delivery.

The manifest records the original scaffold, has deployment_target=none, and is
not proof of configured infrastructure. Run `make init-db` before serving. The
initializer creates missing inbox/expense/audit/session tables and audit triggers;
existing installations need it again after this inbox addition. It does not alter
existing columns or implement versioned migrations. Back up first and use a
migration identity; the runtime identity must not own schema or alter triggers.

Ledger/session pools are capped at five connections each per worker with no
overflow. Ledger queries have a 15-second statement timeout and connection
attempts a 10-second timeout. LiteLLM requests have a 60-second timeout with two
retries. Native Gemini uses its SDK defaults. Size ingress/request timeouts,
Pub/Sub acknowledgement deadlines, max instances and concurrency for model latency.

The container runs as uid 10001. Build with `docker build -t expense-agent .`.
Supply secrets at runtime, never with build arguments. The Docker context excludes
.env variants, credentials, artifacts and developer configuration. Test the image
with your actual target architecture and database/network setup before release.

## Required deployment controls

- Authenticate Pub/Sub pushes with IAM/OIDC at ingress. The application does not
  validate push OIDC claims and subscription names are not authenticated identity.
  Restrict projects/subscriptions upstream to avoid short-name scope collisions.
- Use TLS, network restrictions and rate/usage quotas. The application bounds HTTP
  bodies and input fields but has no per-identity rate limiter or global LLM budget.
- Keep ENABLE_DEV_UI and ENABLE_TRUSTED_INTERFACES disabled. Opt-in ADK/A2A/session
  APIs can inspect or mutate sensitive state and need separate trusted access.
- Inject credentials from a secret manager, rotate scoped manager tokens, isolate
  DB/network roles, enable PostgreSQL backups and test restore procedures.
- Restrict raw ADK sessions and traces. They can retain original unredacted input;
  regex scrubbing only protects known patterns at the model/outcome boundaries.
- Use provider endpoints approved for expense data and configure retention and
  data residency. Validate structured-output behavior for each selected model.
- Configure alerts for HTTP failures, unfinished deliveries, pool exhaustion,
  model errors, pending approvals and unexpected cost. Cloud telemetry is disabled
  by default; no dashboards, paging or SLOs are provisioned by this repository.

For Cloud SQL, attach the instance to Cloud Run and grant the service account
Cloud SQL Client access. A socket URL can be:
`postgresql+asyncpg://expense_app:URL_ENCODED_PASSWORD@/expenses?host=/cloudsql/PROJECT:REGION:INSTANCE`.
Use a regional location supported by Cloud Run/SQL, independently of the model's
GOOGLE_CLOUD_LOCATION (often global). See the
[Cloud SQL connection guide](https://docs.cloud.google.com/sql/docs/postgres/connect-run).

## Delivery and failure recovery

The inbox prevents concurrent or repeated deliveries from starting duplicate
workflows. Its key hashes the original subscription and message ID; its fingerprint
hashes serialized data. It saves the trigger response after successful completion
or pause. Decision writes separately use an immutable key and a conditional
pending transition.

These are separate transactions across inbox, ledger and ADK session storage.
A worker crash can leave PROCESSING, and a caught workflow error leaves FAILED.
Retries return 503 and do not start another workflow. There is no automatic
stale-claim takeover: that would risk duplicate expenses after an ambiguous write.

For an unfinished delivery:

1. Stop/restrict that source and inspect restricted application logs and ADK
   sessions using message ID and subscription. Confirm no worker is still active.
2. Inspect expense_deliveries and canonical expense_records/session events using
   an authorized operator account. Determine whether an expense/decision exists.
3. If an expense reached PENDING, complete it through the authenticated decision
   API. Preserve audit rows. If an outcome exists, retain that canonical outcome.
4. Reconcile the inbox response through an operator-reviewed DB repair. If there
   was provably no workflow or expense created, an operator can remove only that
   inbox claim to allow a retry. Never delete an immutable decision to replay work.
5. Record the repair, verify current expense/session state, then restore delivery.

No repair endpoint or unattended reconciliation job is implemented. Configure
Pub/Sub dead-letter handling for persistent errors. Malformed events return 400;
Pub/Sub may retry those too, so avoid an unbounded poison-message loop. This
service is an approval ledger, not an exactly-once payment processor.

## Release gates

1. Run frozen dependency install, lint/format, Semgrep, build, and the complete
   suite against a disposable PostgreSQL database. CI implements these checks.
2. Generate and grade fresh full traces with the target model and separate eval
   database. Review each rationale, scores, errors, and regression comparisons.
3. Review dependency/container advisories, exercise secret rotation and restore,
   test IAM/ingress, confirm least-privilege DB grants, quotas, dead-letter handling,
   reconciliation procedures and monitoring in the intended environment.
4. Choose a repository license before distributing the combined project. Existing
   source headers do not establish a license for all newly authored files.
5. Obtain explicit human approval for development deployment. Before production,
   choose single-project infrastructure or a full CI/CD deployment pipeline.

Passing repository checks alone does not certify a deployment as production ready.
