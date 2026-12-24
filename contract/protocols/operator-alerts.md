# operator-alerts — operator alerts

| | |
|---|---|
| **ID** | operator-alerts |
| **Purpose** | Raise and clear TSB's own operator alerts, audit each, and stream them only to principals holding `broker.health`. |
| **Status** | built (E1); grows E2 (`vt_unavailable`) |
| **Seams** | C1 |
| **Schemas** (contract-v0.3) | see the list below |

**Words used here.**

- An **operator alert** is TSB's own internal state that an operator must act on: a supervisor that stops answering, a
  worker that will not die, a VT worker that is down. It is bound to no session and no principal.
- The **active set** is the alerts raised and not yet cleared.
- The **alert stream** is the answer to `GET /alerts`: **server-sent events**, one HTTP response of type
  `text/event-stream` that stays open while the core writes events into it as text. Each event here has the type
  `alert`, and its data is one `AlertEvent` as JSON. A **comment line** is a line of that format that carries no event.
- `heartbeat_interval` is a knob (conventions V7).

## Steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | SF-CO | SF → CO | HTTPS | `GET /alerts` (operation `alerts`), the login cookie (`securitySchemes.session`); no ticket | `broker.health` holder | the core opens an alert stream for this login | no valid cookie: 401 `unauthenticated` and no stream opens (`C1/alerts-unauthenticated-401`); no `broker.health`: 403 `forbidden` and no stream opens (`C1/alerts-without-broker-health-403`) | the requester |
| 2 | SF-CO | CO → SF | HTTPS (server-sent events) | 200 `text/event-stream`: one `alert` event, `AlertEvent` state `raised`, per alert in the active set | the core | the core MUST send the active set first (`C1/alerts-stream` (reference; a core test)). A reconnecting surface gets the set again, so no `Last-Event-ID` is needed | — | that stream |
| 3 | — | CO → CO | — | — | the core | The core raises `supervisor_unresponsive`, naming the supervisor in `supervisor_id`, when that supervisor stops answering its heartbeat or a request within its timeout. The alert by itself ends no session and restarts nothing. | — | every `broker.health` holder with a stream open, by step 6 |
| 4 | — | CO → CO | — | — | the core | The core raises `worker_unkillable` when a worker cannot be killed, naming it in `worker_id`, its supervisor in `supervisor_id` and the sessions affected in `session_ids`; the process may still hold its target connections, and those sessions still end. | — | every `broker.health` holder with a stream open, by step 6 |
| 5 | — | CO → CO | — | — | the core | When the broker cannot keep sessions' screen state, the core raises `vt_unavailable`, naming no component of its own and listing in `session_ids` the sessions affected, if any. Those sessions' output is still recorded; one that must reattach meanwhile may lose its screen state, which its clients see as a stale screen with cause `grid_lost`. | — | every `broker.health` holder with a stream open, by step 6 |
| 6 | SF-CO | CO → SF | HTTPS (server-sent events) | `alert` event, `AlertEvent` state `raised` | the core | the core MUST send it on every open stream, in order (`C1/alerts-stream` (reference; a core test: the active set, then each raise and clear); no fixture has a `vt_unavailable` event, so that kind's is owed) | — | every `broker.health` holder with a stream open |
| 7 | — | CO → CO | — | — | the core | A `supervisor_unresponsive` alert clears when its supervisor answers again. | — | every `broker.health` holder with a stream open, by step 10 |
| 8 | — | CO → CO | — | — | the core | A `worker_unkillable` alert clears once its worker is gone. | — | every `broker.health` holder with a stream open, by step 10 |
| 9 | — | CO → CO | — | — | the core | When a supervisor is gone, every `supervisor_unresponsive` and `worker_unkillable` alert naming it clears. | — | every `broker.health` holder with a stream open, by step 10 |
| 10 | SF-CO | CO → SF | HTTPS (server-sent events) | `alert` event, `AlertEvent` state `cleared`, the `alert_id` of its raise | the core | the alert leaves the active set; sent on every open stream, in order (`C1/alerts-stream` (reference; a core test); a `vt_unavailable` clear owed) | — | every `broker.health` holder with a stream open |
| 11 | — | CO → CO | — | — | the core | After a core restart the active set is the alerts raised and not cleared before it; the core re-checks each and clears, with a `cleared` event, every one that no longer holds. | — | every `broker.health` holder with a stream open, by step 10 |
| 12 | SF-CO | CO → SF | HTTPS (server-sent events) | comment line | the core | the core MUST send one whenever no event was sent for `heartbeat_interval` (the stream has no knob of its own), so no proxy closes an idle stream (`C1/alerts-stream` (reference; a core test)) | — | that stream |
| 13 | SF-CO | SF → CO | HTTPS | → login: `POST /auth/logout`, the login expires, device revocation ends it, or an account act ends it (login step 14) | the principal; the core | the login the stream was opened with ends | — | — |
| 14 | — | CO → CO | — | — | the core | A policy change that takes `broker.health` from the principal, or removes the principal, ends the right to the stream. | — | — |
| 15 | SF-CO | CO → SF | HTTPS | the end of the stream | the core | after step 13 or 23 the core MUST end that login's stream: authorization holds for the stream's life, not only at connect (`C1/alerts-stream` (reference; a core test)) | — | that stream's surface |

At core start, raise `recording_retention_off` while either the configured age or count limit is zero. Clear it at a start where neither is zero. Every surface warns while it is active. Raise the single aggregate `recording_low_disk` alert while either configured recording filesystem is below the free-space threshold; clear it only when every configured filesystem is at or above the threshold. Check it every `heartbeat_interval`. It never deletes anything. Neither kind names a component. Both use the usual audit, stream and startup rebuild rules.

## Refusals and who is told

**Refusals.** Only step 1 refuses (401, 403). Losing the right mid-stream ends the stream (step 15); the contract
names no closing event. A supervisor's `error` answers its request, so it is an E11, never a missed one (supervisor
top).

**A principal without `broker.health`** "sees only what an alert does to their own sessions" (policy `permission`). No alert message carries it: a principal sees the session's ordinary signals. Effects that reach such a principal
today belong to other protocols and do not name the alert: the sessions of a `worker_unkillable` worker end through
other protocols, session-end-from-outside among them. During a `vt_unavailable` the recording keeps
every frame; a session that must reattach meanwhile waits at most `snapshot.wait_sec`, then loses its grid, which
reaches the principal through stale-screen as `grid_lost` (common `alert_kind`).

**Consumers.**

- A surface MUST ignore an event type it does not know on the stream (OpenAPI `alerts` 200; conventions V2). Owed.
- A surface MUST show an alert `kind` it does not know as TSB's own alert, never as host state (`AlertEvent`; common
  `alert_kind`; contract README "Senders and receivers"). Owed.
- The 200's schema types one event's data, not the whole body: a stated deviation from OpenAPI 3.1 until 3.2's
  `itemSchema`, which `x-itemSchema` already names. A code generator types each `alert` event's data as
  `AlertEvent`, never the stream as one object (OpenAPI `alerts` 200).

## Security considerations

**The host boundary** (conventions V11). An alert is TSB's own state, not host state. On the stream and
in the audit log it names only TSB's components (a supervisor, a worker, sessions), never a pid, a path or a
hostname. Messages from inside the broker do carry host detail. The core MUST NOT copy any of it into an alert.
`C1/alerts-stream` refuses `pid` and `hostname`.

**The permission** (policy `permission`; conventions V9). Seeing TSB's internals is itself a
permission. `broker.health` is granted per user, and the deploy's template grants
it to the seeded superadmin alone. The stream is authenticated by the login cookie,
never by a ticket or a token in a URL (conventions V10). The right is checked for the stream's whole life (step 15).

**No action through TSB.** operator-alerts only tells. Acting on an alert at the host level, such as restarting a supervisor or
worker container, is host administration: `manage.sh`, out of band, never a TSB API. TSB never restarts a supervisor by itself and decides nothing on the operator's behalf (step 3).
A `worker_unkillable` alert means the process may still hold its target connections (supervisor `kill_failed`).
Ending them is the operator's decision, made out of band.

## Open items

- **When `vt_unavailable` clears**, and how a rebuilt one is re-checked at restart. Unspecified.
- Reported here as unspecified:
  - whether a condition already raised and still active is raised again, for example a VT worker that fails each
    forced snapshot.
- `forbidden` in error `x-codes` does not name the missing-`broker.health` 403 on `/alerts` (conventions open item 7).
- **OPEN — the alert after an unanswered kill** (step 3). The corpus says: "If a kill for a hung
  worker went unanswered, that worker's sessions still end …, and the alert says the process may still hold those
  target connections". The contract gives `supervisor_unresponsive` no way
  to say it (`AlertEvent` carries no text; common `alert_kind` says it of `worker_unkillable` only). Step 3 follows the
  corpus.

## Picture

**Recording hold.** Raise one `recording_unavailable` alert per held session for `broker.health` holders, rebuild the active set at start and clear when `recording_held` clears. [owed]
