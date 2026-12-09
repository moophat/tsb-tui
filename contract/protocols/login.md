# login — TSB's own login

| | |
|---|---|
| **ID** | login |
| **Purpose** | Prove who a principal is with TSB's own password login, hold the resulting login session as a cookie, and end it. |
| **Status** | built (E0; the cross-origin refusal declared at contract-v0.2, E1). Grows E4b (account-administration, disabled login and open item 6); E4 (the vault release). |
| **Seams** | C1 |
| **Schemas** (contract-v0.3) | `openapi/tsb.openapi.json`: `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`, the top-level `security`, `#/components/securitySchemes/session`, `#/components/schemas/LoginRequest`, `#/components/schemas/Principal`, `#/components/schemas/Me`, `#/components/responses/CrossOrigin`, `#/components/responses/Unauthenticated`, `#/components/responses/InvalidRequest`; `error.schema.json` `x-codes`; `common.schema.json#/$defs/username`; from the vault release `#/components/schemas/LockSettings` (on `Principal` and `Me`), `POST /auth/bind`, `POST /auth/screen-unlock`, `ws-frames.schema.json#/x-close-codes` 4015 |

Words used here. A **principal** is a TSB login name (conventions V9). A **login session** is the state the core
keeps from a successful `POST /auth/login` until logout or expiry ("the login session on the server", OpenAPI
`POST /auth/logout`). The **cookie** `tsb_session` is the opaque string that names one login session; the surface
sends it back on each request. Its attributes: **HttpOnly** (page script cannot read it), **Secure** (sent only over
HTTPS), **SameSite=Strict** (a browser never attaches it to a request another site starts). The **Origin header** is
the browser's statement of which site a request comes from. An **audit line** is one JSON object appended to the
audit log on disk. The **alert stream** is
`GET /alerts`, a long-lived HTTPS response of operator alerts (operator-alerts). Fixtures are cited as `<seam>/<name>`, under `fixtures/`.

## Steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | SF-CO | SF → CO | HTTPS | `POST /auth/login`, body `LoginRequest` | anyone: the operation's `security` is empty, no cookie needed | none yet | 403 `forbidden` (`CrossOrigin`) when the Origin header names another origin, before any credential is read; 422 `invalid_request` (`InvalidRequest`) when the body is not a `LoginRequest` | the surface |
| 2 | — | CO → CO | — | — | the core | Too many failed logins are refused with 429 `rate_limited`. What counts as too many, over what window and keyed by what, is not yet fixed. | 429 `rate_limited`, "too many failed logins; try later" (error `x-codes`) | the surface |
| 3 | SF-CO | CO → SF | HTTPS | 200 `Principal` with `Set-Cookie: tsb_session` (HttpOnly, Secure, SameSite=Strict, Path=/); or 401 `invalid_credentials` with no cookie | the core | on 200, a login session exists, named by the cookie. From the vault release `Principal` carries `locks`, the lock settings that apply to the principal now, from the core's per-user resolver (H5 (b)) [C1/principal-lock-settings] | — | the requesting surface only |
| 4 | SF-CO | SF → CO | HTTPS | any operation under the top-level `security` (all but `GET /healthz`, `POST /auth/login`, `GET /ws/attach`), carrying the cookie; `GET /auth/me` → `Me`: the `Principal`'s `username` and, from the release that adds `SessionCreateRequest.login`, `recording.login_input` (session-open step 10), and from the vault release `locks` [C1/principal-lock-settings], and optional `permissions`, the principal’s granted permission names whatever its filters [C1/me-permissions] | whoever presents the cookie acts as its principal | the core resolves the cookie to its principal; what that principal is allowed to do is the policy's and each protocol's; the attach ticket is minted under → session-attach | 401 `unauthenticated` (`Unauthenticated`) without a valid cookie | the surface |
| 5 | SF-CO | SF → CO | HTTPS | `POST /auth/logout`, carrying the cookie | the cookie's principal | none yet | 403 `forbidden` (`CrossOrigin`), before the login session ends; 401 `unauthenticated` | the surface |
| 6 | — | CO → CO | — | — | the core | Logout ends the login session on the server: from then on its cookie is refused, whoever presents it, and a device login in progress under it ends with `device_login_result` `cancelled` and close 4016. A broker restart ends every login session. | — | — |
| 7 | SF-CO | CO → SF | HTTPS | → operator-alerts: that login session's alert stream, if open, ends | the core | stream closed | — | the surface holding the stream |
| 8 | SF-CO | CO → SF | HTTPS | 204, cookie cleared (OpenAPI `logout` summary) | the core | none | — | the surface; no audit line (the `auth_event` actions name no logout) |
| 9 | — | CO → CO | — | — | the core | A login session expires at the first of its lifetime since the login and its idle time since its last request. Its alert stream and its device logins end as on logout, and later requests are answered 401 `unauthenticated`. | — | later requests get step 4's 401 |
| 10 | — | CO → CO | — | — | the core | By default, revoking the device a login is tied to ends that login: its cookie is refused with 401, its vault unlock and unredeemed tickets are void, its alert streams end, its attached clients close 4015 `device_revoked`, and a device login under it closes 4015 with no result frame; terminal sessions live on. Where the broker is set to refuse only the next connection, the login stays and its next create on a new connection is refused. | — | the device's logins' attached clients (4015) and surfaces (401 from then on) |
| 11 | SF-CO | SF → CO | HTTPS | → device-trust step 7: `POST /auth/bind` | the principal, an untied login | On a trusted device, after the password login, a signed `login.bind` challenge ties the login to the device, once; a registration made by an untied login ties it too. An untied login is an untrusted-mode login [C1/login-bind; C7/bind-once] | 403 `device_not_trusted`; 409 `challenge_failed` | the surface |
| 12 | SF-CO | SF → CO | HTTPS | → screen-lock: `POST /auth/screen-unlock` | the principal | The screen lock's password re-check shares step 2's failed-login limiter, so its terms (open item 3) govern both doors [C1/screen-unlock-limiter] | 403 `screen_unlock_failed`, never 401; 429 `rate_limited` | the surface |
| 13 | SF-CO | SF → CO | HTTPS | → vault-lock: `POST /auth/activity`, `POST /auth/lock` | the principal | the activity signal and "lock now" ride the login | 401 `unauthenticated` | the surface |
| 14 | — | CO → CO | — | — | the core | Disabling an account, or an administrator setting its password, ends every login of that account; a principal changing its own password keeps its own login and ends its others. Before the successful account response is sent, each ended login's cookie is refused with 401, its vault unlock and unredeemed tickets are void, its alert streams and device logins end, and its attached clients close 4017 `account_login_ended`, a device-login socket with no result frame. Terminal sessions live on. | — | affected clients (4017) and surfaces (401 from then on) |

Requirements, by step:

- Step 1 — The core MUST refuse `POST /auth/login` and `POST /auth/logout` whose Origin header names another origin with
  403 `forbidden`, before it reads a credential or ends a login session (`CrossOrigin`). Graded by `C1/auth-cross-origin-403`.
- Step 1 — The core MUST refuse a login body that is not a `LoginRequest` with 422 `invalid_request`. Owed.
- Step 2 — A login the core refuses for too many failed logins MUST be answered 429 `rate_limited`. Owed.
- The password check and step 3 — The core MUST answer an unknown name, a wrong password and, from E4b, a disabled account alike, 401 `invalid_credentials`, and MUST NOT set
  a cookie on that answer (OpenAPI `/auth/login` 401). Graded by `C1/auth-login-bad-password`. E4b disabled accounts: [C1/account-disabled-login-401].
- Step 3 — On a correct name and password the core MUST answer 200 with the `Principal` and set `tsb_session` HttpOnly,
  Secure and SameSite=Strict. Graded by `C1/auth-login-ok`.
- Step 4 — The core MUST answer 401 `unauthenticated` to any operation under the top-level `security` that arrives
  without a valid cookie, and MUST answer `GET /auth/me` with the cookie's principal. Graded by `C1/session-create-unauthenticated-401`, `C1/alerts-unauthenticated-401`, `C1/output-page-401`, `C1/auth-login-ok`.
- Step 5 — The core MUST answer `POST /auth/logout` without a valid cookie with 401 `unauthenticated`. Owed.
- Steps 6, 8 — The core MUST end the login session on the server, so the cookie is refused afterwards whoever presents
  it, and answer 204. Graded by `C1/auth-logout`.
- Steps 7, 9 — Ending the alert stream on logout and on expiry is operator-alerts's requirement, graded by `C1/alerts-stream`
  (reference, required-green e1).
- Consumer — A surface MUST hold the cookie in memory only and write it nowhere (`#/components/securitySchemes/session`). Owed: no fixture can see where a client keeps it.

- Step 9 — The core MUST end a login at the first of `auth.login_lifetime` and `auth.login_idle` [owed].
- Step 6 — A cookie from before a core restart MUST be refused afterwards [C1/core-restart-ends-logins].
- Step 10 — Under the default policy a revocation MUST end the device's logins and close their attached clients 4015
  [C7/revoke-default-ends-logins].
- Steps 3, 4 — The core MUST send `locks` on the login answer and on `GET /auth/me` [C1/principal-lock-settings].

## Refusals and who is told

- The 401 on a login does not say whether the account exists or is disabled (OpenAPI `/auth/login` 401; error `x-codes`
  `invalid_credentials`).
- Every refusal body is `error.schema.json`; its `code` is the contract and a surface that meets an unknown code
  acts on the HTTP status (conventions V4). No message names anything of the host (conventions V11).
- Nobody but the requesting surface learns of a login, a refusal or a logout while it happens: no frame or stream in
  the contract announces one. The audit log holds the logins and refusals.
- Logout ends no terminal session: no end reason names it. What logout does to the principal's attached WebSocket clients and unused tickets is unspecified
  (open item 5); a revocation's end of a login, by contrast, closes that login's attached clients 4015 (step 10).

## Security considerations

- **The cookie.** HttpOnly, Secure, SameSite=Strict, Path=/ (OpenAPI `POST /auth/login` 200 `Set-Cookie`). It is
  bound to no installation at v1 (`#/components/securitySchemes/session`), so whoever holds
  it acts as the principal until logout or expiry; "a copied cookie dies with the logout" (`C1/auth-logout`). TSB's
  own surfaces are therefore direct topology, and an input prefilter on one is a guardrail, never a control.
- **Same origin.** The Origin check is declared on `POST /auth/login` and `POST /auth/logout` only (`CrossOrigin`;
  error `x-codes` `forbidden`): a page elsewhere cannot log a browser in or out. Every other cookie-authenticated
  request relies on SameSite=Strict, which keeps the cookie off requests another site starts (`C1/auth-login-ok`
  description). A request with no Origin header is not refused by this rule: `C1/auth-login-ok` logs in without
  one. The WebSocket takes no cookie; its one-time ticket is session-attach's.
- **The limiter.** The contract declares only the 429 `rate_limited` answer. The corpus's "5 attempts per hour" limits vault passphrase attempts (vault-unlock step 6), not this login; the screen
  lock's re-check shares this login's limiter, never the passphrase's.
- **CSRF.** The built measures are the CSRF measures: the SameSite=Strict cookie and the Origin check. Every vault, device and lock write is in the core's same-origin route group; a GET
  writes nothing (the salt read included).
- **The device proof guards the vault unlock only**: after it, the cookie alone uses the unlock until the vault locks;
  the cookie stays unbound.
- **Transport.** The core sits behind a TLS-terminating proxy (OpenAPI `servers`); Secure keeps the cookie off plain
  HTTP. The reference client refuses `http://` except to a loopback host (contract README "Client").
- **The host boundary.** A login grants sessions and targets, never a shell, file or configuration of the TSB host. The TUI logs in like any other consumer: there is no privileged path. `Principal` is
  a closed shape naming the principal only, and refusal messages carry no host detail (conventions V11). A login
  name is path-safe because it becomes a directory name (`common.schema.json#/$defs/username`).

## Open items

1\. **Login session lifetime** — *answered by the vault release:* two knobs, `auth.login_lifetime` and `auth.login_idle`;
   a login ends at the first (step 9).

2\. **A core restart** — *settled by the corpus, 2026-10-28:* login sessions live in the core's memory, so a core
   restart ends every one. The contract requires
   only that logout invalidates the cookie on the server; the restart end's fixture is C1/core-restart-ends-logins.

3\. **The limiter's terms.** What counts as a failed login, the threshold and window, whether it keys on the name or
   the client, and whether a correct password is refused while limited.

5\. **Logout and attachments.** What logout does to the principal's attached WebSocket clients and to tickets minted
   under the login session (→ session-attach).

6\. **Accounts** — *first half answered at E4b:* account-administration creates accounts and changes their passwords,
   disables and enables them. Disable and administrator password set end every login; own change keeps the caller
   and ends the others. The end voids the cookie, unlock, tickets, alert streams, device logins and attached clients
   (close 4017), while terminal sessions run on [C1/account-disable; C1/account-password-set; C1/account-password-change-own; C2/account-login-ended-close-4017]. An account with no policy block can log in
   and holds no permissions [C1/account-create]. Whether a policy reload removing a principal ends its login
   sessions remains OPEN, as do the already-attached-client effects in config-reload open item 1.

7\. **Session fixation.** The corpus's MVP checklist lists "Session fixation protection"; the contract does not
   say a login always gets a fresh cookie, and no ruling says whether it must. The checklist's "CSRF tokens" half is
   answered: the SameSite=Strict cookie and the Origin check are the CSRF measures (Security
   considerations).

8\. **The broker's own origin.** How the core knows the origin it compares the Origin header with, behind its
   TLS-terminating proxy, is unspecified.
