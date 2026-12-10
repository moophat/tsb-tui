# Phase 02 — Vendor and prompt in the target form

**Status:** draft; blocked on Coder01's rulings for Q1 and Q6–Q11. **Gate:** tsb-core phase 06 deployed on the lab.
**After:** phase 01 (same form, same snapshots). **Grades:** `C1/vendor-prompt-template-reads` (U7).

## Context

The contract at v0.32.2:
- `contract/protocols/target-write.md` step 3 (`vendor` and `prompt_pattern` on replace) and § Vendor prompt catalogue;
- `contract/protocols/inventory-list.md` (the record keeps the own pattern, its absence or empty value included, and
  the core supplies the effective one from the vendor's template);
- OpenAPI `VendorPromptTemplate`, `VendorPromptTemplateList`, and `TargetRecord`'s `vendor`, `prompt_pattern` and
  `effective_prompt_pattern`. `TargetDefinition` and `TargetCreateRequest` have `vendor` (an ID or null) and
  `prompt_pattern`;
- the client: `vendor_prompt_templates()` and `get_vendor_prompt_template(vendor)`, which answers 404
  `vendor_template_not_found` for an unknown vendor.

The corpus at v0.32.2, Storage §3.6 and open_decisions §9 "Vendor templates", fix the behaviour:
- a person picks the vendor and is shown that vendor's template as the target's pattern, from the core, never from a
  list of the surface's own;
- an unedited target follows the template and takes its updates;
- editing the pattern detaches it for good;
- clearing leaves a present, empty pattern (no detection, even with a vendor) and never restores following;
- the effective pattern is the own one when present, otherwise the template's if any; it is read-only and never
  submitted as the own field;
- editing another field never changes following or detached state;
- a vendor without a template in the running release has none.

tsb-core: phase 06 (#968). Its risk line: "A surface that falls back to its own pattern list breaks 'the surface uses
the core's template'; that is U7's guard."

The TUI today:
- `vendor` and `effective_prompt_pattern` appear nowhere.
- The own `prompt_pattern` is read in two places: by `terminal.py` `_load_prompt_pattern` for the prompt marks, and by
  the drive send gate in `drive/commands.py`. Both use the I-Regexp compiler in `drive/prompt_pattern.py`.
- `get_target_definition` returns the editable fields only, without the effective pattern.

## Requirements

1. **The vendor control** offers exactly the core's catalogue, plus "no vendor". No vendor ID or pattern is written in
   `tsb_tui`. When the catalogue is read, and what the form does if that read fails: Q7.
2. **Picking a vendor** shows its template as the target's pattern, read from the core.
3. **The own pattern** has three states: absent (following), present non-empty (own), and present `""` (own, no
   detection).
   - Editing makes it own. Clearing leaves `""`.
   - Once a target is detached, no control offers following again.
   - How the form distinguishes and enters these states: Q9.
4. **The effective pattern** is shown read-only, apart from the own pattern, and is never sent:
   - editing a target: the record's `effective_prompt_pattern`, from `get_target`;
   - while the form follows a picked vendor: that vendor's template.
5. **Writes.**
   - `vendor`: omitted when unchanged on a replace; `null` when cleared; its ID when set.
   - `prompt_pattern`: omitted while following (never `null`); `""` when cleared; the text when own.
   - Editing any other field sends neither, so following and detached states never change by accident.
6. **A vendor outside the catalogue** (one an import or an older release set) is kept unless the person changes it.
   How it is shown: Q8.
7. **The details dialog** shows the vendor, the own pattern (or that the target follows its vendor's template), and the
   effective pattern.
8. **Text, not markup.** Patterns and vendor IDs are rendered as text (`as_text`), never as markup or escapes.
9. **Local check of the own pattern:** Q10. **Prompt marks and the send gate:** Q11. **Drive:** Q1.

## Files

May change:
- `tsb_tui/screens/target_form.py`
- `tsb_tui/screens/target_details.py`
- `tsb_tui/screens/terminal.py` (reading the record's effective pattern for the form; `_load_prompt_pattern` only
  under Q11)
- `tsb_tui/drive/commands.py` and `tsb_tui/drive/GUIDE.md`, only under Q1 or Q11

Tests:
- `tests/test_target_form.py`
- `tests/test_u7_graders.py`
- `tests/test_consumer_musts.py`
- `tests/redesign_screen_manifest.json`
- `tests/snapshots/redesign-p6/target-form-*.svg` and `target-details-*.svg`
- `tests/test_drive_target_writes.py`, `tests/test_drive_send_gate.py` and `tests/test_redesign_prompts.py` (the prompt
  marks), only under Q1 or Q11

## Tests, each shown red first

1. **The vendor choices are the core's catalogue.** A server subclass serves a catalogue of one invented vendor. The
   form offers exactly that vendor and "no vendor"; none of the contract's ten appears. *Red today:* there is no
   vendor control.
2. **`test_u7_graders.py::test_vendor_prompt_template_reads`.**
   - Loads `C1/vendor-prompt-template-reads` and serves its list and single-template answers.
   - Picking `cisco-ios` shows the served pattern as the target's pattern.
   - The fixture's 404 `vendor_template_not_found` for a missing vendor is shown as "no template", not as a failure of
     the form.
   - A scan of `tsb_tui/` finds none of the catalogue's vendor IDs or patterns written in it (no local list).

   *Red today:* no vendor control.
3. **Clearing the own pattern sends `""`, never `null`,** and the form then offers no way back to following. *Red
   today:* there is no pattern control.
4. **The effective pattern is shown apart and never sent.** Editing a following target shows the template's pattern as
   the effective one, and the body has no `effective_prompt_pattern` and no `prompt_pattern`. *Red today:* nothing is
   shown.
5. **Clearing the vendor sends `null`; an unchanged vendor is omitted.** *Red today:* no control.
6. **An unrelated edit keeps the state.**
   - A following target's tags edited: no `prompt_pattern` is sent.
   - A detached target's name edited: its own pattern is kept.

   *Green-first guard* (today's form sends neither field). Its red is shown by a mutation that fills the pattern
   control from the effective pattern and sends it, stated in the PR.
7. **A vendor outside the catalogue** is kept on save, per Q8. *Red today:* no control.
8. **Under Q10 and Q11**, the tests the ruling implies:
   - a pattern the compiler refuses is refused or warned before saving;
   - the prompt marks follow a vendor's template;
   - the send gate checks a following target.
9. **Snapshots** at both sizes: the form following a vendor, detached with a pattern, detached and empty; the details
   of each.

## Validation

- These tests red, then green.
- `make lint` and `make test` in the CI image.
- Both snapshot sizes.
- By hand against `python -m tsbc serve`: pick a vendor, edit the pattern, clear it, edit tags; read the record each
  time.

## Risks

- **A naive form detaches every target it saves,** by sending the shown template text as the own pattern. Tests 4 and
  6 guard this; review checks it.
- **The catalogue's patterns are proposals** for release review (tsb-core P6). The TUI must not copy them; test 2's
  scan guards this.
- **Q11 changes a built feature** (the drive send gate, `plans/261029-2339-drive-send-gate/` phase 5) if answered
  "effective".

## OPEN

- **Q7 — when the catalogue is read, and its failure.**
  - (a) At each form open.
  - (b) Once per login, kept for the app's life. It is still the core's list, but a release change while the TUI
    runs is missed.
  - (c) When the vendor control is first used.

  If the read fails:
  - (i) the vendor control is disabled with the reason, and the rest of the form saves without sending `vendor`; or
  - (ii) the form does not open.
- **Q8 — a vendor the running catalogue lacks.**
  - (a) Shown as the selected value with a note that this release has no template for it, and kept unless changed.
  - (b) Shown as text only, with "clear vendor" the only action.
- **Q9 — telling "follows the template" from "own, empty".** The corpus fixes the semantics, not the controls.
  - (a) The pattern input shows the template text while following. Any edit, clearing included, makes it own. The
    form sends `prompt_pattern` only if the person edited the input.
    - Sub-question: is text typed back to exactly the template's still an edit (own, detached)?
  - (b) An explicit three-state control: "Follow the vendor's template", "Own pattern", "No detection". "Follow" is
    offered only while the target has never been detached.
  - (c) The template text shown read-only, with a "Detach and edit" action that copies it into an own pattern.
- **Q10 — a local check of the own pattern.** The TUI has an I-Regexp compiler (`drive/prompt_pattern.py`); the core
  only checks bounds and characters.
  - (a) The form refuses a pattern the compiler cannot build.
  - (b) It saves and warns.
  - (c) No local check.
- **Q11 — which field the prompt marks and the send gate read.** Today both read the own `prompt_pattern`, so a target
  that follows its vendor's template gets no prompt marks and no send-gate check. The corpus defines detection by the
  effective pattern: "an unedited target … takes its updates"; "an empty value means no detection, even with a
  vendor".
  - (a) Both read `effective_prompt_pattern`.
  - (b) Only the prompt marks switch.
  - (c) Unchanged in phase 11; a separate plan.

  The send gate belongs to the drive plan, so the orchestrator decides.
