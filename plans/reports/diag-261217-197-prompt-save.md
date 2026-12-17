# Diagnosis: tsb-tui #197 item 1, a prompt-pattern save that did not land first time

Worktree detached at v0.21.1 (1cdfea7). No code changed; one failing test added.

## Cause (reproduced, mouse path)

`tsb_tui/screens/target_form.py:96` (DEFAULT_CSS) sets `TargetFormScreen Input { height: 1; margin: 0; border: none; }`.
Textual's own `Input:focus` rule (type + pseudo-class) out-ranks that selector, so a focused Input is 2 rows tall and a
blurred one is 1 row. Measured on the edit form (120x40): `#target-prompt-pattern` is (y=26, h=2) while focused and
(y=26, h=1) once Save has focus; everything below it, including `#target-save`, moves up one row (y 33 -> 32).

A pointer click on Save while the pattern input has focus: mouse-down moves focus to Save, the input blurs, the
buttons move up one row, the mouse-up lands one row below the button. Button.Pressed never fires, nothing is sent, the
form stays open with no error. The second click works because no Input has focus any more. This is exactly "first save
did not take, second did, value correct on reopen".

It is not any of the candidate causes the brief listed:
- value read before commit: Input.value is live; `definition()` (target_form.py:~560) reads it at save time. Typed
  text reaches the PUT.
- save sends the previous definition / omits `prompt_pattern`: `_prompt_fields` (target_form.py:~504) sends
  `prompt_pattern` when `(state, text) != _initial_prompt`; PUT body verified `{"prompt_pattern": "^lab#$"}`.
- refresh race reloading the old record: `target_saved` (terminal.py:1579) runs only after a successful PUT; none was sent.
- own/effective mix-up: the form never sends the effective pattern; `^lab#$` compiles in the TUI compiler (no
  PatternWarning / "Save anyway" detour).

Keyboard paths all landed first time (pilot, no pauses between keys): Follow->Own (`down`,`space`,`tab`, type,
`tab`,`enter`), a detached target (clear, type), a no-vendor target. So the defect is pointer-only. Confidence: the
mechanism is proven; that FM01's capture used the mouse (tmux mouse mode) is not known. Another possible cause of
the same symptom, not reproduced as a bug: `Enter` inside the pattern Input does nothing (no `Input.Submitted`
handler), so an operator who types the pattern and presses Enter sees no save.

## Reproduction

`tests/test_target_form.py::test_one_click_on_save_sends_the_pattern_typed_in_the_focused_input`
Run: `env -u NO_COLOR PYTHONPATH=.:contract/client:tools python -m pytest -p no:cacheprovider tests/test_target_form.py -k one_click_on_save`
Result: FAILED, exit 1, twice ("one click on Save sent nothing"). Other test_target_form tests untouched
(76 passed in an earlier full-file run before the test was added). No process left running.

## Fix options (design decision, not taken)

1. Make the Input height fixed in focus too: add `TargetFormScreen Input:focus { height: 1; border: none; }` (or
   `border: none !important`). Layout never moves on focus. Smallest change; applies to every Input in the form.
2. Keep the focus border but reserve its row (height 2 always). Changes the form's look and the 24-row fit
   (`test_the_own_create_form_scrolls_and_squeezes_no_field`, snapshots).
3. Leave the layout and make Save fire on mouse-down (`on_mouse_down`). Odd for a button, not recommended.
Also open, separately: whether Enter in an Input should submit the form (not a defect of item 1 as filed).
Recommend option 1; check the other modals and screens with the same `Input { height: 1 }` pattern for the same
shift (not checked here).

## Fix built (coordinator rulings 1 and 2)

Changed `tsb_tui/screens/target_form.py` only (plus tests and snapshots):
- CSS: `TargetFormScreen Input:focus` (and `.-invalid:focus`) is height 1, `border: none !important`, focus cue
  `background-tint: $accent 30%` (takes no space; `$accent` is what credentials.py's focus cue uses, `Input:focus`
  default is a tint too). Only the target form's Inputs.
- `on_input_submitted`: Enter moves focus to the next Input in `focus_chain` (so hidden or disabled fields are
  skipped); the last Input before the buttons presses Save. Pattern from #194 (new_session.py: `event.stop()`, focus
  the next, press the button on the last).

Tests (red first on unchanged code, all green now), in tests/test_target_form.py:
- `test_one_click_on_save_sends_the_pattern_typed_in_the_focused_input` (the earlier red)
- `test_a_focused_input_keeps_its_height_and_shows_focus_without_a_border`
- `test_enter_in_the_pattern_field_moves_to_the_next_field_without_saving` (own target; next field is share)
- `test_enter_in_the_last_field_presses_save` (shared target; pattern is last)

Snapshots updated, each changed only by the focused field's row and cue (a focused Input no longer takes 2 rows, so
the 24-row scroll window shifts by one row; the fit test `test_the_own_create_form_scrolls_and_squeezes_no_field`
passes unchanged): `tests/snapshots/redesign-p6/target-form-own-edit-{80x24,160x45}.svg`,
`tests/snapshots/redesign-p4/form-{80x24,160x45}.svg` (New session's add-target form, same TargetFormScreen).

Verification (exit codes read after saving): tests/test_target_form.py + gallery target-form + non-gallery:
92 passed, exit 0; test_drive_target_writes 32 passed; test_u7_graders, test_consumer_musts, test_drive_screen_lock,
test_redesign_keys, test_redesign_lists, test_snapshots, test_redesign_new_session (after regen) all pass; full
gallery run earlier: only the two target-form-own-edit snapshots failed, now regenerated. `ruff check` and
`make lint`: exit 0. Not run: the whole suite. Note: system python lacks argon2; tests were run with
a virtualenv with the test extras (the system python lacks argon2).

Other screens with the same `Input { height: 1; border: none }` pattern, NOT fixed (same focus-grow risk,
unchecked): target_import.py:363 (`TargetImportScreen Input`), new_session.py:178 (`#login-row > Input`) and :176
(`#new-session-filter`), chrome_dialogs.py:177 (`SearchPrompt Input`), app.py:372 (login row, width only). Whether
each really grows on focus is unverified.

Status: DONE
