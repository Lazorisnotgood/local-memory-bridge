# Muse and Muse Code

Both integrations use the same encrypted local vault. No historical Muse
conversation importer is included: that format has not been verified.

## Muse Code: local MCP

Meta documents stdio MCP in its [extension guide](https://dev.meta.ai/docs/muse-code/extending)
and user settings in its [configuration guide](https://dev.meta.ai/docs/muse-code/configuration).
Generate a snippet for Muse only:

```powershell
lmb --vault "C:\path\to\LocalMemoryBridge" --project shared config --client muse --output .\private\muse-config
```

Preview registration from a source checkout:

```powershell
python scripts/connect_clients.py --snippets .\private\muse-config --client muse
```

To apply that reviewed entry with encrypted backups, add `--apply`. To restore
one backup, use `--rollback path-to-backup.dpapi`. Existing settings and other
MCP servers are preserved; conflicting entries are refused. Stop other settings
writers during apply/rollback. `--xdg-config-home` selects a non-default XDG root.

Without client selection the original three clients remain the default.
The Muse server entry uses `mcp_servers`, `transport: stdio`, `enabled: true`
and `mode: optional`. Reload Muse Code and use `/mcp` to check the tool list.
Ask it to call `memory_status`, then `handoff_read`. The code accepts eight
existing tools with a distinct `muse` source label.

Muse Code has access to its entire configured project, including imported
history. The HTTP sharing policy below does not restrict that MCP connection.
Text returned to a Meta-hosted model leaves the computer even though the vault
file and its encryption key stay local. Select the MCP project accordingly.

## Muse application: selected-sharing HTTP gateway

Meta's [Custom Connector guide](https://www.meta.com/help/superintelligence/1687253048996149/)
allows connecting a service through its API. This package prepares an API
contract; native connector setup, authentication acceptance and reachability
must still be verified in a real Muse account. Automatic OpenAPI import is
not claimed.

Install the optional gateway dependencies in the environment that runs LMB:

```powershell
python -m pip install -e ".[gateway]"
```

Copy `examples/muse-sharing-policy.json` to a private location. The policy starts
with no shared records and writes disabled. Choose one project and explicitly
approve note/decision/preference IDs and their current revisions:

```json
{
  "version": 1,
  "project": "shared",
  "records": {"00000000-0000-0000-0000-000000000001": 1},
  "allow_writes": false
}
```

The UUID above is an example. Review actual content locally before selecting an
ID. A changed revision stops being shared until you approve the new revision.
Quarantine, deleted records, imported conversations, internal plans, tasks and
handoffs cannot be exposed by this policy. Results omit internal metadata and
evidence references. Search checks only the selected live records.

Generate a cryptographically random token into the current PowerShell process
without printing it:

```powershell
$gatewayBytes = New-Object byte[] 32
$gatewayRandom = [Security.Cryptography.RandomNumberGenerator]::Create()
$gatewayRandom.GetBytes($gatewayBytes)
$gatewayRandom.Dispose()
$env:LMB_GATEWAY_TOKEN = [Convert]::ToBase64String($gatewayBytes).TrimEnd('=').Replace('+','-').Replace('/','_')
```

Keep the token in an OS-protected secret store for service restarts. Supply the
same token to Muse's secure connector credential store. Do not commit it, put it
in a URL, or save it in the sharing policy. Runtime accepts 32–512 URL-safe token
characters; length validation does not prove a token was randomly generated.

Run against an existing initialized vault:

```powershell
lmb --vault "C:\path\to\LocalMemoryBridge" gateway-serve --policy .\private\muse-policy.json
```

Only `127.0.0.1:8787` is bound. The gateway never creates a missing vault/key.
`--port` changes the port; `--token-env` changes the environment variable name.
Access logs are disabled. Token/policy changes require stopping and restarting
the gateway; stop the gateway immediately to revoke access. Each request still
rechecks current record revision, quarantine and deletion.

The API provides:

| Operation | Behavior |
| --- | --- |
| `GET /openapi.json` | Public static schema; no project, record IDs or credentials |
| `POST /v1/search` | Bearer-authenticated search over selected records |
| `GET /v1/records/{id}?offset=0` | Selected approved revision, 1,500 characters per page |
| `POST /v1/notes` | Optional creation of proposed notes, sanitized and quarantined when sensitive |

Newly created notes are not automatically added to the sharing policy. The
gateway cannot import, export, delete, release quarantine or switch projects.
Limits are 500 selected IDs, 64 KiB request bodies, 16 KiB data responses, 20
search results, 10,000-character note input and 60 authenticated tool requests
per minute per process. Public schema and failed-authentication traffic have
a separate 60/minute budget. Exact API paths never redirect to another URL.
Responses use no-store.

## Reachability from cloud Muse

Cloud Muse cannot connect directly to a Windows loopback address. Prepare an
operator-controlled HTTPS reverse proxy, preserving Authorization and enforcing
body, rate and request-timeout limits. Configure the exact public HTTPS origin:

```powershell
lmb --vault "C:\path\to\LocalMemoryBridge" gateway-serve --policy .\private\muse-policy.json --public-origin https://memory.example.com
lmb gateway-schema --public-origin https://memory.example.com --output .\private\muse-openapi.json
```

The domain above is a placeholder. The package creates no DNS record, public
listener, tunnel, cloud deployment or subscription. Hosts and browser origins
outside the declared boundary are refused. There is no wildcard CORS or trust
in forwarded host/proto headers. No real memory should be shared until endpoint
authentication and selected-sharing tests pass in the target account.

The vault stays local and encrypted. Shared text is sent to Meta and may be
retained there; disconnecting does not retract text already received by Muse.
Keep patient identifiers, credentials and private conversation histories out
of the approved set. Automated detection is not a substitute for local review.

## Verification status

Synthetic tests cover four MCP labels, HTTP-to-MCP note visibility, encrypted
configuration rollback, revision pinning and HTTP authorization boundaries.
They are not native Muse model calls. Muse Code was absent during inventory;
no user settings were changed and no actual cloud connector was activated.
