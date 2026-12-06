# HTTP API contract

The backend's production surface is listed below. `/docs`, `/redoc`, and
`/openapi.json` expose generated API documentation. All request bodies are limited
to 256 KiB, including chunked requests. Ingress must authenticate Pub/Sub source
identity; these trigger handlers do not verify OIDC tokens themselves.

| Method and path | Authentication | Result |
| --- | --- | --- |
| POST /pubsub | Trusted authenticated ingress | Process or pause a delivery |
| POST /, /trigger/pubsub, /apps/app/trigger/pubsub | Same as /pubsub | Aliases |
| GET /expenses/{expense_id} | Manager bearer token and subscription scope | Canonical expense, risk, status and decision |
| POST /expenses/{expense_id}/decision | Manager bearer token and scope | Resume pending workflow and return recorded outcome |
| GET /healthz | None | 200 if process is responsive |
| GET /readyz | None | 200 if ledger query succeeds and runner exists; otherwise 503 |

Readiness does not call a model, establish provider readiness, or test every
session/artifact backend. Do not expose a backend publicly based only on probes.

## Expense input

A Pub/Sub object contains `subscription` and `message`, with a `messageId` (or
`message_id`) of 1–256 characters and `data`. Production clients should supply a
fully qualified subscription. For backwards compatibility, a missing subscription
uses `pubsub-trigger`. Data may be base64 UTF-8 JSON, serialized JSON, or a JSON
object for local testing. Expense fields:

| Field | Constraint/default |
| --- | --- |
| amount | Required JSON number, finite, 0 through 1e12 USD; booleans/strings rejected |
| submitter | String up to 320 characters; default Unknown |
| category | String up to 200 characters; default General |
| description | String up to 10,000 characters; default empty |
| date | String up to 64 characters; default server-local current date |

The date is descriptive metadata, not an authorization signal; calendar validity
is not currently enforced. Client-supplied status, identity and security fields
are discarded. Known SSN/card patterns are redacted in every field before the
risk model sees them. Redaction is not comprehensive PII discovery.

A successful trigger returns HTTP 200, including when paused for manager input:

```json
{"status":"success","session_id":"...","expense_id":"...","user_id":"expenses","message_id":"...","hitl_paused":true,"outcome":null,"dev_ui_url":"/dev-ui/?..."}
```

An automatic outcome has status AUTO_APPROVED and decision_by SYSTEM_AUTO_APPROVE.
Human outcomes have APPROVED or REJECTED and decision_by HUMAN_MANAGER. The
canonical audit row separately stores the authenticated actor identity.

Completed redeliveries return the original response, which may still say paused
after a later manager decision. Fetch the expense for current state. The durable
key includes the original full subscription and message ID. Fingerprints compare
serialized message.data (with object keys sorted); changing encoding or JSON-string
whitespace can count as changed data. Pub/Sub redelivery preserves message data.
Different source projects using the same short subscription name still share a
manager scope: restrict accepted projects at ingress.

## Manager decision input

```json
{"decision":"approved","notes":"Optional justification"}
```

`decision` must be exactly approved or rejected. `notes` is nullable and bounded
to 2,000 characters. Extra fields are rejected. Known SSN/card patterns in notes
are scrubbed before recording. The manager token must be at least 32 characters
and match a configured SHA-256 hash; identity and allowed subscription names come
from the server configuration. Neither model arguments nor mutable session state
can establish manager context.

## Errors

| HTTP code | Meaning |
| --- | --- |
| 400 | Invalid JSON/envelope/expense or missing/invalid message ID |
| 401 | Missing or invalid manager bearer credential |
| 403 | Expense outside manager scope or generic ADK approval resume attempted |
| 404 | Expense absent, unknown route, or trusted interface hidden |
| 409 | Changed delivery payload, conflicting decision, or expense not pending |
| 413 | Request body exceeds 256 KiB |
| 422 | Invalid manager decision schema |
| 500 | Workflow/model failure; no fallback approval |
| 503 | Authentication configuration invalid, runner unavailable, readiness failure, or unfinished delivery |

A duplicate unfinished delivery returns Retry-After: 30. It may be actively
processing or may require reconciliation after a failure/crash. See operations.

Generic ADK session/inspection/run and A2A interfaces require ENABLE_DEV_UI=1 or
ENABLE_TRUSTED_INTERFACES=1. They are trusted interfaces: keep them on loopback or
behind separate authorization. Generic approval resumes remain forbidden even
when trusted routes are enabled; use the manager decision endpoint.
