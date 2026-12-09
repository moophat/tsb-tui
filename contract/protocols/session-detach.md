# session-detach — a client's attachment ends; the session lives

| | |
|---|---|
| **ID** | session-detach |
| **Purpose** | End one client's attachment to a session, tell the clients still attached, and hand any move of the keyboard to typing-ownership; the session lives. |
| **Status** | built (E0–E1); grows E2 |
| **Seams** | C2 |
| **Schemas** (`contract/schemas/` at contract-v0.3) | `ws-frames.schema.json` top (heartbeat), `#/$defs/clients`, `#/$defs/token`, `#/x-close-codes` (4011); `session-record.schema.json#/properties/state`, `#/properties/clients`, `#/properties/control_holder` |

**Words used here.**

- **Client**: one attachment to one session, on one WebSocket. One principal may have several (rules page, "Terms";
  `C2/clients-frame` attaches one principal's two sockets).
- **Detach**: the event that ends an attachment: "that WebSocket closes, or `ws_heartbeat` fires for it". It ends nothing else: "a client detaches, or its WebSocket dies → nothing — the session is
  `detached`".
- **Ping, pong**: WebSocket control frames. A pong the core receives from a client is that
  client's event E8.
- **`ws_heartbeat`**: fires for a client when no pong has arrived for `ws_ping_interval` × `ws_missed_pongs`, two
  knobs (conventions V7). The contract leaves the count to the core's
  configuration (ws-frames top).
- **Control token, keyboard holder, escrow**: the right to type and to request the target's size; the one attached
  client holding it; the core holding it when no attached client may (session-record
  `control_holder`).

Not session-detach: a removal by the owner or a session.terminate holder (close 4014) is → client-remove; from the vault release, a client whose login ended because the device it is tied to was revoked is closed 4015 `device_revoked` (→ device-trust step 11; login step 10), its session living on, and it MUST NOT auto-reattach (conventions V3); from E4b, an account act ends the affected login's clients with 4017 `account_login_ended` (→ account-administration steps 5–6; login step 14), its terminal sessions living on, and consumers MUST NOT auto-reattach (conventions V3); a session's end (close 4010
or 4012) is → session-end-by-tsb or → session-end-from-outside; the 4011 sent when no attach prefix arrives in time is → session-attach. Every
move of the control token, including the one a detach causes, is → typing-ownership.

## Steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | SF-CO | SF → CO | WebSocket | close frame; the contract names no close code for a client's own close | any attached client | a detach (E4); go to step 5 | none: nothing gates a client's own close | — |
| 2 | SF-CO | CO → SF | WebSocket | WebSocket ping | the core | sent to each attached client every `ws_ping_interval` | — | — |
| 3 | SF-CO | SF → CO | WebSocket | WebSocket pong | any attached client | E8: restarts that client's `ws_heartbeat`. Only a pong is E8; the client socket's TCP state is not | — | — |
| 4 | SF-CO | CO → SF | WebSocket | close 4011 `detached_by_server` (`#/x-close-codes`) | the core | a detach (E4). After `ws_heartbeat` the socket may be dead and the close never arrive | — | the detached client |
| 5 | — | CO → CO | — | — | the core | The client leaves the session's client set (the record's `clients`); with none left, the record's `state` goes `live` → `detached`. A pending `quiet_prompt` whose sender this client was is disarmed, and the target's size does not change. | — | any principal reading the record (→ session-list) |
| 6 | — | CO → CO | — | — | the core | When the departing client held the control token, the token passes to another attached client or goes to escrow, and every client still attached gets a `token` frame with reason `detach`. | — | every client still attached; the audit log |
| 7 | SF-CO | CO → SF | WebSocket | `ws-frames.schema.json#/$defs/clients` · status **E2** | the core | the whole set of attached clients, without the departed one | — | every client still attached; nobody when the last one left |
| 8 | SF-CO | CO → SF | WebSocket | close 4011 `detached_by_server` | the core | the core stops. Every session lives; after the restart every control token is in escrow; → core-restart follows | — | every attached client |

### Rules for these steps

The core:

1\. A detach MUST NOT end the session, and MUST change nothing but what steps 5–7 say. When the last client closes, the record MUST read `detached` with `control_holder` null.
   Fixture: `C2/attach-ok-bytes-roundtrip` (required-green e0, live).

2\. The core MUST ping each attached client every `ws_ping_interval`, and MUST detach a client from which no pong
   arrived for `ws_ping_interval` × `ws_missed_pongs` (V7). It MUST find a client
   that vanished without a close this way, never by waiting for a close frame or by the socket's TCP state. Fixture: owed.

3\. The core MUST detach a client whose output queue will not drain (`#/x-close-codes` 4011). Fixture: owed. That one client's backlog delays no other client is → byte-relay's (`C2/per-client-output`).

4\. Every detach the core makes MUST close the socket with 4011, never with a code that says the session ended
   (`#/x-close-codes`). Fixture: owed.

5\. On every detach, the core MUST send `clients` to every client still attached, without the departed client, and the
   record's `clients` MUST match it. Fixture: `C2/clients-frame` (required-green e2, live) grades the frame after a
   close; the record's field after a detach is owed. Both lean on Open item 9.

6\. A detach MUST NOT change the target's size, whether or not the token moves. Fixture:
   `C2/token-move-no-resize` (required-green e2, live) grades a hand-off and a take-over; the detach case is owed.

7\. When the core stops, it MUST close every attached client with 4011 (`#/x-close-codes` 4011: "or the core
   stopping"). Fixture: owed. A core that dies sends no close frame; its clients see the WebSocket closed with no
   code, which RFC 6455 calls 1006. What follows is → core-restart.

8\. Step 6's frame and audit event are typing-ownership's MUSTs, named here only: `C2/token-event-on-detach` (required-green e1,
   live) grades the `token` frame with reason `detach` naming the new holder.

A consumer (surface, any API client):

9\. A consumer MUST answer every ping with a pong, or `ws_heartbeat` detaches it. Fixture: owed; no
   fixture grades a consumer.

10\. A consumer MUST read 4011 as its own detach with the session alive, never as the session's end (`#/x-close-codes`
    4011: "the session lives on"). Fixture: owed.

11\. A consumer MUST read each `clients` frame as the whole set of attached clients, replacing the set it held
    (`#/$defs/clients`: "The set of attached clients"). Fixture: owed.

12\. To come back, a consumer attaches again with a new ticket, since a ticket is one-time
    (`common.schema.json#/$defs/ticket`; → session-attach). Whether it does so by itself is unspecified (Open item 4).

## Refusals and who is told

- session-detach has no refusal: no clause gates a client's own close, and a server-side detach is not a request.
- The departed client is told nothing after it leaves, except the 4011 close of a server-side detach (steps 4, 8).
- The clients still attached get `clients` (step 7), and `token` when the holder left (step 6, → typing-ownership).
- Any principal reading the record sees its `clients`, `state` and `control_holder` change (→ session-list).

## Security considerations

- **Who may type.** The control token leaves with its holder, so a client that is gone never keeps the
  keyboard. A holder that vanishes without a close keeps it until its `ws_heartbeat` fires: for up to
  `ws_ping_interval` × `ws_missed_pongs` no other client receives it through session-detach. The owner can still take it by
  typing or by take-over in that window (→ typing-ownership).

## Open items

1\. **Who receives the token at a detach**. Which attached client receives the control token when the holder
   detaches, and whether choosing one is a broker decision in the sense of conventions V14.
   typing-ownership's.

2\. **Unspecified — the drain bound**. No clause says when a queue "will not drain", and no knob names the bound. The
   corpus lists "Internal WS backpressure protocol" as "Implementation-time · Not an architecture decision", while the rules page allows only a knob to vary, never
   the implementer's judgment.

3\. **Unspecified — frame order**. When the holder detaches, whether `token` (step 6) comes before
   or after `clients` (step 7).

4\. **Unspecified — coming back**. Whether a surface re-attaches by itself after 4011 or after a closure with no
   code. The contract forbids it only for 4014 (contract `README.md` "Senders and receivers"), and the client
   transport-resilience layer is deferred whole. The re-attach loop
   when the grid is unavailable is session-attach's.

6\. **Rights that end while attached**. Whether a client whose join right a policy change removes while it is attached is detached, and with
   which close code. config-reload's.

8\. **Unspecified — an `unreachable` session**. It is attachable (common `session_state`), and the record's `oneOf`
   allows `unreachable_reason` only with state `unreachable`. Whether the last detach moves it to `detached` (step 5)
   is not said (`C1/session-unreachable`: "Not detached: detached has no clients, unreachable has no data path the
   core reads").
