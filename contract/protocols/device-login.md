# device-login — answer the device's own SSH login questions in the pane, before any session exists

| | |
|---|---|
| **ID** | device-login |
| **Purpose** | A create in prompt mode opens no session. It answers 202 with a one-time ticket; the pane redeems it, the worker asks the device's own SSH login questions (host key, banner, keyboard-interactive rounds, password), the operator answers them in the pane, and when the device accepts the same socket continues as an ordinary attach to the new session. |
| **Status** | E4 (Release B of login-at-connect: C1 202 and 429, C2 `device_login_*`; Release B fixtures published e3 and required green e5; the three new fixtures published and required green e3b; the account-ended fixture published and required green e4b); the picture is pending. |
| **Seams** | C1, C2 |
| **Schemas** | OpenAPI `createSession`, `#/components/schemas/SessionLogin`, `SessionLoginAuth`, `DeviceLoginPending`; `ws-frames.schema.json` (`device_login_attach`, `device_login_hostkey_answer`, `device_login_answer`, `device_login_cancel`, `device_login_hostkey`, `device_login_prompt`, `device_login_result`, `request_refused`, `x-attach-order`, `x-close-codes` 4016); `common.schema.json` (`login_prompt_id`, `login_attempt`, `login_prompt_item`, `login_answers`) |

**Words used here.**

- **Device login.** The authentication a create in prompt mode runs before any session exists: from the 202 to its
  result. On C2 its frames are `device_login_*`; on C3 its messages are `hostkey_ask`, `hostkey_answer`, `auth_prompt`
  and `auth_answer`, beside `auth` and `auth_failed`. It is not a session: no channel exists before
  `connected`, it is not listed, and it has no recording of its own.
- **Round.** One keyboard-interactive challenge (RFC 4256 `SSH_MSG_USERAUTH_INFO_REQUEST`), one password request, or the
  banner. **Display-only:** a banner, or a round with no prompts, which the worker answers itself with no round trip.
- **Attempt.** One try at the device's authentication, numbered by the worker from 1 (common `login_attempt`): it rises
  only when the device refuses an answer, never on a partial success, so a password followed by a code is one attempt. There is no other field for the signal.
- **Remember.** The user's own separate store of a login into their personal vault, after the device accepts: the
  surface's, through C7 `POST /vault/credentials`. It is not part of this protocol (Security considerations).

## Steps

| n | edge | from → to | message | effect | refusal, or how it ends |
|---|---|---|---|---|---|
| 1 | — | SF → SF | `GET /auth/me`, already read | When `recording.login_input` is true the surface MUST warn, in its own words, that the user name, the device's prompt text and every answer will be recorded, before it asks `login as:`; the operator goes on or stops. No fixed text. | The operator stops: nothing is sent. |
| 2 | — | SF → SF | — | The surface asks `login as:` in TSB's own words, outside any "device login" frame, and the operator types the target account name. Nothing has been sent. | — |
| 3 | SF-CO | SF → CO | `POST /sessions` `{target_id, connection: new, term, cols, rows, login: {user, auth: {kind: prompt}, recording_acknowledged}}` | The prompt branch carries no secret [C1/session-create-device-login-202]. | As session-open step 1: 401; 422 by shape (a `prompt` login on `reuse`, or beside `credential_ref`), a `user` past its bound. A core older than Release B answers 422: its `SessionLoginAuth` is closed. |
| 4 | — | CO → CO | — | The create is checked as session-open's create is: the principal sees the target and holds `session.create`. No join right is required: the creator owns the session and may always attach and type. A prompt login resolves no stored credential. | 404; 403 `forbidden` (no `session.create`); 422 `invalid_request` (not ssh) [C1/session-create-device-login-not-ssh-422]; 409 `login_recording_not_acknowledged` [C1/session-create-device-login-unacknowledged-409]; 403 `device_not_trusted`. |
| 5 | — | CO → CO | — | A principal may have at most a configured number of device logins in progress; a device login holds its place from its 202 until it ends, and two creates at once never both take the last place. | 429 `rate_limited`, fixed text "too many device logins in progress; finish or cancel one". |
| 6 | — | CO → CO | — | Device logins need a broker that supports them; when none does, nothing is placed. | 503 `worker_unavailable`, fixed text "no worker at proto_version 0.7 or later: the workers predate device logins". |
| 7 | SF-CO | CO → SF | 202 `DeviceLoginPending {device_login_id, ticket, expires_in}` | The core holds the device login in memory only: principal, the TSB login's token, target, user, the creator's term and size, the knob's value as read at start, the user name's receipt stamp. The ticket is one-time, bound to (principal, device login, TSB login), and lives `expires_in` seconds, the ticket lifetime (1 to 60). Nothing is listed, placed, dialled, recorded or audited [C1/session-create-device-login-202]. | An unattached device login ends when its ticket's lifetime does, and gives its place back [C2/device-login-unattached-expires]. |
| 8 | SF-CO | SF → CO | `GET /ws/attach`, first frame `device_login_attach {t, v: 1, ticket, device_login_id}` | The checks run in `x-attach-order`'s manner: not a valid first frame, or none in time, 4000; ticket unknown, expired or spent, 4001 (burned on first presentation) [C2/device-login-ticket-once]; a ticket of the other kind or for another device login, 4003 [C2/device-login-ticket-kinds]; the principal no longer sees the target, or no longer holds `session.create` (a policy reload since the 202), 4003 [C2/device-login-permission-lost]; the device login already ended, 4016; the TSB login ended by a revocation, 4015, or by an account act, 4017. On accept **a reader runs on the socket from that moment** for its whole life, so the heartbeat's pongs are read while the person reads a banner or fetches a code, and the heartbeat is armed at once. The socket is tracked under the TSB login as an attached client is (→ login). | As listed. A refusal ends the device login; nothing was placed or dialled. |
| 9 | — | CO → CO | — | The broker finds capacity for the login. | Placement fails, or `worker_created` says below 0.7: `device_login_result {outcome: worker_unavailable}`, close 4016. |
| 10 | SF-CO | CO → SF | `hostkey_ask {event, conn_id, kind: first_use, fingerprint}` → `device_login_hostkey {t, v, kind, fingerprint}` | The pane shows the fingerprint in TSB's own words and asks Accept or Refuse. `kind` has one value at this release; the changed-key acceptance of a later release adds a value, not a message. A surface that meets a `kind` it does not know MUST send `device_login_cancel`, say it is too old for this device login, and never offer Accept for it (conventions V5) [C2/device-login-hostkey-first-use]. | The bound runs (step 14). |
| 11 | SF-CO | SF → CO | `device_login_hostkey_answer {t, v, accept}` → audit → `hostkey_answer {cmd, accept}` | Accept: the core MUST write `target.hostkey_accepted` (user = the principal, target, fingerprint, `conn_id`; no session yet), then relay; the worker records the key under its flock, shared, one per device. Refuse: the core MUST write `target.hostkey_refused`, then relay; the worker records nothing [owed]. **The audit line records the operator's decision.** It is written before the relay. Whether the key ends up recorded is the worker's: a different key recorded meanwhile ends the login `hostkey_changed`, and the accepted line stays as the record of what the operator decided. **When the core cannot write `target.hostkey_accepted`**, the acceptance MUST be refused and the login goes no further: the core sends the worker `disconnect`, never `hostkey_answer {accept: false}`, because the operator accepted and the failure is TSB's own; the pane is told `device_login_result` `outcome: connect_failed` and the socket closes 4016; the core logs the audit failure and writes no `target.hostkey_refused`, since nobody refused; and the worker records no key [C2/device-login-hostkey-audit-unwritable]. A refusal whose audit line cannot be written is logged and the refusal goes on: a refusal records nothing, and the ruling changed only the acceptance. | Refused: `error hostkey_refused` → `hostkey_refused`, 4016 [owed]. A different key recorded meanwhile: `error hostkey_changed` → `hostkey_changed`, 4016. An answer with no ask outstanding: `request_refused {request: device_login_hostkey_answer, reason: not_pending}`, and nothing crosses C3 [C2/device-login-answer-refused]. |
| 12 | SF-CO | CO → SF | `auth_prompt` → `device_login_prompt` | One frame per round, relayed unread: the core checks only kinds, counts and lengths. A banner carries `text` only; a password request carries `attempt` and `prompt_id` and no device text, so the pane shows its own `Password:` outside the "device login" frame; a keyboard-interactive round carries `attempt`, `name`, `instruction`, `prompts` and `prompt_id` exactly when `prompts` is not empty. A surface that meets a `method` it does not know MUST send `device_login_cancel` and say it is too old for this device login (conventions V5) [C2/device-login-relay]. | Past 32 rounds, or past 64 KiB of device text and answers together in this login: the core sends `disconnect` → `too_long`, 4016. A method the core does not know, or an event out of turn: `disconnect` → `connect_failed`, 4016. |
| 13 | SF-CO | SF → CO | `device_login_answer {t, v, prompt_id, answers}` → `auth_answer {cmd, prompt_id, answers}` | The core relays only an answer that names the outstanding `prompt_id`, has one string per prompt (one for `password`) and holds no string past 1024 bytes of UTF-8. An empty string is an answer: a keyboard-interactive "press Enter" prompt takes one. With the knob on and consent given, the core holds a copy for the recording (step 15). The answers cross C2 and C3 only. | Another `prompt_id`, or none outstanding: `request_refused {request: device_login_answer, reason: not_pending}`. A wrong count or an over-long answer: `request_refused {…, reason: invalid}`. Either way the prompt stays outstanding and nothing crosses C3 [C2/device-login-answer-refused]. |
| 14 | — | CO → CO | — | The connect ends in exactly one answer, and every round that came before it has reached the pane first. When the device accepts the login, the device login has not yet succeeded: the core then checks again that the principal may still see the target and create a session, then opens the session, and a cancel read in time or a permission lost meanwhile still stops it. Every other answer ends the device login with one result, followed by close 4016: `refused` when the device has no method left, `timeout` when the login's time bound passes, `password_change_requested` when the device asks for a new password, `hostkey_changed` or `hostkey_refused` for the host key, `worker_unavailable` when the part of the broker serving the login is lost, and `connect_failed` for any other failure. | `refused` → `refused`; `login_timeout` → `timeout`; `password_change_requested` → `password_change_requested`; `error hostkey_changed` → `hostkey_changed`; `error hostkey_refused` → `hostkey_refused`; any other `error`, `bad_request` included → `connect_failed` [owed]; a control-socket EOF → `worker_unavailable` (no re-dial during a device login); the core's own wait expired → it sends `disconnect`, `timeout`. Each is followed by close 4016. |
| 15 | — | CO → CO | — | On success the core opens the session; a cancel read in time withdraws it. | A permission lost meanwhile: `disconnect`, `forbidden`, 4016, nothing audited. A cancel read in time: see "How a device login ends". The open fails: the core sends `disconnect`, `connect_failed`, 4016. |
| 16 | SF-CO | CO → SF | `device_login_result {t, v, outcome: connected}`, then `attached` … | The device login ends and gives its cap place back. The same socket continues in `x-attach-order` from `attached`: `prefix`, the dump, `clients`, the wiggle, live output, with `may_control` as `attach` computes it, and `session.join` audited. The surface shows the session's recording warning before any input (session-attach CR6). If the socket is gone, nothing is sent and the session lives on detached, owned and listed, as a 201 nobody read does [C2/device-login-after-connected]. | — |
| 17 | — | SF → SF | Remember | The surface's own, after `connected`: Security considerations. | — |

## Reusing a prompted connection

A connection a device login opened may carry another session for the principal that opened it. Two ways reach it, both on a
`reuse` create with no login, and both decided at the head of session-open step 5, before that step's vault refusal, its
check that a credential resolves and its candidates: the core resolves no stored credential for it, touches no vault, and opens the session on it.

- **By `connection_id`.** The principal names it. No refusal of session-open step 5 answers it, so a target no stored credential resolves
  for, a choice among several, or a mapping to a missing entry does not make it a 409.
- **Offered back.** The create names no connection and carries no `credential_ref`. The core gathers the principal's own
  prompted connections to the target, still up, and when there is at least one, no refusal of session-open step 5 answers either. The
  candidates are those connections and the connections opened with every stored credential that resolves for the principal
  and target, or none of those when none resolves; one candidate is reused, several answer 409
  `connection_choice_required` listing them in `connection_ids`. A caller who wants a new connection asks for `new` and
  meets the credential choice then. With no prompted connection, session-open step 5 runs as
  it does for any request.

A prompted connection is offered only to the principal who opened it, and is no candidate beside a `credential_ref`: a
`reuse` naming it together with `credential_ref` is 422, since no stored credential opened it, judged before any 409. It
lingers like any connection (`connection_linger`). A connection opened with a supplied login stays never reusable
[C1/reuse-prompted-connection-by-id; C1/reuse-prompted-connection-offered-to-its-principal].

- **After a core restart.** A restart restores a connection's owner from its sessions' records only. A lingering prompted
  connection with no session left comes back with no owner: it is reusable by nobody and lingers out its
  `connection_linger`. One that still carries a session comes back with that session's owner and stays reusable by them
  alone [owed].

## What crosses for one round

An `auth_prompt` (C3) and its `device_login_prompt` (C2, the same fields without `conn_id`) is one of three methods:

- **`banner`**: the `SSH_MSG_USERAUTH_BANNER` text of RFC 4252, section 5.4. Display-only: no `prompt_id`, no `attempt`, no answer.
- **`keyboard-interactive`**: `{attempt, name, instruction, prompts: [{text, echo}], prompt_id}`. `prompt_id` is present
  exactly when `prompts` is not empty. A round with no prompts is display-only: the worker answers it itself.
- **`password`**: `{attempt, prompt_id}`. A password request carries no device text, so the pane shows its own `Password:`
  outside the "device login" frame.

`prompt_id` is the worker's per-connection integer, relayed as it is (common `login_prompt_id`). Bounds, in characters:
banner 16384, `name` 1024, `instruction` 4096, a prompt's text 1024, 0 to 16 prompts a round; past one the worker ends
the login `error not_supported` → `connect_failed`. Device text that is not UTF-8 ends the login inside asyncssh, and the
worker answers an `error` with no code: nothing is relayed.

**The attempt number** (common `login_attempt`). It starts at 1. The worker raises it by one
only when the device refuses (`SSH_MSG_USERAUTH_FAILURE`, partial success false) a request in which the worker gave an
answer: a password, or a keyboard-interactive response to a round with prompts. A partial success leaves it as it is, and
so does a failure of a request with no answer (the opening `none`, a round with no prompts). Three readers rely on it:
the pane says "The device refused the answer." only before a prompt whose attempt is higher than the last one answered;
`target.auth_failed` `attempts` counts every answered attempt; `session.connect` `refused_attempts` counts the answered
attempts below the last. A two-factor login (a password, then a code) is therefore one attempt, and its success records no
refusal. `tsbc`'s control-sequence check grades the part a capture shows: the number starts at 1, never goes down, rises
by one at most, and only after an answer was relayed [owed].

## The ordered queue

The worker's lines arrive on one control socket and are read one at a time. A provider (the core) MUST keep that order up
to the person:

- **Every event reaches the device login in arrival order, the terminal answer included,** and a round before it MUST be
  relayed to the pane, and held for the recording, before the core acts on the terminal answer
  [C2/device-login-order; owed].

**Who may answer.** Only the principal that made the create, on the one socket that redeemed the device login's one-time
ticket. There is no control token before a session exists, and no other client can see a device login: it is not a
session, it is not listed, and its ticket was handed to its creator alone. Before `attached` the core ignores every other
client frame on that socket. A `device_login_*` frame after the device login's end, or after `device_login_result
{connected}`, is ignored, as an unknown `t` is.

**The two cancel points.** A `device_login_cancel` is honoured when the device login takes `connected` and once more inside
`open`, just before the durable record: `open` then withdraws the session the way it withdraws a failed one, leaving
nothing. After that the session exists and the cancel is too late, as one that crosses the result would be. A lost socket
never withdraws: the session lives on detached [C2/device-login-after-connected; owed].

## Bounds

| Bound | Value |
|---|---|
| Unattached, from the 202 to `device_login_attach` | the ticket lifetime, `expires_in` (1 to 60 seconds) |
| Device logins in progress per principal | `worker.device_logins_max`, 1 to 64; checked and registered atomically, released once at every end |
| One device login, held or not | 32 rounds (every `auth_prompt` counts), and 64 KiB of the device's text and the answers together, in bytes of UTF-8; past either, `too_long` |
| One answer | 0 to 1024 bytes of UTF-8 |

## How a device login ends

Every row runs the device login's one end function. That function gives the cap's place back once, drops anything held for
the recording and voids the ticket if it is unredeemed. Except for the device-revocation and account-act rows, it
sends `device_login_result` when the socket is still there, then closes 4016 `device_login_ended` (no session exists, so a client MUST NOT reattach, and it may start a new device login:
conventions V3). The worker's connection is ended by `disconnect`, by its own bound, or by the rule that a prompt-mode
connect never outlives its control peer. **The core never waits for the worker's `connection_lost`**: the
result and the close go at once. A `connection_lost` or a control-socket end that comes later only removes the connection.
A `connected` that arrives after the core sent `disconnect` is dropped as an abandoned connection's is, with no record, no
pinger and no second `disconnect`.

| Cause | Core | Result, close | Audit |
|---|---|---|---|
| The pane sends `device_login_cancel`, or closes its socket, before the core acts on `connected` | `disconnect` | `cancelled`, 4016 | `target.auth_failed` when `attempts` ≥ 1 |
| The pane sends `device_login_cancel` after the core took `connected`, and the core reads it before `open`'s last check | `open` withdraws the session, leaving nothing; `disconnect` | `cancelled`, 4016 | none: the device accepted, and no session exists |
| A `device_login_cancel` read after `open`'s last check | ignored, as a frame after the result | the session opens: `connected`, then the attach | as for any session |
| The pane's socket closes after the core took `connected` | nothing: the open goes on | no result (the socket is gone); the session lives on detached, owned and listed | as for any session |
| A policy reload removes the principal's view of the target or `session.create` | before the attach: nothing to end; at `connected`: `disconnect` | 4003 at `device_login_attach`; `forbidden`, 4016 at `connected` | none |
| The TSB login logs out or expires | `disconnect` | `cancelled`, 4016 | `target.auth_failed` when `attempts` ≥ 1 |
| The TSB login is ended by a device revocation (→ login) | `disconnect` | close 4015, no result | as above |
| The TSB login is ended by an account act (login step 14) [C2/account-device-login-ended-close-4017] | `disconnect` | close 4017, no result | as above |
| A missed WebSocket pong (`ws_heartbeat`, armed at step 8) | `disconnect` | close 4016 | as above |
| The core's own wait expired; `too_long`; an unknown value or an event out of turn | `disconnect` | `timeout`, `too_long` or `connect_failed`; 4016 | as above |
| The core stops | closes its control sockets; the 0.7 worker drops the connection | `cancelled`, 4016 | as above, written before the stop |
| The core restarts unannounced | — (the device login lived in memory) | the socket is gone | none: nothing was left to write |
| The worker dies (control-socket EOF) | — | `worker_unavailable`, 4016 | as above |
| The ticket's lifetime ends with no `device_login_attach` | nothing (nothing was placed) | no socket, nothing sent | none |

A socket close and a `connected` that cross are both possible orders; the rule is which one the device login takes first.
The same holds for a cancel [C2/device-login-cancel; owed].

## Refusals and who is told

| What | Who is told | How |
|---|---|---|
| a refused create (steps 3 to 6) | the creating surface | the status of step 3 to 6; no audit event, as no refused create is audited |
| a bad first frame, a bad ticket, a lost permission at the attach (step 8) | the socket | close 4000, 4001, 4003; 4016 if it already ended; 4015 if the TSB login was revoked; 4017 if an account act ended it; nothing sent first |
| an answer the core will not relay (step 13) | the creator's socket | `request_refused` `not_pending` or `invalid`; the prompt stays outstanding |
| a refused or changed host key | the pane, the audit | `device_login_result` `hostkey_refused` or `hostkey_changed`; `target.hostkey_refused` for a refusal |
| a refused login, or a bound that passed (step 14) | the pane, the audit | `device_login_result` `refused`, `timeout` or `password_change_requested`; `target.auth_failed` with `attempts` when an answer was given |
| any other failure of the connect | the pane | `connect_failed`; the worker's `reason` is for the log and is never shown or parsed |

## Security considerations

- **Answers cross only C2 `device_login_answer` and C3 `auth_answer`.** Never a data socket, the ring, the VT grid, a log,
  a manifest, the spool, or a recording unless `recording.login_input` is on and consent was given (V10; session-open
  Security considerations). `answers` is a credential-named key: a collection holds only the synthetic constant for each
  string, and `tsbc`'s self-check refuses any other (`answers` in `CREDENTIAL_KEYS`, read as "each string of the list").
  The core's payload for the recording is held only while the knob is on, and dropped at the end function.
- **Device text is plain text** in a frame marked "device login". A surface never renders it as markup, and never lets it
  stand in TSB's own chrome: TSB's own questions (`login as:`, the password method's `Password:`, the host-key question,
  Remember) sit outside that frame. TSB's own `login as:` and `Password:` are recorded as sidecar code 8, and only while
  `recording.enabled` and `recording.login_input` are both on and the create acknowledged the recording; the device's text
  is code 6 and the answers code 7 under the same conditions. The host-key question and its answer, and the Remember
  control, are never recorded (the host-key decision is audited). A password request carries no device text for that reason.
- **Who may answer:** the creator, on the one socket that redeemed the ticket (steps 7, 8). The ticket is one-time, bound to
  (principal, device login, TSB login), never in a URL, and of its own kind: a session ticket does not open a device login.
- **The probe sends no user name** and no authentication request, so the device sees no login name until the operator has
  accepted its key, and the key the operator accepts is the key of the address the real connect dials.
- **Remember** is the user's own separate store of a login into their personal vault, through C7 `POST /vault/credentials`: the create, the device login and the core store nothing of a login (V10). It is offered by the surface only on a
  `password` round, never on a keyboard-interactive answer, because a one-time code is never stored; it is not part of this
  protocol's wire.
- **The password method's change request** ends the login `password_change_requested` (C3 `auth_failed.code`), while a PAM
  password change asked through keyboard-interactive rounds is relayed and done in the pane.
- **Nothing here matches a prompt in the byte stream** (V13): the worker relays SSH's own authentication
  messages, never the bytes of a session.

## Open items

3\. **Ruled (2026-11-01 15:00, a DEFAULT, veto by line): a host-key acceptance whose audit line cannot be written.** The core sends
   the worker `disconnect`, never `hostkey_answer {accept: false}`; the pane is told `connect_failed` and the socket closes
   4016; the core logs the failure and writes no `target.hostkey_refused`; the worker records no key (step 11).

4\. **Whether a supplied-login connection becomes reusable by id, as a prompted one is,** is open (session-open's open
   item); at this release it stays never reusable.

5\. **The changed-key acceptance** (`target.hostkey.clear`; a later `kind`) and a rate limiter on refused logins are later
   items; the messages are shaped so that they add a value, not a message.
