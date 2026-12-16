# session-attach — attach a client to a running session

| | |
|---|---|
| **ID** | session-attach |
| **Purpose** | Attach a client to a running session: mint a ticket, open the stream, and give the client the current screen (the prefix and the dump), the list of attached clients and one redraw, then live output. |
| **Status** | built (E0: ticket, `attach`, `attached`, closes 4000–4004, `session.join`); grows E2 (prefix and dump, `clients`, the wiggle) |
| **Seams** | C1, C2 |
| **Schemas** (contract-v0.3) | OpenAPI `POST /auth/ws-ticket` (`mintWsTicket`), `#/components/schemas/TicketRequest`, `#/components/schemas/Ticket`, `#/components/responses/Unauthenticated`, `Forbidden`, `SessionNotFound`, `InvalidRequest`; `GET /ws/attach` (`attach`) and its `x-websocket`; `ws-frames.schema.json#/$defs/attach`, `#/$defs/attached`, `#/$defs/prefix`, `#/$defs/clients`, `#/x-attach-order`, `#/x-close-codes` (4000, 4001, 4003, 4004, 4011); `common.schema.json#/$defs/ticket`, `#/$defs/u64`; `session-record.schema.json` (`state`, `control_holder`, `clients`, `cols`, `rows`, `recording`) |

## Steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | — | SF → SF | — | → session-open or → session-list | the surface | learns the session id and its record, `recording` included (`TicketRequest`: "creates or selects the session first, then mints"); shows the recording warning (rule CR1). On the device-login branch (device-login) the socket attaches before the surface has read the record, so the warning comes after `attached`, before any input (rule CR6) | — | the operator |
| 2 | SF-CO | SF → CO | HTTPS | `POST /auth/ws-ticket`, body `TicketRequest` | a principal holding the login cookie and `session.join.ro` or `session.join.rw` (Open items 5), or the owner (OpenAPI `outputPage`: "one rule with ticket minting") | none yet | no valid cookie: 401 `unauthenticated`; no `session_id`: 422 `invalid_request`; no such session, or one the principal may not see: 404 `session_not_found`, both alike; visible but not joinable: 403 `forbidden` (rule R1) | the caller |
| 3 | SF-CO | CO → SF | HTTPS | 200 `Ticket` | the core | a ticket bound to (principal, `session_id`), in memory, alive `expires_in` seconds (1–60, the core's configuration); the response carries `v` 1, its shape version, "so a later token format can be told apart" (`Ticket`; `C1/ws-ticket-mint`) | — | the caller |
| 4 | SF-CO | SF → CO | HTTPS | `GET /ws/attach` → 101 | any client | a WebSocket opens; no cookie is needed and nothing in the URL names the session or carries the ticket (`attach` operation) | — | — |
| 5 | SF-CO | SF → CO | WebSocket | `ws-frames.schema.json#/$defs/attach` | the client | the core checks it in `#/x-attach-order`'s order; its `cols`/`rows` (E2) are the client's viewport, information only (rule R5) | close 4000, 4001, 4003 or 4004, the first check that fails (rule R3) | the client |
| 6 | SF-CO | CO → SF | WebSocket | `ws-frames.schema.json#/$defs/attached` | the core | carries the record (size in effect, `control_holder`, `clients`, countdown, `recording`) and this client's `client_id`, so the client learns whether it holds the token (`attached`) | — | the attaching client |
| 7 | SF-CO | CO → SF | WebSocket | `ws-frames.schema.json#/$defs/prefix` · **E2** | the core | `through_seq`, `cols`, `rows` of the dump that follows: its geometry. `scrollback` is → scroll-control (required e5) | — | the attaching client |
| 8 | SF-CO | CO → SF | WebSocket | binary: dump (conventions V15) · **E2** | the core | exactly one binary message, at least one byte. A v0.2 client ignores step 7 and renders this as bytes (ws-frames `prefix`) | — | the attaching client |
| 9 | SF-CO | CO → SF | WebSocket | close 4011 `detached_by_server` (`#/x-close-codes`) · **E2** | the core | instead of steps 7–8 when the grid is unavailable (for example its VT worker is down: → grid-restore, → operator-alerts `vt_unavailable`): the client's output is held until the prefix exists, bounded by a knob, then the socket closes; the session lives (ws-frames `prefix`). What follows is OPEN | — | the attaching client |
| 10 | SF-CO | CO → SF | WebSocket | `ws-frames.schema.json#/$defs/clients` · **E2** | the core | the whole set of attached clients, the new one included; the record's `clients` holds the same set, never restored from disk (`clients`) | — | every attached client |
| 11 | SF-CO | CO → SF | WebSocket | → stale-screen: `stale` (`pending`), and `stale_prompt` when this attach made this client the holder · **E2** | the core | only while a stale choice is pending; `stale` after `clients` (ws-frames `stale`); where `stale_prompt` falls is unspecified | — | the attaching client |
| 12 | SF-CO | CO → SF | WebSocket | → typing-ownership: `token`, reason `attach` | the core | only when this attach moved the token; the attaching client learns it from step 6's `control_holder`; whether it also gets this frame is open (told column) (`C2/token-escrow-after-restart` grades a client already attached) | — | every attached client, per ws-frames `token`; whether the joiner also gets it is open (typing-ownership open item 12) |
| 13 | — | CO → CO | — | — | the core | Live output to this client is exactly the frames with `seq` greater than the `prefix`'s `through_seq`, in order, none repeated, none skipped; a non-`shell` session gets no prefix and its output follows `attached` directly. | — | the attaching client |

### Rules for these steps

- **R1 — mint.** The core MUST mint a ticket only for an authenticated principal, bound to one session, with
  `expires_in` at most 60 (`C1/ws-ticket-mint`, e0 live). It MUST refuse a request without `session_id` with 422
  (`C1/ws-ticket-missing-session-422`, e0 live), and MUST answer an absent session and an invisible one alike with
  404, so a refusal never confirms that a session exists (`C1/ws-ticket-unknown-session-404`, e0 live, grades the
  absent one; the invisible one is owed). The 401 and the 403 are owed.
- **R2 — never in a URL.** The core MUST take the ticket only from the first frame and MUST NOT accept one from the
  upgrade URL (`attach` operation; common `ticket`). `C2/attach-ok-bytes-roundtrip` (e0 live) opens with nothing in
  the URL; refusing a URL-borne ticket is owed.
- **R3 — the attach order.** The core MUST apply `#/x-attach-order`'s checks in order and close with the first that
  fails, sending nothing before (no session byte flows on a socket that has not presented a ticket):
  4000 for a first frame that is not a text `attach` (or, on a device-login socket, `device_login_attach`: R3a) with `v` 1 (`C2/attach-first-frame-invalid-close-4000`, e0 live;
  `C2/frame-versioning`, e2 reference), or none within the attach timeout (owed); 4001 for an unknown, expired or
  presented ticket (`C2/attach-bad-ticket-close-4001`, `C2/attach-ticket-expired-close-4001`,
  `C2/attach-ticket-reused-close-4001`, all e0 live); 4003 for a ticket minted for another session
  (`C2/attach-ticket-wrong-session-close-4003`, e0 live) or a principal that may no longer join (owed); 4004 for a
  session that no longer exists or has ended (owed).
- **R3a — the device-login branch (Release B).** A socket whose first frame is `device_login_attach` is checked in the order
  `#/x-attach-order` gives for it (4000, 4001, 4003, 4016, and 4015 when a device revocation has ended the TSB login,
  as login gives it), then carries only the device-login frames until `device_login_result`; with outcome `connected`
  it continues in this protocol's order from `attached`, the creator holding the owner token and taking the control
  token as any first client does (device-login step 16) [C2/device-login-ticket-kinds; C2/device-login-relay; owed].
- **R4 — one presentation.** The core MUST burn a ticket on its first presentation, valid or not for the session
  named (ws-frames `attach`). Reuse after a successful attach: `C2/attach-ticket-reused-close-4001`; after a 4003: owed.
- **R5 — the viewport is information.** An attach MUST NOT change the target's size or the record's `cols`/`rows`,
  whoever attaches and whatever `cols`/`rows` it reports (ws-frames `attach`). Owed: `C2/token-move-no-resize` grades a hand-off and a take-over only.
- **R6 — `attached`.** The core MUST send `attached` with this client's `client_id` and the closed record, naming
  this client in `control_holder` when this attach gave it the token (the owner or a principal holding `session.join.rw` on the target is eligible), and the record MUST read `live`
  (`C2/attach-ok-bytes-roundtrip`, e0 live, whose run validates frames against `C2/ws-frames-shape-v0.3`, e2;
  `C2/token-escrow-after-restart`, e1 reference).
- **R7 — prefix, dump, live (E2).** For a PTY `shell` session the core MUST send `prefix`, then exactly one binary
  message of at least one byte, then exactly the output frames with `seq` > `through_seq`, in order, none repeated,
  none skipped, with `through_seq` 0 before any output (ws-frames `prefix`). `C2/attach-prefix-mid-session`
  (e2 live); `C2/prefix-after-restart` (e2 reference) after a core or VT restart; each client gets its own prefix
  (`C2/per-client-output`, e2 reference; its grader owed).
- **R9a — renderers.** A renderer that disagrees with libghostty-vt is a surface defect, never a core
  change, and no surface renderer is part of the contract.
- **R10 — the grid unavailable (E2).** The core MUST NOT send live bytes to a client before its prefix; it MUST hold
  that client's output until the prefix exists, for at most the held-output knob, then close 4011 (ws-frames
  `prefix`; `#/x-close-codes` 4011). Owed.
- **R11 — `clients` (E2).** On every attach the core MUST send `clients` to every attached client, the new one
  included, after the dump, and the record's `clients` MUST hold the same set (`C2/clients-frame`, e2 live, grades
  the frame; the record's field is owed). Both lean on Open items 7.

A consumer (surface, any API client). No fixture grades a consumer, so each MUST below is owed.

- **CR1.** Before it attaches by a session ticket or sends input, a consumer MUST show `session.recording.warning_text`
  when `recording.active` is true (session-record `recording`). A device-login socket attaches
  before the consumer has seen `recording`: rule CR6 is its rule.
- **CR2.** A consumer MUST present the ticket only in the `attach` frame, never in a URL, and MUST mint a new ticket for
  every attach (common `ticket`).
- **CR3.** After `prefix` a consumer MUST read the next binary message as the dump and render it at `prefix.cols` ×
  `prefix.rows`; with no `prefix`, output follows `attached` directly (contract `README.md` "Senders and receivers").
- **CR4.** A consumer MUST NOT treat its attach viewport as a size request: to change the target's size it holds the
  keyboard and sends `resize` (→ size-control).
- **CR6 (Release B).** On `attached` after a device login the consumer MUST show `session.recording.warning_text` when
  `recording.active` is true before it sends any input: the device login ran before the consumer had read the record, so
  CR1's "before it attaches" could not hold [owed].
- **CR5.** A consumer MAY zoom, pan, scroll and reflow at its own viewport; none of it reaches the target.

## Refusals and who is told

- Every refusal goes to the caller or the attaching client only: an HTTP answer at steps 2–3, a close code at step 5.
- A consumer reads a 4xxx code it does not know as 4010 (ws-frames top; conventions V3). 4011 is a detach with the
  session alive (→ session-detach), and after step 9 nothing stops the client from attaching again.
- Other clients learn of a join from `clients` (step 10) and, when the token moved, `token` (step 12). A reader of
  the record sees `state`, `clients` and `control_holder` change (→ session-list).
- No answer or close carries host detail (OpenAPI `info`; conventions V11).

## Private target disclosure

When a principal is authorized to see or join an existing session on a target whose share list does not name them, every session record, list and attach answer exposes its target ID only. It must not expose the target's name, host or definition. Session access does not confer inventory access or a credential.

## Open items

1\. **OPEN: joining while the VT worker is down**. While the VT worker is down a joining client gets `attached`, is held, then closed
   4011 (step 9), and 4011 invites a re-attach, so a surface can loop until the VT worker returns. Options: (a) wait then refuse, as written, plus a receiver rule in the contract README to
   back off after a 4011 that follows `attached` with no `prefix`; (b) join with the stale flow (→ stale-screen), a contract
   change before the tag that removes the loop. Approval and verifier recommend (b). Not ruled.

5\. **Unspecified:** which principals may join. The corpus names `session.join.ro` and
   `session.join.rw`; how the `targets:` filter and "may see" apply to a session
   rather than a target, is stated nowhere (session-list's first open item).

6\. **Ambiguity:** `#/x-attach-order` puts `clients` after the dump for a `shell` session and says
   a non-`shell` session's "output follows `attached` directly", while `clients` goes "to every attached client on
   each attach". Where `clients` falls for a non-`shell` session is not said; no v0.3 request opens one.
