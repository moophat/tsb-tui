# session-open — open a shell session on a target

| | |
|---|---|
| **ID** | session-open |
| **Purpose** | Open a shell session on a target: check the target and the credential, take a connection (reuse one or make a new one), open the shell, and offer the session northbound only once it is live. |
| **Status** | built (E0–E1); grows E2, E3 (telnet), and E4 with the credential choice, from the vault release; serial with a later release; a login supplied at create (Release A of login-at-connect); a device login, `login.auth.kind` prompt (Release B; device-login) |
| **Seams** | C1 |
| **Schemas** (contract-v0.3) | OpenAPI `POST /sessions` (`createSession`), `#/components/schemas/SessionCreateRequest`, `#/components/schemas/SessionLogin`, `#/components/schemas/SessionLoginAuth`, `#/components/schemas/SessionCreateResponse`, `#/components/schemas/Me` (`GET /auth/me`), `#/components/schemas/HostKey`, `#/components/schemas/SessionRecord`, `#/components/responses/Unauthenticated`, `#/components/responses/InvalidRequest`; `error.schema.json` (`#/properties/error/properties/connection_ids`, `x-codes`); `session-record.schema.json` (`recording`); from the vault release `SessionCreateRequest` `credential_ref`, `credential_layer`, `error.schema.json` `candidates`, `common.schema.json#/$defs/credential_ref`, `#/$defs/credential_layer`, error `x-codes` `org_credential_locked`; `common.schema.json#/$defs/id`, `#/$defs/term`, `#/$defs/cols`, `#/$defs/rows`, `#/$defs/fingerprint`, `#/$defs/session_type` |

**Words used here.**

- **Connection.** One authenticated transport to one target, inside one worker process, which holds N of them. A telnet connection is one TCP connection with no authentication of its own (RFC 854): its one
  login is typed by the operator in its one session. **Session.** One channel opened on a connection: what is recorded, attached to and ended. Here it is always a `shell`: a `session` channel with `pty-req` and `shell` (common `session_type`).
- **Candidate.** A connection `connection: reuse` may take: this principal's own, to this target, with the same
  credential, transport up, with or without a session on it (`SessionCreateRequest`).
- **Lingering connection.** A connection with no session left, kept up for `connection_linger` so that a quick
  reopen reuses the login.
- **Host key, fingerprint.** The key an SSH server proves itself with, and its digest in OpenSSH `SHA256:` form
  (common `fingerprint`). **First use:** the first time the worker meets a target's key. On a connect that is not in
  prompt mode it accepts, warns and records it; in prompt mode the worker asks first (`hostkey_ask`) and records the key
  only when the operator accepts (device-login). A different key later is refused (`HostKey`; `hostkey`).
- **Supplied login.** A username and password for one new connection, carried in `SessionCreateRequest.login` and used
  only to authenticate that connection. The create stores nothing of it (V10; a user who keeps a login saves it into their own vault by a separate store request of their own, C7, which is the vault's), and it is the operator's explicit choice of credential
  (conventions V14). **Stored credential:** the one the core resolves for the principal and target
  (step 5): from the vault release a vault entry, named by its reference and its layer (`personal` through the
  principal's Layer 2a mapping, `org` through a grant). A request with a login resolves none.
- **Device login (prompt mode).** A login whose `auth.kind` is `prompt`: the create carries only the account, answers 202 and opens
  nothing; the device's own SSH login questions are answered in the pane before any session exists (device-login). It is
  not a supplied login: no secret is on the request. **Prompted connection:** one a device login opened; its record
  keeps `credential_ref` `supplied` and carries `login: prompted`, and its principal may reuse it by naming its
  `connection_id`, or by a reuse that names none, as one of its candidates (steps 5 and 6).
- **Escrow.** The control token held by the core while no attached client may hold it.

## Steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | SF-CO | SF → CO | HTTPS | `POST /sessions`, body `SessionCreateRequest` | any principal holding the login cookie | none yet. The `new` branch may carry `login` (`SessionLogin`): the target account's username and its password (or, in prompt mode, nothing yet) for this one connection, supplied by the caller, and optionally `recording_acknowledged` (a boolean, absent means false): the operator's consent that the login be recorded (step 4). The `reuse` branch is closed, so a `login` on a reuse is a body that is not `SessionCreateRequest`. From Release B a `login` whose `auth.kind` is `prompt` carries no password: it is a device login, which after steps 2, 3 and 4 goes to device-login (steps 3 to 8) and is answered 202 with `DeviceLoginPending`, and opens no session, connection or recording until the pane has answered the device's questions [C1/session-create-device-login-202]. | No valid cookie: the core MUST answer 401 `unauthenticated` and open nothing [C1/session-create-unauthenticated-401]. A body that is not `SessionCreateRequest`: 422 `invalid_request`. `connection` is required, so no surface leaves the reuse-or-new choice to a broker default; the core MUST refuse a request without it [C1/session-create-missing-connection-422]. Other schema failures (a size out of range, `connection_id` with `new`) are owed. A `login` on `connection: reuse`: 422 `invalid_request`, by shape, and no connection is asked about [C1/session-create-login-on-reuse-422]. A `login.auth.password` past 1024 bytes of UTF-8 (the schema's `maxLength` counts characters, so the byte bound is the core's): 422 `invalid_request` [owed]. A `login.recording_acknowledged` that is not a boolean: 422, by shape (`SessionLogin`). Every message here is fixed text that echoes no value of the request (V4) [C1/session-create-login-never-echoed]. | the caller |
| 2 | — | CO → CO | — | — | the core | The core looks the target up among the targets this principal may see and checks `session.create` against the caller's target filters; an absent target and one the principal may not see are answered alike. | No such target, or one the principal may not see: 404 `target_not_found`. The core MUST answer both alike, so the gate never confirms that a target exists [C1/session-create-unknown-target-404; owed]. Visible without `session.create`, or own target outside the caller's normal session filters: 403 `forbidden` [owed]. | the caller |
| 3 | — | CO → CO | — | — | the core | A `login` is accepted only for an ssh target, and is refused before anything is opened. | 422 `invalid_request`, fixed text, with no worker asked for anything [C1/session-create-login-not-ssh-422; owed]. | the caller |
| 4 | — | CO → CO | — | — | the core | While `GET /auth/me` says `recording.login_input` is true, a create with a `login` whose `recording_acknowledged` is not true is refused before anything is opened or recorded; while it is false, the create is accepted whether the field is set or not. | 409 `login_recording_not_acknowledged`, fixed text that echoes no value of the request (V4); the surface re-reads `GET /auth/me`, warns the operator that the login will be recorded and repeats the request with `recording_acknowledged` true [C1/session-create-login-unacknowledged-409; owed]. | the caller |
| 5 | — | CO → CO | — | — | the core | For a new connection without a `login`, the core resolves the principal's stored credential for the target; it never picks between two. A reuse of the caller's own prompted connection resolves none. For `new`, the stored credential's unlock and the revocation switch are checked here; a `reuse` meets them only when it finds no candidate and opens a new connection, and step 6 checks them then. | A stored-credential resolution fault other than a missing personal mapping (such as a corrupt grant scan, selector or org record), for a `new` connection or a reuse: 500 `internal_error`, fixed text with no host detail (V4, V11) [C1/reuse-prompted-connection-resolution-fault; C1/reuse-named-connection-verification-fault]. None resolves: 409 `no_resolving_credential`, never 403 [C1/no-resolving-credential-409]. Two or more and no choice, except an eligible connection named as above: the core MUST NOT pick one and answers 409 `credential_choice_required` with `candidates`, each a reference and its layer, never a kind, label, login name or secret [C1/credential-choice-required-candidates-409; C1/credential-choice-required-409]. A choice that is not a candidate: 422 `invalid_request`; a choice on a request that also carries `login`: 422 by shape, since the two are exclusive: each is the operator's choice of credential [C1/credential-choice-with-login-422]. This login's unlock missing for a personal credential: 409 `vault_locked`, never 401 or 403 [C1/session-create-vault-locked-409; C7/vault-locked-other-login]. No login of the storing administrator holding an unlock for a `user_unlocked` org credential: 409 `org_credential_locked`, fixed text and no field, never `vault_locked`, since the caller's passphrase cannot help [C1/session-create-org-credential-locked-409]. The revocation switch: 403 `device_not_trusted` [C7/revoke-switch-next-connection]. When the revocation switch refuses this login and the selected credential also needs an unlock that is not held, 403 `device_not_trusted` answers, not `vault_locked` or `org_credential_locked`: a revoked device is never invited to enter a passphrase that cannot help it, and a missing unlock alone is still never 401 or 403 [owed]. `vault_locked` and `org_credential_locked` are alternatives, by the selected credential's kind, and never apply together. For resolution for a new connection, a Layer 2a mapping whose reference is not in the principal's index (a `profiles.yaml` edited or restored by hand): 409 `mapped_credential_missing`, carrying the reference as `credential_ref`, never a silent skip, whatever else resolves [C1/session-create-mapped-credential-missing-409]. A named reuse of an eligible listed connection bypasses an unrelated broken mapping; if the connection was opened with the missing mapped credential itself, the retry is refused with `mapped_credential_missing` [C1/reuse-listed-connection-unrelated-missing-mapping; C1/reuse-connection-own-missing-mapping]. If a separate resolution fault prevents verification of the named connection's own credential while an unrelated personal mapping is missing, the fault answers 500 `internal_error`, never `mapped_credential_missing` [C1/reuse-named-connection-verification-fault]. | the caller |
| 6 | — | CO → CO | — | — | the core | `new` always opens a new connection, with its own `connection_id`. `reuse` takes one of the principal's own candidate connections to the target, never another principal's and never one opened with a supplied login: the one named by `connection_id`; with no `connection_id`, the only candidate, or, when there is none, a new connection with its own `connection_id`, opened as `new` opens one: it needs capacity in the broker; on an ssh target it is authenticated by the target with the stored credential the create resolves, and needs that credential's unlock as `new` does; a telnet connection opens with no login sent by the broker, and the operator types any target login inside the session. A reuse that finds no candidate is refused before any worker is asked, as step 5 refuses a `new`: when, under the revocation switch, this login is tied to a revoked device, or else when that credential's unlock is not held. A `reuse` naming an eligible connection by `connection_id`, without a credential choice, selects it before any credential ambiguity refusal, provided its stored credential still resolves for the principal and target; otherwise the existing refusal applies. A connection the principal's own device login opened is a candidate on a `reuse` without `credential_ref`, and may be named by `connection_id`; a `credential_ref` narrows the candidates to the connections opened with that credential. A telnet connection carries one session: once that session has ended, a reuse of the connection is answered 502 `target_connect_failed` until the connection has closed. | `connection_id` that is not a candidate, and not a prompted connection of this principal: 422 `invalid_request` [C1/session-create-reuse-ambiguous-409; owed]. Two or more candidates and no `connection_id`: the core MUST NOT pick and answers 409 `connection_choice_required`. `connection_ids` MUST list the principal's own candidates, a prompted connection among them, and no other principal's, and none opened with a supplied login [C1/session-create-reuse-ambiguous-409; C1/reuse-409-lists-candidates]. A `reuse` that finds no candidate is refused as a new connection, in step 5's terms and precedence: the revocation switch, 403 `device_not_trusted` [owed], which answers before either unlock code; otherwise, by the selected credential's kind, this login's unlock missing for a personal credential, 409 `vault_locked` [owed], or no login of the storing administrator holding an unlock for a `user_unlocked` org credential, 409 `org_credential_locked` [owed]. | the caller |
| 7 | — | CO → CO | — | — | the core | Every new connection needs capacity in the broker, whether the create asked for `new` or a `reuse` found no candidate and opens one; only a reuse that takes an existing connection needs none. | Every failure to get a worker: 503 `worker_unavailable`. | the caller |
| 8 | — | CO → CO | — | — | the core | The target authenticates the connection; a changed host key or a refused credential opens nothing. | `hostkey_changed`: the worker MUST refuse a changed key and send no `connected` after it [owed]; the error names both fingerprints, the recorded and the presented, in its `message`, free text for the log (that fixture's description and capture; `error` has no fingerprint field); the core answers 409 `hostkey_changed` [owed]. `auth_failed`: the worker MUST report the target's refusal and establish no connection [owed]; the core answers 502 `target_auth_failed` [owed]. When the refused credential was a supplied login, or a device login with an answered attempt, the core MUST also write the audit event `target.auth_failed`, and retries nothing: the device counts wrong passwords, and the caller may try again with a new create. After either, nothing more crosses that socket (tsbc control-sequence rule "order") [owed]. An unreachable target is 502 `target_connect_failed`, "The target could not be reached, or the connection failed before a session opened" (error `x-codes`), but no event reports it (Open items). | the caller |
| 9 | SF-CO | CO → SF | HTTPS | 201 `SessionCreateResponse` | the core | The core MUST NOT offer the session northbound (the 201, and so any attach) before the session's first handshake reached `live`, so a client's first keystrokes are never refused as replaying (`live`; `createSession`) [owed]. The record MUST be `detached`, Tier 1, `shell`, owned by the creator, with `control_holder` null and `recording` present, and closed [C1/session-create-new; C1/session-record-shape-v0.3]. `recording` follows the policy's `recording.enabled` [owed]. `hostkey` MUST be present exactly when this request's connection accepted a key on first use, and absent on a reuse or a known key [C1/session-create-hostkey-first-use]. | — | the caller only. Nobody else is pushed anything; others find the session through session-list. |
| 10 | — | SF → SF | — | — | the surface | The recording warning before it attaches or sends input is session-attach's (→ session-attach rule CR1). When `hostkey` is present the surface MUST show the fingerprint and require the operator's acknowledgement before it attaches (`HostKey`; contract `README.md` "Client") [owed]. It then attaches through session-attach. **Before it sends a login** the surface MUST warn the operator when `GET /auth/me` says `recording.login_input` is true, that the login will be recorded; the words are the surface's own, and the contract fixes no text or code for them [owed]. The core MUST send `recording.login_input` on `GET /auth/me` as the effective value: true only while `recording.enabled` and `recording.login_input` are both on, so a surface never warns of a recording nobody writes [owed]. The surface sets `login.recording_acknowledged` true when the operator has seen the warning; it MAY set it always. On 409 `login_recording_not_acknowledged` (the value changed between its read and its create, or it never read it) the surface re-reads `GET /auth/me`, warns, and repeats the request with the field set [owed]. | The operator declines the host key: the session is already live, and what the surface does is unspecified. | the operator |

## Refusals and who is told

- **The choices the broker presents.** Two or more credentials, or two or more candidate connections, are answered
  409 and never picked (conventions V14). After `connection_choice_required` a surface MUST let the
  operator pick one of `connection_ids` and repeat the request with `connection_id` (error `connection_ids`)
  [owed]. A surface MUST NOT describe reuse or a new connection as isolation: both land in a worker that holds N
  connections and die with it [owed].
- **Telnet and serial targets**: telnet connects from this release; its create sends no credential. Serial is
  answered 502 `target_connect_failed` until a later release connects it [C1/session-create-serial-502; owed]. A create on a telnet target
  with no supervisor at `proto_version` 0.5 or later is 503 `worker_unavailable`, and no worker is asked for
  [C1/session-create-needs-v0.5-503; owed].
- **The credential (from the vault release).** `credential_choice_required` carries its candidates; a choice that is
  not a candidate, or one made beside a `login`, is 422; a new connection whose personal credential needs an unlock this
  login does not hold is 409 `vault_locked`, and the surface unlocks (→ vault-unlock) and repeats the create; a new
  connection whose `user_unlocked` org credential's storing administrator holds no unlock on any login is 409
  `org_credential_locked`, and the surface says that the administrator must unlock and never asks for the operator's
  passphrase, which cannot help; under the
  revocation switch a login tied to a revoked device is 403 `device_not_trusted`, which answers before either unlock code, so a
  revoked device is never asked to unlock; a Layer 2a mapping to a reference the vault no longer holds is 409 `mapped_credential_missing`, naming it (steps 5, 6). Each is decided before any
  worker is asked, so a refused create leaves nothing behind.
- **A supplied login.** A `login` on `reuse` and on a target that is not `ssh` are 422 `invalid_request`; one the
  target refuses is 502 `target_auth_failed`; none of them echoes a value of the request, and no refusal of a request
  with a login is 409 `no_resolving_credential` or `credential_choice_required` (steps 1, 3, 5, 8). A login that
  would be recorded and does not set `recording_acknowledged` is 409 `login_recording_not_acknowledged`: nothing was
  sent to a worker or recorded, and the surface warns and repeats the request with the field set (steps 4, 10).
- **A device login (Release B).** A prompt-mode create is refused 403 `forbidden` when the principal lacks `session.create` on the visible
  target; its creator needs no join right (device-login step 4). It is refused 429 `rate_limited` past `worker.device_logins_max`, and 503 `worker_unavailable` when no worker
  at `proto_version` 0.7 or later can be placed, each before anything is placed; an unacknowledged recording is 409 as
  for any login; none echoes a value of the request (device-login steps 3 to 6).
- **An unknown code.** A consumer handles an error code it does not know by its HTTP status (V4) [owed].
- **Which answer wins** when a visible target fails both `session.create` and credential resolution, 403 or 409, is
  not stated: `createSession` describes each alone (Open items).
- **Who is told.** Only the caller, in every case.
- **No host detail** in any answer: an error `message` names no broker path, pid or connection directory (error
  top; V11).

## Security considerations

- **A device login (Release B).** The create carries no secret. The answers cross only C2 `device_login_answer` and C3
  `auth_answer`, never a data socket, the ring, the VT grid, a log, a manifest or the spool, and are recorded only when
  `recording.login_input` is on and consent was given; the create, the device login and the core store nothing of a
  login (V10). Remember is the user's own separate store into their vault, never the create's. Full text: device-login
  Security considerations.
- **A telnet `connect` carries no credential**: TSB types no vault secret into a stream. What the operator types (a
  telnet login, an enable secret) is session input, recorded verbatim.
- **Host keys.** Accepted on first use, recorded, reported to the creator in the 201 and audited
  (`target.hostkey_accepted`); a changed key is refused with no connection made (`HostKey`; `hostkey`). Only the creator is shown the fingerprint: `hostkey` exists in `SessionCreateResponse` alone, and no record or
  frame carries it, but `device_login_hostkey` (a device login's, in prompt mode, to the creator's device-login socket
  alone); the audit event keeps it. A refusal for a changed key writes no audit event (the vocabulary has
  none), so a possible interception attempt is not on the audit record.
- **The recording warning.** Whether a session is recorded is in the record, with fixed text that no surface can
  soften (session-record `recording`); a surface shows it before attaching or typing (→ session-attach rule CR1). The recording's
  path never reaches a surface: `recording_path` is data of the core's database and of the audit only,
  and the record is closed [C1/session-record-shape].
- **The vault (from the vault release).** The core never returns a decrypted credential; at each establishment it opens
  a personal credential from the principal's set in the core's database with this login's unlock, and a `user_unlocked` org credential
  with its storing administrator's, and drops the plaintext once `connect.auth` is encoded.
  The login name the target receives is the credential's. A credential choice lists references and
  layers only. An establishment is the only time the vault is read.
- **Tenants.** `connection_ids` lists the requesting principal's own connections only
  [C1/reuse-409-lists-candidates]. An invisible target reads as an absent one (step 2).

## Open items

- **A supplied-login connection and reuse by id.** Whether a connection opened with a supplied login becomes reusable by
  `connection_id`, as a prompted one is (step 6), is open; at this release it stays never reusable.
- **The creation clamp, wording only**. The creation size is clamped and the 201 carries the applied size (→ size-control steps 11–13);
  the contract text does not say so yet.
- **Declining a first-use host key**. What the surface does when the operator declines a first-use host key, with the session already live
  (step 10).
- **Also unspecified**:
  - the HTTP answer, and whether the core closes what it opened, when `open_shell` is answered `error`, the
    connection is lost before `channel_opened`, or the handshake does not reach `live`. Error
    `x-codes` gives 502 `target_connect_failed` to "the connection failed before a session opened"; whether "opened"
    means `channel_opened` or `live` is not said. One late case is settled: a `channel_opened` that arrives after the
    core's own wait expired is closed with `close_channel` and, on its `channel_closed`, released, with nothing
    recorded; a late `error` drops the open;
  - 403 or 409 when a principal lacks `session.create` and no credential resolves (step 2–5);
  - whether `GET /sessions` may list a session before its handshake reaches `live` (`live` says "offered
    northbound", naming the 201 and attach only).
- **Reusing a connection opened with a supplied login.** At this release such a connection is never a reuse candidate
  (step 6): every create with a login is a new connection. A later release may let the same principal reuse it by naming
  its `connection_id`, or list every live connection of the principal to the target as candidates, which would change
  step 5's order: today a reuse with no stored credential is refused before candidates are looked at.
- **Known gap.** A target whose host key changes legitimately is refused
  `hostkey_changed`, and no API accepts the new key. An administrator's acceptance of a changed key, and a declined
  first-use key, are one item after E4, each needing a worker message and a C3 change.
