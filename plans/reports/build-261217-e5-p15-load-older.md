# E5 phase 15, "Load older" over broker pages (TUI)

Branch feat/e5-load-older, uncommitted. Built under ruling 17 (the three earlier stops are ruled: older pages drawn from a
fresh engine per run above the held rows with seam headers; Enter loads with no selection and copies with one, `y` always
copies; drive `load_older`).

## What was built, and where

- `tsb_tui/model/older.py` (new): `OlderPages` (the pages loaded for one attachment), `Page`, `Run`, `LoadResult`,
  `has_scrollback`. One `load` asks `before_seq` = the oldest seq loaded, else the prefix's `through_seq + 1`; follows a
  no-ground answer through `TSB-Page-Next-Before-Seq` inside the same call (rule 14, bounded, and refused if the cursor
  does not move back); stops at `TSB-Page-More` false and then asks nothing more; an empty body that is not a no-ground
  answer is the end, never a loop. Runs: pages are one run only if contiguous and the newer one carries no gap.
- `tsb_tui/widgets/older_rows.py` (new): each run is fed oldest byte first into a fresh `VTBackend` at the session's
  width (muted), read back as finished strips; a gap line before a run that follows a declared gap; a header line
  ("older output, loaded on request · seq A to B · N bytes") at the seam, directly above the held rows.
- `tsb_tui/widgets/canvas.py`: the canvas keeps the older strips and how many of them the window shows above the engine's
  rows (`set_older`, `older_shown`, `older_rows`); `scroll_by` moves the engine's viewport first and what it cannot go
  up carries on into the older rows; a move down comes back through them first; `scroll_to_bottom` (Esc) and
  `scroll_to_row` (search) drop them from view; a new dump or size clears them. `_build_strip` takes `cols` and `plain`.
- `tsb_tui/screens/terminal.py`: Enter in the scroll view loads older when nothing is selected, copies when a selection
  exists; `y` always copies; the footer shows `⏎ Load older` only with no selection and only for a session whose prefix
  carried `scrollback`; the hint is a click too; the status note says where the view is in the older rows and when the
  broker has nothing older. A session without `scrollback` is never asked. Nothing is sent on the session.
- `tsb_tui/drive/commands.py` and `tsb_tui/drive/GUIDE.md`: `load_older {"session"}` (after `read` in `OPS` and in the
  guide's table). Answers `first_seq`, `last_seq`, `bytes`, `more`, `gap`, `lines` (the page as the terminal shows it,
  capped by `drive.reply_max_lines`) and `truncated`; repeated calls walk older from the oldest seq this drive client loaded
  for that session; at the end `more: false` with nulls and no request; `not_available` for a session with no scrollback;
  `request_failed` for a failed request. Existing error codes only (the guide/code error-set test still holds).
- Tests: `tests/test_load_older.py` (6), `tests/test_drive_load_older.py` (3), `tests/page_stub.py` (the TUI's own page
  handler: header names read from the OpenAPI `outputPage` description, answer shapes from the C1 output-page fixtures).
  One existing test changed: `tests/test_scroll_copy.py::test_y_or_enter_with_no_selection_sends_nothing_and_v_toggles_the_selection`
  (see below).

## Tests, red then green

Red = the new tests against the source stashed to the unchanged branch (`git stash -u -- tsb_tui`); green = after restoring it.
Exit codes saved before reading output.

| test | red | green |
|---|---|---|
| test_load_older: walks back page by page to More false, then asks no more (tsbc serve) | 1 | 0 |
| test_load_older: a session whose prefix carried no scrollback is never paged (tsbc serve variant) | 1 | 0 |
| test_load_older: a no-ground answer is followed by its next-before-seq (stub) | 1 | 0 |
| test_load_older: a page above a gap under a gap line, the seam header names loaded seqs and bytes (stub) | 1 | 0 |
| test_load_older: Esc returns to the live view unchanged, nothing sent | 1 | 0 |
| test_load_older: Enter loads with no selection and copies with one, `y` always copies, footer follows | 1 | 0 |
| test_drive_load_older: walks to more false, one page per call | 1 | 0 |
| test_drive_load_older: follows a no-ground answer inside the one command (stub) | 1 | 0 |
| test_drive_load_older: gap flag, and `not_available` without scrollback | 1 | 0 |

The no-scrollback test's red is the missing note on unchanged code (the unchanged TUI also asked nothing); its other
assertions hold on both.

Focused set (scroll view, scroll copy, scroll search, canvas, drive commands, drive accounts, and the two new files),
project venv: 164 tests, 163 passed and 1 failed before the fix below; the failed test then passed alone (exit 0).
`make lint`: exit 0.

## The full suite

`env -u NO_COLOR pytest tests/` (project venv) was run once under a 20-minute limit and stopped by it (exit 124) at about
29% of the suite, with no failure printed in the part that ran. It is NOT a full pass: roughly 70% of the suite never ran.
Run `make test` (with the project venv) where it can take the time. `make lint` after the last edit: exit 0.

## What the phase file, the ruling and the tests got wrong or left open

1. **An existing test contradicted ruling 17.** The ruling says the built copy tests keep passing because they press Enter
   with a selection, but `test_y_or_enter_with_no_selection_sends_nothing_and_v_toggles_the_selection` presses Enter with
   none and expected "nothing selected: v to select". It now expects that note for `y` and, for Enter, Load older's answer
   (here "nothing older", the ring was empty at attach). Nothing else in the scroll tests needed a change.
2. **"The oldest seq the TUI holds" is not stated for this client.** The client holds the dump (the screen at the prefix's
   `through_seq`) and the live frames after it, and no frame is held as bytes. I took the first `before_seq` as
   `through_seq + 1`, so the first page ends at the frame the dump ends on (the ring "up to through_seq", which is what
   `scrollback.bytes` counts); every later page asks for the first seq of the oldest page loaded. The first page therefore
   repeats rows the screen already shows. Flag for the orchestrator: `through_seq` instead would drop that one frame.
3. **A seam not declared as a gap.** After a no-ground answer the broker serves a page below the cursor and the frames
   between are unserved. Such a break is drawn, in the gap line's place, as "output not loaded here (no clean start within
   the broker's page cap)", so the view never joins two stretches that do not touch. Ruling 17 names only the gap line.
4. **Selection and search do not reach the older rows**: they work on the engine's rows, which sit below the older block
   while it is in view (the older rows are drawn, scrolled and left, not selectable or searchable).
5. Where the header sits: directly above the held rows, at the join, as "A header line sits at each seam" says; the
   mockup draws it at the top of the older block.
6. The wide-character, wrapped-across-the-seam case shows broken at the seam, as ruled.
7. The project's tests need a virtualenv with the test extras (`argon2` is absent from the system python); under the system python the
   quit action and the account commands fail on `argon2`, with or without this change.
