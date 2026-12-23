# Conventions — the rules every TSB protocol obeys

**Status:** normative, 2026-10-07, released with the schemas and fixtures of the same release, under the rules page [`README.md`](README.md).

## V1 — Versioning and additivity

Every seam grows by addition only: a later tag adds a message, a frame type or an optional field, never a new
meaning for an old one. WebSocket text frames carry `v`, 1 at this tag and kept (ws-frames
top). REST has
none but `Ticket.v` (const 1, "so a later token format can be told apart": OpenAPI `Ticket`; `C1/ws-ticket-mint`);
responses are closed (OpenAPI `info`). A field added to a message is optional in its schema; what a newer
sender must send is graded by fixtures, never by `required`.

- **Consumers** MUST ignore a known `t` with an unknown `v` as an unknown `t` (the attach first-frame rule wins:
  4000); with no `prefix` frame, output follows `attached` (ws-frames top; README "Senders and receivers").
- **Graded by** `C2/frame-versioning`, `C1/create-refused-v0.1-workers`, `C2/ws-frames-shape-device-login`. Consumers: owed.

## V2 — Closed shapes; receivers ignore what they do not know

A sender emits exactly the shape its tag defines; a receiver ignores fields, frame types and events it does not know,
so a later tag never breaks an earlier peer (contract `README.md` "Senders and receivers"; ws-frames top). How to
act on an unknown *value* sits with its registry: V1, V3, V4, V5.

- **Consumers** MUST ignore unknown fields, frame types and events, alert-stream event types included.
- **Server-computed frames.** `notice`, `quiet_prompt`, `token`, `input_refused` and `data_path` are computed by the
  core alone; a surface only renders them. None carries a delivered position: there is no client-side ack or resume
  frame (ws-frames top).
- **The target file and import preview definition are open shapes**: the preview carries the target-file shape in a response. It is drift-friendly, so a reader ignores what it does
  not use; it refuses the secret keys the corpus removed [owed].
- the `frontend` blob, a recursively open JSON object that the core stores and serves and never reads.

The envelopes that carry the blob are closed for their senders, and their receivers ignore unknown members.
- **Graded by** `C2/unknown-frame-ignored`. The core ignoring an unknown event, and consumers: owed.

## V3 — Close codes

A **close code** is the number a WebSocket close carries (RFC 6455). The session stream ends only with a code from
one registry, each naming its cause: a `killed` end closes 4010, a `terminated` one 4012; 4013 is
retired vocabulary (`x-close-codes` 4014).

- **Providers**: the core MUST close with the code the registry gives for the cause, and only with a listed code.
  OPEN: the registry has no code for a failure of the core's own, and the built core closes 1011 there (open item 13).
- **Consumers** MUST treat an unknown 4xxx as 4010 and MUST NOT auto-reattach after 4014 (README "Senders and
  receivers"; ws-frames top), nor, from the vault release, after 4015 `device_revoked`: the client's login was ended by
  a revocation of the device it is tied to, and its session lives on (device-trust step 11). An earlier client reads
  4015 as 4010, so it does not reattach either (red-team LOW-11). From Release B, nor after 4016 `device_login_ended`: the device login this
  socket held ended with no session (the `device_login_result` before it says how), so there is nothing to reattach to, and
  a client may start a new device login. An earlier client reads 4016 as 4010.
- **E4b:** the core MUST close an attached client whose login an account act ended with 4017
  `account_login_ended`; the terminal session lives on. A device-login socket gets 4017 with no result frame; no session exists yet, so the session-lives-on clause has nothing to apply to. Consumers MUST NOT auto-reattach; an older consumer reads
  it as 4010 and does not reattach either [C2/account-login-ended-close-4017; C2/account-device-login-ended-close-4017].
- **Registry** `ws-frames.schema.json#/x-close-codes`.
- **Graded by** `C2/attach-first-frame-invalid-close-4000`, `C2/attach-ticket-wrong-session-close-4003`, `C2/session-closed-close-4010`, `C1/session-ended-unexpectedly`, `C1/client-remove-by-owner`, `C7/revoke-default-ends-logins`, `C2/device-login-cancel`. 4012 for `target_closed` and `connection_lost`,
  4004, 4011, consumers: owed.

## V4 — Error codes

A non-2xx JSON response on the REST API carries the error body: its `code` is the contract, with one HTTP status;
its `message` is human text without host detail, V11 (`error.schema.json` top). Local seams keep their own refusal
vocabularies, which no consumer sees.
- **Providers**: the core MUST answer with a registered code at its listed status and MUST NOT invent one; `target_id_taken` is a create’s 409 when any source already holds the id [C1/target-create-id-taken-409]. Only
  `connection_choice_required` carries `connection_ids` (error top). From the vault release: only
  `credential_choice_required` carries `candidates`, only `unlock_failed` carries `attempts_remaining`, only
  `vault_wipe_blocked` carries `credential_refs`, only `mapped_credential_missing` carries `credential_ref`; the vault's codes (`vault_locked`, `vault_not_initialized`,
  `vault_exists`, `vault_not_minted`, `unlock_failed`, `part2_missing`, `challenge_failed`, `credential_exists`,
  `credential_has_grants`, `broker_unlock_unavailable`, `vault_wipe_blocked`, `mapped_credential_missing`, `org_credential_locked` at 409; `device_not_trusted`, `screen_unlock_failed` at 403;
  `device_not_found`, `credential_not_found`, `grant_not_found`, `user_not_found` at 404) are never 401, which a surface
  reads as a lost login. An E3 surface meets them by their status. A local peer MUST refuse from its seam's enum.
  No message on the create path echoes a value of the
  request: every one is fixed text, and a `SessionCreateRequest.login` above all is never in any answer (session-open
  step 1; V10). From Release B no device-login message echoes an answer either, and the two codes it extends keep their
  status: `rate_limited` (429) also answers a prompt-mode create past the principal's device logins in progress, and
  `worker_unavailable` (503) one when no supervisor provides a worker at proto_version 0.7 or later (`error.schema.json`
  `x-codes`; no new code). On C2 `request_refused` gains the reason `invalid` (a device-login answer of the wrong count or
  length), and every refusal leaves the prompt outstanding.
- **Consumers** MUST handle an unknown code by its HTTP status (error top; README "Senders and receivers").
- Only `internal_error`, `inventory_unavailable`, and `import_conflict` may carry `import_progress`; other codes MUST NOT carry it.
- **Registry** `error.schema.json#/x-codes`, `#/$defs/code`; OpenAPI `components.responses`.
- **Graded by** `C1/auth-login-bad-password`, `C1/output-page-401`, `C1/error-codes-vault`, `C1/session-create-login-never-echoed`, `C1/session-create-device-login-limit-429`, `C2/device-login-answer-refused`. Never acting on free text, consumers: owed.

E4b registers 409 `user_exists`, `account_self_disable`, `account_already_enabled`, `account_disabled` and
403 `password_change_failed`. `user_not_found` (404) also covers account mutations. Own-change failures never
answer 401; the existing login limiter answers 429. Account 422 text names a violated rule and never echoes a value.
The core MUST use these answers [C1/account-create-name-exists-409; C1/account-create-disabled-name-exists-409; C1/account-disable-self-409; C1/account-enable-already-enabled-409; C1/account-password-set-disabled-409; C1/account-password-change-wrong-current-403; C1/account-password-change-limited-429; C1/account-name-shape-422; C1/account-name-reserved-422; C1/account-password-empty-422; C1/account-password-utf8-422; C1/account-password-too-long-422; C1/account-password-too-short-422].
Already-disabled disable is a 204 no-op, not an error [C1/account-disable-already-disabled].

The profile release registers 409 `profile_version_stale`, `profile_user_mismatch`, `picture_limit_reached`; 413 `profile_too_large`, `picture_too_large`; 415 `unsupported_media_type`; 404 `picture_not_found`; 500 `profile_unreadable`. `invalid_request` covers malformed envelopes and canonical refusals; fixed text names the rule, never a value. `forbidden` also covers the three profile/picture browser writes. Registry: `error.schema.json#/x-codes`. Fixtures: [profile-settings](profile-settings.md#requirement-to-fixture-table).

## V5 — States and reasons

Every state (where something is) and reason (why it happened) comes from one schema enum; a document names the
`$def`, never the values.

| Registry | Where | A receiver meeting an unknown value |
|---|---|---|
| session state | `common#/$defs/session_state` (`session-record` `oneOf` narrows it) | the session is not attachable (README) |
| session type | `common#/$defs/session_type` | an opaque type, never an error (README) |
| target type | OpenAPI `TargetRecord` `type` | an opaque type, never an error |
| target login hint | OpenAPI `TargetRecord/$defs/login_hint` | suppress the hint; retain the target and normal connect flow, never infer none [C1/target-login-hint-older-core-and-unknown] |
| countdown | `session-record` `ends_by` | show `ends_at` (README) |
| size answer | `ws-frames#/$defs/size` `reason` | `cols`/`rows` are the size in effect (README) |
| alert | `common#/$defs/alert_kind`, `alert_subjects`; OpenAPI `AlertEvent` | TSB's own alert, never host state (README) |
| import format | OpenAPI `TargetImportFormat`; `import-receipt` | refuse unknown request values; do not act on an unknown response format |
| share entry kind | `common#/$defs/share_entry` | refuse a request entry of a kind this release does not know (422); a reader meeting one matches no principal and shows it as text |
| import action | OpenAPI `TargetImportRequest` | refuse an unknown request action |
| import outcome and credential choice, destination and class | OpenAPI `TargetImportResult`, `TargetImportCredentialDisposition`; `import-receipt` `choice` | refuse unknown request values; do not infer success, credential handling, destination or class from unknown response values |
| import issue kind and reason | `import-receipt#/$defs/issue` | display a generic “not carried”; do not infer the kind or reason |
| import row change, credential kind and stored layer | OpenAPI `TargetImportPreview`; `import-receipt` `plan`, `stored_credential` | do not act on an unknown change, credential kind or layer |
| import mapping states | `import-receipt#/$defs/plan_mapping`; OpenAPI `TargetImportMapping` | do not act on or infer a mapping from an unknown state |
| import receipt stage, audit and index progress | `import-receipt` `stage`, `audit`, `index`, `progress` | do not infer completion or act on unknown progress values |
| device login outcome (consumer) | `ws-frames#/$defs/device_login_result` `outcome` | a failed device login (device-login) |
| device login host-key kind (consumer) | `ws-frames#/$defs/device_login_hostkey` `kind` | send `device_login_cancel`, say the surface is too old for this device login, and never offer Accept (device-login) |
| device login prompt method (consumer) | `ws-frames#/$defs/device_login_prompt` `method` | send `device_login_cancel` and say the surface is too old for this device login (device-login) |

- **Providers** MUST send only values their tag lists. **Consumers** MUST apply the last column where it has a rule.
- **Graded by** `C2/ws-frames-shape-v0.3`, `C2/ws-frames-shape-device-login`, `C2/device-login-hostkey-first-use`. Consumers: owed.

## V6 — Common shapes

A shape more than one seam uses is defined once in `common.schema.json` `$defs` and referenced (its top); at this tag
`engine` and `proto_version` are each defined twice (open item 14). `id` and
`username` are path-safe, because they become file names (OpenAPI `SessionId`, `ClientId` use `id`). **`u64`** (seq,
byte counts) exceeds 2^53: a reader MUST decode it as a 64-bit integer (README "Validator subset"). **`timestamp`** is
RFC 3339 UTC with `Z`, which every writer MUST write, never 29 February of a common year; `timestamp_any_zone` only
reads back an older core's C6 clock. `cols`/`rows` are u16 from 1, never 0
(1 to 65535: `common#/$defs/cols`, `rows`); `term`, `fingerprint`, `ticket`
(V10), `duration_ms`, `count` (V7), `proto_version` (V1) and the enums (V5) complete the set.

- Consumers' decoding: owed.

## V7 — Knobs, not defaults

A **knob** is a value of the core's configuration. What varies between deployments is a knob, never an
implementer's judgment. The contract fixes a knob's field and range, never its
value (`common#/$defs/duration_ms`, `count`); a default the corpus names lives
in the configuration, never in a schema. Every session timer takes a per-target override, except:

| Knob | Contract field and range | Where |
|---|---|---|
| ticket lifetime | `Ticket.expires_in`: 1 to 60 s | OpenAPI `Ticket` |

- **Consumers** meet knobs only as effects (`ends_at`, a `size` answer, `expires_in`), never as values to assume. From the
  vault release the caller's resolved lock settings (`Principal.locks`, `Me.locks`) are values the core states, as it
  states `expires_in`: a surface takes its screen-lock time and activity interval from them, never from a local value.
- **Graded by** `C2/size-request-clamped`, `C2/size-pinned`, `C2/attach-ticket-expired-close-4001`, `C1/principal-lock-settings`. One pair
  everywhere: owed.

## V8 — Fixture marks

Every fixture carries a `mark`: `required-green: eN` (providers must pass it from eN), `published: eN` (surfaces may
build and mock against it from eN), or both; `--profile eN` asserts everything required green at or before eN, later
profiles being supersets (contract `README.md` "Results, grades, marks"). The e3b profile follows e4b and precedes e5; old fixtures retain their classifications. In a document every provider requirement
names its fixture or says owed (rules page); a `published`-only fixture is cited with the epoch it turns required. Grade
kinds and run output are tooling (`contract/README.md`). The contract README's other tree-wide constraints
have no V here (open item 15).
- **Registry** `fixture.schema.json` `mark`, `#/$defs/epoch`.

## V9 — Roles

A step's role column says who may act, in the rules page's words: a **principal** is a login, a **client** one
attachment, a **surface** the software (component SF). The processes are named by component.

| Role | Who | Source |
|---|---|---|
| principal | a login, proven by TSB's own password login, no third-party IdP | rules page; `common#/$defs/username` |
| client | one attachment of a surface to one session, named by `client_id` | `ws-frames#/$defs/attached`; `session-record` `clients` |
| owner | the principal holding the owner token, the creator: lifecycle authority, never auto-transferred | `session-record` `owner` |
| keyboard holder | the one attached client holding the control token (input and target size); none in escrow | `session-record` `control_holder` |
| view-only client | an attached client without the control token; one whose principal is not the owner and holds only `session.join.ro` never gets it | `session-record` `control_holder` |
| admin | a principal holding `session.terminate`; an end it causes has reason `admin` | — |
| `broker.health` holder | a principal granted `broker.health`: sees the operator alerts | `policy#/$defs/permission` |
| recording input holder | a principal granted `recording.input`, adding input and login frames to a recording they may watch | `policy#/$defs/permission`; recording-playback |
| recording export holder | a principal granted `recording.export`, independently of watch or input permission, for matching targets | `policy#/$defs/permission`; recording-playback |
| target editor | a principal granted `target.edit`: creates, replaces, deletes and reads definitions in the `tsb` source, subject to its `targets:` filters; `*` is a filter, never a permission | `policy#/$defs/permission`; target-write [C1/target-write-forbidden-without-permission] |
| account administrator | a principal granted `account.admin`: list, create, disable, enable and set account passwords; every login may change its own password without that permission | `policy#/$defs/permission`; account-administration [C1/account-list-forbidden-403; C1/account-create-forbidden-403; C1/account-disable-forbidden-403; C1/account-enable-forbidden-403; C1/account-password-set-forbidden-403; C1/account-password-change-own] |
| vault administrator | from the vault release, a principal granted `vault.admin`: stores org credentials and sets their unlock class, grants, rescopes and revokes grants, lists and revokes any principal's devices, wipes a user's vault | `policy#/$defs/permission` |

Permissions and target filters are `policy#/$defs/permission`, `target_filter`, `user`, a closed set. How RBAC roles
are defined and assigned is OPEN (policy top), so "role" here is never an RBAC role.
- **Providers**: the core MUST check the actor's right on every request, refusing by V3 or V4; a control-token move MUST NOT change the owner.
- **Consumers** MAY suppress what their principal may not do, as a guardrail, never the control; the owner's typing is typing-ownership's exception.
- **Graded by** `C1/session-delete-not-owner-403`, `C1/client-remove-not-owner-403`, `C1/alerts-without-broker-health-403`, `C2/handoff-refused`, `C2/size-request-not-typist`, `C2/quiet-prompt-owner-only`, `C7/vault-wipe`, `C7/grant-revoke`, `C7/device-list`.

A principal granted `target.private` may manage only their own targets and who their share lists name; own-target visibility requires being named and an enabled owner, but not that permission or `target.discover` or a target filter. Session creation still requires `session.create` and a matching filter.

## V10 — Trust

Two doors, and from the vault release a third for one purpose. **Inside the host** the kernel vouches: SO_PEERCRED (each end of a unix socket learns the other's uid)
must give the TSB service uid; no token, no TLS, no identity handshake. **From outside**
a consumer logs in for a cookie and attaches with a one-time ticket (OpenAPI `securitySchemes`). **The
device proof** (from the vault release): a trusted device signs a single-use challenge to register, to tie a login, to
unlock the vault and to regenerate Part 2 (device-trust, the challenge). It guards the vault unlock only: after it the
cookie alone uses the unlock until the vault locks, and the cookie stays unbound.
- **Providers.** A target
  credential MUST travel only in `SessionCreateRequest.login` on C1 (a login supplied for one new connection),
  `device_login_answer.answers` on C2 and `connect.auth` and `auth_answer.answers` on C3; a raw export in the target import request is the explicit import exception, held only for that request and discarded after its answer. Credentials and raw exports are never in `create_worker`, argv,
  the environment, a manifest, the spool or a data socket, and a supplied login or a device login's
  answer MUST NOT be logged, put in an audit event or echoed in any answer. The create, the device login and the core
  MUST store nothing of a login: a user who keeps one saves it into their own vault by a separate store request of their
  own (C7, `POST /vault/credentials`), which is the vault's. A confirmed target import may
  instead store a carried password through the import transaction in [target-import](target-import.md).
  From the vault release a vault secret travels SF → CO only inside a store request's `secret` (C7) or the raw export in
  an authorized target-import request, and CO → PW only in
  `connect.auth`; it is stored only sealed (`vault.schema.json`), never returned to a surface, and never in an audit
  event; the passphrase never crosses any wire. The core MUST set `tsb_session` HttpOnly, Secure, SameSite=Strict; MUST
  accept an attach only by a one-time, short-lived ticket in the first frame, bound to principal and session
  (`common#/$defs/ticket`; `ws-frames#/$defs/attach`) or, from Release B, to principal and device login, redeemable only
  by `device_login_attach` (`ws-frames#/$defs/device_login_attach`), whose socket becomes that one session's attach
  when the device accepts; neither kind of ticket redeems the other (4003); MUST refuse a foreign-origin browser write to
  `POST /auth/login` and `/auth/logout` (OpenAPI `CrossOrigin`).
- **E4b account passwords:** a password in an account request MUST travel only in that request's body and MUST
  NOT be logged, audited, echoed or stored except as an argon2id hash [C1/account-password-never-echoed]. The core MUST refuse every account write
  with a foreign Origin after cookie authentication and before account or request-input reads [C1/account-cross-origin-403].
- **Consumers** MUST hold the cookie in memory only (`securitySchemes.session`) and MUST NOT put a
  ticket or token in a URL (`common#/$defs/ticket`).
- **Graded by** `C1/ws-ticket-mint`, `C1/auth-cross-origin-403`, `C1/session-create-login-never-echoed`, `C2/device-login-ticket-once`, `C2/device-login-ticket-kinds`, `C2/ws-frames-shape-device-login`. Foreign-uid refusal, the only-dialler rule and consumers: owed.

The core MUST refuse a foreign-origin browser write to PUT /profile, POST /pictures and DELETE /pictures/{id} with 403 forbidden, after cookie authentication and before it reads request input or stored state [C1/profile-foreign-origin]. The core never logs, audits or echoes the blob or picture bytes [C1/profile-no-echo].

## V11 — The host boundary

A consumer is a tenant of the broker, never a principal on its host. TSB's own state may be shown behind a
permission; the host itself — a pid, a path, a hostname, a process list — never.
- **Providers** MUST NOT put a pid, host path, hostname, software version or uptime (a shape version such as a
  frame's `v` is not one) into any northbound response, frame,
  error, alert or stream (error top; OpenAPI `Health`, `info`), nor copy what local manifests and
  `workers` replies carry. An alert names TSB components by id only (`common#/$defs/alert_subjects`). A target's
  device path is a broker-host path and is never northbound [C1/target-record-shape].
- **Consumers**: a surface, plugin or API client MUST NOT bridge a consumer to the broker host.
- **Graded by** `C1/healthz`, `C1/session-record-shape`, `C1/alerts-stream`. The rest: owed.

A recording export projects each path-valued audit field to a bundle-relative member name, or removes it if that member is absent; it never sends a host path. The stored audit is unchanged.

No profile or picture answer or error carries a host path or a file name [C1/profile-no-echo].

## V12 — Encodings

JSON is RFC 8259, with no `NaN` or `Infinity` (README "Validator subset"). WebSocket text
frames are JSON with `t` and `v`; binary frames are raw bytes, no envelope (ws-frames top). The alert stream is
server-sent events (an HTTPS response that keeps sending events), each event's data one JSON object.
A schema pattern means what ECMA-262 says: `$` only at the string's end, ASCII classes (README "Validator subset").

- **Bytes and free text, from the vault release.** Every byte value on SF-CO is padded base64, but
  `device_id`, which is a path segment and is written base64url without padding; import `export_bytes` is padded base64, the opaque preview token is unpadded base64url, `import_id` is lower-case unpadded RFC 4648 base32 and `plan_digest` is lower-case hex. Vendor-password vector bytes are lower-case hex. In shape fixtures byte values are
  base64 synthetic constants; in the C7 vector files they are lower-case hex, as the standards print them.
  Free text a person reads (references, labels, device names, login names) has a length and character-set bound in the
  schema (no control character) and is rendered as plain text, never as markup, by every surface.
- **Providers** MUST emit these encodings; **consumers** MUST decode by them.
- **Graded by** `C7/device-list-shape`.

The padded-base64 rule covers byte values inside JSON. Picture bodies on SF-CO (POST /pictures' request and GET /pictures/{id}'s answer) are raw image bytes, never base64 and never inside JSON. A PUT /profile body is UTF-8 JSON, and one that is not UTF-8 is refused 422.

The blob's text has no per-string bound: its total canonical bytes and its depth bound it for storage, and a surface that shows a blob value renders it as plain text.

## V13 — Vocabulary

Three words are fixed. A **connection** is one authenticated transport to one
target, inside one worker. A telnet connection (from this release) is one TCP connection with no authentication of
its own (RFC 854); its one login is typed by the operator in its one session. A **session** is TSB's record of one thing opened on it, one channel or one forward: what
a client attaches to, what is recorded and what ends. **Channel** is the wire word for that same thing, never used in
contrast to session. Nobody attaches to a connection. A session ends **`killed`** (by TSB or through it) or
**`terminated`** (from outside TSB); there is no `disconnected` state (README).
- **Providers** MUST end a session only `killed` or `terminated`; closing one MUST close that channel only, siblings
  and connection living on; a telnet connection carries one session and closes with it; MUST NOT act on an exit status (it decides nothing; at this release the contract does not carry it, and carrying it to the clients as data is E5's, with exec) or match a prompt. Relaying SSH's own authentication messages — the pre-login banner, a keyboard-interactive info request, a password request — to the pane, and the answers back into SSH's authentication, is not matching a prompt in the stream: the worker reads a protocol message, never the bytes of a session (the device login, from Release B).
- **Consumers** MUST NOT describe a second connection as isolation.
- **Graded by** `C1/session-delete`, `C1/session-ended-unexpectedly`. The rest: owed.

## V14 — The broker presents choices, never picks

Where more than one valid option exists the broker presents them and records the operator's choice: no silent
precedence, no default. Presentation is exempt, narrowly: resize arbitration and VT state on attach
are mechanical, so clamp, coalescing and attach wiggle are no choice; the target, the credential and the session's
fate always are. Today: 409 `connection_choice_required` with `connection_ids`; 409
`credential_choice_required` with `candidates`, each a reference and its layer, answered by repeating the create with
`credential_ref` and `credential_layer` (from the vault release; error `x-codes`); the
stale prompt (`ws-frames#/$defs/stale_prompt`); the quiet prompt.
- **A login the request carries is the operator's choice of credential** (session-open step 5): the broker resolves no
  stored credential for such a request and presents no credential choice, so `no_resolving_credential` and
  `credential_choice_required` never answer it, and a request carrying both a login and a credential choice is not the
  request's shape (422).
- **A prompt-mode login is the operator's choice of credential** too (from Release B): a create whose `login.auth.kind` is `prompt` resolves no stored credential and touches no vault, and the operator answers the device's own questions in the pane.
- **A recorded login needs the operator's consent** (session-open step 4): while a login would be recorded
  (`GET /auth/me` says `recording.login_input` is true), a request whose `login.recording_acknowledged` is not true is
  409 `login_recording_not_acknowledged`, and the surface warns and repeats the request with it set. The broker never
  records a login on a default.
- **Providers** MUST present the options and MUST NOT pick, or act on a session's fate, without the answer.
- **Consumers** MUST put the choice to their operator and repeat the request with it.
- **Graded by** `C1/session-create-reuse-ambiguous-409`, `C1/reuse-409-lists-candidates`, `C1/credential-choice-required-409`, `C1/credential-choice-required-candidates-409`, `C1/credential-choice-made`, `C1/credential-choice-same-name-two-layers`, `C1/credential-choice-with-login-422`, `C2/stale-flow`, `C2/quiet-prompt-owner-only`, `C1/session-create-supplied-login`, `C1/session-create-login-unacknowledged-409`, `C1/session-create-device-login-202`, `C1/session-create-device-login-unacknowledged-409` (reference, tests owed). Consumers: owed.

## V15 — Naming binary WebSocket messages in a step

Binary WebSocket messages have no schema name (ws-frames top). A step names them by content: **"binary: input
bytes"** (SF → CO), **"binary: output bytes"** (CO → SF), **"binary: dump"** (the one binary message after `prefix`,
`ws-frames#/$defs/prefix`). **Adopted for the drafts; the operator may veto it**. Control frames keep
RFC 6455 names, "WebSocket ping", "WebSocket pong" and a close by its V3 code.

## V16 — No privileged path

Every capability is in the northbound API, and TSB's own surfaces get no shortcut (OpenAPI `info`).
There is no plugin API: a plugin or panel uses the public API with its user's rights, a server-side plugin is another
API client with its own login, and a missing need becomes a public endpoint.
- **Providers** MUST NOT offer any consumer, TSB's own included, a capability, endpoint or socket outside the
  published contract. **Consumers** MUST reach the broker only through it, with their principal's rights.
