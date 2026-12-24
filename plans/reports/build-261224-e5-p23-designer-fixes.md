# Build — tsb-tui #223: the designer's notes fixed before merge

**AI-Model:** claude-opus-5-5 (c01-worker3) · branch `feat/replay-view` (on cda283e) · brief
`e5-p23-designer-fixes-1415.md` · verdict `tui-p23-replay-view/DESIGNER-VERDICT.md` (PASS with notes: 0 BLOCKER, 0
HIGH, 3 MEDIUM, 3 LOW).

**Outcome.** All four items are done, each red first where a test can show it. The three LOWs are left for the issue
the orchestrator files, as the brief says.

## What changed

| Item | Commit | The fix | Red first |
|---|---|---|---|
| 1, Menu hint (P4; D1) | 7706b3b | The replay row ends with the TUI's protected Menu hint, `F1 Menu`, which is the last hint to go as the row narrows. It takes no other hint of the session's, because a replay has no typist. F1 and a click on the hint both open the Menu | 3 status-row tests and 1 view test, red without the fix |
| 2, timeline colours (P31; D2) | 021e83f | The row painted its whole text in `text` after the pieces, over their roles. The base style now goes under them (`stylize_before`), so `╳` is drawn in `warn` (amber), the part not yet played in `border` and the part played in `steel` | 1 test, red: every cell was drawn in text |
| 4, the end (ruled) | a98a9eb | At the end state the head stands at the record's end, so the timeline fills. The elapsed time follows the head (§3.5) and reads the length. A gap's mark stays | 1 test, red: the head stood at the last output |
| 3, state snapshots (U3; D3) | c78615a | 12 new pictures from a recording 29:33 long with input and a gap, held at a frame by the player's own sleep so each picture is the same on every run: playing past the gap with input withheld, paused, input on with its tape, and a 503 failure line, each at 160x45, 80x24 and 65x30 (the phone profile). Each test also asserts what its picture shows | new pictures; their tests passed as written |
| the moved pictures | 7647e7e | replay-view, replay-goto and replay-input, at both sizes | — |

**The Menu hint's form.** P4 writes it as `≡ Menu ^\`. The redesign's ruled form, from P1 and #98, is the protected
hint `F1 Menu`, which every other row shows. The replay row uses the ruled form. P4 also names a Fleet hint, which the
brief does not ask for, so the row has none. FM01 was told at 14:2x, with a veto by line, and no veto had come by the push.

## Pictures (`tui-p23-replay-view/moved/`)

- **Moved, as before/after pairs:** replay-view, replay-goto and replay-input, each at 160x45 and 80x24. These replace
  the six `-names-before/after` pairs of the same pictures, whose after is this round's before.
- **New, after only:** replay-playing, replay-paused, replay-input-tape and replay-failure, each at 160x45, 80x24 and
  65x30.

## What the new pictures show that is not right (found, not fixed: outside this brief)

1. **replay-failure at 80x24.** The failure sentence runs past the row, so `… what is shown stays · r Retry` is cut. The
   status row still offers `r Retry`. The design gives no narrow form for §3.11's sentences.
2. **replay-input-tape at 65x30.** While the player waits out a long silence, the time piece grows
   (`14:14:34 · idle 6 s shortened to 5 s`) and pushes the timeline and the rest off the row. The design does not say
   how the idle note compacts.
3. **The 503 sentence is drawn in `text`.** The code gives `danger` only to a stopping failure, and a 503 keeps what is
   shown. P31 says `danger` for failure sentences. Whether a 503 counts as one is the designer's call.

## Checks

- The unit and view tests above: 40 status-row and transport-row tests, and the new state tests (12).
- `make lint` in the CI image: exit 0.
- gitleaks 8.24.3 over cda283e..HEAD: no leaks, 5 commits scanned.
- The full suite, as `make test` runs it (`contract-copy-check`, then pytest), in two shards over all 157 test files
  in the CI image `ci-tui-py:v0.22.4-7cf2643b…`, on 7647e7e:
  - shard 0: 1474 passed, 0 failed, exit 0 (46 min);
  - shard 1: 1863 passed, 0 failed, exit 0 (53 min);
  - together: 3337 passed, 0 failed.

## Unresolved questions

1. Items 1 to 3 of the found list: fix them in #223, or in the LOWs' issue?

## Round 2: the designer's second check (brief `e5-p23-designer-fixes-2-1545.md`)

The verdict was `DESIGNER-VERDICT-2.md`: the three MEDIUMs were fixed, one MEDIUM was new, and there were five LOWs.
The orchestrator's rulings (a) to (c) and item 4 are done here. The input tape cut at 65x30 and the missing rows range
at 80x24 go to tsb-tui #225, as ruled.

| Ruling | Commit | The fix | Red first |
|---|---|---|---|
| (a) a sentence that does not fit | 98ede0f | It is cut at a word boundary and ends in `…`, never mid-word. The way on (`r Retry`, or `Esc Back`) stays after it on the transport row. The status row shows `Esc Back` at every width where a stop says so; before, it appeared only from 120 columns. The whole sentence stays in the toast and the event log | 4 transport tests (80, 65, 44 columns, and fits-whole); 1 view test at 80x24 (a 404 mid-replay), red without the view change |
| (c) sentence colour | 98ede0f | Every failure or refusal sentence is drawn in `danger`, the 503 included. The 409's sentence (`seek is not available …: playing from the start`) stays in `text` | 1 test: the 503 was drawn in text |
| (b) the idle note | 98ede0f | At 80 columns or less it reads `idle 6 s → 5 s` (ASCII `->`). When even that does not fit, it drops. The timeline only shrinks | 2 tests, plus the glyph test |
| 4, Space stays | 9cf41fa | On the replay row, Space, `r Retry` and the Menu hint are protected, and the other hints go before them. The row used to drop its hints from the left, so Space and `r Retry` went first | 1 test at 160, 120, 80, 65 and 50 columns |
| the pictures | ab47fbd | the five pictures below | — |
| the stub's tests | 34e1a15 | two stub tests take the cut sentence at a 102-cell row | — |

**Two readings to confirm or veto.**
- **The cut sentence keeps its action.** When a sentence is cut, the transport row keeps its own `r Retry` or
  `Esc Back` after the `…`, as the 160-column rows draw it, and the status row carries the action too. I removed
  nothing from the row.
- **Below 65 columns.** The design names no width below the phone's 65 columns. There, if even the protected hints do
  not fit, they leave in this order: Space, then Esc Back, then `r Retry`, and the Menu hint last (D43). No named size
  reaches that point.

**Moved pictures** (in `tui-p23-replay-view/moved/`, as `-before` and `-after`; each `-before` is round 1's `-after`):

| Picture | Why it moved |
|---|---|
| replay-failure-160x45 | The 503 sentence is in `danger` (c). `Space Play` stays on the status row (4) |
| replay-failure-80x24 | The sentence is cut at a word with `…`, and `r Retry` stays on the transport row (a). It is in `danger` (c). `Space Play` is on the status row (4) |
| replay-failure-65x30 | As at 80x24 (a, c, 4) |
| replay-input-tape-80x24 | The idle note's short form, `idle 6 s → 5 s` (b) |
| replay-input-tape-65x30 | The short form, with the timeline back on the row (b) |

No other picture moved. The other seven state pictures, and replay-view, -goto, -input, -not-shell and the Recordings
tab at both sizes, compare equal.

**Checks.**
- `make lint` in the CI image: exit 0.
- gitleaks over 4bbbb30..HEAD: no leaks.
- The full suite, in two shards over all 157 test files on ab47fbd:
  - shard 0: 1475 passed, 0 failed, exit 0;
  - shard 1: 1874 passed, 2 failed. Both failures were in `test_replay_stub.py`: s7/s8 and s9/s10 waited for the whole
    failure sentence on a transport row that is 102 cells wide at 160x45 with the sidebar open. Ruling (a) now cuts
    those sentences at a word. 34e1a15 makes the tests accept the whole sentence or a cut at a word, and check that the
    whole sentence is still the player's notice. `test_replay_stub.py` then passed: 15 tests;
  - `make lint` exit 0 again after 34e1a15.

## Round 3: text-screen-settings-80x24 failed 4 of 4 CI runs on #223

**Cause.** The Settings picture depended on where the repository is checked out, not on timing. The gallery's
environment sets `TSB_TUI_TERM_LIBRARY` to an absolute path inside the checkout, and Settings shows it as
`term.library`, at line 88, below the fold. At this node's path (`/root/tsb-worker/tui-p23-view/…`) that line wraps onto
two rows, so the list is 142 rows long; at CI's `/work` it fits on one, so the list is 141 rows. One row moves the
scrollbar thumb at 80x24, from `▅▅` to `▄▄` on row 10. Main has the same leak. #223 lengthened the list with the
`replay.*` knobs, and only at that length does the one-row difference change the thumb's glyph. My 13:11 call
("flake") was wrong: every run at a given path gives the same answer. I reproduced CI's failure by mounting the
worktree at `/work`.

**Fix** (test-only):
- **Red first:** the gallery now asserts that no TextScreen entry shows the checkout's path. It failed for
  text-screen-settings at both sizes.
- **The fix:** the gallery pins the displayed `term.library` for Settings, as it already did for About.
- **The baseline:** text-screen-settings-80x24 is regenerated. Only the thumb glyph changes (`▅▅` to `▄▄`, row 10,
  CI's own capture). The 160x45 picture is unchanged. The before and after PNGs are in `moved/`.

**Checks.**
- The whole gallery, run at this node's path and again mounted at `/work`: 112 passed each time, with the two
  pictures identical at both paths.
- `make lint`: exit 0.
