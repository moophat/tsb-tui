# Fix Report: two CI flakes in `tests/test_redesign_new_session.py` (#144)

**AI-Model:** claude-sonnet-5-5
**Branch:** fix/tui-ci-flakes (from `main` ad84f63, `program/` at v0.27.0)
**Touched:** `tests/test_redesign_new_session.py`, `tests/snapshot_support.py`, four baselines under
`tests/snapshots/redesign-p4/` (`error-80x24`, `error-160x45`, `credential-80x24`, `credential-160x45`), this report.
No product code, no commit.

How the tests ran: the project's test environment, `NO_COLOR` unset, `-p no:cacheprovider`. "Under load" is 16
busy-loop processes on the 8-core machine, started before the runs and stopped after.

## 1. Focus flake: `test_r_after_a_not_found_refusal_refetches_the_list`

**Cause.** `_on_create_error` (`tsb_tui/screens/new_session.py`) writes the refusal line and calls
`#create-button`.`focus()` in the same handler. Textual's `Widget.focus()` does not move focus there; it queues the
move to run a message turn later. The test waited for the refusal text and then asserted the focus at once. Under load
the poll sees the text one turn before the queued focus lands, so focus is still on `new-session-filter`. The
sibling test for the connect refusal already waits for the focus (its own comment says the two are separate steps);
this one did not. The product is right: the focus does land on Create.

**Change.** The same bounded `wait_until` on `focused.id == "create-button"` before the assertion, with the same
comment, before the `r` press. The assertion stays.

**Red before.** Under load, `r_after` tests, 25 runs: 8 failed, all at the assertion line the issue names
(`app.screen.focused.id == "create-button"`, got `new-session-filter`). A later 6-run series: 2 failed at the same line.
Unloaded, it passed in the one run I made.

**Mutation.** In a scratch copy outside the tree, the product's `focus()` call on a refusal that names `r` was
removed. The test now fails with `timed out after 10s waiting for the keyboard to leave the filter for Create`
(the connect-refusal sibling fails the same way). A focus that really lands in the filter still fails the test.

## 2. Snapshot colour flake: `error-*` and `credential-*` baselines

**Cause.** Two separate timing effects, both in the harness's capture, neither a product bug.

1. **Button press effect (the colour in the issue).** The case presses `#create-button` with `Button.press()`, which
   adds the class `-active` and removes it from a timer after `active_effect_duration` (0.2 s). I sampled the SVG every
   10 ms after the press: the "Create session" label is `#192026` while `-active` is on (first sample, 57 ms) and
   `#11181b` from 247 ms on, for good, with the matching background rect changing beside it. The committed
   baselines were captured inside that 0.2 s window: `settle_snapshot` accepts two identical frames, and on a fast
   machine two frames fit in the window. `#192026` is a state the button never rests in. Any slower run (CI, or a
   loaded machine) passes the window, captures `#11181b` and mismatches. Under load, before any change, 15 of 15 runs
   of `error-size1`, `credential-size1` and the not-found test (stopping at the first failure) failed: 8 at
   `error-160x45.svg`, 7 at `credential-160x45.svg`, each with the issue's diff (`#192026` vs `#11181b` in the label
   class, plus the rect line).
2. **Input cursor blink (found while repeating).** The filter `Input` is focused in these states and Textual blinks its
   cursor on a 0.5 s timer that never rests. With only the press-effect wait in place, the loaded series still failed
   twice (`error-size1`, `connection-size1`): the captured SVG differs from the baseline where the cursor cell is
   hidden (the "f" of the placeholder is no longer a separate cell). The baselines show the cursor drawn.

**Change** (`tests/snapshot_support.py`, which every snapshot test goes through):
- `settle_snapshot` does not settle while a widget on the screen stack has `-active`; it steps 50 ms at a time (the
  effect ends on a timer, not on a refresh), so it captures the rest state. The failure message names it if it never
  ends.
- `settle_snapshot` sets `cursor_blink = False` on every `Input` of the screen stack before each capture, which holds
  the cursor on its visible state.
- The four baselines that held the transient state are regenerated at the rest state (`UPDATE_P4_SNAPSHOTS=1`, only
  the `error` and `credential` cases). Each file differs by two lines: the label's fill `#192026` -> `#11181b` and the
  button's background rect row. Review the diff: this is the one change that alters committed expected output.

The other eight snapshot test files (focus, gallery, keys, layout, lists, lists_filter, prompts, new_session) all use the
same helper. The full set of 375 tests passed unloaded with the new helper against the committed baselines
(one run, 18 min 49 s), so no other baseline held a press-effect or a hidden-cursor state.

**Mutations (scratch copy outside the tree).**
- The Create button's variant changed from `primary` to `default`: all four `error`/`credential` snapshots fail with the
  label fill diff. The tests still fail when the rest-state look changes.
- The filter no longer takes focus on open (so no cursor is drawn): `matches` and `error` snapshots fail at both sizes.
  Caveat: that mutation also stops typing from reaching the filter, so it shows the snapshots can fail on a missing
  focus, not on the cursor glyph alone.
- Note the freeze forces the cursor visible, so a product bug that only hides the cursor while the Input is focused would
  not show in a snapshot; a lost focus does.

## 3. Evidence

- Red before: above (focus 8/25 and 2/6 under load; snapshot 15/15 under load).
- Green after, under load, `test_redesign_new_session.py -k "two_size_baselines or r_after"`, 20 runs of 15 tests:
  19 runs fully green; 1 run failed in `[form-size1]` for a third, different cause (section 4).
- Unloaded, whole `tests/test_redesign_new_session.py` (42 tests), 20 runs in a row: 20 of 20 green (42 passed each).

## 4. A third flake, not fixed (outside the brief)

Run 17 of the loaded series failed `test_two_size_baselines_for_the_ruled_states[form-size1]` with
`textual.worker.WorkerFailed: NoMatches("No nodes match '#new-session-position' on NewSessionScreen()")`. The trace is
`TerminalScreen._fetch_targets` -> `call_api` `on_done` -> `_targets_reply` -> the New session screen's
`notify_target_rows_changed`, which queries a node of a screen that is no longer showing its widgets (the `form` case
presses Enter, which leaves for the target form). It looks like a product race: a background list reply notifies a
screen that has been replaced. It happened once in 20 loaded runs and never unloaded; I did not reproduce it on
demand and did not touch the product. It needs a decision on where the guard belongs, so it is for the orchestrator.

## 5. Not run / not verified

- `tests/snapshot_support.py` is shared by eight test files; only `test_redesign_new_session.py` was repeated 20 times.
- The same wait-for-focus gap may exist in `test_the_add_target_watch_bounds_and_shows_the_inventory_state`: it reads
  `focused.id` after one `pilot.pause()` instead of a `wait_until`. It did not fail under load in these runs, so I left
  it.
- The other eight snapshot files were run once unloaded, not 20 times and not under load (about 19 min per run).
- `make lint`: ruff clean; `import_lint`, the docs-branch guard (no-op without an event), engine check pass; the leak
  check skips here ("runs on the maintainers' side"). The repo's pytest step of `make lint` shows 2 failures,
  `test_contract_wheel_builds_from_the_copy_alone` and `test_contract_wheel_matches_program_contract_wheel`: `pip wheel
  --no-build-isolation` of the contract copy fails in this sandbox (exit 2). I did not touch the contract; I did not run
  them on a clean `main` to prove they fail there too.
- A `pkill -f pytest` I ran once while cleaning up a stalled loop may have ended other pytest processes of the same
  user on this machine.
