# Security

Do not put credentials, real receipts, or personal data into public issues or
pull requests. Report suspected vulnerabilities privately to the repository
maintainers through the hosting platform's private vulnerability reporting
feature when enabled; otherwise arrange a private channel with a maintainer.
No dedicated security mailbox or response SLA is established yet.

See [the threat model](threat_model.md) for trust boundaries and remaining risks,
and [operations](docs/operations.md) for deployment controls. This application
records expense decisions and does not transfer money.

Bearer tokens are scoped service credentials, not SSO. Rotate them in Secret
Manager and remove old hashes from EXPENSE_MANAGER_CREDENTIALS. Restrict ingress,
use TLS, isolate the runtime DB role, and keep development interfaces disabled.
Treat model output as advisory and raw ADK events/eval artifacts as sensitive.

Use the committed uv.lock and frozen dependency installation for releases. CI
runs deterministic contracts and local Semgrep rules; the custom scan currently
checks hard-coded Google API keys only and is not a comprehensive vulnerability
or secret scanner. Review dependency advisories and container vulnerabilities
before release. No independent penetration test has been performed.
