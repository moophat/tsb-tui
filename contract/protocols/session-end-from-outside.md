# session-end-from-outside — a session ended from outside TSB

| | |
|---|---|
| **ID** | session-end-from-outside |
| **Purpose** | Learn that a session ended from outside TSB — the target closed it, the connection was lost, or the worker died — and finalize it: record, recording, audit, grid and clients; while the core is gone, from the spool when the core returns. |
| **Status** | built (E0–E1); grows E2; telnet ends from this release; serial ends with a later release |
| **Seams** | C1 (the record), C2 (close 4012) |
| **Schemas** (`contract/schemas/` at contract-v0.3) | `session-record.schema.json` (`state`); `common.schema.json#/$defs/session_state`; `ws-frames.schema.json#/x-close-codes` |

**Words used here.**

- **End from outside TSB**: end_state `terminated`, with end_reason `worker_lost`, `target_closed` or
  `connection_lost`. Neither TSB nor anyone through TSB ended it.

## Steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | — | CO → CO | — | — | the core | A session ended from outside the broker ends `terminated`: the target closed the session or its whole connection, or the connection to the target was lost. An end the core cannot place is read as an end from outside. | — | — |
| 2 | — | CO → CO | — | — | the core | When the part of the broker that serves a connection is lost, or is stopped because it stopped answering, every session on that connection ends `terminated`. A brief interruption the core recovers from at once ends nothing. | — | — |
| 3 | SF-CO | CO → SF | WebSocket | close 4012 `session_terminated` (ws-frames `x-close-codes`) | the core | The core MUST close every client attached to the session with 4012 [C1/session-ended-unexpectedly; owed]. A listed session whose spool entry the core recorded at step 1 as `killed` is closed 4010 (spooled-end-finalize step 2). The session is no longer attachable: a later attach is closed 4004 (session-attach). The core MUST NOT reopen it: a reconnect is a new session (session-open), on a new connection when the end took the connection with it; after `channel_closed` by target the connection lives and stays a reuse candidate (`SessionCreateRequest`) [C1/session-ended-unexpectedly; owed]. | — | every attached client; everyone else reads the record (session-list) |

## Refusals and who is told

- **Input in flight at the end.** The worker does not deliver an input frame for an ended channel. It answers
  `input_refused` `ended`, naming the frame's seq, and counts and logs it
  [owed]. Input the core recorded before sending stays in the recording (ttyrec `x-sidecar`, input
  rule). C2's `input_refused` has no `ended` reason, so a client learns of the end from 4012 alone.
- **A control socket that ends and re-dials.** The control socket's end and the core's one dial end nothing when the
  worker answers, and nothing northbound says the socket ended.
- **Siblings.** `channel_closed` ends one session; its siblings and their clients are untouched.
  `connection_lost` ends every session on its connection; other connections, even in the same worker, have their
  own transports. A dead worker ends every session on every connection in it: the worker is the blast radius.
- **Who is told.** Attached clients by 4012 (step 3). Every other principal reads `terminated` in the record
  (session-list; C2/session-closed-close-4010: "GET /sessions/{id} gives the rest"). Auditors read `session.disconnect`.
  No operator alert is raised for an end; a failed kill of a worker that stopped answering raises `worker_unkillable`
  (operator-alerts).
- **A spooled end** found by the returning core closes no client; one a running core finds closes every
  attached client with its end state's code: 4012 for `terminated`, as every end from outside, and 4010 for a `killed` entry (spooled-end-finalize step 2).

## Security considerations

- **Who may type.** From the end no byte reaches the target: the worker refuses in-flight input (`ended`), and the
  session is not attachable after 4012.
- **The host boundary.** The 4012 close and the record name no pid, path or hostname (conventions V11)
  [owed]. The worker's `reason` is for the log, and no clause sends it northbound.
