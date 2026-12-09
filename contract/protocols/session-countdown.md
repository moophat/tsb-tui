# session-countdown — when each session will end, and the warning before it

| | |
|---|---|
| **ID** | session-countdown |
| **Purpose** | Tell every user when each session will end and which timer ends it, with a warning inside the window. |
| **Status** | built (E1); the two durable clocks since E0 |
| **Seams** | C1, C2 |
| **Schemas** (contract-v0.3) | `session-record.schema.json#/properties/ends_at`, `#/properties/ends_by`, `#/properties/ending`, `#/properties/state`; `ws-frames.schema.json#/$defs/notice`, `#/$defs/attached`; OpenAPI `#/components/schemas/SessionRecord`, `#/components/schemas/SessionList` |

**Words used here.**

- The **countdown** is three fields on a session record: `ends_at`, when the soonest timer that will end the
  session fires if nothing resets it; `ends_by`, which timer that is (`link_timeout`, `idle` or `unattended`); and
  `ending`, whether the session is inside a warning window (session-record `ends_at`, `ends_by`, `ending`).
- **E1** is input the core forwarded to the worker, ≥ 1 byte, from the **keyboard holder**; **E2** is output the core received from the worker, ≥ 1 byte; **E3** is
  any sign from the target's SSH server that it still answers, the keepalive reply included.
- The two **clocks**: `activity` is the last byte either way (E1 or E2), `idle`'s clock; `client_touch` is the last
  byte a client sent (E1), `unattended`'s clock. Both start at session creation.
- A **warning window**: for `idle` and `unattended`, the last `expiry_notice` before the timer fires (a
  knob; the corpus default is 72 h, conventions V7); for `link_timeout`, from the worker's `link_state` `missing`
  until `answering`. With the corpus
  defaults `idle` (7 d) warns at 4 d and `unattended` (30 d) at 27 d (T1, T4); `link_timeout` (360 s) warns from
  the first missed keepalive (T6, T7).

## Steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | — | CO → CO | — | — | the core | When the target stops answering the broker's keepalives, `link_timeout` enters the countdown, counted from the last sign of the target, and its warning window opens; when the target answers again, `link_timeout` leaves the countdown, the window closes and nothing ends. | — | the core |
| 2 | SF-CO | CO → SF | WebSocket | `notice` | the core | a warning appears, updates or is withdrawn (rule 6) | — | every attached client |
| 3 | SF-CO | CO → SF | HTTPS | `→ session-open: SessionCreateResponse` | the core | the new session's record carries the countdown (rule 1) | — | the caller |
| 4 | SF-CO | CO → SF | HTTPS | `→ session-list: SessionRecord`, alone or in a `SessionList` | the core | the record carries the countdown as computed at the read (rule 1) | as session-list says | the caller |
| 5 | SF-CO | CO → SF | WebSocket | `→ session-attach: attached` | the core | its `session` record carries the countdown, so a client learns it at attach. Whether a `notice` also follows inside a window is unspecified | as session-attach says | the attaching client |
| 6 | — | CO → CO | — | — | the core | When `link_timeout` fires, the connection to the target is closed and every session on it ends `terminated`. | — | the attached clients of the sessions it ends, as session-end-from-outside says |
| 7 | — | CO → CO | — | — | the core | While the core is away, a session's `idle` and `unattended` timers still run and can end it; no countdown is served until the core is back. | — | nobody while the core is gone; an end the worker spooled is told as spooled-end-finalize says |
| 8 | — | CO → CO | — | — | the core | A restart of the core resets no timer: `idle` continues from the session's `activity` clock (its last input or output) and `unattended` from its `client_touch` clock (its last client input), as the core last kept them before it stopped, never from the restart. `link_timeout` is not one of them: it is counted, as before the restart, from the last sign of the target on the connection, and only while the target is not answering. | — | — |

### Rules for these steps

Provider rules.

1\. The core MUST put `ends_at`, `ends_by` and `ending` together on every record of a session not ended, an
   `unreachable` one included, and none of them on a `killed` or `terminated` record (session-record `anyOf`,
   `oneOf`). Fixtures: `C1/session-countdown` (required-green e1, live: present on the `POST /sessions` answer and on
   `GET /sessions/{id}`); `C1/session-record-shape-v0.2` (e1: the three together, absent once ended).

2\. `ends_at` MUST be the soonest of the fire times below, computed with the timer values in force for the session's
   target, and `ends_by` MUST name that timer:
   `idle` at `activity_at` + `idle`; `unattended` at `client_touch_at` + `unattended`; `link_timeout` at
   `last_ack_at` + `keepalive_interval` × `keepalive_count_max`, counted only while the connection's latest
   `link_state` is `missing` — "the countdown runs from the first missed keepalive".
   Fixture: owed; `C1/session-countdown` "asserts that they are there, never what they are".

3\. `ending` MUST be true inside a warning window and false outside one (session-record `ending`). Fixture: the
   frame's value, `C2/notice-changes` (e1, reference); the record's, owed.

5\. The core MUST move `activity` on E1 and E2 only, and `client_touch` on E1 only. An attach, a detach, a read, a
   `resize`, a WebSocket ping or pong, a keepalive reply, a zero-length frame and input from a client without the
   control token move neither.
   Fixture: owed.

6\. The core MUST send `notice` to every attached client when `ending` changes, and while `ending` is true when
   `ends_by` changes or `ends_at` moves, and MUST NOT send one while `ending` stays false: "never outside a window".
   Its three values MUST be the record's at that moment (ws-frames `notice`). Fixtures: `C2/notice-changes` (e1,
   reference); shape also `C2/ws-frames-shape-v0.2`.

Consumer rules.

9\. A consumer MUST take the countdown only from the core — a record (steps 3–5) or a `notice` — and MUST NOT
   derive `ends_at`, `ends_by` or `ending` from anything else (session-record `ends_at`: "Computed by the core only;
   a surface only renders it"; ws-frames top). Fixture: owed; no fixture grades a consumer.

10\. A consumer that meets an `ends_by` it does not know MUST show `ends_at` (session-record `ends_by`; contract
    `README.md` "Senders and receivers"; V2). Fixture: owed.

11\. A consumer MUST withdraw its warning when a `notice` carries `ending` false (ws-frames `notice`). Fixture: owed.

Outside a window no `notice` comes (`idle` moves with every byte, ws-frames `notice`), so an attached client's
`ends_at` can be old; a read gives the current one (→ session-list). A v0.1 worker's `unreachable` session still carries
a countdown (rule 1), but its `idle` sees none of its output and it sends no `link_state`, an
event added at contract-v0.2.

## Refusals and who is told

- session-countdown takes no request, so it refuses nothing. Reading the record is session-list's, with session-list's refusals.
- Every attached client gets `notice`, view-only ones included (ws-frames `notice`); a principal not attached learns
  the countdown only by reading the record.
- No last `notice` precedes an end: when a timer fires the clients are closed 4010 (→ session-end-by-tsb) or 4012 (→ session-end-from-outside),
  and the record reads ended, with no countdown (rule 1).

## Open items

1\. **A `notice` at attach.** `attached` carries the countdown; whether a client attaching inside a window also gets
   a `notice`, and where in `x-attach-order`, is unspecified.

2\. **`ending` when two windows disagree.** With `link_state` `missing` while `idle` or `unattended` is the soonest
   and outside its own window — possible only when `expiry_notice` is set below `link_timeout`'s span — whether
   `ending` is true is unspecified. `ending` names both windows without saying how they combine.

4\. **A tie.** Which `ends_by` names two timers that fall due at the same instant is unspecified.
