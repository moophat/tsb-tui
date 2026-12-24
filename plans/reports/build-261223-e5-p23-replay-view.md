# E5 phase 23 (U7): the TUI's replay view — build report

**Verdict: built.** The view, the Recordings tab, the drive op and their tests are on `feat/replay-view`. That branch
sits on `main` at `05de128`, where the pin (#222) merged.

| | |
|---|---|
| **Date** | 2026-12-23 / 24 (Asia/Saigon) |
| **By** | claude-opus-5-5 (c01-worker3) |
| **Contract** | v0.37.0 (`37088ac9`), the authority over the design |
| **Design** | `plans/261223-1250-replay-view/design.md` revision 2, with the three rulings files beside it |
| **Corrections applied** | the 19:20 ruling (a frame code above 10 fails the range for good); the 19:35 ruling (`output incomplete`) |
| **Gap rulings applied** | the 22:39 rulings G1 to G3 and R1 to R7 (`e5-p23-u7-replay-view-rulings`), on this lane's gap report |

## 1. What was built

| Phase 23 requirement / design item | Where | Graded by |
|---|---|---|
| 1. The Recordings tab | `screens/fleet_view.py`, `model/recordings.py` | T1; `test_recordings_model.py` |
| 1. TSB's paging | the `▾ more` row and the `N+` count (P21) | T1 |
| 1. The query | `target:`, `owner:`, `type:`, `since:`, `until:`; a date means local midnight (L5); a word with no field is refused before sending | `test_recordings_model.py`; view test |
| 1. `target:` by name (M2) | resolves to the id; an ambiguous name sends nothing and lists the ids (N7) | `test_recordings_model.py`; view test |
| 1. `m Mine│all`; `r Retry` on a failed load | the tab | S2 |
| 1. Open by id; an ended row replays its recording (P29) | `TerminalScreen.replay_session`, which asks `getRecording`; a 404 gets the "may not be finalized yet" sentence | T2 |
| 2. Play by half-open ranges | `model/replay_player.py`: each next `from_index` is the last `to_index`; one range read ahead, never two in flight | T3; engine tests |
| 2. A range applies whole | nothing from a failed answer applies; the end record's flags are read | S4, S13 |
| 2. The grid gets code 0 only (P6, OQ-2) | TSB's frames are lines over the canvas top (P7) | T4 |
| 2. Gaps never spliced | the gap line and `╳` on the timeline | T4 |
| 2. Size markers followed (P15) | the canvas pans | S10 |
| 2. A size beyond `replay.max_size` stops play (P28, G1) | `replay.max_size`, default `1000x1000` | S10 |
| 2. Pacing by output stamps with the idle cap (P8, P9) | an injected sleep in tests | S11, S12 |
| 3. Seek through `getRecordingScreen` | then frames from `TSB-Frame-Index` | T7 |
| 3. The interim size scan of the uncovered interval only (M1) | never with input | S15; engine |
| 3. 409 (OQ-5 (a), OQ-6 (b)) | asked once per open, then rebuilt from frame 0 unpaced; forward jumps play ahead (P13) | T8 |
| 3. 429 and both 503s | the screen, position and play state are kept; play goes on after `seek_worker_unavailable` | S1 to S3 |
| 3. The clock after a seek (M4, N1) | `--:--:--` and a `┄` timeline when no head is known | U5 |
| 3. `,` and `.` | `,` does nothing at frame 0 (L2) | U6 |
| 3. Presses coalesce over 300 ms | one seek in flight; a newer jump replaces a waiting one | coalescing test |
| 4. Input | only the toggle needs `recording.input`; `Me` is re-read on open (OQ-7); the withheld indicator shows to everyone (H1, P17, M3) | T5, T9, T10 |
| 4. The first `i` per recording per run asks | the dialog says each read is audited | T9 |
| 4. Turning input on re-reads from the next frame not yet applied | OQ-4 | engine test |
| 5. Export | not in the view (P25) | — |
| 6. Nothing else | no ticket, no WebSocket; the grid is muted; unknown error codes go by status (V4) | U2, S7, S8 |
| 6. An unknown frame code | permanent, as the 19:20 ruling says; its bytes never reach the grid | S6 (corrected), R1 |
| 6. An unknown alert kind | keeps the TUI's existing rule | unchanged |
| 7. drive `replay` | `list`, `frames`, `seek`, with §5's fields and errors; a 409 answers `by: frames`, `seek_refused` and `asked` (H2); permanent failures answer `sent: false` on repeats (N5); `ambiguous_target` (N6); at the end `served: 0`, `sent: false` (G3) | D1 to D4, D2 from the stub |
| Keys, the Menu, mouse | a `replay` scope in the action table; `^\ P` (see "The leader letter" below); the Menu's "This recording · target · id" group heads the Menu only while the view is in front; hints by width (L1); clicks on the play state, speed, time, timeline, input word and hints; a canvas click plays or pauses (P20) | U1; Menu test |
| Non-shell recordings | a notice, then play (P22) | test; gallery |
| Glyphs | the ASCII fallbacks of P31 | — |
| Knobs | `replay.speed`, `idle_cap_s`, `line_hold_s`, `jump_s`, `coalesce_ms`, `assumed_size`, `max_size`, `list_limit`, `range_frames` | config tests |

### The leader letter: a STOP, ruled

**The conflict.** P1 and L4 gave Recordings… the leader letter `p`, checked free in the action table only. The view's
full suite then found it taken: `p` is the full view Targets tab's Map…, and
`test_no_letter_means_two_things_between_the_lists_and_the_leader` keeps a list key and a leader letter from meaning two
things.

**The ruling** (09:48, the orchestrator): `^\ P`, the test kept as it is. That test compares letters case-sensitively, so
`P` and `p` are two letters to it.

**What changed with it:**
- The key is noted in the design's §6.1 key table, as the ruling asked. This is the one plan file the build wrote.
- The Menu and All keys pictures (160x45) move by that letter alone. Before and after PNGs are with the others.

**Two more tests, updated to P29.** They expected the old ended-row notice, "This session has ended". They now prove
that the ended row's `⏎` asks for its replay and attaches nothing.

### Two choices the rulings confirmed

- **The frames decoder (R2).** The view decodes `x-binary-layout` itself (`model/replay.decode_frames`). It reads the
  body through the client's private `_recording_bytes`, because the client's own decoder raises one error for both an
  unknown code and a cut record. The ruling notes a tsb-program issue for a typed error or the raw body.
- **No `TSB-Screen-*` code (R3).** The seek size comes only from the frame scan, and S16 is not built.

## 2. Readings taken without a ruling

Each is a detail of look or of drive's surface. None changes what is fetched, sent, refused, recorded or audited.
Veto by line.

| # | Reading |
|---|---|
| R8 | A request that gets no HTTP answer at all (a refused connection, a timeout) says "TSB could not be reached (…); what is shown stays", with `r Retry`. §3.11 has no row for it. drive answers `request_failed` |
| R9 | The Recordings table drops columns as it narrows, in this order: TYPE, LENGTH, OWNER, ENDED, ID, SEEK. START, TARGET and RECORD stay. The design gives no order |
| R10 | A broker or output-incomplete line that breaks its grammar still shows, with "(its line could not be read)", as the gap line does (§3.7) |
| R11 | drive opens a recording of another session type without the P22 notice: the call is the agent's choice, as R5 rules for input |
| R12 | At open, before any output, the time and the timeline head are the record's start. M4 rules only the clock after a seek |
| R13 | A TSB line clears when an applied output frame's stamp is `replay.line_hold_s` past the line's own stamp. At the end of a recording it stays |
| R14 | The end row shows no input word, as §3.11's end mockup shows none. During play and when paused the word never drops |
| R15 | In the query, `owner:` wins over `m mine` |
| R16 | drive `frames`: `end` is the record's end state once the view stands at the end (its end marker or an `empty` answer), and null before |
| R17 | The Menu lists "Jump to 0–90 %" greyed, with "press 0 to 9 in the view": it needs a digit |
| R18 | Only H3 and R1's permanent stops block further sends. After a 404, a 422 or an unknown 4xx the view offers Esc Back, and Space plays again if the user asks |
| R19 | While the replay is in front, the canvas frame's title reads "Replay · target · id" |
| R20 | `include_input` in drive is stated per call (R5); a call without it turns input off for that read and sends nothing about input |
| R21 | After a 409 no action is greyed: jumps still work, rebuilt from frames (P13, OQ-6 (b)). §6.2's example "seek is not available for this recording" is read as the transport sentence, not as a greyed row |
| R22 | A recording id that breaks `common#/$defs/id` (path-safe) is refused before anything is sent, with a toast. The frames path is built from the id itself, since `tsb_tui` may not import `urllib` (the import lint) |
| R23 | All keys lists the replay view's keys under "In the replay view", as it lists Who's here's and Size's |

## 3. Tests: red first, then green

**Red.**
- The new and changed test files were run on the pin commit, before any of the view's code existed. The result: 6
  failed (the action table and config tests, on the new scope, rows and knobs) and 7 collection errors (the new
  modules are absent). The 99 tests the files share with the pin passed.
- **Mutation checks.** Each key rule was broken by hand and its test run. All 19 were caught (`KILLED`):
  - the next range from the last served index plus one (in the model and in the engine: two runs);
  - a frame code above 10 not permanent;
  - the size line matched with `$` rather than whole;
  - the withheld count past the last served index;
  - unknown codes accepted;
  - the idle cap off;
  - a scan from frame 0 every time;
  - the 409 not remembered;
  - a permanent stop not blocking a jump;
  - every frame paced (this first survived, and the test was strengthened to catch it);
  - a time seek not clamped;
  - the range check removed;
  - input asked for by default;
  - an ended row's old notice;
  - drive reading past the end;
  - an ambiguous name not refused;
  - the `+` count;
  - `input withheld` made droppable.

**Green**, as counted on the branch:

| File | Passed |
|---|---|
| `test_replay_model.py` | 37 |
| `test_replay_player.py` | 23 |
| `test_transport_row.py` | 9 |
| `test_replay_view.py` | 10 |
| `test_replay_stub.py` | 13 |
| `test_drive_replay.py` | 8 |
| `test_recordings_model.py` | 13 |

`test_actions.py` and `test_config.py` were extended. `test_discoverability.py` reaches Recordings… by a click.

**The gallery: new entries.** Five entries were added, each at 80x24 and 160x45:
- `recordings-tab`;
- `replay-view`;
- `replay-goto`;
- `replay-input`;
- `replay-not-shell`.

Their PNGs (`<entry>-<size>.png`) are delivered to the designer agent and the orchestrator beside this report's notice.

**The gallery: what else moved.** 27 baselines moved (25 in the gallery, 2 in P1), and for each a text diff of the old and new SVG shows only these
rows:
- **The full view's tab row now names Recordings after Alerts (P1), with its underline.** This moves:
  - `terminal-full-view` and `alerts-tab` (both sizes);
  - the target dialogs drawn over the Targets tab: `confirm-delete-target` and `target-details-own` (both sizes);
    `target-details-vendor-{follow,own,none}` (both sizes); `target-form-own-edit` and
    `target-form-vendor-{follow,own,none,warning}` (160x45).
- **`menu-palette` gains `Recordings…`.**
- **`text-screen-all-keys` gains `Recordings…` and "In the replay view".**
- **`text-screen-settings` gains `fleet_view.tabs`' new value and the `replay.*` knobs.**
- Their scrollbar thumbs move with the longer lists.
- **The leader-letter ruling then moved two of these again,** by one letter: `menu-palette` and `text-screen-all-keys`
  at 160x45 read `Ctrl+\ P` for `Ctrl+\ p`.
- **The P1 Menu pictures** (`redesign-p1/menu-list`, both sizes), which the full suite found, are drawn over the full
  view. Only their tab row moves, to name Recordings.

Before and after PNGs of each are delivered with the others (`moved/<entry>-<size>-{before,after}.png`).

**Other fixtures that moved.**
- The painted-rows golden (`fleet_view_painted_golden.json`) moves by the same tab row and underline, rows 1 and 2 in
  all six cases, regenerated with its own script.
- `test_the_alerts_tab_is_there_for_a_holder_and_absent_after_a_403` now walks the Recordings tab.

## 4. Checks before the push

**The view branch.**
- `make lint` exits 0: ruff, the 125 script tests, the import lint clean, and the engine check. The leak check SKIPs
  here, because its pattern is not on this machine; CI runs it.
- The environment grep over the added lines has 0 hits, and gitleaks 8.24.3 finds no leaks.
- **The full suite (`make contract-copy-check` and pytest), in three shards over every one of the 156 test files:
  3301 passed, every shard exit 0.**
  - Shard 0 ran on `d5e9fa8` and passed 1137. The commit after it touches only the two P1 Menu SVGs, whose one test
    file ran in shard 2.
  - Shards 1 and 2 ran on the head, `0b23991`, and passed 1219 and 945.
- **What the first full pass found, all fixed before the green run:**
  - the leader letter, a STOP that was ruled (§1);
  - two sidebar tests that expected the old ended-row notice (§1);
  - the two P1 Menu pictures (§3).
- **One more failure in that first pass, not fixed here.** `test_target_private_alone_offers_the_add_row_and_saves_an_own_target`
  failed once with `NoMatches('#new-session-position')`: a targets reply repainted a New session screen that was not
  composed yet.
  - Its file passed 44 of 44 run alone, and it passed in the green run.
  - It is the race of tsb-tui #147 (open), which this branch does not touch.

**The pin branch.**
- `make contract-check` exits 0, also committed.
- `make lint` exits 0.
- `make test` was run twice locally:
  - run 1: 3174 passed, 1 failed (tsb-tui #220, the alerts count under load);
  - run 2, in shards covering every file: one failure, tsb-tui #221, a flake already on main.
- On the orchestrator's go it was pushed. CI's full `test` job passed (1h24m), with lint and gitleaks. It merged as #222
  (`05de128`), and this branch was rebased onto it with no change to its tree.

## 5. What was not verified

- **The phone profile at 65x30.** U3 asks for 65x30 snapshots too. The gallery covers 80x24 and 160x45 only, so there
  is no phone snapshot.
- **S16 and the size headers.** Not built (R3).
- **Pacing in wall-clock time.** It is tested through an injected sleep. `tsbc serve`'s recordings stamp every frame
  alike, so no real wait occurs in the pilot tests.
- **Some keys and controls at the view level.** Shift+arrows, PgUp and PgDn, `<` `>` and the timeline click are wired
  and in the table, but no pilot test presses them. The engine's seek and speed are tested.
- **The ASCII glyph set** in the replay's pictures.
- **The lab.** Phase 24's drive case against the lab is U11's, after the pin. No lab, staging or rig was used.

## 6. Diff

| Branch | Change |
|---|---|
| `feat/pin-v0.37.0` | 57 files, +3245 −199. That is the contract copy at v0.37.0, the `program` gitlink, and the two About SVGs (the version string only) |
| `feat/replay-view` over `main` | 70 files, +9841 −2372 (the 27 regenerated SVGs make up most of the deletions), plus this report and the one-row note in the design's key table |

## Unresolved questions

- R8 to R23 above, for veto.
- The phone (65x30) snapshot of U3: wanted at this phase or not?
