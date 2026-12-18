# Issue 201: Load older search and selection

## Inputs and ruling

Read `AGENTS.md`, `README.md`, the work tracker and manifest, issue 201, `tsb_tui/widgets/canvas.py`, `tsb_tui/screens/terminal.py`, their scroll and Load older tests, `tsb_tui/widgets/older_rows.py`, and `plans/reports/build-261217-e5-p15-load-older.md`. The latter describes E5 phase 15 ruling 17: older runs are drawn by separate engines above held rows, with seam headers. The original ruling was not located in this worktree or the sibling spine.

The orchestrator ruled option (b): seam rows are ordinary selection positions, including keyboard movement and mouse or keyboard endpoints; copy omits them without a blank stand-in. A seam-only selection follows the existing empty-copy path, which sends no OSC 52 write and says `nothing to copy: the selection is blank`. Search never matches seams.

## Change

The scroll view reads loaded output rows and held rows through a common row space. Older output retains the engine's text and wrapping metadata. Search and selection use that space; seam rows remain selectable but are excluded from matching and copying. Search and copy make no broker request. The live view uses the same canvas but does not show older rows, and drive commands do not call the new search or selection adapter; no drive command was changed.

## Verification

Commands below ran from the worktree root with `NO_COLOR` unset and the requested test virtualenv's Python as `$PYTHON`. Exit codes were saved before reading the output. Temporary paths are represented by `$BASELINE` and `$LOG`.

- `gh issue view 201 -R moophat/tsb-tui`: exit 1, GitHub Projects classic GraphQL error. `gh api repos/moophat/tsb-tui/issues/201 --jq '{title,body,state}'`: exit 0.
- `git archive HEAD tsb_tui | tar -x -C "$BASELINE"`: exit 0. Running the ten initial pilots with that archived source first on Python's import path: exit 1, **10 failed**. These cover older-only search, both search directions across the seam, seam exclusion, copy within and across runs, keyboard seam movement and endpoints, seam-only copy, and mouse endpoints.
- The additional visible-bottom pilot against archived main: exit 1, **1 failed**, 10 deselected. It also failed against the initial implementation before the visibility correction.
- `$PYTHON -m pytest tests/test_load_older_search_selection.py -q -p no:cacheprovider`: exit 0, **10 passed** before the additional visibility pilot.
- `$PYTHON -m pytest tests/test_canvas.py tests/test_term_read_path.py tests/test_scroll_view.py tests/test_drive_load_older.py -q -p no:cacheprovider`: exit 0, **49 passed** before the final visibility correction.
- `$PYTHON -m pytest tests/test_load_older_search_selection.py tests/test_load_older.py tests/test_load_older_review.py tests/test_scroll_search.py tests/test_scroll_copy.py -q -p no:cacheprovider`: exit 0, **76 passed** on the final revision.
- `make lint`: initial exit 2 for two style findings, corrected; final exit 0, including 125 script/import tests and repository checks.
- `git diff --check`: exit 0.

No whole-suite run or external broker/sshd was used.

## Cross-family review follow-up

Each of the six reported defects was reproduced against commit `97e02b5` before its fix. The new regression tests preserve the existing Load older review tests.

1. **Reanchor after prepend — fixed.** The search snapshot records the older-row count, so its anchor shifts with a prepend before the existing history-trim reanchor. Both `n` and `N` are tested with duplicate row text.
2. **Panned mixed viewport — fixed.** Visibility accounts for vertical pan and reveals a held row hidden above the panned window; the test also checks the lower selection endpoint.
3. **Search highlight generation — fixed.** Highlights carry the search snapshot's combined-view generation, and the canvas compares that generation when painting.
4. **Older search padding — fixed.** Older search lines trim trailing whitespace like held lines; a regression checks the resulting search text.
5. **Generation locking — fixed.** `ViewRows.changed_since` compares under the backend lock; a lock-checking test verifies it.
6. **Selection-moved notice — fixed.** Clearing the previous notice precedes selection validation, so its new notice survives a load.
7. **Wrap at a seam — preserved.** The added test confirms a wrapped row ends before a seam and does not join to the row after it. This test passes on the baseline; no change to that behavior was made.

Verification commands ran from the worktree root with `NO_COLOR` unset and the requested test virtualenv's Python as `$PYTHON`; exit codes were saved before reading output. `$BASELINE` denotes a temporary directory.

- `git archive HEAD tsb_tui | tar -x -C "$BASELINE"`: exit 0. Running `tests/test_load_older_regressions.py` with that archived source first on Python's import path: exit 1, **7 failed, 1 passed**. The seven failures cover the six findings, with separate direction cases for the first; the passing test pins the existing seam-wrap behavior.
- `$PYTHON -m pytest tests/test_load_older_regressions.py tests/test_load_older_review.py tests/test_load_older_search_selection.py tests/test_scroll_search.py tests/test_scroll_copy.py tests/test_canvas.py -p no:cacheprovider -q`: exit 0, **95 passed** on the final revision.
- `make lint`: an intermediate run exited 2 for import ordering, corrected; final run exit 0.
- `git diff --check`: exit 0.
