# session-end-by-tsb — a session ended by TSB or through it

| | |
|---|---|
| **ID** | session-end-by-tsb |
| **Purpose** | End one session through TSB — its owner or an admin over REST, the owner's yes to "Kill the session?", or a timer (`idle`, `unattended`, `orphan`) — closing that one channel, finishing its recording and audit record, and closing every attached client with 4010; while the core is gone, the worker ends and spools it, also tells a core that reads its control socket at the end (`channel_closed` `by: worker`), and the returning or present core records it. |
| **Status** | built (E0–E1); grows E2 |
| **Seams** | C1, C2 |
| **Schemas** (`contract/schemas/` and `contract/openapi/` at contract-v0.3) | OpenAPI `DELETE /sessions/{id}` (`closeSession`), `#/components/responses/Unauthenticated`, `#/components/responses/Forbidden`, `#/components/responses/SessionNotFound`; `session-record.schema.json`; `ws-frames.schema.json#/x-close-codes` (4010) |

**Words used here.**

- **killed** and **terminated** are the two end states. `killed` is an end by TSB or through it: a timer, the owner,
  an admin. `terminated` is an end from outside TSB, which is session-end-from-outside's (conventions V13).
- The **owner** holds the owner token, the session's lifecycle authority, which never moves by itself. An **admin** is a principal holding the `session.terminate` permission, "terminate any session"
  (conventions V9).

## Steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | SF-CO | SF → CO | HTTPS | `DELETE /sessions/{id}` (`closeSession`) | the owner, or an admin | Asks to end the session. | The core MUST refuse 403 `forbidden` to a principal that can see the session but is neither owner nor admin, and the session lives on [C1/session-delete-not-owner-403]. It MUST answer 401 `unauthenticated` without a valid login cookie, and 404 `session_not_found` for no such session or one the principal may not see (OpenAPI `closeSession` responses) [owed]. | the caller |
| 2 | — | CO → CO | — | — | the core | When the owner answers the quiet prompt with `quiet_prompt_answer` `kill: true`, the core ends the session `killed`, as the owner's `DELETE /sessions/{id}` does. | — | as quiet-prompt says |
| 3 | — | CO → CO | — | — | the core | The core ends the session `killed`, whether its owner, an admin holding `session.terminate`, or its idle or unattended timer ended it. A session ends once: the first end stands, and nothing later changes it. | A request or a yes for a session already ended: unspecified. | — |
| 4 | SF-CO | CO → SF | HTTPS | 204 | the core | DELETE only. The core MUST answer 204 only once the record reads `killed` [C1/session-delete]. Whether the 204 also waits for the rest of the end, through the 4010 close of every attached client (step 5), is unspecified. | — | the caller |
| 5 | SF-CO | CO → SF | WebSocket | close code 4010 `session_closed` (`ws-frames.schema.json#/x-close-codes`) | the core | The core MUST close every attached client with 4010 (OpenAPI `closeSession`) [C2/session-closed-close-4010; owed]. A client MUST read any 4xxx code it does not know as 4010 (`x-close-codes`; conventions V3) [owed]. An attach to the ended session gets 4004 (→ session-attach). | — | every attached client |
| 6 | — | CO → CO | — | — | the core | While the core is away, the session's timers still run: when its idle, unattended or orphan timer fires, the session ends `killed`, and the core shows that end once it serves clients again. | — | — |
| 7 | SF-CO | CO → SF | WebSocket | close 4010 | the core | Every attached client is closed 4010 (step 5) when the core records an end the worker reported: the session ends `killed` with the worker's end reason, never `terminated`. | — | every attached client (4010) |

## Refusals and who is told

- **403 against 404.** A principal that may not see the session gets 404, exactly as for an id that does not exist
  (`SessionNotFound`). Who may see which session is open (session-list, Open item 1).
- **Who learns of the end.** The caller (step 4), every attached client (step 5), any principal reading the record
  (session-list), and the audit log. Sibling sessions and their clients learn nothing: nothing of theirs changed.
- **A spooled end** found by the returning core closes no client; one a running core finds closes every attached
  client 4010 (→ spooled-end-finalize step 2 and "Refusals and who is told"); so does an end a core is told of on `channel_closed` `by: worker` (step 7).
- **Unspecified:** what the core does when the worker answers `close_channel` with `error`, or
  never answers; what a client's input meets between step 3 and step 5 (ws-frames `input_refused` has no reason for
  an ended session); and the order of the end's later steps, from the end marker to the 4010 close, beyond end marker
  → audit event → `release`, including whether 4010 waits until the last output has reached the clients.

## Security considerations

- **Lifecycle authority.** Over REST only the owner token and `session.terminate` end a session [C1/session-delete-not-owner-403]. Holding the control token, the right to type, gives no right
  to end. Over the attach stream only the owner's answer to a prompt sent to that client ends it; `prompt_id` is
  unguessable, so a WebSocket frame cannot end a session without the owner's authority (quiet-prompt).
- **The broker decides nothing**. TSB ends a session only on a principal's request, a principal's
  answer, or a configured timer. It never ends one because a task looks hung; it asks (ws-frames `quiet_prompt`).
- **Cross-origin writes.** The login cookie is `SameSite=Strict` (`securitySchemes.session`). The explicit Origin
  check (`CrossOrigin`) is declared on login and logout only; whether `DELETE /sessions/{id}` refuses a foreign
  Origin is unspecified.
- **Independence.** Ending one session never ends a sibling or the connection: a forward opened from a shell
  outlives the shell. A telnet connection is the exception: it carries one
  session and closes with it, reporting `connection_lost` cause `single_session` once this end has reached the core;
  on a C3 0.8 end, after the core's seal and release, bounded by the heartbeat pair.
- **The host boundary** (conventions V11). The 204, the error bodies and the 4010 close name no pid,
  path or host. `recording_path` is audit data and never reaches a surface (session-record top).

## Open items

2\. **Ending an ended session.** What `DELETE` (204, 404 or other) or a late yes does for a session already ended.

3\. **The 204's timing.** Whether it waits for the session's channel to the target to close.
