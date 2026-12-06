# Local Project Context & Secure Coding Standards

## Core Paved Roads

We systematically address common vulnerability classes by guiding the agent
to use our pre-configured, secure-by-default helper patterns instead of
writing raw implementation logic from scratch.

1. **Tool Input Validation**: Every agent tool must validate incoming
   parameters against strict Pydantic schemas rather than parsing raw
   dictionaries or strings.

2. **No Shell Execution**: Never use `run_command` or raw shell execution
   tools unless explicitly approved by `hooks.json`.

3. **Pre-Commit Remediation Loop**: If a git commit fails due to a pre-commit
   hook error (such as a Semgrep scan finding), you MUST treat the violation
   as a refactoring task, apply targeted fixes, run tests to verify no
   regressions, and attempt to commit again.

## TDD Planning Gate

During the Plan phase, you must decompose the workspace task into logical,
modular stages. Every implementation plan MUST include a dedicated
**Security Boundaries & Assertions** section outlining specific edge cases
that could exploit the feature.


## Release and model portability

Model configuration is server-owned. Preserve the configured model unless the
user requests a change; provider portability must not move authorization into
model output. Keep the risk reviewer tool-free and use strict output schemas.

Run the complete test suite, including a disposable PostgreSQL run for database
changes. Live evaluations must use EXPENSE_EVAL_DATABASE_URL and synthetic data;
never inherit the application database for evaluation writes. Do not claim
production readiness without separating verified checks from ingress/IAM,
least-privilege DB grants, quotas, retention, recovery and deployment work.

Development hooks depend on the client's support and are not shell sandboxes.
Use supported hooks for command inspection; runtime tool validation is a separate
Python boundary. Never expose .env contents when diagnosing configuration.
