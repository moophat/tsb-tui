# spooled-end-finalize — the core finalizes an end a worker spooled

| | |
|---|---|
| **ID** | spooled-end-finalize |
| **Purpose** | The core finalizes an end a worker spooled that no core has audited, on its return or, while it runs, when a re-dial or a handshake finds the entry, or a `connection_lost` lists a session with an entry: it reads the spool entry, replays a retained session, writes the record, the recording's markers and the audit event once, releases the session, deletes the entry, and a running core closes the session's attached clients. |
| **Status** | built (E1) |
| **Seams** | C2 (a running core's close) |
| **Schemas** (`contract/schemas/` at contract-v0.3) | `ws-frames.schema.json#/x-close-codes` (4010, 4012) |

**Words used here.**

- **The end state** (the parameter): `killed` or `terminated`, as the spool entry's pair says. Where a step differs
  by it, the step says so.

## Steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | — | CO → CO | — | — | the core | A session that ended while the core was away, or whose end the core learns of only later, keeps the end it had: `killed` when its own timer ended it, `terminated` when it ended from outside the broker, even when the part of the broker that served it has gone since. | — | — |
| 2 | SF-CO | CO → SF | WebSocket | close 4012 `session_terminated` (`terminated`) or 4010 `session_closed` (`killed`) (`ws-frames.schema.json#/x-close-codes`) | the core | A running core only: an entry found by a failed re-dial, a `no_such_session` or a handshake answering `ended: true` while the core runs (data-socket-redial step 4, reattach-handshake step 3), and an end read from the spool at a `connection_lost` (session-end-from-outside step 1) can have clients attached. The core MUST close every one with the end state's code: 4012 for an end from outside, and 4010 for `killed` [owed]. A returning core has none to close. Where this falls among the steps that persist the end, mark the recording, audit it, release a retained session and delete the entry is not said. | — | every attached client |

## Refusals and who is told

- **Nothing here refuses a principal.** The core acts on what the spool says.
- **Who is told.** A returning core has no client to close: every client was disconnected with its core, so no 4010 or 4012 goes out. A running core that finds the entry closes every attached
  client with the end state's code (step 2). A later attach is closed 4004, "No such session, or it has ended"
  (ws-frames `x-close-codes`; session-attach). Principals read the end in the record (session-list); auditors read
  `session.disconnect`.

## Security considerations

- **Credentials and the host boundary.** The spool carries no credential and no terminal byte
  [owed]. The spool reaches no surface, and the record and the audit event the returning core writes
  name no pid, path or host (conventions V11) [owed].
