# Contributing

Read AGENTS.md and .agents/CONTEXT.md first. Changes need a modular plan with a
Security Boundaries & Assertions section. Reproduce deterministic defects with
outcome-based tests before patching; use full-trace evals for model quality.

```bash
make install
uv run --no-sync pre-commit install
make lint
make test
```

`make test` runs the full suite, including local HTTP subprocess tests. The default
isolated SQLite database requires no API keys. Set EXPENSE_TEST_DATABASE_URL to a
disposable PostgreSQL database to verify production transactions; never use an
application or production database. CI supplies its own PostgreSQL service.

Run `make generate-traces` and `make grade` for model/workflow changes. The
generator requires a separate EXPENSE_EVAL_DATABASE_URL and uses synthetic data.
Record model/backend, reports, per-case explanations and comparison results in
your PR. Do not commit traces or secrets. Do not optimize prompts or deploy
without the explicit authorization required by AGENTS.md.

Run pre-commit on candidate files before committing. Because this repository
may initially be entirely untracked, `pre-commit run --all-files` sees nothing
until files are staged; pass explicit filenames for a pre-staging audit. Fix
findings instead of bypassing hooks. There is no project-wide license grant yet;
existing source copyright/license headers must be preserved. Repository owners
must choose the distribution license before a public release.
