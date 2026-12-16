# core-restart — stop the core, and take back every session that survived

| | |
|---|---|
| **ID** | core-restart |
| **Purpose** | Stop the core without ending any session, and on start take back every session that survived: spool, rediscovery, the recording's end, handshake, grids, escrow, timers. |
| **Status** | built (E1); grows E2 |
| **Seams** | C1, C2 |
| **Schemas** (`schemas/` at contract-v0.3) | `session-record.schema.json` (`state`, `unreachable_reason`, `control_holder`, `clients`); `ws-frames.schema.json#/$defs/input_refused`, `#/x-close-codes` (4011) |

**Words used here.**

- **taken back**: a stored session whose worker answers and speaks the handshake. It runs on, `detached`.
- **escrow**: the control token held by the core because no attached client holds it.

## Steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | SF-CO | CO → SF | WebSocket | → session-detach: close 4011 `detached_by_server` (`ws-frames.schema.json#/x-close-codes`) | the core | When the core stops, every attached client is closed 4011, "the core stopping"; session-detach step 8 and rule 7 own that requirement. The session lives on (`x-close-codes`). A core that dies sends no close: its clients see the socket end with no code (→ session-detach). | — | every attached client |
| 2 | — | CO → CO | — | — | the core | On start the core settles every stored session once: one whose end was recorded while the core was away ends as recorded; one whose serving part of the broker is gone ends `terminated`; one served by a version the core cannot speak to reads `unreachable` with `unreachable_reason` `protocol` and is never ended for it; every other session is taken back and lives on. | records and manifests that disagree: Open item 4; a `killed` end the core persisted but did not finish: Open item 10 | as session-end-from-outside or session-end-by-tsb says |
| 3 | — | CO → CO | — | — | the core | After a restart no client holds the control token: `control_holder` reads null on every session not ended until a client that may type attaches and takes it. | — | as typing-ownership says |
| 4 | — | CO → CO | — | — | the core | A stale-screen choice that was pending when the core stopped is still pending after the restart. | — | as stale-screen says |
| 5 | — | CO → CO | — | — | the core | After a restart, `GET /alerts` lists only the alerts raised before it whose condition still holds; the core clears the rest. | — | as operator-alerts says |
| 6 | SF-CO | SF → CO | WebSocket | → session-attach: `attach` | a client of a principal that may join | The session reads `detached` until then (session-record `state`). The first client whose principal is the owner or holds `session.join.rw` on the target takes the token from escrow (step 3) [C2/token-escrow-after-restart]. **E2:** its prefix's dump yields the screen the restored grid holds [C2/prefix-after-restart; owed]. | as session-attach says | as session-attach says |
| 7 | SF-CO | SF → CO | WebSocket | → byte-relay: binary: input bytes | an attached client (who may type is typing-ownership's) | Not forwarded before reattach-handshake's `live` [C2/stream-input-refused-replaying]; never forwarded to a case (c) session (`input_refused`) [C2/stream-input-refused-unreachable]. | `input_refused` `replaying` (reattach-handshake step 1) or `unreachable` | the sending client |

## Refusals and who is told

- **Nothing in core-restart refuses a principal.** Its branches are the dead peer (E10), the version (`unreachable`) and
  input refused until `live` or for good (step 7).
- **Who learns of a restart.** Attached clients get 4011 (step 1). After it, a principal reads each session's state
  and countdown on its record (→ session-list); an end decided at step 2 is on the record and in the audit log, and any
  client attached by then is closed as session-end-from-outside or session-end-by-tsb says.
- **A consumer** MUST treat a session `state` it does not know as not attachable, so a v0.1 consumer never attaches
  to `unreachable` (session-record `state`; contract README "Senders and receivers") [owed].

## Security considerations

- **Who may type.** No holder survives a restart: every token goes to escrow and only an attach takes it [C2/token-escrow-after-restart]. No byte reaches the target from `hello` until `live`, and none ever reaches an `unreachable` session. Lifecycle authority survives by storage: the owner is
  stored durably from creation.

## Open items

5\. **Serving before rediscovery ends**: whether the core answers REST and attaches
   before step 2 completes. system-architecture says rediscovery runs first, but it is descriptive only.

9\. **OPEN, the contract against itself — the scope of `unreachable`.** common `session_state`: "at this tag only a
   v0.1 worker under a v0.2 core"; C1/session-unreachable: "locally, only a v0.1 worker". The local IPC seam reads it
   wider: `unsupported_proto` or `unknown_cmd` from any peer whose version the core does not know makes its sessions
   `unreachable` / `protocol`. Not in the queue or the review log; conventions open item 17
   carries it.
