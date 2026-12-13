# Muse Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Add Muse Code MCP support and a selected-sharing gateway for Muse.

**Architecture:** One encrypted vault, with local stdio and an optional HTTP
boundary. HTTP authorization never expands the MCP server's project scope.

**Tech Stack:** Python 3.12+, existing MCP/Pydantic, optional Starlette/Uvicorn.

**Spec:** `docs/superpowers/specs/2026-12-13-muse-integration-design.md`

## Global Constraints

- Preserve all existing client defaults, data, encryption and schema.
- No real client settings, public listeners, tunnels or private data in tests.
- HTTP defaults to no shared records and no writes; pin UUIDs and revisions.
- Only an explicit administrator can select records and enable note creation.
- Keep model/provider, native client, and real connector verification distinct.

## Review Focus

- Existing configuration conflicts must preserve every original byte on failure.
- A note changed after sharing must not expose its new text automatically.
- Search must not let private matches displace approved matches from results.
- Rejected JSON, invalid auth and resource IDs must not leak metadata or secrets.
- The HTTP token must not authorize MCP administration or another project.

## Task 1: Muse Code

Files: `config.py`, `connections.py`, `cli.py`, `server.py`,
`tests/test_muse.py`, `tests/test_server.py`.

- [x] Write failing tests for Muse's exact `mcp_servers` schema, explicit client
  selection, XDG settings, preserved existing servers and four-client handoffs.
- [x] Run the tests and confirm the missing-support failure.
- [x] Add `generate_configs(..., clients=None)`, preserve the original default,
  and opt-in `prepare_connections(..., clients=None, xdg_config_home=None)`.
- [x] Accept the `muse` client in CLI and server, then pass tests.
- [ ] Commit the tested client integration (combined with Task 2; see ledger).

## Task 2: Muse application gateway

Files: new `gateway.py`, `tests/test_gateway.py`, CLI, optional dependencies,
`docs/muse-integration.md` and the example sharing policy.

- [x] Write failing ASGI tests with a synthetic encrypted vault and bearer token.
- [x] Implement `build_gateway(vault, policy, token, public_origin=None)` with
  strict policy validation and no default shares or writes.
- [x] Add an authenticated, bounded request boundary and the three operations.
- [x] Add the static OpenAPI contract and loopback-only `gateway-serve` command.
- [x] Test stale revisions, wrong project, quarantine, forgetting, hidden kinds,
  private-heavy searches, malformed/large input, host/origin rejection and writes.
- [x] Document HTTPS deployment requirements and actual external blockers.
- [x] Run the full suite, lint/format, build and an HTTP-to-MCP synthetic handoff.
- [ ] Review the whole branch, fix material findings and commit.

## External verification

- [ ] Muse Code native tool call (requires installed/authenticated Muse).
- [ ] Muse application custom connector (requires account and HTTPS endpoint).
- [ ] Publish the branch only after code, tests and docs contain no private data.
