# target-import — preview and confirm a raw target export

| | |
|---|---|
| **ID** | target-import |
| **Purpose** | Preview a supported raw export, then explicitly commit or abort; resume a confirmed receipt without secrets. |
| **Status** | E3b; credential saving requires E4 vault support. |
| **Seams** | C1, C7. |
| **Schemas** | `openapi/tsb.openapi.json`, `schemas/import-receipt.schema.json`, `schemas/error.schema.json`, `schemas/vault.schema.json` |

## Steps

`POST /target-imports` (`importTargets`), JSON with cookie authentication, carries the closed tagged request. Preview and commit supply padded-base64 raw bytes plus explicit format, and for an own import an optional `share` list (absent means shared); commit also supplies the token and required readable-secret choice. Abort supplies the token only. The fourth branch, `TargetImportResumeRequest`, supplies exactly `action: "resume"` and `import_id`: no token, export, unlock or new choice. Preview returns required public `import_id` beside the opaque token; a surface keeps the ID from preview onward. Every progress/conflict/result repeats it. Field shapes and response definitions are in OpenAPI and the schemas above.

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | SF-CO | SF → CO | HTTPS JSON | `TargetImportRequest` | Cookie principal | Authenticate → Origin → closed envelope. Preview/commit then enforces destination (own under `target.private` if `share` present, shared under `target.edit` if absent) and org permission before export decoding. Abort derives metadata from its token; resume derives it from a caller-owned receipt, never a new choice. | Ordered Refusals below. | Caller. |
| 2 | — | CO → CO | — | — | the core | The core checks the caller's rights and the destination's source and owner against the current targets of that destination; a refusal is a fixed safe error. | Destination/filter/validation refusal. | Caller, fixed safe error. |
| 3 | — | CO → CO | — | — | the core | On preview and commit the core decodes the export and checks the declared format's signature, version and container before parsing it in full within its bounds; it then plans each row, giving a new target a fresh ID, and reports invalid rows as skips. | Unsupported signature 422 import_format_unsupported; recognized malformed input 422 invalid_request; invalid rows reported as skips. | Caller. |
| 4 | SF-CO | CO → SF | HTTPS JSON | 200 `TargetImportPreview` | Core | End preview with required public import ID, opaque token, previewed IDs/counters/definitions/mapping rows and credential metadata; no mutation. Drop request/secret buffers. | — | Caller only, no-store. |
| 5 | — | CO → CO | — | — | the core | On commit, abort and resume the core handles one request per import ID at a time and looks only at the caller's own import: a resume with none is 409 `import_preview_stale`, a new commit overlapping an unfinished import of the same caller and destination is 409 `import_conflict` naming that import, and an abort never undoes a commit. | No receipt for resume caller: 409 import_preview_stale. Overlap: 409 import_conflict naming existing ID/progress. Other caller learns no receipt. | Caller. |
| 6 | — | CO → CO | — | — | the core | A new commit must carry the previewed export byte for byte and still match the plan as it stands now, or it is refused as stale with no effects; its save or discard choice, destination and any vault unlock a new store needs are checked here. A resume skips this and keeps its recorded choice and target IDs. | Stale preview or ordinary new-store refusal; no new effects. | Caller. |
| 7 | — | CO → CO | — | — | the core | A commit becomes durable in one step: on save the stored credentials and the import's record together, otherwise the record alone. From then on a resume by `import_id` needs no export, token or unlock. | 500 progress/import ID; never infer commit from audit alone. | Caller. |
| 8 | — | CO → CO | — | — | the core | The core publishes all the import's targets at once and leaves unrelated targets in place; a target already published by this import is never written twice, and a conflicting current state is neither overwritten nor brought back. | Conflict/storage error with actual progress/import ID. | Caller. |
| 9 | — | CO → CO | — | — | the core | Each target the import lands is audited before the core waits for it to be listed; a failed audit answers 500 with the targets kept and the audit reported missing, and a resume never repairs it. | 500, targets retained, audit missing, import ID. | Audit; caller on failure. |
| 10 | — | CO → CO | — | — | the core | On a personal save the core maps each stored credential to its targets only where the caller has no mapping, keeping and reporting an existing one; an org save, a discard or an import without a readable secret maps nothing. | 500 distinguishes pending mapping from success. | Caller with import ID. |
| 11 | — | CO → CO | — | — | the core | After the audits the core waits once for the whole batch to be listed, within the bound of a single target write; past it the answer is 503 `inventory_unavailable`, and an audit failure takes precedence with 500. | 503 pending; audit failure takes precedence with 500. | Caller with import ID. |
| 12 | — | CO → CO | — | — | the core | The core records how far the import got; if it cannot, it reports the progress as partial or unknown, never as success. | Failure reports partial/unknown progress, never false success. | Caller. |
| 13 | SF-CO | CO → SF | HTTPS JSON | `TargetImportResult` or `TargetImportFailure` | Core | Required import ID in every result/progress/conflict; actual targets/refs/losses/effects. Forget raw/secret buffers. A missing receipt for this caller is stale with no foreign progress. | Registered codes/statuses only. | Caller only, no-store. |

The core MUST enforce the ordered gates and bounded parser before any mutation [C1/target-import-cross-origin-403; C1/target-import-scope-forbidden-403; C1/target-import-org-forbidden-403]. It MUST implement preview, every explicit confirmation branch and receipt-only resume through this same capability [C1/target-import-preview-no-write; C1/target-import-discard; C1/target-import-abort; C1/target-import-no-secret; C1/target-import-save-personal; C1/target-import-save-org; C1/target-import-resume-after-restart-no-duplicate].

For a shared import, before preview or commit reveals any definition or makes any mutation, the core MUST check each planned create and update against the caller's `target.edit` `targets:` filters and, for an update, check the matched existing target as well. If any row or matched target fails, refuse the entire import with 403 `forbidden`, fixed text and no row detail. An invisible matched target is never revealed; an out-of-filter match and an out-of-filter create receive the same answer [C1/target-import-scope-forbidden-403]. Own imports skip shared filters; a named non-owner never imports into another user's targets.

The core MUST follow steps 5–12's store/receipt/swap/audit/mapping/index order and report durable partial effects without claiming rollback [C1/target-import-partial-failure; C1/target-import-retry-idempotent; C7/import-save-profile-mappings; C1/target-import-resume-after-restart-no-duplicate]. Provider tests are owed where the fixture registry says so.

## Refusals and who is told

The error registry and OpenAPI responses own the error codes and statuses.

| Condition | HTTP / code |
|---|---|
| No valid login | 401 `unauthenticated` |
| Foreign Origin | 403 `forbidden`, before envelope/body processing |
| Request body larger than the bound derived from `import.max_bytes` | 422 `invalid_request`, fixed text, at body read: after authentication and Origin, before the envelope is parsed |
| Invalid closed envelope/action fields/types or choice/destination/class combination | 422 `invalid_request`, before destination/org permission |
| Missing destination right or org save right | 403 `forbidden`, after envelope and before decoding |
| Invalid base64 | 422 `invalid_request`, after permissions |
| Decoded export exceeds `import.max_bytes` | 422 `invalid_request`, fixed text |
| Signature/container/version/encoding not recognized for declared format: missing XML 3.0 root, unsupported Tabby version, SecureCRT INI, archive or binary | 422 `import_format_unsupported` (new), before full parsing |
| Recognized container with syntax, duplicate-key or document-bounds failure | 422 `invalid_request` |
| New store with absent vault / this login's unlock / broker key for chosen broker-unlocked class | 409 `vault_not_initialized` / `vault_locked` / `broker_unlock_unavailable`; resume stores/seals nothing and needs no unlock/key |
| Occupied credential reference outside owned receipt | 409 `credential_exists` |
| Bad/foreign/expired preview token, restart, changed exact bytes/preview plan; resume with no retained receipt for this caller | 409 `import_preview_stale` (new), no foreign receipt disclosure |
| Readable credential but commit omits `credential_choice` | 422 `invalid_request`, fixed text, after parse and stale check; a choice supplied when no readable credential exists is ignored and the result's choice is `none` |
| Conflicting confirmation/abort/current state or new commit overlapping incomplete retained receipt of same caller and destination | 409 `import_conflict` (new), required existing import ID/progress for overlap |
| Storage, audit, mapping or receipt failure | 500 `internal_error`, actual known progress/import ID |
| Required inventory validation unavailable; audited publication's apply exceeds bound | 503 `inventory_unavailable`, actual known progress/import ID where effects occurred |

This table is in evaluation order: authentication → Origin → body bound → envelope → destination/org permission → decoding → container recognition → full parsing. Resume resolves the caller-owned receipt after the envelope to obtain its destination/recorded choice; it never decodes an export or validates an old token. Different single-target precedence remains target-write's. No permission failure falls back to another list/tier. Unsupported rows and ambiguous refs are skips, not new error codes.

**Wire-shape detail — Revision 3 item 10.** `TargetImportCredentialPreview` is closed and requires `reference` (`common.credential_ref`), `kind` (`common.credential_kind`), bounded `login_name` (`common.login_name`, metadata not a secret), `target_ids` (array of `common.id`). `TargetImportProgress.credentials_stored` is an array of closed `{reference, layer, kind, target_ids}` objects, with existing `common.credential_ref`/`common.credential_layer`; use the same layer enum as credential-choice candidates. Every progress object requires `import_id`. `TargetImportPreview` and every `TargetImportResult` expose it directly beside their other fields; every conflict includes authorized progress repeating it. For overlap, it is the **existing incomplete** import's ID. The token stays opaque; a client retains the public ID from preview onward rather than parsing the token.

Only the authorized caller receives progress. `error.import_progress` is allowed for `internal_error`, `inventory_unavailable`, and `import_conflict`, required on conflicts that report this caller's import. No other error discloses receipt existence. Missing/foreign/expired receipt is the same stale response. The operator sees existing target/credential audits and loader diagnostics by ID/source, never a path. No import-summary event; missing target audit is reported, not repaired. All answers are no-store and safe fixed error text [C1/target-import-errors; C1/target-import-never-echoes-secrets; C1/target-import-resume-after-restart-no-duplicate].

## Format recognition, parsing bounds and common mapping

The `format` enum is explicit: byte signatures validate that declaration rather than silently selecting a different importer. No filename extension is trusted. The container/signature/version check runs before full document parsing: unsupported recognition (including XML without the VanDyke 3.0 root, a Tabby version outside 1/2, archive or binary) is `import_format_unsupported`; a recognized container whose syntax, duplicate keys or document bounds fail is `invalid_request`. Invalid base64 remains invalid_request at decoding. Recognition never silently switches importers. The four mapping tables below describe supported inputs, not all releases or configurations of the named products.

**Limits:** decoded bytes bounded by `import.max_bytes` (by default 4 MiB, a deployment setting); input entries by `import.max_entries` (by default 5000, including skipped rows); YAML nesting depth `import.max_yaml_depth` (by default 32, a deployment setting). The request body itself is bounded by the base64 length of `import.max_bytes` (four thirds of it, rounded up to a multiple of four) plus a fixed envelope allowance of 64 KiB; a larger body is refused 422 `invalid_request` at body read, so the core never allocates past the bound [owed]. Every mapped field obeys its existing schema bound. Schema/config owners define fields/ranges without schema defaults. Preview TTL by default 10 minutes (`import.preview_ttl`); receipt retention by default 7 days (`import.receipt_retention`). Core enforces bounds without plaintext body spooling or unbounded decoded allocations [owed].

Foreign display name maps to `name`; decoded folder path segments join `/` into `group`, omitted at root; no folder tags. Extract a native reference before generating a TSB ID. The qualified lookup tuple is `(format, destination, source_ref)`, exact strings after format decoding, only in `tsb` or this caller's private source. Missing refs skip as `missing_source_ref`; all ambiguous export/destination matches skip as `ambiguous_source_ref`, while other rows proceed. Unknown/invalid rows skip/report without saving their credentials. Two unrelated exports' equal native refs intentionally match in the same list. Changes are previewed before commit [owed].

### Tabby mapping table

Password: `options.password`; inline private key: none.

**Recognition/version/encoding:** one UTF-8 YAML mapping, config `version: 1` or `version: 2`, `profiles` sequence. Version 1 uses literal group strings; version 2 uses `groups` with IDs/parent links. LF/CRLF accepted. A whole-config-encrypted form has `encrypted: true`, encrypted `vault` and no readable profiles: it is outside the supported readable-profile export, not a request for a Tabby passphrase. Recognize from bytes, never a client filename. Duplicate YAML keys are malformed.

**Native reference:** nonempty `profiles[].id`; preserves identity under rename/move in the researched format. No invented host/name/row-number fallback. Mapping fixture `C1/target-import-preview-tabby`.

| Source field or form | Mapping / handling | Evidence |
|---|---|---|
| Re-import update ownership | Overwrite/remove this format's `name`, `group`, `type`, host/port/SSH-user and carried SSH options (`auth`, `x11`, `skipBanner`, `agentForward`, algorithms members, forwardedPorts, keepaliveInterval/keepaliveCountMax) or carried Telnet stream/input options. Remove an owned field absent from the export; root removes group. Omitted port removes the stored port and the effective protocol default applies. Preserve tags/vendor/own prompt and presence/last_seen/unmapped options/private_owner/import_ref; no wholesale options replacement. Foreign jumpHost/readyTimeout are dropped, so preexisting TSB values remain unmapped and unchanged. | Revision 3 item 3 with items 6/8 |
| `profiles[].id` | Persist as `import_ref.source_ref`; new TSB ID generated separately. | T-primary |
| `type: ssh`, `type: telnet` | Same target type. `serial` skips `local_serial`; local/plugin/other types skip `unsupported_type`. Builtin/template profiles are not connectable imported targets. | T-primary; ruled loss policy |
| `name` | `name`, existing text bound/control rules. | T-primary |
| `group`, `groups[].id/name/parentGroupId` | Resolve folder ancestors, join display-name segments `/`. Version-1 literal/nonmatching group string remains literal as researched; absent/null/empty means root. No folder tags. Cycles/invalid row metadata cannot be followed indefinitely. | T-primary claim |
| SSH `options.host/port/user` | Same SSH options; absent port omits the stored field and uses effective default 22; login name is also used for a carried password's store metadata. | T-primary; Y-authority |
| SSH `readyTimeout` | **Drop/report `unsupported_option`**: no inventory schema field/bound; no field is added in this release. Supersedes the research's carry/convert recommendation. | Revision 3 item 8 |
| SSH `jumpHost` | **Drop/report `unsupported_option`**: a foreign Tabby profile ID is not a TSB ID; no remapping/route inference. | Revision 3 item 6 |
| SSH `options.password` | Clear legacy/manual password: readable carried secret, extracted only in memory, never copied into YAML/results. | T-primary; baseline credential handling below |
| SSH `options.privateKeys` | Paths/file URIs → `key_file_reference`; `vault://` → `unreadable_credential`; strip all. Never read a path or decode a Tabby vault. | T-primary |
| Nonempty encrypted top-level `vault.contents` with readable profiles | Foreign vault unavailable without user secret; report unreadable credentials without claiming per-profile ciphertext-to-password resolution. No master-password API. OS-keychain-only secrets are absent from the file and cannot be fetched. | T-primary |
| Telnet `host/port` | Same Telnet fields; omitted stored port uses effective default 23. No account field in Telnet target. | T-primary; Y-authority |
| `proxyCommand`, scripts/login scripts, macros, startup hooks | Drop/report each unsupported option, never carry/run. Includes Telnet expect/send secrets; no script inference or password harvesting from script text. | — |
| UI icon/color/weight/terminal settings; SSH input/proxy settings without TSB field; group defaults; `reuseSession`; any other foreign option | Drop/report structurally per option; never use imported values to execute or silently invent another target field. `reuseSession` is not operational. | T-primary; ruled allowlist |
| Serial `port`, baud/data/parity/flow settings | Entire client-local serial row skipped; no serial path or options are published. | T-primary; ruled local-serial refusal |

### SecureCRT mapping table

Password fields: `Password V2` and legacy `Password`; inline private key: none.

**Recognition/version/encoding:** only one XML 1.0 UTF-8 settings export, optional UTF-8 BOM, root **`<VanDyke version="3.0">`**, with a `Sessions` key hierarchy. Accept LF/CRLF as XML text. Other root/version/encoding/container is unsupported. Standalone typed session INI has no name/folder/reference in its bytes and is **`import_format_unsupported`**, not a host-derived target. No archive input. Disable entity/DTD resolution.

**Native reference:** XML-decoded `key/@name` path strictly under `Sessions`, including the session leaf, joined `/`. Display name is the leaf; `group` is its ancestor path. No UUID exists; rename/move makes a new source reference and leaves the earlier TSB target in place. `Is Session` and `Protocol Name` distinguish sessions from folder/default data. `Default` is a template, not a target. Fixture `C1/target-import-preview-securecrt`.

| XML property (`name`) or structure | Mapping / handling | Evidence |
|---|---|---|
| Re-import update ownership | Overwrite/remove SecureCRT-owned name/group/type/host/port/SSH-user and mapped keepaliveInterval/x11/agentForward. Owned omitted fields are removed (disabled/absent mapped keepalive removes its override); root removes group and absent port uses the effective protocol default. Preserve tags/vendor/own prompt and presence/last_seen/unmapped options/private_owner/import_ref. SSH1 is skipped, never an update to SSH2. | Revision 3 items 3/7 |
| `Sessions` nested `key` names | Leaf → `name`, ancestors → `group`, full decoded path → source reference. Root has no group. | S-primary claim |
| `Is Session` | 1 identifies a session; 0/folder/default data does not create a target. | S-primary claim |
| `Protocol Name` | Only **SSH2** → `ssh`; **SSH1** skips/reports `unsupported_type`. Telnet → `telnet`; Serial skips `local_serial`; Telnet/SSL, RDP, SFTP, RLogin, TAPI, Raw, Local Shell and unknown kinds skip `unsupported_type`. No silent protocol upgrade. | S-primary claim; ruled loss policy |
| `Hostname` | `options.host` for SSH/Telnet. | S-primary claim |
| `[SSH2] Port` | `options.port` if present; absent stored port uses effective default 22. No SSH1 row imports. | S-primary claim |
| Telnet `Port` / `[Telnet] Port` | `options.port`, default 23 if absent. | S-primary claim |
| SSH `Username` | `options.user`; account metadata for carried credential, not a public target record field. | S-primary claim |
| `Password`, `Password V2` | Credential fields only. Baseline is `unreadable_credential`; the isolated bytes-only decoder DEFAULT below upgrades a verified readable value to a carried secret. Never copy ciphertext into targets/answers. | S-primary for feature; **S-secondary** for algorithms |
| `Credential Title` | External global-manager reference → `unreadable_credential`; do not resolve it. | S-primary claim |
| `Identity Filename`, `Identity Filename V2` | Strip/report `key_file_reference`, without path expansion or access. | S-primary claim |
| `Firewall Name`, cipher/MAC/KEX lists, compression/forward tables | No documented safe 1:1 TSB mapping in the research; drop/report, never invent a jump-host ID or algorithm translation. | S-primary claim; ruled allowlist |
| Logon Script, Use Script File, Expect Send/Expect Send V2, Automate Logon | Drop/report individually, never execute or mine script text for a login. | — |
| Emulation, logical rows/columns, description, other unmapped fields | Drop/report; no copying UI settings into target options or profile defaults. | S-primary claim; Y-authority |
| Serial device/baud/parity/flow properties | Whole row skipped as local serial, never a broker-device request. | S-primary claim |

Where researched alias properties coexist inconsistently, the provider cannot invent a winner; malformed/invalid entry handling reports the row instead of silently selecting settings. Such inputs are not a broadened promise of every SecureCRT configuration.

### MobaXterm mapping table — secondary-source observed dialect

Password: none readable; inline private key: none.

**Recognition (M-primary container claim):** one `.mxtsessions` bookmark export or INI configuration whose bytes contain `[Bookmarks]` / `[Bookmarks_<N>]`, `SubRep=`, `ImgNum=` and bookmark lines `name=#<icon>#<type>%...`. No format-version header exists; support is the **observed signature/positional dialect**, not a fabricated product-version range. Filename and icon number do not select the protocol. Research's encoding rule is UTF-8 first (optional UTF-8 BOM), otherwise Windows-1252; LF/CRLF text parsing, with native sample CRLF. Unsupported containers/encodings are refused, not guessed into another importer.

**Parsing and identity:** split a bookmark at its first `=`; RHS `#` blocks give protocol block `h[2]`; its `%` fields are `p`. Display key is the left side with trailing spaces before `=` removed. `SubRep` backslashes become `/` for both group and reference. Reference is that folder plus display key, or display key at root. Section numbers/icons are not references. Duplicate keys remain visible to ambiguity handling, not an INI parser's last-write-wins collapse. There is no immutable UUID; rename/move changes reference. Folder/reference rules **rest on secondary evidence** as required by the ruling. Fixture `C1/target-import-preview-mobaxterm` uses sanitized samples; the orchestrator still owes a real export check before release.

| Observed source | Mapping / handling | Evidence |
|---|---|---|
| Re-import update ownership | Overwrite/remove observed-format-owned name/group/type/host/port/SSH-user/x11/agentForward; absent/empty mapped values remove their owned field, with empty port using the effective protocol default. Preserve tags/vendor/own prompt and presence/last_seen/unmapped options/private_owner/import_ref. No inferred gateway, script or proxy field becomes owned/mapped. | Revision 3 item 3; positional mapping still M-secondary |
| Section `SubRep`, bookmark key | `/`-joined `group`, key → `name`, folder/key → `import_ref.source_ref`. Root omits group. `ImgNum`/section suffix ignored as UI metadata, not identity. | **M-secondary** observed mapping; M-primary container context |
| `p[0]` | 0 SSH, 1 Telnet; 8 local serial skipped; RDP/VNC/local/file/browser/Mosh/SFTP/FTP/WSL/unknown types skipped `unsupported_type`. | **M-secondary** |
| SSH/Telnet `p[1]`, `p[2]` | Host, numeric port; empty port omits the stored field and uses effective SSH 22/Telnet 23. | **M-secondary**; Y-authority bounds |
| SSH `p[3]` | `options.user`, omitted if empty. Telnet same-position user is unsupported and reported, not a Telnet account field. | **M-secondary**; Y-authority |
| SSH `p[6]` | Compression flag has no corresponding TSB boolean field; drop/report. | **M-secondary** |
| SSH `p[7]`, startup macro `h[4]` | Drop/report startup command/macro; never execute. | **M-secondary** |
| SSH gateway `p[8..10]` | Drop/report per option; raw foreign host/user/port is not a TSB `jumpHost` ID. No implicit target creation or routing. | **M-secondary** |
| SSH `p[14]`, `p[15]` | Target/gateway key-file references: strip/report `key_file_reference`; no variable expansion or file read. | **M-secondary** |
| Proxy `p[18..21]`, sidebar/display/remaining fields | Drop/report per unmapped option. No proxy command, automatic gateway or guessed keepalive conversion. | **M-secondary** |
| `h[3]` terminal/font/display block, `h[5]` comment, `h[6]` color | Drop/report. Research suggests a possible Telnet backspace mapping but does not establish a required mapping; no unsupported display setting reaches YAML. | **M-secondary**; ruled drop-without-supported-field policy |
| `.mxtsessions` credentials | Research says none exported; key-file references alone carry no secret. Never fetch Registry credentials. | M-primary/M-secondary labels as in research |
| INI `[Passwords]`, `[Credentials]` | Credential fields are stripped and reported unreadable; no password is carried. | M-primary feature; **M-secondary** cipher/context |
| Serial COM/baud/data/parity/flow fields | Whole row skipped `local_serial`; no mapping to a broker-local serial device. | **M-secondary**; ruled local-serial skip |

### Plain YAML mapping table

Password: none; inline private key: none.

**Recognition:** one YAML document, root sequence of TSB target definitions or one target mapping; UTF-8 text. No wrapper with an inferred export format, archive or multi-file path is accepted. Duplicate keys are malformed. Each entry's `id` is its source reference, never a request to use/replace that TSB ID. Native target fields/limits come from the corpus and the inventory schema; retain its scalar-text mapping at string-typed keys. This input is TSB target YAML, not Tabby's config wrapper or a client-generated conversion protocol. Fixture `C1/target-import-preview-yaml`.

| Source field | Mapping / handling | Evidence |
|---|---|---|
| Re-import update ownership | Overwrite/remove YAML-owned name/group/type/host/port/SSH-user and the explicitly carried known timer/size/inert option fields. An owned field absent from the entry is removed; omitted port uses effective protocol default. Preserve all other keys, including tags/vendor/last_seen/unmapped options/private_owner/import_ref. Own prompt is preserved when absent; explicit YAML own prompt, empty included, is the exception that replaces it and detaches. YAML tags/vendor initialize creates but remain unchanged on updates. | Revision 3 item 3 plus existing own-prompt exception |
| `id` | Exact decoded reference → core-owned `import_ref.source_ref`; independent generated/retained TSB ID. Missing/unusable skips; duplicates all ambiguous. | Y-authority |
| `type`, `name`, `group`, `tags` | Supported fields within existing bounds; tags initialize creates but are preserved on re-import updates. No folder tags. Client-local serial rows skipped, unsupported kinds reported. | Y-authority; ruled import policy |
| SSH/Telnet `options.host`, `options.port`, SSH `options.user` | Same target semantics and defaults as inventory schema; no millisecond conversion for TSB YAML. | Y-authority |
| `vendor` | Open `common.id` pointer on create, no inference; preserve existing vendor on re-import update. | — |
| Explicit `prompt_pattern`, including `""` | Own pattern, detached; absence on re-import preserves previous presence/value. No effective pattern accepted as own. | — |
| `discovered_by`, `share`, `owner`, prior import provenance | Destination source/owner/share list/provenance are core-owned; never trust an export to select another destination, set a share list, or overwrite another format's identity. Original export ID remains this YAML source reference. | — |
| Secret/credential fields forbidden by inventory schema; scripts/macros/proxy commands; unknown keys | Do not persist them. Inventory schema is not a plaintext credential-export dialect. Report invalid/unsupported row/field according to the common parse/loss rules; no invented inline-key or credential-reference resolution. | Y-authority |

An import's share list, or its absence, is its destination, not export data: every target the import writes, created or updated, takes it, and an export's own `share` or `owner` key is never read.

## Baseline credential handling and confirmation

Only credentials attached to valid carried target rows participate in save. A carried password must pass existing vault kind, login-name and secret validation. No supported format carries an inline private key. Imported username/secret values are never target audit values. Existing schemas own those bounds; this protocol adds no foreign master-password field or key-file capability.

The core MUST extract a readable clear carried secret in request memory, remove it from every target representation, and request explicit save/discard confirmation before effects [C1/target-import-save-personal; C1/target-import-discard]. Foreign credentials requiring a user secret or external state MUST be reported `unreadable_credential`; key-file references MUST be reported without paths or reads [C1/target-import-key-file-report; C1/target-import-no-secret; C1/target-import-never-echoes-secrets]. Vendor-encoded bytes default to unreadable in this baseline; the next isolated section is the sole exception under the operator-question DEFAULT.

Personal save stores one entry per distinct `(kind, login name, secret)` **within the import**, references `import-<short import id>-<n>`, compares only in memory, and never deduplicates by decrypting existing vault entries. Personal Layer 2a maps only after sealed entries/targets exist; a different existing mapping remains and preview reports `keep`, result `kept`. Both carry the newly imported reference, not the old mapping. On resume an existing mapping equal to the planned reference reports `mapped`. No row is `ambiguous` in this release: the core defines no condition that produces it, and the value stays in `plan_mapping` and `TargetImportMapping` only so a later release can define one; a surface renders it if it ever appears. Re-import with a changed secret creates another entry, preserves the earlier ref and keeps any existing mapping. Org save uses explicit org/class and `vault.admin`, with no map/grant. The core MUST preserve these boundaries [C7/import-save-profile-mappings; C1/target-import-save-org].

A new store needs initialization and this login's unlock under the real vault lock. Once seals and the complete receipt commit, resume uses the receipt without token/export/unlock/material or another credential store, including after restart/preview expiry. A stale preview without a durable receipt still requires a fresh preview; no receipt for this caller is stale. Recorded choice/destination/class govern resume, never a new confirmation choice. No cross-store rollback or exactly-once audit is promised. Target audits follow publication; a missing one is reported, not repaired. The core MUST communicate the actual known stages using `TargetImportProgress` [C1/target-import-save-vault-locked-409; C1/target-import-partial-failure; C1/target-import-retry-idempotent].

## Optional policy section — bytes-only vendor-password decoding DEFAULT

| Credential form | Research algorithm claim; treatment | Source label |
|---|---|---|
| MobaXterm with master password; Tabby vault; passphrase-protected SecureCRT | User-secret-dependent, unreadable; no foreign master-password API. | T-primary / S-primary / M-primary feature claims; secondary details remain labeled |

## Security considerations

- Surfaces MUST hold the user-supplied export only for the active request, forget it after the answer and reacquire it for commit; neither surface nor core follows export key paths. Existing unlock flows are used before resending, with no foreign master-password input [C1/target-import-surface-memory; C1/target-import-key-file-report].
- The core MUST apply membership and owner state on own targets and current disabled-account checks consistently despite stale index data. Being named or session visibility does not imply a credential, unlock, session-create permission or target-filter bypass; admin grants/forced recording retain their selectors. Non-owner allowed session viewers receive target ID only [C1/target-private-owner-only; C1/target-private-disabled-owner; C1/target-private-grant-resolution; C1/target-private-session-disclosure].
- No host path, PID, host context, parser excerpt, key filename or raw foreign row appears northbound. New IDs, source refs, locators and field reports are bounded data, rendered as text, not markup/terminal escapes. No import opens a session, probes a target, executes a command, or changes the worker's connect-time broker-host refusal [C1/target-import-never-echoes-secrets; C1/target-import-unsupported-rows].
