# config-reload — apply a changed configuration or policy

| | |
|---|---|
| **ID** | config-reload |
| **Purpose** | Apply a changed configuration or policy to the running core: new timer values to every worker connection that can take them, new permissions to every later request. |
| **Status** | built (E1) for a policy change; E3 for a configuration change; grows E2 |
| **Seams** | C1, C2 |
| **Schemas** (contract-v0.3) | see the list below |

## Steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | — | CO → CO | — | — | the core | A changed timer value moves a session's countdown, and so its `ends_at`; any `notice` follows the countdown's rule. | — | as session-countdown says |
| 2 | — | CO → CO | — | — | the core | After a policy change the core checks every later request against the policy now in force; a request it no longer allows is refused as that operation refuses it. | each operation's own refusal (→ session-open, session-attach, session-end-by-tsb, client-remove, operator-alerts) | the requester |
| 3 | SF-CO | CO → SF | WebSocket | → session-attach: close 4003 `forbidden` | the core | a ticket minted before the reload and presented after it by a principal that "may no longer join this one": the core MUST close 4003 (ws-frames `x-attach-order`, `x-close-codes`). Owed: `C2/attach-ticket-wrong-session-close-4003` (e0) grades the wrong-session case only | — | that client |
| 4 | SF-CO | CO → SF | HTTPS (server-sent events) | → operator-alerts: the end of the alert stream | the core | a reload that removes `broker.health` from a principal, or removes the principal: the core MUST end that principal's stream, since "Authorization holds for the stream's life" (OpenAPI `alerts`). Fixture: `C1/alerts-stream` (reference; a core test) | — | that stream's surface |

## Refusals and who is told

- **Northbound**, a reload refuses nothing by itself. A principal learns of a narrower policy only through a later
  request's refusal (steps 2, 3) or the end of its alert stream (step 4). No consumer step follows from a reload.

## Security considerations

- **Policy is authorisation.** RBAC enforcement is the core's; whether an identity may reach a target is
  broker-owned. A reload is how access is granted and withdrawn, and today a withdrawal reaches later
  requests (steps 2–4) but not a client already attached. The verifier's words: "a policy revoke that
  a live client survives is not a revoke".
- **Who changes it.** Only an admin writes the policy, on the host and out of band. No TSB API writes
  either file: authentication "never grants shell, filesystem, or configuration access to the TSB host".
- **Recording.** Users are warned at session open when recording is active. What a policy
  reload of `recording.enabled` does to sessions already open is unspecified (Open item 8).

## Open items

1\. **Rights that end while attached**. A client attached when a reload removes its right to join, or the
   keyboard holder when it loses `session.join.rw`, keeps watching and perhaps typing until it leaves. The `clients`
   frame, which carries `may_control` (the principal is the owner or holds `session.join.rw` on the target, ws-frames `clients`), goes out
   on attach, detach and removal only, not on a reload. Removing a join right never removes the owner's `may_control`. The verifier's options: **(a)** on reload, close a client that
   may no longer join with 4003, and move the keyboard off a holder that lost `session.join.rw`, with a `token` reason
   the contract names and `clients` updating `may_control`; **(b)** rights are checked at attach only, and the contract
   says so. The verifier recommends (a), matching the alert stream. Not ruled.

6\. **OPEN — a shortened timer** (unspecified). Each timer is a clock against
   a bound, so a reload moves the bound and keeps the clock. A session or connection already past a
   shortened bound (`idle`, `unattended`, `orphan_timeout`, `connection_linger`, `link_timeout`) would end at once. No
   clause says whether a reload may do that. The red-team's recommendation (never fire at once; give one
   `expiry_notice` window) is not ruled.

7\. **Closed — requests in flight.** A request checked before a reload and answered after it: the answer stands
   (beside open item 1).

8\. **`recording.enabled`** (unspecified). Whether a policy reload changes recording for
   sessions already open or only later ones.
