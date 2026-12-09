# client-remove — remove one attached client; the session lives

| | |
|---|---|
| **ID** | client-remove |
| **Purpose** | Let the owner, or a holder of `session.terminate`, remove one attached client: close its socket with 4014, tell the clients that remain, and hand any move of the keyboard to typing-ownership; the session lives on. |
| **Status** | E2 |
| **Seams** | C1, C2 |
| **Schemas** (contract-v0.3) | OpenAPI `DELETE /sessions/{id}/clients/{client_id}` (`removeClient`), `#/components/parameters/SessionId`, `#/components/parameters/ClientId`, `#/components/responses/Unauthenticated`, `#/components/responses/Forbidden`, `#/components/responses/ClientNotFound`; `error.schema.json` `x-codes` (`unauthenticated`, `forbidden`, `session_not_found`, `client_not_found`); `ws-frames.schema.json#/x-close-codes` (4014), `#/$defs/clients`, `#/$defs/token`; `session-record.schema.json#/properties/owner`, `#/properties/state`, `#/properties/clients`, `#/properties/control_holder` |

Not client-remove: a client's own close, a missed heartbeat or the core's stop (close 4011) is → session-detach; the session's end
(4010) is → session-end-by-tsb; who receives the keyboard is → typing-ownership; a later attach is → session-attach.

## Steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | SF-CO | SF → CO | HTTPS | `DELETE /sessions/{id}/clients/{client_id}` (`removeClient`) | the owner, or a `session.terminate` holder (OPEN: Open item 1); attached or not ("the owner need not be attached to use it", `removeClient`) | asks to remove that one client | no valid cookie: 401 `unauthenticated` | the caller |
| 2 | — | CO → CO | — | — | the core | The broker checks that the session exists and the caller may see it, then that the caller is the owner or holds `session.terminate`, before it looks at `client_id`, then that `client_id` names a client attached now. A refused request changes nothing. | no such session, or one the principal may not see: 404, its code OPEN; seen but neither owner nor holder: 403 `forbidden`, whatever the `client_id`; no such attached client, or one the principal may not see: 404 `client_not_found` (`ClientNotFound`). Nothing changes | the caller |
| 3 | SF-CO | CO → SF | WebSocket | close 4014 `removed` (`#/x-close-codes`) | the core | the client's socket closes: a detach, event E4. 4013 is retired (conventions V3) | — | the removed client |
| 4 | — | CO → CO | — | — | the core | The client leaves the session's client set (the record's `clients`); the session lives on. A `live` session stays `live` while clients remain and goes `detached` when its last client is removed; whether removing the last client of an `unreachable` session changes its `state` is not specified. A `quiet_prompt` armed by this client's input disarms, and the target's size does not change. | — | any reader of the record (→ session-list) |
| 5 | — | CO → CO | — | — | the core | When the removed client held the control token, the token moves as on a detach: it passes to another attached client or goes to escrow, and every client still attached gets a `token` frame with reason `detach`. Removing any other client leaves the token where it is. | — | every client still attached; the audit log |
| 6 | SF-CO | CO → SF | WebSocket | `ws-frames.schema.json#/$defs/clients` | the core | the whole set of attached clients, without the removed one (`#/$defs/clients`: "on each attach, detach and removal") | — | every client still attached; nobody when none is left |
| 7 | SF-CO | CO → SF | HTTPS | 204 | the core | "Removed." (`removeClient`). Its place among steps 3–6 is unspecified (Open item 5) | — | the caller |

### Rules for these steps

The core. Marks are the fixture's (`required-green` epoch, grade kind).

1\. **Authority.** The core MUST remove a client only for the owner or a `session.terminate` holder, attached or not
   (`removeClient`, the contract's text; Open item 1), and MUST refuse 403 `forbidden` to a principal that can see
   the session but is neither, before it reads `client_id`, touching nothing (conventions V9).
   Fixture: `C1/client-remove-not-owner-403` (e2, live). The owner not attached, and the 401: owed.

2\. **Not found.** The core MUST answer 404 `client_not_found` when `client_id` names no client attached to the
   session, touching nothing (`ClientNotFound`). Fixture: `C1/client-remove-unknown-404` (e2, live). A client the
   principal may not see, and a session that is absent or invisible (Open item 3): owed.

3\. **The close; the session lives.** The core MUST answer 204, close the removed client's socket with 4014 and no
   other code, and MUST NOT end the session (`removeClient`; `#/x-close-codes` 4014). Fixture:
   `C1/client-remove-by-owner` (e2, live): 204, 4014, `live` with a client left. The last one removed: owed.

4\. **`clients`.** The core MUST send `clients` to every client still attached, without the removed one, and the
   record's `clients` MUST hold the same set (`#/$defs/clients`). Fixture: `C1/client-remove-by-owner` grades the
   frame; the record's field: owed. Both lean on Open item 8.

5\. **The keyboard.** Removing a client that does not hold the control token MUST leave the token where it is.
   Fixture: `C1/client-remove-by-owner` (`control_holder` stays the remaining client). Removing the holder MUST move
   the token as a detach (step 5); its frame and audit line are typing-ownership's MUSTs. Fixture: owed;
   `C2/token-event-on-detach` (e1, live) grades a holder's own close, not a removal.

6\. **No resize.** A removal MUST NOT change the target's size, whether or not the token moves. Fixture: owed; `C2/token-move-no-resize` (e2,
   live) grades a hand-off and a take-over only.

A consumer (surface, any API client). No fixture grades a consumer, so each MUST below is owed.

8\. A consumer MUST NOT re-attach by itself after 4014 (contract `README.md` "Senders and receivers"; conventions
   V3). A v0.2 consumer does not know 4014, reads it as 4010 and stops: "4014 `removed` reads safe-by-4010".

9\. A surface's owner kill button MUST ask for confirmation before it sends the request. `clients` is read as session-detach rule 11 says; error codes by V4.

## Refusals and who is told

- A refusal goes to the caller alone (steps 1–2) and changes nothing; no audit event exists for it (`$defs`).
- The removed client learns of it from 4014 only; no frame names who removed it. A v0.2 client reads 4014 as 4010,
  "the session was killed" (contract `README.md`), so its user is told the session ended while it lives on.
- Every client still attached gets `clients` (step 6), and `token` when the holder was removed (step 5); neither
  frame names the remover. The audit log names both: `user` the remover, `client_user` the removed.
- A reader of the record sees `clients`, `state`, `control_holder` change (→ session-list). No host detail anywhere (V11).

## Security considerations

- **Lifecycle authority.** Removal is the owner token's power, "kill any attached client".
  Holding the control token gives no right to remove: the two tokens "are never conflated". The
  contract also grants it to `session.terminate` holders, which the corpus does not (Open item 1).
- **Who may type.** Removing the keyboard holder takes the keyboard from it at once: its socket is closed, so no
  further input of its arrives, and the token moves as a detach (→ typing-ownership). The owner can remove the holder too.
- **Removal is not exclusion.** 4014 forbids only the surface's own re-attach. The removed principal keeps its
  policy rights; nothing in session-attach refuses a new ticket and attach by hand (→ session-attach steps 2, 5). Open item 2.
- **Cross-origin writes.** The cookie is SameSite=Strict (`securitySchemes.session`); whether this DELETE refuses
  a foreign Origin is conventions open item 8 (the check is declared on login and logout only).

## Open items

1\. **OPEN — who may remove (conventions open item 4).** The contract allows the owner and
   `session.terminate` holders (`removeClient`; `#/x-close-codes` 4014; `#/$defs/session_kick`;
   `C1/client-remove-not-owner-403`). The corpus gives "kill any attached client" to the owner token alone; `session.terminate` is "terminate any session";
   An agreed decision names the owner only. Steps 1–2 and rule 1 carry the contract's text. Options: B1.

2\. **OPEN — may the removed principal come back by hand.** The contract forbids only
   auto-reattach (contract `README.md`). Removal as "close this connection" or "keep them out" is not ruled; B2's
   option (a) leans on B3. Options: queue B2.

3\. **OPEN — the contract against itself: the 404 for the session.** `removeClient` declares only
   `ClientNotFound`, so whether an absent or invisible session answers 404 `session_not_found` or `client_not_found`
   on this route is not settled. Step 2 picks neither.

5\. **Unspecified:** the order of steps 3, 5, 6 and 7 and the audit line, and whether the 204 waits for the close;
   a caller removing its own client; a client still waiting for its prefix (→ session-attach); what makes a client of a
   visible session invisible (`ClientNotFound`; session-list open item 1).

7\. **Unspecified: an `unreachable` session.** It is attachable (common `session_state`), and the
   record's `oneOf` allows `unreachable_reason` only with state `unreachable`. Whether removing its last client moves
   it to `detached` (step 4) is not said (`C1/session-unreachable`: "Not detached: detached has no clients,
   unreachable has no data path the core reads").
