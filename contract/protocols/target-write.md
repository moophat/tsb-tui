# target-write — create, replace, read and delete a target definition

| | |
|---|---|
| **ID** | target-write |
| **Purpose** | A principal edits the eight target fields through the public API; the core writes its own source and waits for the index. |
| **Status** | E4 |
| **Seams** | C1 |
| **Schemas** | `openapi/tsb.openapi.json`: `createTarget`, `getTargetDefinition`, `replaceTarget`, `deleteTarget`, `TargetDefinition`, `TargetRecord`, `TargetWriteRecord`, `Me.permissions`; `schemas/error.schema.json` |

Paths above are relative to `contract/`. Fixtures below are under `contract/fixtures/`.
The operator's target-write direction and the orchestrator's revision 2 rulings govern this flow. `target.edit` governs shared writes, while `target.private` governs the enabled caller’s own-target writes (owner only). Neither is implied by `*` or by the other. Shared writes use the existing target filters; own-target management is independent of shared filters.

## Steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | SF-CO | SF → CO | HTTPS | `POST /targets`, body `TargetCreateRequest`; `PUT /targets/{id}`, body `TargetDefinition`; `DELETE /targets/{id}`; `GET /targets/{id}/definition` | the cookie's principal | authenticate, check Origin, check `target.edit` or `target.private`, check no query parameter (422), then kind right on create (`target.private` for `share`, `target.edit` without); body id equals path id on PUT | 401 `unauthenticated` without cookie; 403 `forbidden` without permission; create and replace only: 422 `invalid_request` for query parameters, shape, secret keys, telnet user, supplied own id, or mismatched id [C1/target-create-secret-field-422; C1/target-replace; C1/target-write-query-parameter-422; C1/target-share-create-refusals] | caller |
| 2 | — | CO → CO | — | — | the core | On a replace, a delete or a definition read, the core checks that the id exists, is visible to the principal and comes from a source edited through TSB, and that the principal holds the right for where it lives: `target.edit` with matching target filters for a shared target, `target.private` as its owner for an own target. An absent and an invisible id are answered alike. A create names no existing target, so these id checks do not apply to it: a shared create is allowed only for a definition inside the caller's target filters, and an own-target create is checked against no target filter. A shared create without an id, and every own-target create, gets an id the core generates; a supplied shared id is checked against every existing target when the target is written. | 404 `target_not_found` alike for absent/invisible (a core test owed); 403 `forbidden` without destination permission, a named non-owner [C1/target-share-write-owner-only], outside filters [C1/target-create-outside-filter-403; owed], or another source [C1/target-edit-other-source-403; C1/target-definition-read]; definition read: 503 `inventory_unavailable` if visibility cannot be decided (a core test owed) | caller |
| 3 | — | CO → CO | — | — | the core | Create and replace are validated as any target definition; replace sets the editable fields and keeps `vendor`, the own `prompt_pattern` and `share` when omitted, a null `vendor` clears it, a null `prompt_pattern` or `share` is invalid, an empty `prompt_pattern` detaches, an absent port means 22 for ssh and 23 for telnet, and changing ssh to telnet drops `user`. The definition read returns only the editable fields, and the last write wins. | create and replace only: loader refusal 422; definition read returns only the editable fields [C1/target-definition-read]; mapping and preservation owed (a core test) | caller |
| 4 | — | CO → CO | — | — | the core | A create whose id any target already holds, from any source, is refused 409 `target_id_taken` and writes nothing; a replace or delete checks again, at the moment of writing, where the target lives and who owns it. | create id held anywhere: 409 `target_id_taken`, nothing written [C1/target-create-id-taken-409]; absent/other source: 404/403 [C1/target-edit-other-source-403]; disk/lock cases owed (core tests) | caller |
| 5 | — | CO → CO | — | — | the core | Every landed write, a no-op update included, is audited by field names; when the audit fails the core answers 500 `internal_error`, the change has taken effect, and a client re-reads before retrying. | audit failure: 500 `internal_error`, change took effect and audit line is missing; takes precedence whatever the index does; client re-reads before retrying; the landed change remains [owed] | audit log; caller on failure |
| 6 | — | CO → CO | — | — | the core | The core answers a write only once the change is listed, waiting at most 5 seconds; past that it answers 503 `inventory_unavailable`: the change took effect and is audited but is not yet listed. | after 5 s: 503 `inventory_unavailable`; the change took effect and is audited but is not yet listed; reload/restart indexes it [C1/target-write-index-timeout-503; owed] (core tests owed) | caller |
| 7 | SF-CO | CO → SF | HTTPS | 201/200 `TargetWriteRecord`, 200 `TargetDefinition`, or 204 | the core | create/replace record equals indexed GET apart from `login_hint`, which a write answer never carries; delete removes target; existing sessions remain open [C1/target-create; C1/target-replace; C1/target-delete; C1/target-definition-read] | — | caller |

For `GET /targets/{id}/definition`, steps 1–2 check authentication, Origin, target permission, no query parameters, visibility, filters where applicable, and where the id lives. Once allowed, read the file (the read side of step 3) and return
only `TargetDefinition` in step 7 [C1/target-definition-read]. The read never performs steps 4–6; unavailable
visibility answers 503 `inventory_unavailable` [owed]. Request-shape and loader 422 refusals apply only to
create and replace, never delete or the definition read.

Requirements: the core MUST enforce steps 1–2 [owed]; MUST perform
steps 3–4, and the file write that follows them, under the existing inventory writer rules [owed]; MUST
audit every landed write before the index wait (step 5), including a no-op update, with field names only on create
and update and no fields on delete [owed]; MUST wait for apply with the
bound in step 6 only after the audit line is written [C1/target-write-index-timeout-503; owed]. The definition read MUST
never return keys outside `TargetDefinition` [C1/target-definition-read].

## Share list and generated IDs

Create kind is chosen by the presence of `share` in the body: present makes the caller's own target under `target.private` (owner must be in the list, no duplicate, existing accounts only, no kind entries); absent makes a shared target under `target.edit`. Shared creates with no ID and every own-target create use the ruled `tsb-create-target-id` HMAC allocation with a fresh 16-byte random input, checking all target files under the inventory lock. A supplied own ID or supplied shared ID beginning `g-` is invalid (422); old host-written files remain loadable. PUT keeps a required, immutable path-equal ID; on an own target, omitted `share` preserves the stored list, while `share` on a shared target is 422. Any query parameter on create, replace, delete or definition read is 422 `invalid_request`. There is no move between shared and own targets and no change of owner: copy and delete are separate actions. Writes audit the selected shared or validated owner source with field names only before the index wait; existing sessions live on.

## Vendor prompt catalogue

The catalogue is read-only product data shipped with the core release. Any authenticated principal may list or read templates; there is no instance template write, inferred vendor, generic fallback, personal overlay or template audit. A missing own `prompt_pattern` follows the release template named by `vendor`; a present pattern, including empty, detaches. The core validates bounds and characters without compiling or acting on patterns. The patterns below are proposed product data, synthesized from the labeled research claims, and require release review.

| Vendor ID | Pattern — **proposal** | Research's source label / example basis | Known limitation |
|---|---|---|---|
| `cisco-ios` | `[A-Za-z0-9._-]+(\([A-Za-z0-9._-]+\))?[>#]` | **Primary claim:** Cisco IOS/IOS-XE CLI command-mode documentation; `router>`, `router(config-if)#`. Pattern synthesized. | Custom prompts/spaces/ROMMON excluded; single-token output can resemble prompt. |
| `cisco-ios-xr` | `[A-Za-z0-9]+/[0-9A-Za-z]+/[0-9A-Za-z]+/[0-9A-Za-z]+:[A-Za-z0-9._-]+(\([A-Za-z0-9._-]+\))?#` | **Primary claim:** Cisco IOS XR “CLI Tips, Techniques, and Shortcuts”; `RP/0/RP0/CPU0:router#`. Pattern synthesized. | Excludes sysadmin-VM prompt form without the slash prefix. |
| `cisco-nxos` | `[A-Za-z0-9._-]+(\([A-Za-z0-9._-]+\))?[>#]` | **Primary claim:** Nexus NX-OS Fundamentals, command modes; `switch(config-vrf)#`. Pattern synthesized. | Custom prompt and underlying shell excluded; single-token false positives possible. |
| `juniper-junos` | `[A-Za-z0-9._-]+@[A-Za-z0-9._-]+[>#]` | **Primary claim:** Junos CLI User Guide, operational/configuration modes. Pattern synthesized. | Excludes root C-shell `%`; email-like output can resemble a prompt. |
| `arista-eos` | `[A-Za-z0-9._-]+(\([A-Za-z0-9._,:+-]+\))?[>#]` | **Primary claim:** Arista EOS User Manual, CLI command modes and interface ranges. Pattern synthesized. | Excludes custom timestamps/spaces and Bash; prompt-like single-token output possible. |
| `huawei-vrp` | `(HRP_[MS])?(<[A-Za-z0-9._-]+>\|\[[~*]?[A-Za-z0-9._/-]+\])` | **Primary claim:** Huawei VRP command views and USG HRP prompt indicators. Pattern synthesized; table escape before alternation pipe is Markdown only. | Nonmatching sysname characters excluded; standalone XML tags/bracketed headers can match. |
| `mikrotik-routeros` | `\[[A-Za-z0-9._-]+@[A-Za-z0-9._-]+\]( /[A-Za-z0-9._/-]+)? >` | **Primary claim:** MikroTik Console/CLI documentation; `[admin@MikroTik] >`. Pattern synthesized. | Excludes identity spaces, some submenu spacing and Safe Mode `<SAFE>`. |
| `fortinet-fortios` | `[A-Za-z0-9._-]+( \([A-Za-z0-9._-]+\))? [#$]` | **Primary claim:** FortiOS CLI basics/permissions/sub-shells, `FortiGate (global) #`. Pattern synthesized. | Object names with spaces/slashes excluded; word-plus-marker output can match. |
| `paloalto-panos` | `[A-Za-z0-9._-]+@[A-Za-z0-9._-]+(\([A-Za-z0-9._-]+\))?[>#]` | **Primary claim:** PAN-OS CLI Quick Start / High Availability guide; HA-state prompt suffix. Pattern synthesized. | Non-ASCII/custom names excluded; email-like output can match. |
| `posix-shell` | `([^ \t]+ )?[$#]` | **Primary claim:** POSIX Shell Variables (PS1), Bash “Controlling the Prompt”. Pattern synthesized. | Narrow proposal: misses `bash-5.2$`, common no-space prompts and Zsh `%`; bare `$`/`#` can be output. |

The Huawei pattern as a literal (no Markdown table escaping) is:

```text
(HRP_[MS])?(<[A-Za-z0-9._-]+>|\[[~*]?[A-Za-z0-9._/-]+\])
```

## Refusals and who is told

Only the caller receives a refusal. An absent target and an invisible target are answered alike, word for word,
404 `target_not_found`; no file is written on a validation/authorization/id conflict refusal. Another source's
visible target answers 403 with fixed text: "This target comes from <source> and is not edited through TSB."
`discovered_by` already exposes that source in the public record. A timed-out index or failed audit does not undo
the file write. Audit failure takes precedence over the index and answers 500 `internal_error`: the dedicated
`TargetWriteNotAudited` response says the change took effect and its audit line is missing; a client re-reads before
retrying. Only with the audit line written can the index wait time out to 503 `inventory_unavailable`, whose message
says the change took effect and is audited but is not yet listed. A definition read instead answers 503 when its
visibility decision cannot be made; it has no write or audit line. The vault’s `ActNotAudited`
response is never used here. A foreign-origin browser write is 403 `forbidden` on POST,
PUT and DELETE under the existing same-origin gate [C1/auth-cross-origin-403; owed].

## Security considerations

- The definition is closed and has no secret field. The inventory loader's refused `password`, `privateKeys`,
  `credential_ref` keys still apply [C1/target-create-secret-field-422]. A saved login is
  a separate vault resource; this API never saves one.
- Only the core on a principal's request writes reserved source `tsb` or an owner's own source; no discovery writer or adapter writes either.
  Another source's files are never edited [C1/target-edit-other-source-403; owed].
- The worker's deny list stays at connect: no core resolver or deny-list check at create.
  A refused address answers 502 `target_connect_failed` at connect [owed].
- No host filesystem path appears northbound. The target account user is visible only in the editor's
  definition; public `TargetRecord` remains unchanged [C1/target-definition-read].
- Live sessions are untouched by replace/delete. A subsequent session create on a deleted id is 404; changed host
  applies to the next connection [owed].
