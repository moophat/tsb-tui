# E5 phase 23 (#223): the cross-family review's findings, fixed

**Verdict: done.** Of the eleven findings, eight were real and are fixed. Each fix has a test that fails on `df21a49`
and passes now. Finding 9 stands as ruled (R2), and finding 11 is not real. Two findings needed a ruling, given at
12:25.

| | |
|---|---|
| **Date** | 2026-12-24 (Asia/Saigon) |
| **By** | claude-opus-5-5 (c01-worker3) |
| **Base** | `feat/replay-view` at `df21a49` (#223) |
| **Review** | agy, static: 0 BLOCKER, 2 HIGH, 5 MEDIUM, 4 LOW |
| **Rulings** | findings 1 and 2, option (a) each (12:25); 9 and 11 accepted as found |

## 1. Each finding

| # | Real? | The fix | Its test |
|---|---|---|---|
| 1 HIGH | real | The names loaded before the full view emptied the shared targets model are kept. The Recordings tab, `target:` and the replay's title use them, overlaid by what has loaded since. Nothing more is sent, and the Targets tab is unchanged (ruling (a)) | `test_target_names_loaded_before_the_full_view_opened_still_name_the_recordings` |
| 2 HIGH | real | A notice that does not stop play stays, with its `r` offer, until the user's next transport action (Space, a jump, `,`, `.`, `r`, a speed change) or the end. At the end, P19's end line takes the row. An action that fails puts up its own notice (ruling (a)) | `test_a_seek_worker_notice_and_its_r_stay_while_playing_and_go_at_the_end`, `test_each_transport_action_ends_a_notice_that_did_not_stop_play`, `test_pausing_ends_a_notice_…_puts_up_its_own`, `test_a_409_sentence_stays_while_the_rebuild_plays_on_and_goes_at_the_end` |
| 3 MEDIUM | real | One reader at a time (details below) | `test_two_quick_steps_apply_the_next_two_output_frames_each_once`, `test_play_pressed_while_a_step_reads_applies_every_frame_once`, `test_a_seek_that_lands_while_a_step_reads_applies_nothing_from_the_older_read` |
| 4 MEDIUM | real | The play state and the speed are two pieces with the same text. `▶ playing ` plays or pauses, and `×1` steps the speed (§6.3, P10) | `test_the_speed_takes_its_own_click_and_the_play_state_another` (the row); `test_a_click_on_the_speed_steps_it_and_a_click_on_the_play_state_plays_or_pauses` (a pilot click on the real row) |
| 5 MEDIUM | real | Enter on an ended row of the full view leaves the closing to the replay. A 404 keeps the list with its sentence (§3.11), and a recording TSB serves takes the view's place (P2) | `test_enter_on_an_ended_row_of_the_full_view_keeps_the_list_until_tsb_answers` |
| 6 MEDIUM | real | The full view gets the tab's note and whether it may be retried, whatever rows are loaded. `r` and the "r retry" line follow the status row's `r Retry` | `test_a_failed_more_page_offers_r_and_r_sends_that_page_again`, `test_after_a_refusal_r_sends_nothing` |
| 7 MEDIUM | real | After a 409, a time jump goes forward only when no output frame applied since frame 0 is stamped at or after the time (details below) | `test_a_time_jump_to_an_applied_output_stamp_after_a_409_lands_before_that_frame`, `test_a_time_jump_after_a_409_follows_file_order_not_the_last_stamp` |
| 8 LOW | real | Any line the player shows or clears ends the open line's hold (P7) | `test_the_line_at_open_never_wipes_a_later_tsb_line` |
| 9 LOW | no change | The pinned client's public `recording_frames` returns parsed frames and turns every malformed answer into a plain `ValueError`. No public call returns the raw bytes, so R2 stands | — |
| 10 LOW | real | `as_text` on TSB's strings (details below) | `test_broker_strings_in_rows_and_the_details_line_are_shown_as_text`, `test_the_replays_status_note_and_title_show_broker_strings_as_text` |
| 11 LOW | not real | `_field` (`drive/commands.py`) refuses booleans before any range check. I ran it: `limit` and `count` set to `true` or `false` are each answered `bad_request: … expected int`. Nothing changed | — |

**Finding 3, one reader at a time.**
- Play, `.`, a retry and the 409 rebuild share one reader. A second caller waits for the read in flight instead of
  sending its own.
- A seek, a restart, or input turned on moves an epoch. A read begun before it applies nothing and shows no failure.
- Quick `.` presses step one after another. Play pressed, or a seek sent, while a step reads takes over from the step.

**Finding 7, the time-to-index rule.**
- The point is the first output frame at or after the time, in file order (recording-playback). So the rebuild goes
  forward only when no output frame applied since frame 0 is stamped at or after the time.
- That covers the review's case, a time equal to the last applied stamp. It also covers stamps out of file order. Both
  are tested.

**Finding 10, TSB's strings as text.** `as_text` is the Targets tab's function: each C0 and C1 control becomes its
picture. It now covers:
- the Recordings rows: target, id, type, owner, end words, and an unknown accounting state;
- the details line;
- the replay's status note;
- the replay's frame title, which shows the same target string.

## 2. Red, then green

- **Red:** all 18 new tests, run on `df21a49` itself (a throwaway worktree with only the new test files copied in):
  `18 failed`. The worktree has been removed.
- **Green:** the same 18 tests pass on the fixes, with the replay, Recordings, drive, fleet view, sidebar and gallery
  tests around them.
- **Four tests needed fixing while I wrote them; none of these was a code defect:**
  - The play-during-a-step test passed on `df21a49` at first, because its read finished before play started. It now
    holds the step's read open.
  - The 422 test passed at first for the wrong reason: rows already loaded hid the note. It now refuses the tab's first
    load, as the review describes.
  - The click test clicked before the row was laid out, and landed on the rail.
  - The gated seek test also held the seek's own size scan, and so hung. Only the step's read waits now.

## 3. Checks before the push

- **The full suite** (`make contract-copy-check` and pytest), in three shards over every one of the 156 test files:
  **3319 passed, every shard exit 0.**
  - Shards 0 and 2 ran on `37181c2` and passed 1142 and 948.
  - The two commits after `37181c2` touch only these:
    - the import order of `test_replay_view.py`;
    - the manifest's one expected text;
    - the ten regenerated SVGs.
  - Shard 0's two files those commits reach, `test_replay_view.py` and `test_snapshot_regeneration.py`, passed again on
    the head (18 passed).
  - Shard 1, which holds the gallery, ran again on the head, `d8f7ab3`: 1229 passed.
  - Its first run had failed 11: the ten pictures (the gallery entry below) and the New session race (§4), which did not recur.
- **`make lint` exits 0:** ruff, the 125 script tests, the import lint and the engine check. The leak check SKIPs
  locally; CI runs it.
  - Lint's first run found the import order of `tests/test_replay_view.py`, which I fixed in its own commit.
  - The shards had already collected that file, and the change is to import order only.
- **gitleaks 8.24.3:** no leaks, over the commits and over the report itself. **The environment grep** over the added
  lines and this report: 0 hits.
- **The gallery: ten pictures move, by the target's name alone.** Finding 1's fix names the fixture target where the
  replay and Recordings pictures showed its id. The suite found this; the ruling's line "the gallery is unchanged" holds
  for every other picture.
  - The ten are `recordings-tab`, `replay-view`, `replay-goto`, `replay-input` and `replay-not-shell`, at both sizes.
  - Their text diff moves only the rows that carry the target: "fixture-target" becomes "fixture target" in the
    Recordings rows and details line, the replay's frame title and its status note.
  - The `recordings-tab` entry's expected text follows the name.
  - Before and after PNGs are delivered beside the others (`moved/<entry>-<size>-names-{before,after}.png`), and the
    new-screen PNGs are refreshed.
- **The transport row's text is unchanged by finding 4.**
- **CI's one failure on `df21a49`,** `test_every_manifest_entry_is_reachable_by_keys[text-screen-settings-size0]`, is a
  flake (asked at 13:04).
  - Its diff is the scrollbar thumb's glyph on row 9 alone: `▅▅` committed, `▄▄` captured. The text rows match.
  - The entry passed 10 of 10 idle and 30 of 30 under load (six at once), on this branch and on `main` alike.
  - #223 did change Settings (the `replay.*` knobs). Its before and after pictures were delivered with the build.

## 4. What was not verified

- **Wall-clock pacing,** as before: the tests inject the sleep.
- **The `§3.11` status-row sentence for a 404 on `getRecording` from the Sessions tab.** The list now stays, with the
  toast. The table also names "the list's status", which the Sessions tab's status row does not show. That was outside
  finding 5, so I left it.

- **A New session race,** seen twice today, in no file this branch touches:
  `test_a_prefilled_target_not_in_the_loaded_list_is_created_not_the_first_row` failed with
  `NoMatches('#login-remember')`. The test's create meets a 404. The test then ends, and the late error reply queries a
  screen the test has already left (`new_session.py` `_on_create_error`).
  - It is the family of tsb-tui #147, which is open: a late reply on a New session screen that has changed.
  - Run alone, it passed 6 of 6.

## 5. Diff over `df21a49`

22 files, +1366 −919 (the ten regenerated SVGs make up most of both), plus this report:
- **`tsb_tui/`:** `model/replay_player.py`, `model/recordings.py`, `screens/terminal.py`, `screens/fleet_view.py`,
  `screens/replay_view.py`, `widgets/transport_row.py`;
- **`tests/`:** five test files, the manifest's one expected text, and the ten SVGs above;
- this report.

## Unresolved questions

- The 404 sentence in the Sessions tab's status row (§4 above): wanted, or is the toast enough?
- The New session race (§4): file it as a seen-once tsb-tui issue beside #147, or add it to #147?
