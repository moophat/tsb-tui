# size-control — the target's terminal size, on the keyboard holder's request

| | |
|---|---|
| **ID** | size-control |
| **Purpose** | Set the target's terminal size on the keyboard holder's request — clamped, coalesced and answered — and tell every attached client the size in effect. |
| **Status** | built (E0); grows E2; E3 (`not_resizable` required, telnet NAWS) |
| **Seams** | C1, C2 |
| **Schemas** (contract-v0.3) | `ws-frames.schema.json` (top: the ordering rule), `#/$defs/resize`, `#/$defs/size`, `#/$defs/attached`, `#/$defs/attach` (S-3 only); `session-record.schema.json#/properties/cols`, `#/properties/rows`, `#/properties/resizable`, `#/properties/pinned`; `common.schema.json#/$defs/cols`, `#/$defs/rows`; OpenAPI `#/components/schemas/SessionCreateRequest`, `#/components/schemas/SessionCreateResponse` (for the creation clamp only) |

**Words used here.** A **target size request** is a `resize` frame asking the core to change the target PTY's size,
never a report of how the surface renders. There is no REST resize: after the session opens,
the holder's C2 `resize` is the only size request (session-record `cols`). The **size in effect** is the PTY's one size, the
size the target sees. The **keyboard holder** is the one attached client holding the control token, the right to type
and to request the size; in **escrow** the core holds it. **Floor, ceiling, threshold** and
**coalescing window** are knobs with per-target overrides, with no contract field or value (conventions V7). A **window-change** is the SSH request that carries a new size; telnet's is
NAWS (RFC 1073); serial has none.

## Steps

The contract fixes "coalesces, then answers each request in order"; the order of the steps that apply a size and of its answer (step 7) is open.

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | SF-CO | SF → CO | WebSocket | `ws-frames.schema.json#/$defs/resize` | any attached client; only the keyboard holder's counts (→ typing-ownership) | a target size request. Not event E1, so it moves no timer clock. One client's frames apply in the order sent (ws-frames top) | step 2 | — |
| 2 | — | CO → CO | — | — | the core | Only the keyboard holder's request counts: any other client's is answered `size` reason `not_typist` with the size in effect, and nothing changes. | not the holder: step 7 answers `not_typist` with the size in effect, and the size is not changed · **E2** | the requester |
| 3 | — | CO → CO | — | — | the core | A session whose `resizable` is false answers every holder's request `not_resizable`, and one whose `pinned` is true answers `pinned`; each answer carries the size that stands, and nothing changes. | `resizable` false: answer `not_resizable` (required **E3**); `pinned` true: answer `pinned`; each with the size that stands, and the size is not changed | the requester |
| 4 | — | CO → CO | — | — | the core | The broker clamps the requested `cols` and `rows` to the target's floor and ceiling; a clamped request is answered `clamped_floor` or `clamped_ceiling` with the size applied. No choice is presented. | — | — |
| 5 | — | CO → CO | — | — | the core | The broker coalesces a burst of requests, the last one winning, and still answers every request of the burst in order; this is a backstop to the surface's own debounce. | — | — |
| 6 | — | CO → CO | — | — | the core | A change no larger than the broker's propagation threshold is not applied to the target. | its answer is OPEN | — |
| 7 | SF-CO | CO → SF | WebSocket | `ws-frames.schema.json#/$defs/size` · **E2** | the core | one answer per request, in request order: `cols`/`rows` the size in effect after it, `reason` why | — | the requester |
| 8 | SF-CO | CO → SF | WebSocket | `ws-frames.schema.json#/$defs/size` · **E2** | the core | the applied size, to every attached client. The record's `cols`/`rows` now read it (→ session-list); a client attaching later reads it in `attached` (`x-attach-order`; → session-attach) | — | every attached client; any principal reading the record |
| 9 | — | SF → SF | — | — | the surface | renders the size in effect at its own font, zoom and pan, and shows the result | — | the operator |
| 10 | — | CO → CO | — | — | the core | A token move, or a token in escrow, never changes the size: no `size` frame is sent for it. | — | no `size` frame; the `token` frame is typing-ownership's |
| 11 | SF-CO | SF → CO | HTTPS | → session-open: `POST /sessions`, `SessionCreateRequest` (`cols`, `rows` required) | the creator | the creator's size, a size request at session open | session-open's | — |
| 12 | — | CO → CO | — | — | the core | The creator's `cols` and `rows` are clamped to the target's floor and ceiling like any request, and the 201 carries the size applied. | — | — |
| 13 | SF-CO | CO → SF | HTTPS | → session-open: 201 `SessionCreateResponse` | the core | `session.cols`/`rows` are the size applied, "the terminal size in effect" (session-record `cols`) | — | the creator |

### Rules for the core and the worker ("owed": no fixture grades it yet)

1\. **Every request is answered** (steps 1, 7). The core MUST answer every `resize` with a `size` frame to the
   requester and MUST NOT drop one silently [C2/size-request-applied; C2/size-request-clamped; C2/size-request-not-typist; C2/size-coalesced; owed].

2\. **Only the holder** (step 2). A request from a client without the control token MUST be answered `size` reason
   `not_typist`, carrying the size in effect, with the PTY unchanged; it MUST NOT be answered `request_refused`
   (ws-frames `resize`, `request_refused`) [C2/size-request-not-typist]. `not_typist` is decided before
   `resizable` is read [C2/size-not-resizable].

3\. **No size, fixed size** (step 3). With `resizable` false the core MUST answer every request `not_resizable`
   [C2/size-not-resizable; owed]. With floor equal
   to ceiling the size is pinned: the core MUST answer every request `pinned` with the fixed size, and the record
   reads `pinned` true and `resizable` true [C2/size-pinned; owed]. The core MUST put
   both fields on every record not ended (session-record) [C1/session-record-shape-v0.3; owed].

4\. **Clamp** (step 4). A request below the floor MUST be answered `clamped_floor` with the floor's size, one above
   the ceiling `clamped_ceiling` with the ceiling's [C2/size-request-clamped].
   The floor is a proper terminal size; the ceiling sits above any real screen and may be off.

5\. **Coalesce** (steps 5, 7). The core MUST apply the last request of a burst and answer every request of it in
   request order, each with the size that applied and the reason that size got [C2/size-coalesced; owed]. No reason names coalescing [C2/size-coalesced].

6\. **Threshold** (step 6). The core MUST NOT send the target a change no larger than the threshold [owed]. What it answers is OPEN.

9\. **Tell everyone** (step 8). The core MUST send the applied size to every attached client, and the record's
   `cols`/`rows` MUST read the size in effect after the request [C2/size-request-applied; C2/size-request-clamped; C2/resize-control].

10\. **Token moves never resize** (step 10). The core MUST NOT change the size, send a C3 or VT `resize`, or send a
    `size` frame because the token moved [C2/token-move-no-resize; owed]. With the token in escrow the PTY MUST keep its size [owed].

11\. **Session open** (steps 11–13). The core MUST clamp the creator's size to the floor and ceiling before
    `open_shell`, and the 201's record MUST carry the size applied [owed].

### Rules for surfaces (no fixture grades a consumer: every MUST here is owed)

- A surface MUST NOT send a `resize` for its own rendering: font size, zoom or pinch, rotation, an on-screen
  keyboard, scrolling, panning, or a window resize while auto-request is off. It MAY show a target
  of any size at any font, scrolling and panning; a view-only client reflows at its own viewport.
- A surface MAY offer an explicit request, labelled with the size it asks for; the label MUST NOT hide that this is
  a request to the target that may come back different.
- A surface MAY auto-request on its own window resize: on by default for a desktop browser and the TUI, off on a
  phone, switchable by each user per surface. It MUST debounce, and MUST NOT
  auto-request on zoom or a font change. At session open it sends the creator's size.
- A surface MUST NOT send a request because it got the token: not on a hand-off, a take-over, an auto-release or an
  escrow grant.
- After a clamped answer a surface MUST NOT ask again until its own window changes (contract
  `README.md` "Senders and receivers").
- A surface MUST show the target's real size, quietly, and the result of each request, with the reason when it is
  not `applied` (contract `README.md` "Senders and receivers").
- A surface that meets a `reason` it does not know MUST read `cols`/`rows` as the size in effect (ws-frames `size`;
  conventions V2, V5).

**Not size-control.** The redraw wiggle — one column narrower and back — is session-attach's (at attach) and stale-screen's (the holder's
`wiggle` choice). It is a C3 `resize` pair the core issues, never a size request: never answered with `size`, never
announced, recorded as code-10 markers for each applied size, never fired while a stale choice is pending (ws-frames `x-attach-order`) [owed].
The `attach` frame's `cols`/`rows` is a viewport report, never a request (→ session-attach).

## Refusals and who is told

| `size` reason | when | step | told |
|---|---|---|---|
| `applied` | the request was applied | steps 7–8 | the requester; the applied size to every attached client |
| `clamped_floor`, `clamped_ceiling` | clamped up to the floor, down to the ceiling | steps 4, 7–8 | the same |
| `pinned` | floor equals ceiling; the size is fixed | steps 3, 7 | the requester |
| `not_resizable` | the protocol has no size (serial, when a later release connects it), or a telnet peer that refused NAWS (`channel_opened` `resizable`) | steps 3, 7 | the requester |
| `not_typist` | the requester does not hold the control token; the one refusal path for a size request | steps 2, 7 | the requester |

Every answer carries the size in effect, a refusal included (ws-frames `size`; registry: conventions V5). A request
inside the threshold has no reason.

## Security considerations

- **Only the keyboard holder changes the size**. A client of a principal
  holding only `session.join.ro` is never given the token (ws-frames `attached`), so its every request is answered
  `not_typist` and changes nothing [C2/size-request-not-typist]. Every refusal is explicit, never silent.
- **Bounds**: the ceiling guards against a buggy client asking for 10 000 columns; every request
  is within 1–65535 (common `cols`, `rows`); coalescing is a backstop against a burst.
- **Presentation, not input**: a size change is out-of-band, never bytes in the target's input
  stream, and never an operational decision. A `size` frame carries no host detail (conventions V11).

## Open items

- **OPEN: a change no larger than the threshold**. The corpus says "A change no
  larger than the threshold is not sent to the target", and also that every request is answered with "the size actually applied and why" from six
  reasons (ws-frames `size`). None of the six fits. The verifier's options: (a) contract only — answer
  `applied` with the unchanged size, plus a receiver rule; cheap, but misleading. (b) A seventh reason, such as
  `below_threshold`: one corpus line and one contract value, additive under the receiver rule
  "an unknown reason → read cols/rows"; **the verifier recommends (b)**. (c) Change the corpus and its decision: drop the threshold for
  explicit requests, keeping coalescing, so it applies only to the redraw wiggle. Not ruled.
- **Wording only, agreed rules the contract text lags:**
  - **S-3.** `resize` never declares a viewport. Still stale: ws-frames `attach` — "Absent (a v0.2
    client), the client has no declared viewport until its first `resize`". Fix proposed in the verifier report.
  - **The creation clamp**. The creator's size is a size request, so it is clamped, and the 201's record
    carries the size applied (steps 12, 13). The contract is silent: neither `POST /sessions` nor
    `SessionCreateRequest` says so.
- **Unspecified:** (1) the `reason` for a request clamped one way in cols and the other in rows —
  an answer has one; (2) how a change is measured against the threshold, and whether before or after clamping;
  (3) the broadcast — whether a refusal is copied to other clients, how many frames with which reason they get for a
  burst, whether the requester's answer is also its copy (C2/size-request-applied grades one applied request);
  (4) the order of the steps that apply a size and of its answer (step 7), and where the VT `resize` falls among the
  output frames; (5) whether a
  holder's request while a stale choice is pending, which "is still answered", reaches the target —
  the corpus forbids only what TSB sends on its own; (6) where a restarted core reads the size in effect: the
  durable session record has none, `grid_snapshot_record` has the size at the last snapshot (shell sessions only);
  (7) whether a grid restored after the VT worker was down is resized to the PTY's size (→ grid-restore); (8) what the
  worker answers to a `resize` it cannot deliver: an `error` naming the session; which code
  (`not_supported`, `internal`, …) is unspecified.
