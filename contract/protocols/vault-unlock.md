# vault-unlock — unlock a principal's vault for one login, and wipe it

| | |
|---|---|
| **ID** | vault-unlock |
| **Purpose** | Create a principal's vault in two calls (mint the salts, then seal the empty set); turn a passphrase the surface holds into an unlock the core holds for one login, under the vault lock, so new connections can be established with the principal's stored credentials; and let a vault administrator wipe a vault whose passphrase is lost. |
| **Status** | E4 (the vault release) |
| **Seams** | C7, C1 |
| **Schemas** (this release) | `openapi/tsb.openapi.json`: `GET /vault/salt` and `POST /vault/salt` (`VaultSalt`), `POST /vault/init` (`VaultInitRequest`), `POST /vault/unlock` (`VaultUnlockRequest`), `POST /vault/part2` (`Part2RegenerateRequest`), `DELETE /vault/users/{username}`, `POST /devices/challenges` (`DeviceChallengeRequest`, `DeviceChallenge`), `#/components/responses/PassphraseLimited`, `DeviceNotTrusted`, `VaultAdminForbidden`, `ActNotAudited`; `vault.schema.json` (`b64_16`, `signature`); `vault-vectors.schema.json`; `error.schema.json` `x-codes` |

**Words used here.**

- **Passphrase.** The principal's vault secret, distinct from the login password. It lives in the operator's head and,
  for one derivation, in the surface's memory; it never crosses a wire or reaches a disk.
- **master_hash, Part 1, Part 2.** master_hash = argon2id(passphrase bytes, `user_salt`), 32 bytes; Part 1 is its first
  16 bytes, Part 2 its last 16. The passphrase's bytes are UTF-8 after RFC 8265's
  OpaqueString profile [C7/kat-opaquestring; C7/chain-passphrase-bytes].
- **encryption_key.** PBKDF2-HMAC-SHA256(master_hash, `salt2`, 100,000), derived by the core only; it opens the
  principal's sealed credential set [C7/chain-encryption-key].
- **The set, the index.** One AES-256-GCM blob per principal holding every personal credential, and beside it in the
  same stored record a plaintext list of each entry's reference and kind (`vault_user`). The GCM tag is what checks a
  passphrase: halves that do not open the set are a wrong passphrase.
- **Minted, sealed.** A vault is minted when the core has stored its two salts and nothing else; it is sealed when the
  empty set has been sealed under the key the passphrase derives. Only a sealed vault can be unlocked. A minted vault
  does not expire; a wipe removes it.
- **An unlock.** What the core holds for one login after a passphrase entry: `encryption_key`, never the plaintext set, under the vault lock (→ vault-lock). It belongs to the login that made it.
- **Trusted, untrusted.** A trusted surface has registered its device (→ device-trust): it keeps a sealed Part 1 and a
  device key, and only Part 1 crosses the wire. An untrusted surface keeps nothing and sends both halves. A login is tied to one device once (→ device-trust); an untied login is an untrusted-mode login.
- **Bytes on the wire** are padded base64; `device_id` is base64url. Vector files write bytes in hex (conventions,
  encodings).

## Steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | SF-CO | SF → CO | HTTPS | `GET /vault/salt` → `VaultSalt` | the principal (cookie) | none: the read writes nothing, so a GET never creates a vault. It answers `initialized` true and the salt for a sealed vault; `initialized` false and the salt for a minted one; `initialized` false and no salt when there is none [C7/salt-read; C7/salt-read-shape] | 401 `unauthenticated` | the surface |
| 2 | SF-CO | SF → CO | HTTPS | **the mint**, initialisation's first call: `POST /vault/salt`, no body → `VaultSalt` | the principal; the login alone | The first call stores fresh `user_salt` and `salt2`, 16 bytes each from a CSPRNG, in a `vault_user` record that is minted, not sealed, and answers `user_salt` with `initialized` false. A repeat while the vault is unsealed answers the same salts and writes nothing [C7/salt-mint; C7/salt-mint-repeat-same-salts]. No audit line: no credential is stored, and the corpus has no such event [C7/mint-and-init-write-no-audit-line] | 401; on a sealed vault 409 `vault_exists` [C7/salt-mint] | the surface |
| 3 | — | SF → SF | — | — | the surface | The surface turns the passphrase into bytes (OpaqueString), derives master_hash and splits it; a trusted surface also derives `storage_key` = argon2id(passphrase bytes, `device_id`) and opens its sealed Part 1 [C7/chain-master-hash; C7/chain-split; C7/chain-storage-key; C7/chain-part1-seal]. Every derivation finishes before a challenge is requested (step 4), because a challenge lives seconds and argon2id at 64 MiB takes seconds | a passphrase the profile refuses: the surface derives nothing [C7/kat-opaquestring] | — |
| 4 | SF-CO | SF → CO | HTTPS | one of: **init**, initialisation's second call, `POST /vault/init` `{part1, part2}`, the halves derived from the minted salt; **untrusted unlock** `POST /vault/unlock` `{mode: untrusted, part1, part2}`; **trusted unlock** `{mode: trusted, challenge_id, part1, signature}` with a `vault.unlock` challenge issued for this login's tied device (→ device-trust, the challenge); **regeneration** `POST /vault/part2` `{challenge_id, part1, part2, signature}` with a `part2.regenerate` challenge from the tied device | the principal | none yet | 422 `invalid_request` (not the shape) [C7/unlock-untrusted; C7/part2-regenerate; C7/init]; init with no minted salt: 409 `vault_not_minted` [C7/init-before-mint-refused]; init on a sealed vault: 409 `vault_exists` [C7/init]; challenge refusals per device-trust: 403 `device_not_trusted`, 409 `challenge_failed` | the surface |
| 5 | — | CO → CO | — | — | the core | Only a sealed vault can be unlocked, and a trusted unlock also needs the device's Part 2 held by the broker. When that Part 2 is gone the surface regenerates it with the passphrase it holds; neither refusal counts against the passphrase limit. | no sealed vault, none at all or one minted and not sealed: 409 `vault_not_initialized`, not counted [C7/unlock-on-minted-vault-not-initialized]. A trusted unlock that finds no Part 2: 409 `part2_missing`, **not counted**, and never read as `device_not_trusted`: the surface regenerates (step 4) with the passphrase it holds [C7/part2-missing-409-uncounted] | the surface |
| 6 | — | CO → CO | — | — | the core | The broker checks the passphrase by whether the two halves open the principal's sealed vault; init instead seals an empty vault from the minted salts. A wrong passphrase counts against one limit per principal across all its logins, and past it an untrusted unlock is refused; a correctly signed trusted unlock or regeneration is never counted or refused by the limit. | a failed tag: 409 `unlock_failed` with `attempts_remaining`, counted **per principal** across its logins (DEFAULTs 14, 45) [C7/unlock-untrusted]; past the limit: 429 `rate_limited` until the window passes [C7/unlock-attempt-limit]. A correctly signed trusted unlock or regeneration is never counted and never refused by the limit [C7/trusted-unlock-never-counted] | the surface |
| 7 | — | CO → CO | — | — | the core | The unlock belongs to this login and replaces any unlock it held; its hard cap runs from this passphrase entry, and init leaves the login holding an unlock too. An unlock never takes effect on a login that has ended or after its device was revoked. | — | — |
| 8 | SF-CO | CO → SF | HTTPS | 204 | the core | the login holds an unlock. No credential is ever returned to a surface | — | the surface |
| 9 | — | CO → CO | — | — | the core | A create on a new connection that needs the principal's stored credential uses this login's unlock; another login of the same principal is answered 409 `vault_locked` until it unlocks itself. An organisation credential unlocked by its storing administrator works while any login of that administrator holds an unlock, whatever the caller's own, and is otherwise answered 409 `org_credential_locked`. A login that the device revocation switch refuses is answered 403 `device_not_trusted` instead of either code (session-open step 5). A reuse of an existing connection needs no unlock. | — | — |
| 10 | — | CO → CO | — | — | the core | The unlock ends at the vault idle timer or the hard cap, on lock now, when its login logs out or expires, when the device the login is tied to is revoked, at a wipe of the vault, and when the broker restarts. Sessions already open are untouched. | — | — |
| 11 | SF-CO | SF → CO | HTTPS | `DELETE /vault/users/{username}` | a vault administrator (the policy's `vault.admin`) | **The wipe**, in order: the `vault.wipe` line first (step 12); every device of the user revoked as device-trust step 5 revokes one, reason `admin`, the records kept and marked; the user's `vault_user` record deleted (salts, set, index), minted or sealed [C7/vault-wipe-removes-minted]; every unlock of the user purged; every Layer 2a mapping of the user cleared (O30), in the order step 12 gives. Nothing is recovered: the user's next salt read answers initialized false and the user initialises again with the login alone [C7/vault-wipe; C7/vault-wipe-fresh-start]. Live sessions are untouched | 403 `forbidden` without `vault.admin`; 404 `user_not_found`; 409 `vault_wipe_blocked` when the user is the storing administrator of any user-unlocked org credential, `credential_refs` naming them, until each is deleted (its grants revoked first) or stored again by another administrator (O31) [C7/vault-wipe] | the administrator |
| 12 | — | CO → CO | — | — | the core | A wipe the broker cannot record is refused with 500 `internal_error`, and nothing changes. | — | readers of the audit log |

Requirements, by step:

- Step 1 — The core MUST answer the salt read without writing anything: `initialized` false with the salt for a minted
  vault, with no salt for a principal with none [C7/salt-read].
- Steps 2, 4, 6 — The core MUST mint once and answer the same salts on a repeat while unsealed, refuse a mint or an init on a
  sealed vault with `vault_exists` and an init with no mint with `vault_not_minted`, and seal only from the minted
  salts; neither call writes an audit line [C7/salt-mint; C7/salt-mint-repeat-same-salts; C7/init; C7/init-before-mint-refused; C7/mint-and-init-write-no-audit-line]. An unlock or a registration on a minted vault
  MUST be `vault_not_initialized` [C7/unlock-on-minted-vault-not-initialized].
- Step 3 — A surface MUST derive master_hash and `storage_key` with argon2id, `version` 19, at time cost 3, memory
  65,536 KiB and parallelism 4, giving 32 bytes, as the chain vectors `C7/chain-master-hash` and `C7/chain-storage-key`
  carry them, with the encoding of the chain vectors, and MUST finish every derivation before it requests a challenge.
  Graded against the C7 vectors (owed).
- Steps 4–6 — The core MUST refuse a wrong passphrase with `unlock_failed`, count it per principal, and refuse past the limit
  with `rate_limited`; it MUST NOT count a correctly signed trusted unlock or regeneration, nor a `part2_missing`
  answer [C7/unlock-untrusted; C7/unlock-attempt-limit; C7/trusted-unlock-never-counted; C7/part2-missing-409-uncounted].
- Step 7 — The core MUST hold the unlock on the login that made it, replacing any it held, and MUST NOT install an unlock
  into a login that has ended or after the device's revocation purged it [C7/register-holds-unlock; C7/revoke-inflight-unlock-not-installed].
- Storing a regenerated Part 2 — The core MUST accept a regenerated Part 2 only when the halves open the set, only for
  the login's tied device on the allowlist [C7/part2-regenerate; C7/part2-regenerate-revoked-refused].
- Step 8 — The core MUST NOT return a decrypted credential, a key or a Part to any surface. Owed: no fixture can see every
  answer.
- Step 9 — A create that needs the credential for a new connection, a `reuse` that finds no
  candidate included (session-open step 6), and that the device revocation switch does not refuse (a login it refuses
  is answered 403 `device_not_trusted` first, session-open step 5 [owed]), is answered so: from another login of the
  same user it MUST be answered `vault_locked` until that login unlocks itself [C7/vault-locked-other-login]; a
  `user_unlocked` org credential MUST be used while any login of its storing administrator holds an unlock, whatever
  the caller's own, and MUST be answered `org_credential_locked` while none does
  [C1/session-create-org-credential-locked-409]; a reuse of an existing connection MUST NOT need an unlock
  [C7/reuse-on-locked-vault].
- Steps 11, 12 — The wipe MUST write its line first and MUST be refused when it cannot; it MUST refuse while it would strand a
  user-unlocked org credential; it MUST remove a minted vault too [C7/vault-wipe; C7/vault-wipe-fresh-start; C7/vault-wipe-removes-minted]. A wipe or a delete MUST order the audit line, the
  `profiles.yaml` rewrite and the database commit as step 12 says [C7/credential-delete-clears-mappings].

## Refusals and who is told

- Every refusal is the error body (V4) and names no host detail (V11). `unlock_failed`, `part2_missing`,
  `vault_not_initialized`, `vault_not_minted`, `vault_exists`, `challenge_failed`, `vault_wipe_blocked` and, on session create,
  `org_credential_locked` are 409; `device_not_trusted` is 403; none is
  401, which a surface reads as a lost login. A surface of an earlier release meets these codes by
  their status.
- Only the requesting surface learns of an unlock or a refusal. An unlock writes no audit line: vault unlock and lock
  events are deferred. Neither the mint nor init writes one. The wipe is audited (step 12).

## Security considerations

- **The passphrase is never sent.** Untrusted mode sends the whole master_hash over TLS and keeps nothing on the
  device, and the core then holds the unlock up to the hard cap. Trusted mode sends Part 1 only.
- **What device trust buys and does not**: only Part 1 crosses the wire; the device key proves which device is
  unlocking; revoking the device ends its logins. It buys no fewer prompts: every unlock, trusted or not, lasts
  until the vault lock. It does not lock the user out: a revoked device's user can still unlock in untrusted mode.
- **The device proof guards the unlock only**: after an unlock, the login cookie alone opens connections with the
  unlocked credentials and writes to the vault until the vault locks (30 minutes idle, 8 hours at most by default).
  The cookie stays unbound.
- **A password holder can block a user's untrusted unlocks** for the limiter's window by spending the attempts: accepted, since keying the limit per login would multiply the guess budget.
- **A passphrase typed into a client running inside a TSB session is recorded by that session**:
  every TUI passphrase prompt says so.
- **The wipe destroys, it does not recover**: a forgotten passphrase stays unrecoverable; only a vault administrator may wipe, audited first.

## Open items

1\. **How a vault is initialised** — *ruled 2026-10-29 21:07 (G1):* two calls, the mint (`POST /vault/salt`, step 2)
   and init (`POST /vault/init`, step 4), which the plan's one-call init could not be once the ruling had init mint
   the salt its halves are derived from.

3\. **Passphrase change.** No flow; the credential model has none either; a known gap.
