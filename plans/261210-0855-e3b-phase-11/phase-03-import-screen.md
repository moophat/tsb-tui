# Phase 03 — The import screen

**Status:** draft; blocked on Coder01's rulings for Q1–Q3 and Q12–Q20. **Gate:** tsb-core phase 14 deployed on the lab
(the route mounted, with phases 08, 09 and 10 behind it); B1 and B2 resolved as tsb-core's plan records.
**After:** phase 01 (its share-list control). **Grades:** `C1/target-import-surface-memory` and
`C1/target-import-key-file-report` (U7).

## Context

The contract at v0.32.2:
- `contract/protocols/target-import.md`, whole: steps 1–13, Refusals in evaluation order, the wire-shape detail,
  § Baseline credential handling and confirmation, § Security considerations;
- OpenAPI `TargetImport*` and `import-receipt.schema.json` (`issue`, `locator`, `plan_mapping`, `progress`,
  `stored_credential`, `import_id`);
- the client's four actions:
  - `preview_import(format, export_bytes, share=)`;
  - `commit_import(preview_token, format, export_bytes, share=, credential_choice=, credential_destination=,
    unlock_class=)`;
  - `abort_import(preview_token)`;
  - `resume_import(import_id)`.

  The client sends the export once as base64, deletes its own references, and reports progress on a 409, 500 or 503
  as `ApiError.detail.get("import_progress")`.
- the fixtures `C1/target-import-*` and `C7/import-save-profile-mappings`. Their preview steps carry sanitized exports
  in each of the four formats, which the tests reuse.

The TUI today:
- It has no file chooser and no whole-file reader for a user's path; `drive/commands.py` `read_password_file` reads a
  first line only.
- `tsb_tui/vault_flow.py` has:
  - `unlock(app, …)`: the passphrase screen, which offers `init_vault` on an uninitialised vault;
  - `with_unlock(app, func, *args)`, which on 409 `vault_locked` unlocks and repeats `func(*args)` once.
- `vault.admin` is read nowhere.
- On the Targets tab of the full view, `I`, `u` and `v` are free; `I` is also free in the leader's `ACTIONS`.

## Requirements

1. **Who.** The Import action is offered with `target.edit` (shared import) or `target.private` (own import). Org save
   also needs `vault.admin` (Q19). Where the action lives: Q12.
2. **Input.**
   - The person chooses a file (Q13) and declares its format: Tabby, SecureCRT, MobaXterm or YAML. The format is never
     taken from the file name.
   - The destination is shared, or own with a share list. Kind with both rights: Q2. Share-list entry: Q3, the caller
     always on it.
3. **Preview.**
   - The file's raw bytes are read in the call's worker, immediately before `preview_import`, and every reference the
     TUI holds is dropped once the answer arrives.
   - The screen shows:
     - the `import_id`;
     - each entry's locator (index and name), change (create or update) and planned target;
     - each `not_carried` issue by locator, kind, reason, and `fields` or `position`;
     - each previewed credential by reference, kind, login name and target IDs;
     - each entry's planned mapping (`map`, `keep`, `ambiguous`).
   - Presentation of up to 5000 rows: Q20.
4. **Choices on a preview.**
   - With credentials listed: Save, Discard or Abort. Save or discard is the person's choice, with no default and no
     focus that commits on Enter.
   - Without credentials: Write or Abort.
   - Leaving without choosing: Q16.
5. **Commit.**
   - The export is reacquired (Q14), read just before `commit_import`, with the same format and share list, and
     dropped after the answer.
   - The result shows the written targets, `not_carried`, and the credential disposition: choice, stored references,
     and mappings (`mapped`, `kept`, `ambiguous`).
   - The Targets list refreshes.
6. **Save on a locked vault.**
   - On 409 `vault_locked`: forget the export, run the existing unlock flow, then reacquire and send the commit again.
   - The export is never held while the passphrase screen is up, so `with_unlock` is not given the bytes as an
     argument. The function it repeats reads the file itself on each attempt.
   - A token that expires meanwhile answers 409 `import_preview_stale`: requirement 8.
   - 409 `vault_not_initialized` goes through the same flow, which offers initialisation.
7. **Org save** (only if Q19 offers it): destination `org` with an unlock class (`user_unlocked` or
   `broker_unlocked`), asked with no default. 409 `broker_unlock_unavailable` is shown.
8. **Refusals.** The core's fixed text, with what the person can do next:
   - 422 `import_format_unsupported`: name the declared format and offer to change it;
   - 422 `invalid_request`: the core's message;
   - 403: the core's message;
   - 409 `import_preview_stale`: offer a new preview;
   - 409 `credential_exists`: the core's message;
   - 409 `import_conflict`: Q18.
9. **Progress and resume.**
   - A 500 or 503 carrying `import_progress` shows each stage: credentials stored, targets written, mapping, audit,
     index, effects known. It then offers Resume, which sends `resume_import(import_id)` and nothing else.
   - A 503 without progress says no effect is known.
   - Where the ID is kept: Q17.
10. **No inspection.** The TUI never parses, converts, previews locally or caches the export, never opens a path named
    inside it, and never shows a path the core did not send (it sends none).
11. **Text, not markup.** All strings from the answers (names, source references, locators, login names) are rendered
    as text.
12. **Drive:** Q1.

## Files

New:
- `tsb_tui/screens/target_import.py`
- `tests/test_target_import.py`
- the snapshot baselines `tests/snapshots/redesign-p6/target-import-*.svg`

May change:
- `tsb_tui/screens/terminal.py` (the command, refresh after a write)
- `tsb_tui/screens/fleet_view.py` (key and help)
- `tsb_tui/screens/chrome_dialogs.py` (key help)
- `tsb_tui/model/actions.py` (only if Q12 puts it on the leader)
- `tsb_tui/vault_flow.py` (only to add a repeat that takes a callable without arguments, if `with_unlock` cannot be
  used as above)
- `tsb_tui/config.py` and `tsb_tui/config_default.toml` (only if Q15 or Q17 asks for a setting or local state)
- `tsb_tui/drive/commands.py` and `tsb_tui/drive/GUIDE.md` (only under Q1)

Tests: `tests/test_u7_graders.py`, `tests/test_consumer_musts.py`, `tests/redesign_screen_manifest.json`, and
`tests/test_redesign_gallery.py`'s inputs. Every new `Screen` class needs a manifest entry and both baselines
(`test_manifest_lists_every_screen_class`).

## Tests, each shown red first

All are red today because there is no import screen. Each also names the specific behaviour it pins.

1. **Preview shows what the core planned.** The YAML, Tabby, SecureCRT and MobaXterm preview fixtures' exports are
   served by the fixture server. The screen shows the ID, each entry's locator, change and target, each issue, and
   each credential's metadata.
2. **The format is declared, never guessed.** A file named `hosts.yaml`, declared Tabby, is sent as `tabby`. The
   served 422 `import_format_unsupported` is shown with the offer to change the format.
3. **No default credential choice.** A preview with credentials: Enter on the first focus commits nothing, and the
   commit carries the choice pressed.
4. **Discard, abort, and abort spending the token.** Discard writes targets with choice `discard`. Abort answers
   `aborted`. A commit after an abort shows the stale answer and offers a new preview (`C1/target-import-abort`).
5. **Save on a locked vault.**
   - A served 409 `vault_locked` brings up the unlock screen.
   - While it is up, no object the TUI holds contains the export.
   - After unlock the file is read again and the commit is sent again.
6. **Progress and resume.**
   - A served 503 with `import_progress` shows each stage.
   - Resume sends only `{"action": "resume", "import_id": …}`.
   - A served 503 without progress says no effect is known.
7. **Conflict:** per Q18, with the existing import's ID and progress shown.
8. **`ambiguous` is rendered** when an answer carries it, in a preview mapping and in a result mapping.
9. **Own import with a share list** sends `share` with the caller on it. A shared import sends none.
10. **`test_u7_graders.py::test_target_import_surface_memory`.** Loads `C1/target-import-surface-memory` and serves its
    credential document in a preview. Then, for each request:
    - **Fresh read:** the file-read seam is called once per request (preview, commit, each retry after an unlock).
      Changing the file between preview and commit sends the new bytes, which the core answers as stale.
    - **No cache:** after each answer, no object reachable from the app holds the export. The read seam returns a
      `bytes` subclass that the garbage collector tracks, so the test can count live instances.
    - **No key lookup:** an export naming an existing key file on disk never opens it, proved with an audit hook on
      `open` for that path.
11. **`test_u7_graders.py::test_target_import_key_file_report`.** Loads `C1/target-import-key-file-report`.
    - A preview whose `not_carried` holds the fixture's valid issue shows the locator and `key_file_reference`.
    - A preview holding the fixture's invalid document (with a `path`) never puts that path on screen: the screen
      renders the known fields only.
12. **Snapshots** at both sizes: the chooser, a preview with credentials, a result, and progress with Resume.

## Validation

- These tests red, then green.
- `make lint` and `make test` in the CI image.
- Both snapshot sizes.
- By hand against `python -m tsbc serve` with each fixture export: preview, abort, discard, save, a save while
  locked, resume.
- After release: tsb-core rig 12b through the installed TUI (per Q1).

## Risks

- **Python cannot erase an immutable `bytes`.** Test 10 proves the TUI keeps no reference. It cannot prove the memory
  was overwritten; neither can the client.
- **A large file read whole** (Q15).
- **The token's 10-minute default TTL against a slow unlock:** the flow must treat stale as "preview again", never as
  a failure to hide.
- **The fixture server is not the deployed core:** the PR names the tsb-core commit of phase 14 it was checked against.

## OPEN

- **Q12 — where Import lives.** (a) `I` on the Targets tab of the full view. (b) A leader action. (c) Both. Free today:
  `I`, `u` and `v` on the Targets tab; `I` on the leader.
- **Q13 — choosing the file, and the format control.**
  - The file: (a) a path input (with `~` expanded or not); (b) a directory browser (Textual `DirectoryTree`); (c) a
    path input with completion.
  - The format control's initial state: (i) nothing selected, the person must pick; (ii) the last format used. Never
    from the file name.
- **Q14 — reacquiring for commit.** (a) Re-read the remembered path silently. (b) Ask the person to confirm or choose
  the file again, with the path filled in.
- **Q15 — a size cap before reading.** `import.max_bytes` (by default 4 MiB) is a deployment setting the API does not
  expose; the core refuses a larger body with 422 at body read.
  - (a) No cap: read the whole file and let the core refuse. A huge file is read into memory.
  - (b) A fixed cap. A deployment with a larger setting then has imports the TUI refuses.
  - (c) A cap in the TUI's config, with a default.
- **Q16 — leaving a preview without choosing** (Esc, closing the screen, quitting).
  - (a) Send abort.
  - (b) Ask "Abort this preview?".
  - (c) Forget the token and let it expire (10 minutes by default).
- **Q17 — keeping the import ID.** The contract asks a surface to keep it from the preview onward.
  - (a) In memory for the screen's life, shown on screen.
  - (b) Also kept in the TUI's local state, so a restarted TUI can resume. The ID is public, not a secret.
  - (c) (a) or (b), plus a "Resume import…" entry that takes a typed ID.
- **Q18 — 409 `import_conflict` naming another unfinished import** of the same caller and destination.
  - (a) Offer to resume that import directly.
  - (b) Show its ID and progress only; resuming is the separate entry of Q17 (c).
- **Q19 — org save in this phase.** (a) Offered to `vault.admin` holders, with destination and unlock class asked and
  no default. (b) Personal save only for now.
- **Q20 — presenting a preview.** Up to `import.max_entries` (5000 by default) rows.
  - (a) A list like the Targets list (which handles 8000 rows), one row per entry, with issues and credentials in
    their own sections.
  - (b) Counts first (create, update, skipped, credentials), and a filterable list on demand.

  For updates:
  - (i) the planned record only;
  - (ii) a field diff against the current record, which needs a read per updated target.
