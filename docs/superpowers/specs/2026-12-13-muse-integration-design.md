# Muse integration design

Approved direction: the user asked to continue after choosing both Muse Code
and the Muse application, with one local encrypted memory and selected sharing.

## Approach

1. Muse Code uses the existing fixed-project stdio MCP server, with a distinct
   `muse` client label and a generated settings snippet. Existing clients keep
   their current defaults; adding Muse to connection installation is opt-in.
2. The Muse application uses an optional, authenticated HTTP gateway. Its
   initial contract is search, get and optional creation of proposed notes.
   It uses the same vault, without exposing imports, exports, deletion, keys,
   file browsing, project switching or quarantined records.

Direct MCP suits Muse Code. A separate memory copy would drift. Exposing the
entire vault over HTTP would conflict with selected sharing. Muse application
custom connectors are documented, but real connector authentication and network
reachability must be verified in the user's account before claiming completion.

## Local client

`config --client muse` generates Muse's `mcp_servers` JSON with transport stdio,
enabled true and mode optional. The existing unqualified config command still
generates the original three clients. `prepare_connections(..., clients=...)`
can explicitly install Muse into `.config/muse/settings.json` (or an explicit
XDG configuration root). Merge and rollback preserve unrelated settings.
Muse Code has the same full-project MCP access as the existing clients,
including imported history. The HTTP record allowlist does not apply to it.
Any text it retrieves may be sent to Meta; no actual client is activated here.

## HTTP boundary

The gateway binds only to 127.0.0.1. It requires a random bearer token of at
least 32 characters from a named environment variable; secrets are never put
into snippets, manifests, URLs, responses or logs. Persistent credentials must
be kept in an OS-protected secret store by the operator, not a plaintext file.
Token, policy and origin validation happen before opening an existing vault;
gateway startup must never initialize a missing database or key.

A local policy selects exactly one project and maps record UUIDs to approved
revisions. No records are shared by default. Each read rechecks the live vault:
deleted, quarantined, modified, or unapproved records are unavailable. Only
note/decision/preference records may be shared; histories and internal plans
cannot be shared. Policy changes and token rotation require a gateway restart.

Search runs only over the selected live records, not the full-vault top N.
Responses contain ID, revision, kind and bounded content only, without internal
metadata or references to unshared records. Note creation is disabled unless
the local policy enables it; input is sanitized and sensitive notes are
quarantined. Newly created notes still require explicit approval for retrieval.

Requests have bounded bodies, query/content sizes, result counts and rate.
Unrecognized input fields, origins and hosts are rejected. No CORS wildcard.
Errors never include source text or exception details. Responses use no-store.

`GET /openapi.json` is a static, credential-free contract. Protected operations:
`POST /v1/search`, `GET /v1/records/{id}`, `POST /v1/notes`.

## Network deployment and privacy

The package does not open a public listener or create a tunnel automatically.
An operator-controlled HTTPS reverse proxy and explicit public origin are
required before the cloud Muse connector can reach the gateway. The proxy must
preserve bearer authorization and enforce TLS, body limits and rate limits.
The encrypted database and key stay on the computer; returned text is sent to
Meta. No real private notes or conversation history are used in verification.

## Acceptance

Synthetic tests cover Muse config merge/rollback, four MCP client labels sharing
notes/handoffs, bearer denial, wrong projects/revisions, forbidden kinds,
quarantine, deletion, bounded and malformed requests, token-free OpenAPI,
optional sanitized writes and cross-client visibility. Full existing tests,
lint, format and wheel build must pass. Real Muse client and cloud connector
checks remain external gates if Muse/account/domain access is absent.
