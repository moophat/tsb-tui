# profile-pictures — store, list, read and delete the caller's own background pictures

| | |
|---|---|
| **ID** | profile-pictures |
| **Purpose** | store, list, read and delete the caller's own background pictures |
| **Status** | E5 (published E3) |
| **Seams** | C1 |
| **Schemas** | [OpenAPI](../openapi/tsb.openapi.json), [errors](../schemas/error.schema.json) |

## Path and steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | SF-CO | SF → CO | HTTPS | GET /pictures | signed-in principal | list own pictures, user and limits | profile-settings R28 | caller |
| 2 | — | CO → CO | — | — | the core | The list contains the caller’s pictures, oldest first with ties by id, and ignores stray files. | internal_error | caller |
| 3 | SF-CO | CO → SF | HTTPS JSON | 200 PictureList | core | no-store; no modification time exposed | — | caller |
| 4 | SF-CO | SF → CO | HTTPS raw image | POST /pictures?user=name | signed-in principal | new immutable id | R23 in order | caller |
| 5 | — | CO → CO | — | — | the core | The core checks the picture limit and publishes the new picture; a failure may leave the picture stored. | profile-settings R29–R30; no success before flush | caller |
| 6 | SF-CO | CO → SF | HTTPS JSON | 201 Picture | core | id, type, bytes; no-store | internal_error: list before retry | caller |
| 7 | SF-CO | SF → CO | HTTPS | GET /pictures/{id}, optional If-None-Match | signed-in principal | owner check before conditional read | R25 | caller |
| 8 | — | CO → CO | — | — | the core | The core checks the id and returns only a picture owned by the caller. | R21 | caller |
| 9 | SF-CO | CO → SF | HTTPS raw image | 200 bytes or 304 | core | R18's type and security/cache headers | — | caller |
| 10 | SF-CO | SF → CO | HTTPS | DELETE /pictures/{id} | signed-in principal | body and Content-Type ignored | R24 | caller |
| 11 | — | CO → CO | — | — | the core | The core deletes the caller’s picture without changing the profile blob. | profile-settings R29–R30 | caller |
| 12 | SF-CO | CO → SF | HTTPS | 204, no body | core | only after directory flush | internal_error: read id before retry | caller |

## Provider and consumer requirements

- **R16. The id.** It is `pic-` followed by 26 lower-case RFC 4648 base32 characters that hold exactly 128 bits:
  `^pic-[a-z2-7]{25}[aeimquy4]$`, built the way `import_id` is. The core MUST make each id from 128 bits drawn from the
  cryptographic random source. If a draw names a picture the user has stored, under any extension, the core draws
  again. No list of deleted ids is kept. "Never reused" means exactly this.

- **R18. The read.** `GET /pictures/{id}` answers 200 with the stored bytes and these headers:
  - `Content-Type`: the stored type;
  - `X-Content-Type-Options: nosniff`;
  - `Content-Disposition: inline`;
  - `Content-Security-Policy: default-src 'none'; sandbox`;
  - `Cache-Control: private, no-cache`;
  - `ETag: "<id>"`. A stored picture never changes, because there is no replace: a new upload is a new id. So the id is
    a strong validator.

The core MUST answer 304 to an `If-None-Match` that names that `ETag`, and only after the owner check. Another
user's id, or a deleted one, therefore still answers 404 (R21).

- **R21. Owner only.** The core MUST answer 404 `picture_not_found` to `GET` and `DELETE /pictures/{id}` alike, with
  the same body, when the id is:
  - off the pattern;
  - unknown;
  - deleted;
  - another user's.

- **R23. `POST /pictures`:**

  1\. 401

  2\. 403, for a foreign origin

  3\. 415 for the `Content-Type`

  4\. 413 `picture_too_large`

  5\. 422, for `user` absent or not a username

  6\. 409 `profile_user_mismatch` (profile-settings R34)

  7\. 415 for the leading bytes

  9\. 409 `picture_limit_reached`

  10\. commit (profile-settings R29, R30)

- **R24. `DELETE /pictures/{id}`:**

  1\. 401

  2\. 403, for a foreign origin

  4\. 404 `picture_not_found`, for a malformed id too

  5\. commit

It carries no `user`. A delete under the wrong cookie names an
id the other user does not own, and answers 404.

**R24a.** The core MUST ignore a body and a `Content-Type` sent with a `DELETE`: they change no answer.

- **R25. `GET /pictures/{id}`:**

  1\. 401

  2\. 404 `picture_not_found`

  3\. 304 or 200

- **R35.** A picture's delete MUST NOT read or change the blob, and the profile's tag is the same before and after it.
  The core never reads a key of the blob.

- **S6.** A surface whose `theme.term.picture` id answers 404 MUST draw no picture. It clears the key at its next
  write of that key, never by a write of its own made for this.

- **S8. Pictures.** A surface MUST fetch a picture through its API seam, on the TSB address, and:
  - check its width and height from the file's header against `profile.picture_max_side_px` before decoding;
  - draw it on a canvas;
  - make no `blob:` address, and ask for no change to its content-security policy (the shell's policy has
    `img-src 'self' data:`).
