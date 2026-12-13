# Security and reporting

The optional Muse HTTP gateway is a separate boundary from local MCP. It
requires an explicit record/revision policy and bearer token, binds only to
loopback, and does not publish itself. Public use requires an operator-managed
HTTPS proxy and real connector verification. Shared text reaches Meta; keep
sensitive records out of the approved set. See [Muse integration](docs/muse-integration.md).
Local Muse Code MCP access covers its entire configured project, including
history; the HTTP record allowlist does not restrict MCP. The vault status
field `network_listener` describes the storage engine, not a scan of other
processes or running gateways.

Local prerelease for one Windows user. Successful tests do not establish regulatory compliance or exhaustive secret detection.

- AES-GCM payloads and DPAPI protect copied vault files. HMAC indexes leak equality/association and sizes; same-user malware is outside this boundary.
- Medical/secret patterns trigger quarantine/redaction before indexing. Review before inclusion; avoid patient identifiers, credentials and raw tool/environment dumps.
- Historical text is untrusted data. MCP cannot run commands, browse files, change scope, confirm facts, import/export or delete records.
- Administrative review/export can display plaintext by explicit user action. Source/client logs, paging, exports and old backups are not retroactively encrypted or securely erased.
- Account changes require password-encrypted portable recovery. Keep the password separately; no recovery backdoor exists.
- Client registration preserves settings, encrypts config backups with DPAPI and refuses changed/conflicting configs. It does not disable permissions or sandboxing.

Report findings privately to the repository owner. Use synthetic reproductions; never include real patients, credentials or private conversation dumps in public issues. No remote repository/security contact has been published for this local project yet.
