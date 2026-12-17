# profile-settings — read and write the caller's own `frontend:` blob

| | |
|---|---|
| **ID** | profile-settings |
| **Purpose** | read and write the caller's own `frontend:` blob |
| **Status** | E5 (published E3) |
| **Seams** | C1 |
| **Schemas** | [OpenAPI](../openapi/tsb.openapi.json), [errors](../schemas/error.schema.json) |

## Path and steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | SF-CO | SF → CO | HTTPS | GET /profile | signed-in principal | request own blob, version, user and four limits | R28, R26 | caller |
| 2 | — | CO → CO | — | — | the core | The read returns the stored frontend blob and its matching version as one consistent result. | 500 `profile_unreadable` | caller |
| 3 | SF-CO | CO → SF | HTTPS JSON | 200 Profile | core | no-store | 500 profile_unreadable | caller |
| 4 | SF-CO | SF → CO | HTTPS JSON | PUT /profile: ProfileWriteRequest | signed-in principal | request whole-blob replacement with expected user and version | R22 in its exact order | caller |
| 5 | — | CO → CO | — | — | the core | Concurrent writes are checked and committed one at a time; the version is checked before replacement and an unsuccessful write can leave the version changed. | R14, R29, R30 | caller |
| 6 | SF-CO | CO → SF | HTTPS JSON | 200 ProfileWritten | core | new tag only after directory flush; no-store | 500 may have taken effect, re-read | caller |

## Wire shapes

**The schema map.** The OpenAPI components hold the wire shapes, as they hold `ProfileMapRequest`. Each envelope
is closed for its sender (`additionalProperties: false`), and its receiver ignores members it does not know (V2).

## Provider and consumer requirements

The numbered clauses below are normative. [profile-pictures](profile-pictures.md) owns the picture-specific clauses and uses the shared refusals, limits, answers, safety and reconciliation rules here. A picture body is raw bytes.

- **R1.** The core MUST answer `PUT /profile` with 409 `profile_version_stale`, and change nothing, when either:
  - `version` is `null` and a blob is stored; or
  - `version` is a tag that is not the stored blob's current tag. This includes any tag sent when no blob is stored.

- **R2.** The core MUST answer `PUT /profile` with 413 `profile_too_large`, and change nothing, in two cases:
  - the body is longer than the request bound (item 6). The core refuses this before it parses the body.
  - the canonical blob is longer than `profile.frontend_max_bytes`.

- **R3.** The core MUST answer `POST /pictures` with 413 `picture_too_large`, and change nothing, when the body is
  longer than `profile.picture_max_bytes`. It reads at most that many bytes plus one, and never buffers a longer body
  whole.

- **R4.** The core MUST answer `POST /pictures` with 409 `picture_limit_reached`, and change nothing, when the user
  already has `profile.pictures_max` pictures. With `profile.pictures_max: 0` every upload gets this answer.

- **S1.** A surface MUST act on a 413 by its status when the body is not the error body. nginx sends its own 413
  without one (V4: an unknown code, or none, is handled by its status).

- **R5.** The core MUST answer `PUT /profile` with 422 `invalid_request`, and change nothing, when any of these holds:
  - **The body.** It is not UTF-8. It is not one RFC 8259 JSON value. Or it is not an object.
  - **Duplicate members.** Any object in the body has two members with the same name, compared after unescaping. This
    covers the envelope (`frontend`, `version`, `user`, or any other member) and every object inside `frontend`.
  - **`frontend`.** It is absent, or it is not a JSON object: an array, a string, a number, `true`, `false` and `null`
    are all refused at the root.
  - **`version`.** It is absent, or it is neither `null` nor a string matching `^[0-9]{1,16}\.[0-9a-f]{16}$`.
  - **`user`.** It is absent, or it is not a `common#/$defs/username`.
  - **The canonical form.** It refuses the blob (R13), or the read-back differs (R14).

- **R6.** The core MUST answer 415 `unsupported_media_type`, and change nothing, in these cases:
  - `PUT /profile` whose `Content-Type` media type is not `application/json`. A parameter is accepted:
    `application/json; charset=utf-8` passes;
  - `POST /pictures` whose `Content-Type` is not exactly `image/png`, `image/jpeg` or `image/webp`, with no parameter.
    So `image/svg+xml`, every other type and `image/png; x=y` are refused;
  - `POST /pictures` whose leading bytes do not match its declared type. The signatures are:
    - PNG: `89 50 4e 47 0d 0a 1a 0a`;
    - JPEG: `ff d8 ff`;
    - WebP: `52 49 46 46` (`RIFF`) at offset 0 and `57 45 42 50` (`WEBP`) at offset 8.

- **R7. The tag.** For a stored blob the tag is `<c>.<h>`:
  - `<c>` is the user's counter, in decimal with no leading zero;
  - `<h>` is the first 16 lower-case hex digits of the SHA-256 of the stored blob's canonical bytes (item 5).

It matches `^[0-9]{1,16}\.[0-9a-f]{16}$`. With no blob stored there is no tag, and the read answers `version: null`.

Every accepted write raises the counter by one, so the core MUST answer every accepted write with a new tag, also
when the blob written equals the one stored. A write matches only when both halves match the stored tag (R1). A
consumer treats the tag as opaque: it reads nothing out of it and sends back the tag it read.

- **R12. The canonical form.** The canonical bytes of a blob are its RFC 8785 serialization (the JSON Canonicalization
  Scheme), in UTF-8:
  - **Numbers** are written as RFC 8785 writes them, the shortest text that reads back to the same double: `1e3` →
    `1000`, `1.0` → `1`, `-0` → `0`.
  - **Keys** are sorted in RFC 8785's order.
  - **Strings** use RFC 8785's escaping, and their text is otherwise kept as sent, with no Unicode normalisation.
  - **Empty objects and arrays** are kept.

The core MUST serve a stored blob as a value equal to the canonical form of what was written. Non-ASCII
text and the TUI's keys come back unchanged, and so does any key the core does not know.

- **R13. Canonical refusals.** The core MUST refuse with 422 `invalid_request` a blob that holds any of these:
  - a member name twice in one object;
  - a number that is not finite once read as a double (for example `1e400`);
  - a number whose magnitude is above 2^53 − 1, however it is written (`9007199254740992`, `1e16`, `-1e300`), as
    I-JSON (RFC 7493), which RFC 8785 requires, advises;
  - an escaped lone surrogate (`"\ud800"` with no pair);
  - nesting past depth 16. The blob itself is depth 1, and each nested object or array adds 1. The deepest key the
    web uses today is at depth 4 (`theme.term.colors`, a list).

- **R14. The read-back.** The core MUST read its own rendering of `frontend:` back and compare it with the canonical
  blob, byte for byte, before it writes any file. On any difference it answers 422 `invalid_request` and
  writes nothing, so the counter does not move either.

- **R15.** `profile.frontend_max_bytes` measures the canonical bytes (R12) of the blob. The request bound for
  `PUT /profile` is **6 × `profile.frontend_max_bytes` + 1024 bytes**. The core MUST read no more than the bound plus
  one byte, and MUST refuse a longer body with 413 `profile_too_large` before it parses anything (R2).
  - Across the knob's range the bound runs from 7,168 bytes to 6,292,480 bytes.

- **S2. The compact-JSON rule.** A surface MUST send the body of `PUT /profile` as compact JSON, in the form
  ECMAScript's `JSON.stringify` writes it with no indentation argument. A body padded with whitespace, or with escapes
  `JSON.stringify` would not write, may be refused at the bound with 413 `profile_too_large`, even when its blob fits
  the knob.
- **Pictures.** A picture's limit measures the body, which is the file, and `POST /pictures`' bound equals
  `profile.picture_max_bytes` (R3).

- **R19. Answers.** The core MUST answer:
  - the read with `Profile`, where `user` is the cookie's principal and `limits` holds the four knobs;
  - an accepted write with 200 `ProfileWritten`;
  - the list with `PictureList`, where `user` is the cookie's principal, oldest upload first by the file's modification
    time, ties broken by id, with the time not exposed;
  - an upload with 201 `Picture`;
  - a delete with 204 and no body;
  - every JSON answer with `Cache-Control: no-store`.

- **R20. Receiving.** The core MUST ignore a member of `ProfileWriteRequest` it does not know, and act on the declared
  members as if the unknown one were absent. It MUST emit only the declared members in every answer.

- **R22. `PUT /profile`:**

  1\. 401 `unauthenticated`

  2\. 403 `forbidden`, for a foreign origin (R27)

  3\. 415 for the type

  4\. 413 `profile_too_large`, for the body past the bound

  5\. 422 for the envelope's own shape. These are R5's rules other than the canonical form:
     - the body is UTF-8 JSON and an object;
     - no envelope member appears twice;
     - `frontend` is an object;
     - `version` and `user` are well formed.

  6\. 409 `profile_user_mismatch` (R34)

  7\. 422 for the canonical form (R13)

  8\. 413 `profile_too_large`, for the blob past the knob

  10\. 500 `profile_unreadable`

  11\. 409 `profile_version_stale` (R1)

  12\. 422 for the read-back (R14)

- **R26. `GET /profile`:**

  1\. 401

  3\. 500 `profile_unreadable`

  4\. 200

- **`GET /pictures`** (R26):

  1\. 401

  2\. 200

- **R27. Foreign origin.** The core MUST refuse `PUT /profile`, `POST /pictures` and `DELETE /pictures/{id}` with 403
  `forbidden` when the `Origin` header names another origin. It does this after cookie authentication and before it
  reads any request input or stored state, as E4b's account writes do. So an invalid body from a foreign origin
  answers 403. A request with no `Origin` header is not refused by this rule (login's rule).

- **R28. Authentication.** The core MUST answer each of the six operations without a valid cookie with 401
  `unauthenticated` before any other check. No policy permission is needed: every principal reads and writes their
  own profile and pictures only.

- **R29. Before the commit point.** A failure there (any step of the write failing before its commit point) MUST answer 500 `internal_error`. The stored blob and the pictures are as
  they were, and the temporary file is removed. **On a profile write the counter, and so the tag, may have moved**:
  the client's tag may now be stale, and its next write with it may get 409.
  - The message says exactly that: "the profile and pictures were not changed; the profile's version may have
    changed; re-read before retrying". It never says "nothing changed".

- **R30. At or after the commit point.** A detectable failure there MUST answer
  500 `internal_error` when a response can still be sent, and the change may have taken effect. This is the rule SF-CO
  already states for target writes. The message says to re-read before retrying. An answer that cannot be sent reaches
  nobody; the caller reconciles under S3. A crash at or after the commit point gives no answer at all, and the client
  treats that the same way.
  - **The core MUST NOT answer 200, 201 or 204 before the commit point is durable.**

- **S3. Reconciling.** A surface cannot tell the two 500s apart by code, so it MUST treat every 500, and every write
  whose answer was lost, as "may have taken effect":
  - **A profile write:** re-read the profile before retrying, and keep its pending entries until a read shows them.
    The settings sync's landed rule (B25) then drops what landed.
  - **An upload:** list the pictures before uploading again. A picture of the same type and size that was not there
    before is taken as the one sent.
    - **The trade-off, stated (the orchestrator, 2026-12-02).** A concurrent upload of other bytes with the same type
      and size can be taken for the lost one. Both pictures belong to the same user, because the upload names its user
      (R34). So the mistake costs only which of the user's own pictures the client takes as the one it sent, and the
      user sees both in the list.
    - The contract has no idempotency key and no content check for this.
  - **A delete:** read the id. A 404 means it is gone.
  - **`profile_unreadable`:** stop writing, keep the pending entries, and say "Your profile file needs repair; ask an
    administrator." It is not retried on a timer.

- **R33. Nothing leaks.** The core MUST NOT:
  - log, audit or echo any part of a blob or any byte of a picture (V10, V11);
  - write a host path, a file name or a request value into any answer or error message.

- **R34.** The core MUST compare `ProfileWriteRequest.user`, and the `user` query parameter of `POST /pictures`, with
  the cookie's principal. The principal's name is `Principal.username`, as the login answered it, and the two must be
  the same string. A difference MUST be answered 409 `profile_user_mismatch`:
  - at the place R22 and profile-pictures R23 give;
  - before any stored state is read, so a mismatch with a stale version answers the mismatch;
  - changing nothing.

- **S4. On a mismatch.** A surface that meets `profile_user_mismatch` MUST:
  - stop its sync as if signed out of the login it expected;
  - keep that login's pending entries under that login;
  - never re-read and apply them to the profile the cookie now names.

A read whose `user` is not the principal the surface expects MUST be discarded, never applied to that login's copy.
This covers a profile read and a picture list alike. Only `profile_version_stale` leads to a re-read and re-apply.

- **S7. Consumer safety.** The core classifies no content, so a surface that reads the blob MUST:
  - render every key and value it shows as plain text, never as markup (V12);
  - validate a recognised theme, font or colour value before applying it, and apply the default when the value fails;
  - keep content it does not know when it writes, and never act on it;
  - never write a credential, token, ticket, URL or any detail of the broker host into the blob.

- **S9. An older core.** A surface MUST read these answers to `GET /profile` as "this core keeps no profiles":
  - 404, 405 or 501;
  - an answer that is not JSON, such as an HTML page from nginx.

The surface then keeps its local settings and its pending entries, and writes nothing: no profile write, no upload,
no delete. Settings says this TSB does not keep profiles yet. The surface never reads such an answer as `{}` and
`null`, never creates, and never says "Saved to your TSB profile."

- **S10. An older surface.** A surface MUST ignore members it does not know in `Profile`, `ProfileWritten`,
  `PictureList` and `Picture` (V2). It MUST keep every part of the blob it does not know, nested where it was, when it
  writes.

## Requirement-to-fixture table

- **Grade "live":** a plain request and answer that `tsbc verify` can run against a URL.
- **Grade "reference":** a case a fixture server cannot show (concurrency, crashes, file states, `Origin`, logs, a
  restart). Only the named provider test grades it. A "live" fixture whose request the live runner cannot send (a PUT,
  a raw body) is reference until it can, as `C1/account-cross-origin-403` is for `Origin`.

**Not proved by any fixture server.** A `tsbc serve` answer shows the shapes and statuses a surface builds against. It
proves nothing about the core's atomicity, durability, serialization or ordering. Those rows are reference, and the core's
tests grade them.
