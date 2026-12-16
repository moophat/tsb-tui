# typing-ownership — who may type, and how that right moves

| | |
|---|---|
| **ID** | typing-ownership |
| **Purpose** | Decide which one attached client may type and request the target's size, and move that right: escrow, pass-on, hand-off, the owner's revoke and reassign, the owner's take-over, and auto-release. |
| **Status** | built (E0: escrow at creation, grant at attach; E1: escrow after a restart, pass-on at a detach, `token` reasons `attach` and `detach`); grows E2 (hand-off, revoke and reassign, take-over and the ordering rule, auto-release, `request_refused`, `input_refused` `not_typist`, `may_control`) |
| **Seams** | C2 |
| **Schemas** (`schemas/` at contract-v0.3) | `ws-frames.schema.json` top (the ordering rule), `#/$defs/handoff`, `#/$defs/token`, `#/$defs/request_refused`, `#/$defs/input_refused`, `#/$defs/attached`, `#/$defs/clients`; `session-record.schema.json#/properties/owner`, `#/properties/control_holder`, `#/properties/clients` |

**Words used here.**

- **Two tokens, never conflated**. The **owner token** is lifecycle authority (end the session, remove
  a client, revoke and reassign the control token). The principal that created the session holds it; it is stored
  durably from creation and never auto-transferred (session-record `owner`). Nothing moves it
  at this tag (→ ownership-transfer, later). The **control token** is the right to type and to request
  the target's size; one attached client holds it (session-record `control_holder`).
- **Keyboard holder**: the client holding the control token. **An owner's client**: any client whose principal is the
  owner; one principal may have several (rules page "Terms").
- **Escrow**: the core holds the control token, `control_holder` null: no attached client may hold it (none is
  attached, or only view-only ones are: session-record `control_holder`), or the owner revoked it (ws-frames
  `handoff`). `control_holder` names only the first cause (Open item 16).
- **`may_control`**: the client's principal is the session's owner or holds `session.join.rw` on the target (session-record `clients`). A
  **view-only client** does not hold the token; one whose principal is not the owner and holds only `session.join.ro` never gets it
  (ws-frames `attached`). Roles are conventions V9.
- **Take-over**: an owner's client taking the token for itself, by typing while not the holder or by `handoff` to its
  own `client_id`. **Auto-release**: N seconds after the owner's last keystroke the token returns to the client
  that held it before the take-over. N is a knob; 0, the default, means never (conventions V7).

## Steps

Steps 15–18 follow every move, whatever caused it. The contract fixes no order among the record's change, the `token` frame and the audit line (Open item 13).

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | — | CO → CO | — | — | the core | A new session starts with the control token in escrow: the 201's record reads `control_holder` null, and the creating principal is its `owner`. | — | the creator, in the 201 (→ session-open) |
| 2 | — | CO → CO | — | — | the core | After a broker restart every session's control token is in escrow and no holder is restored; the next attaching client whose `may_control` is true takes it, and `owner` is unchanged. | — | nobody until an attach |
| 3 | SF-CO | SF → CO | WebSocket | → session-attach: `attach` | a client that may_control | with the token in escrow and not revoked (step 6) this client takes it, reason `attach`. An attach never takes a token another client holds, the owner's attach included; a non-owner holding only `session.join.ro` never takes it | — | the joiner by `attached`'s `control_holder` (→ session-attach); the others by step 16 |
| 4 | — | CO → CO | — | — | the core | When the holder's client detaches or is removed, the token passes to another attached client whose `may_control` is true, or to escrow when none is, with reason `detach`. | — | steps 15–18 |
| 5 | SF-CO | SF → CO | WebSocket | `handoff`, `to` an attached client's `client_id` · **E2** | keyboard holder | the token moves to `to`, reason `handoff` | steps 12–13 | steps 15–18 |
| 6 | SF-CO | SF → CO | WebSocket | `handoff`, `to` null · **E2** | an owner's client | revoke: the token goes to escrow, reason `owner`, and stays there through detaches and attaches until an owner's client reassigns it (step 7) or takes it (steps 8–9) (ws-frames `handoff`) | steps 12–13 | steps 15–18 |
| 7 | SF-CO | SF → CO | WebSocket | `handoff`, `to` another client's `client_id` · **E2** | an owner's client that is not the holder | reassign, from a holder or from escrow, reason `owner`. An owner's client that holds the token and passes it on makes a plain hand-off, reason `handoff` (ws-frames `token`) | steps 12–13 | steps 15–18 |
| 8 | SF-CO | SF → CO | WebSocket | → byte-relay: binary: input bytes (conventions V15) · **E2** | an owner's client that is not the holder | take-over by typing: the token moves to this client, reason `takeover`, before its bytes are handled; the bytes then go on as the holder's | the bytes may still be refused for another reason (→ byte-relay; `stale` → stale-screen) | steps 15–18 |
| 9 | SF-CO | SF → CO | WebSocket | `handoff`, `to` its own `client_id` · **E2** | an owner's client | explicit take-over: step 8 without bytes, reason `takeover` (ws-frames `handoff`) | — | steps 15–18 |
| 10 | — | CO → CO | — | — | the core | The core applies one client's frames in the order sent, and a take-over before that client's next frame, so a `handoff` to itself followed by input reaches the target in one trip. From the instant of any move, input from a client that neither holds the token nor is an owner's client is refused. | — | — |
| 11 | — | CO → CO | — | — | the core | When auto-release is configured above 0 seconds, that long after the owner's last keystroke the token returns to the client that held it before the take-over, with reason `release`; 0 means never. | — | steps 15–18 |
| 12 | — | CO → CO | — | — | the core | A `handoff` applies in exactly two cases: `to` is null and the sender is an owner's client, which revokes the token to escrow; or `to` names an attached client whose `may_control` is true and the sender holds the token or is an owner's client. Any other `handoff` is refused and moves nothing. | step 13 | — |
| 13 | SF-CO | CO → SF | WebSocket | `request_refused`, `request` `handoff` · **E2** | the core | nothing moves | reason `not_allowed`, `no_such_client` or `view_only` (table below) | the sender only |
| 14 | SF-CO | CO → SF | WebSocket | `input_refused`, reason `not_typist` · **E2** | the core | input from a client that neither holds the token nor is an owner's client: not forwarded, never held (ws-frames `input_refused`). A non-holder's `resize`, the owner's included, is no take-over: it is answered `size` `not_typist` (→ size-control step 2) | — | the sender only |
| 15 | — | CO → CO | — | — | the core | The session record's `control_holder` names the new holder, or null; its `owner` and its size do not change. | — | any reader of the record (→ session-list) |
| 16 | SF-CO | CO → SF | WebSocket | `token` | the core | `holder` in the record's `control_holder` shape; `reason` names the cause, never the destination (ws-frames `token`) | — | every attached client (the joiner at step 3: Open item 12) |
| 17 | — | CO → CO | — | — | the core | A token move never changes the session's size and sends no `size` frame. | — | — |
| 18 | — | CO → CO | — | — | the core | While a stale choice is pending, the outstanding prompt is void: a client that receives the token gets `stale_prompt` with a new `prompt_id`, and when the token goes to escrow nobody is asked. | — | as stale-screen says |

### Rules for these steps

The core. "Owed": no fixture grades it yet.

1\. **Two tokens.** A control-token move MUST NOT change `owner`, and no message moves the owner token at this tag. Owed.

2\. **Escrow** (steps 1–2). Every session MUST start with `control_holder` null [C1/session-create-new]. After
   a restart every control token MUST be in escrow and the core MUST NOT restore a holder from disk
   [C2/token-escrow-after-restart]. With no attached client that may_control, `control_holder` MUST be null [C2/attach-ok-bytes-roundtrip; C2/token-escrow-after-restart].

3\. **Grant at attach** (step 3). From escrow not revoked, the next client to attach that may_control MUST take the
   token, and its `attached` MUST name it [C2/attach-ok-bytes-roundtrip; C2/token-escrow-after-restart; C2/owner-no-join-attach; owed]. An attach
   MUST NOT take a token another client holds, the owner's attach included, nor one the owner revoked
   [C2/token-owner-revoke-reassign].

4\. **View-only.** A move MUST NOT give the token to a client whose principal is not the owner and holds only `session.join.ro`: at attach
   [C2/token-escrow-after-restart]; by hand-off or reassign [C2/handoff-refused]; by
   pass-on or release [owed]. Its `clients` entry MUST read `may_control` false [C2/handoff-refused]. Its input is
   refused `not_typist` [C2/size-request-not-typist].

5\. **Pass-on** (step 4). When the holder detaches or is removed, the token MUST pass to another attached client that
   may_control, or to escrow when none is, reason `detach` [C2/token-event-on-detach; owed].

6\. **Hand-off** (step 5). The core MUST accept `handoff` from the holder's client to an attached client that
   may_control [C2/token-handoff].

7\. **Revoke and reassign** (steps 6–7). The core MUST accept `handoff` from any owner's client, `to` null or an
   attached client that may_control, reason `owner`, except from an owner's client that holds the token and names
   another client: that is a plain hand-off, reason `handoff` (rule 6; ws-frames `token`). After a revoke an attach
   MUST NOT take the token until an owner's client reassigns or takes it [C2/token-owner-revoke-reassign].

8\. **Refusals** (steps 12–13). A `handoff` the core does not apply MUST be answered `request_refused`, request
   `handoff`, with the reason the table below gives, and MUST move nothing; never silently [C2/handoff-refused].

9\. **Take-over** (steps 8–9). Whatever join right its principal holds, an owner's client's input while it is not the holder MUST move the token to that client,
   reason `takeover`, and the bytes MUST then be handled as the holder's [C2/owner-takeover-by-typing; C2/owner-no-join-takeover; owed];
   `handoff` to its own `client_id` likewise [C2/owner-takeover-then-ctrl-c; C2/token-move-no-resize].

10\. **Order** (step 10). The core MUST apply one client's frames in the order sent, and a take-over before that
    client's next frame [C2/owner-takeover-then-ctrl-c].

11\. **Never two typists** (steps 10, 14). From the instant of a move the core MUST refuse, with `input_refused`
    `not_typist`, the input of every client that is not the holder, other than an owner's client, and MUST NOT forward
    or hold it [C2/owner-takeover-by-typing; C2/token-handoff; owed]. Only
    the v0.3 plan defines the instant.

12\. **Auto-release** (step 11). The delay MUST be a knob with no contract field; 0 MUST mean never;
    above 0 the return MUST carry reason `release` [C2/token-auto-release; owed]. The `token` frame with the previous holder gone: owed.

13\. **Tell** (steps 15–16). Every move MUST set `control_holder` and send `token` to every attached client
    [C2/token-event-on-detach; C2/token-handoff; C2/token-owner-revoke-reassign; C2/owner-takeover-by-typing; owed]. The record read over C1 after a move: owed.

15\. **No resize** (step 17). A move MUST NOT change the size or send a resize or a `size` frame
    [C2/token-move-no-resize; owed].

16\. **Stale** (step 18). A move while a stale choice is pending MUST void the prompt and give the new holder a new
    `prompt_id` [owed].

A consumer (surface, any API client). No fixture grades a consumer, so each MUST is owed.

- **CR1.** A consumer MUST take a `token` frame's `holder` as the holder, whatever the `reason`, and read a reason it
  does not know by `holder` (contract `README.md` "Senders and receivers"; ws-frames top). It knows it holds the token
  when `holder.client_id` equals its own `client_id` from `attached`.
- **CR2.** A consumer MUST NOT send a size request because it got the token: not on a hand-off, a take-over, an
  auto-release or an escrow grant (→ size-control).
- **CR3.** A consumer MAY suppress input client-side while it does not hold the token, as a guardrail and never the control. It MUST NOT
  suppress an owner's client's typing, which takes the keyboard (Open item 9). The token UI
  the corpus lists (holder indicator, hand-off, view-only mark, pass-on notice) is surface design over these frames.

## Refusals and who is told

| `request_refused` reason | when | graded |
|---|---|---|
| `not_allowed` | request `handoff`: the sender neither holds the token nor is an owner's client | C2/handoff-refused |
| `no_such_client` | request `handoff`: `to` names no attached client | C2/handoff-refused |
| `view_only` | request `handoff`: `to`'s principal is not the owner and holds only `session.join.ro` | C2/handoff-refused |
| `not_pending` | request `stale_answer` only; `stale_answer` also uses `not_allowed` | → stale-screen |

- A holder that is not an owner's client sending `to` null is outside `handoff`'s grant; no text or fixture names the
  reason (Open item 11). No unknown-reason rule exists for `request_refused` (conventions open item 5).
- Refused input is told to its sender only (step 14). `stale`, `replaying` and `unreachable` are other protocols'
  reasons (byte-relay's table); which wins when several apply is byte-relay's open item 6.
- Every move is told to every attached client (`token`), every reader of the record (→ session-list) and the audit log.

## Security considerations

- **One typist, enforced by the core.** Only the holder's bytes reach the target; every other client's input is
  refused explicitly (steps 10, 14). A surface's suppression is a guardrail, never the control (CR3). No move
  gives the token to a client whose principal is not the owner and holds only `session.join.ro` (rule 4).
- **The owner's brake.** When a contractor or an agent holds the keyboard, the owner takes it back by typing or by
  `handoff` to self, and a Ctrl-C right behind reaches the target in the same trip. The
  accepted cost: an owner's stray keystroke takes the keyboard. Every client sees the move (`token` `takeover`).
- **Where the right outlives its reason.** A holder that vanished without a close keeps the token until `ws_heartbeat`
  fires (→ session-detach). A non-owner holder whose `session.join.rw` a reload removes keeps typing until it leaves (Open item 6). A core
  restart lifts an owner's revoke: the next client that may type takes the token at attach (Open item 8).

## Open items

1\. **OPEN: asking for the keyboard**. The corpus says "the owner hands it back explicitly,
   and the other client may ask". No message lets a client without the token ask: the client frames are `attach`,
   `resize`, `quiet_prompt_answer`, `handoff`, `stale_answer` (ws-frames `client`). Options: (a) a client
   frame and a server frame in v0.3, answered by an ordinary `handoff` or by nothing; (b) the same in v0.4, additive; (c) no message, asking out of band, and the corpus reworded. Not ruled. Either way the rationale
   page's "left to surface design" is stale (`rationale/` not read here).

2\. **OPEN: who receives the token at a detach**. Which attached client gets the control
   token when its holder detaches is not specified.

3\. **OPEN: auto-release with nobody to return to**. The client that held the token
   before the take-over has left or lost `session.join.rw`; also a take-over from escrow, with no
   previous holder. Fill S2 proposes: nothing fires, the owner keeps the keyboard, no frame. Not ruled. Also
   unspecified: which keystrokes count as the owner's last (refused ones?), what cancels the timer (a
   later hand-off or revoke), whether it runs after a reassign; the v0.3 plan leaves "timer scope, reset and firing"
   to the core, and the contract is silent.

5\. **Wording only, not yet in the contract**. ws-frames `stale_prompt`: "Token in
   escrow: the next eligible attach gets it", while `handoff` says no attach takes a revoked token. After a revoke
   nobody is asked until the owner reassigns or takes the token (stale-screen open item 1).

6\. **OPEN: rights that end while connected**. A policy reload that removes a non-owner holder's
   `session.join.rw` leaves it typing until it leaves, and no `token` reason names a move off it. Options:
   (a) immediate, with a `token` reason the contract names and `clients` refreshing `may_control`; (b) rights checked
   at attach only, and said so. Not ruled. Shared with session-attach, config-reload, login.

7\. **Queue fills S4, S5 — OPEN.** S4: after a holder leaves, `token` before `clients` (session-detach open item 3). S5: at a
   core stop, one `session_control` `detach` to null per holder before its 4011, none on a crash (session-detach open item 7;
   core-restart open item 6). Not ruled.

8\. **New, the contract against itself: a revoke across a restart.** ws-frames `handoff`: after a
   revoke the token "sits in escrow until the owner reassigns". C2/token-escrow-after-restart and the corpus:
   after a restart "the first client of a principal that may type takes it", and the core stores no escrow state.
   So a restart lifts a revoke. Reported, not resolved.

11\. **Unspecified — `handoff` edges.** `to` null from a holder that is not an owner's client
    (`not_allowed`'s text reads on it; no fixture); `to` the current holder; an owner's client that already holds the
    token sending `to` itself; which reason wins when two apply; `session.control` `user` for `attach`, `handoff`,
    `release` (stated for `detach`, `owner`, `takeover` only), and for a removal's `detach` (client-remove open item 4).

12\. **Unspecified — `token` at attach.** ws-frames `token` goes "to every attached client"; session-attach
    step 12 sends it to every other client, the joiner learning from `attached`; C2/token-escrow-after-restart grades
    only a client already attached. Where it falls is open.

14\. **Ruled — an owner without `session.join.rw`** (operator, 2026-12-13): “He's session owner, why does he need extra permission?” The owner always may control, whatever join right the principal holds. A policy reload removing a join right never removes the owner's `may_control` (rules 3, 4 and 9).

15\. **Unspecified — a take-over while input is refused for another reason.** Under `stale` the token
    moves and the keystroke is refused (stale-screen rule 5); under `replaying`
    or `unreachable` nothing says whether the token moves. The v0.3 plan's "an owner frame applied after [a release]
    is refused `not_typist`" contradicts the contract's take-over by typing; it is not in ``.

16\. **OPEN, the contract against itself — what escrow is.** session-record `control_holder`: null
    "when the token is in broker escrow because no attached client may hold it — none is attached, or only view-only
    ones are". ws-frames `handoff`: after a revoke "the token sits in escrow until the owner reassigns; an attach does
    not take it", so `control_holder` is null while clients that may_control are attached. The record's text leaves
    out the revoke (Words, step 6). Not in the queue, the review log or the verifier. Not resolved here.
