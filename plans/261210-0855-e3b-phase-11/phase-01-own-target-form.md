# Phase 01 — Own targets in the target form, with the share list

**Status:** completed 2026-12-12 (built and released in v0.21.0). **Gate:** tsb-core phase 05 deployed on the lab.
**Grades:** `C1/target-private-session-disclosure` (U7).

## Context

The contract at v0.32.2:
- `contract/protocols/target-write.md` steps 1–4 and § Share list and generated IDs;
- `contract/protocols/inventory-list.md` (the record's `share` and `owner`);
- `contract/protocols/target-import.md` § Security considerations, last but one bullet (a non-owner viewer gets the
  target's ID only);
- OpenAPI `TargetCreateRequest`, `TargetDefinition`, `TargetRecord`, `TargetWriteRecord`, `Me.permissions`;
  `common.schema.json#/$defs/share_entry`;
- fixtures `C1/target-share-*`, `C1/target-private-*`, `C1/target-create-generated-id`.

tsb-core: phase 05 (#957), and R11 in its `plan.md` (the compatibility answers phase 05 lists for this lane).

The TUI today:
- `tsb_tui/screens/target_form.py` `TargetFormScreen` has eight fields (`id type name group tags host port user`). Its
  `definition()` requires an Id ("Id and Host are required.") and never sends `share`.
- `tsb_tui/screens/terminal.py` `_target_write_command` offers the form only with `target.edit`, and refuses a row
  whose `discovered_by` is not `tsb`. An own target's `discovered_by` is a `private-…` source, so today the TUI would
  refuse to edit one.
- `target.private` is read nowhere in `tsb_tui`. `share` and `owner` (of a target) are shown nowhere.
  `screens/target_details.py` `FIELDS` lists id, name, type, host, port, group, tags, discovered_by and last_seen.
- The drive's `target_new` and `target_edit` (`drive/commands.py`) take only the form's eight `FIELDS`.
- Session views (sidebar, Sessions tab, who's here, status row) show a session's raw `target_id`; nothing looks a
  name up for them.

## Requirements

1. **Rights.** Offer Add when the caller holds `target.edit` or `target.private`. Offer Edit and Delete on a row when
   either:
   - it is shared (no `owner`), `discovered_by` is `tsb`, and the caller holds `target.edit` (today's rule); or
   - it is own (`owner` present), `owner` equals the logged-in username, and the caller holds `target.private`.

   A row whose `owner` is someone else is never offered for edit or delete. Its reason goes on the query-error line,
   as the other-source reason does today; the exact words are reviewed in the PR's snapshots.
2. **Create kind.** One right held: the kind follows it. Both held: Q2.
3. **Own create.** Sends `share` with the caller on it, and never sends `id`. The caller stays on the list and cannot
   be removed (tsb-core phase 11: "the caller always in it"). Entry: Q3.
4. **Shared create.** Never sends `share`. The Id: Q4.
5. **Edit an own target.** Fill from `get_target_definition`, which carries `share`. The kind is fixed: no move between
   shared and own, no change of owner. Send `share` as edited, the caller still on it.
6. **Edit a shared target.** Never sends `share`.
7. **Refusals.** The core's message is shown and every field kept, as today: 403 before shape (no right, or a hot
   policy change), 403 for a named non-owner, 404, 409 `target_id_taken`, and 422 (a `g-` ID, a duplicate, an unknown
   account, or the owner missing from the list). Local checks stay as narrow as today's port and tag checks; Q3 may
   add one for empty share entries. The client never sends a query parameter on a write.
8. **Show `share` and `owner`.** At least in the details dialog (`i`) when present; anything more is Q5.
9. **Session disclosure.** Every session view shows a session's target as its ID alone when the target is not in this
   principal's list, and nothing else about that target, not even a name or type remembered from an earlier list.
   This also holds for the attached pane.
10. **Drive.** Per Q1.

## Files

May change:
- `tsb_tui/screens/target_form.py`
- `tsb_tui/screens/terminal.py` (`_target_write_command`, `target_saved`)
- `tsb_tui/screens/fleet_view.py` (where `a`, `e` and `D` are offered, and help text)
- `tsb_tui/screens/target_details.py`
- `tsb_tui/screens/chrome_dialogs.py` (key help), if the keys' conditions change their help lines

Only if Q5 or Q1 asks for them: `tsb_tui/model/targets.py`, `tsb_tui/widgets/sidebar.py`, `tsb_tui/drive/commands.py`,
`tsb_tui/drive/GUIDE.md`.

Tests:
- `tests/test_target_form.py`
- `tests/test_u7_graders.py` (new)
- `tests/test_consumer_musts.py`
- `tests/redesign_screen_manifest.json`
- `tests/snapshots/redesign-p6/target-form-*.svg` and `target-details-*.svg`, each regenerated baseline stated in its
  commit
- `tests/test_drive_target_writes.py`, only under Q1

The fixture server's users are `USER` (all three rights), `PEER` and `VIEWER`. A test that needs a login with only
`target.private`, or a named non-owner holding `target.private`, subclasses the server (the existing pattern). It
never edits `contract/`.

## Tests, each shown red first

1. **An own create sends the share list with the caller and no Id.** A login with only `target.private`; `a`, fill,
   save. The request carries `share` with the caller and no `id`; the record has `owner`.
   *Red today:* the form demands an Id and sends no `share`.
2. **The keys follow the rights and the owner.** Extends `test_keys_follow_auth_me_permission`: `target.private`
   alone offers `a`; it offers `e` and `D` on the caller's own row; not on a row owned by someone else; not on a
   shared row. *Red today:* only `target.edit` opens anything.
3. **Editing an own target keeps its kind and its owner.**
   - Own target: no kind control, the caller cannot be removed, `share` is sent.
   - Shared target: no `share` is sent.

   *Red today:* the `discovered_by` check refuses the own row.
4. **A named non-owner is not offered edit or delete,** and sees the reason. *Red today:* the row is refused for its
   source with the wrong reason.
5. **Shared create under Q4.** Per the ruling: no Id gives a generated one, or a typed `g-` Id is refused. *Red
   today:* "Id and Host are required."
6. **The compatibility refusals keep the form.**
   - a 403 `forbidden` served on create;
   - a 422 served for a `g-` Id and for a share list without the owner.

   The message is shown and every field kept. *This is a green-first guard:* today's form already keeps fields. Its
   red is shown by a mutation (a save that clears the form on error), stated in the PR.
7. **The details show `owner` and `share`** for an own target, and neither for a shared one. *Red today:* `FIELDS`
   lacks both.
8. **`test_u7_graders.py::test_target_private_session_disclosure`.**
   - Loads `C1/target-private-session-disclosure`.
   - Serves a login holding `target.discover` and `session.join.ro`, and a session from the fixture's valid document
     whose target is not in that login's list.
   - Asserts the Sessions tab, the sidebar, who's here, the status row and the attached pane show that ID and nothing
     else of a target.
   - Then: a target visible on one refresh and gone on the next; its sessions fall back to the ID alone.

   *Green-first guard* (today's views already show the raw ID). Its red is shown by a mutation that labels a session
   from a remembered target record, stated in the PR.
9. **Snapshots** at 80x24 and 160x45: the form for an own create and an own edit, and the details of an own target.

## Validation

- These tests red, then green.
- `make lint` and `make test` in the CI image.
- Both snapshot sizes.
- By hand against the fixture server (`python -m tsbc serve`): create own, edit the share list, delete; as a named
  login, the row is not editable.

## Risks

- The fixture server is not the deployed core. The PR names the tsb-core commit of phase 05 it was checked against.
- The form outgrowing 80x24 (Q6).
- `owner` is compared with the logged-in username exactly, as the core compares usernames; no case folding.

## OPEN

- **Q1 — drive (all phases).** tsb-core phase 12 says rigs 12a and 12b are "driven through the installed `tsb-tui`
  where the TUI has the act". Today's `rig-target-crud` drives `tsb-tui drive target_new`, `target_edit` and
  `target_delete`, and `_target_fields` takes only the eight `FIELDS`. The options:
  - (a) each phase adds its drive part: `share` on `target_new`/`target_edit` (01); `vendor` and `prompt_pattern`
    (02); a `target_import` op with preview, commit, abort and resume (03);
  - (b) screens only; the rigs do these acts through the API, and phase 12's wording changes;
  - (c) drive for 01 and 02 only, the import through the API.

  For (a) on 03: drive has no vault unlock today, so a save on a locked vault cannot unlock under drive.
- **Q2 — create kind with both rights.** (a) The form asks, Shared or Own, nothing preselected. (b) Own preselected.
  (c) Shared preselected (today's only kind).
- **Q3 — share list entry.** `GET /accounts` needs `account.admin`, so most callers cannot list usernames. The options:
  - (a) a comma-separated usernames input, like Tags, with the caller shown as fixed;
  - (b) a list editor that adds and removes one name at a time;
  - (c) (a) or (b), plus a picker from `accounts()` for `account.admin` holders.
- **Q4 — the Id on create.** The contract lets a shared create send an Id (not `g-…`) or none, and forbids an Id on an
  own create. The options:
  - (a) Id optional on a shared create (blank: the core generates one), hidden on an own create;
  - (b) no Id input on any create;
  - (c) (a), plus a local refusal of a `g-` Id before sending (otherwise the core's 422 is shown).
- **Q5 — where `share` and `owner` show.** (a) The details dialog only. (b) Also a Targets-tab column (owner, or an
  "own" marker) and a sidebar fact. (c) Details, plus a marker in list rows only.
- **Q6 — the form's layout (01 and 02).** The form's CSS records that every field fits a 24-row window, and the
  gallery's `L1-geometry` is "no control clips" at both sizes. Adding a kind choice, a share list, a vendor, an own
  pattern and an effective pattern exceeds 24 rows. The options:
  - (a) the panel scrolls (it is a `VerticalScroll`), with some fields below the fold at 80x24;
  - (b) a denser two-column layout;
  - (c) vendor and prompt in a second step or sub-dialog of the form.
