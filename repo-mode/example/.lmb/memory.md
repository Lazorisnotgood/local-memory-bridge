# Project memory — clinic-booking

Shared memory for AI tools working on this project (Local Memory Bridge,
repo mode). If you are an AI tool starting a session here: read this file
first, follow the active decisions, do not revive rejected ideas, and
append a record when you make a decision, reject an approach, or hand off.

Format: append-only record blocks. Never edit or delete an old block;
to change a decision, append a new record with a `supersedes:` line
pointing at the old record's id. `kind: rejected` records are ideas that
were considered and dropped — do not re-propose them unless their
`revisit-when:` condition is met.

WARNING — this file is plaintext and travels with the repo, including
git history. Never put secrets, credentials, tokens, personal data, or
customer data here. Private memory belongs in the encrypted Local
Memory Bridge vault, not in this file.

---

## [note:20261214-62b1fd] Use Redis for the session cache
- date: 2026-12-14
- client: claude
- kind: note

Redis would handle session cache lookups fast once booking traffic grows.

## [dec:20261215-58417a] Session caching: SQLite chosen, Redis rejected
- date: 2026-12-15
- client: codex
- kind: decision
- supersedes: note:20261214-62b1fd
- rejected: Redis
- revisit-when: session volume outgrows single-node SQLite
- non-goals: no new infrastructure services

Single clinic, single server. Caching stays in SQLite next to the bookings.

Options considered:
- Redis — extra service to deploy/monitor/back up/secure
- SQLite — single-node ceiling, zero new infra

## [dec:20261216-9b03bb] Booking confirmation over WhatsApp, not SMS
- date: 2026-12-16
- client: claude
- kind: decision
- rejected: SMS gateway
- revisit-when: WhatsApp delivery rate drops below 90%

Patients actually read WhatsApp. Confirmation message includes clinic location pin and a cancel link.

Options considered:
- WhatsApp — cheap, read receipts, patients already use it
- SMS — reliable but costly per message and rarely read

## [rej:20261216-a42fc0] Rejected: native mobile app for v1
- date: 2026-12-16
- client: antigravity
- kind: rejected
- revisit-when: repeat-booking rate justifies an app

Web-first; patients book from phone browsers. An app adds store review delays we cannot afford before launch.

## [note:20261217-cec9fb] حجز العيادة
- date: 2026-12-17
- client: claude
- kind: note

المدرسة القريبة من العيادة هي نقطة التجمع للمرضى، والحجز بالتليفون لسه شغال جنب الحجز الأونلاين.

## [hand:20261220-736d6b] Handoff: booking form half done, Claude limit reached
- date: 2026-12-20
- client: claude
- kind: handoff

Done: booking form UI + SQLite schema.
Next: wire the Paymob webhook, then WhatsApp confirmation send.
Watch out: do not re-add Redis or SMS — see rejected records above.
