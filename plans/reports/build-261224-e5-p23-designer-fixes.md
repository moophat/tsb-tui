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
