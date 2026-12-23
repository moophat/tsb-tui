### Severity counts

- **BLOCKER:** 0
- **HIGH:** 3
- **MEDIUM:** 5
- **LOW:** 5

---

### Findings

#### HIGH

1. **H1 — Input word visibility contradicts Phase 23 Requirement 4 and P17**
   - **Where:** [design-r1.md](design-r1.md#L534) (§3.10, P16)
   - **Rule broken:** [phase-23-u7-replay-view.md](phase-23-u7-replay-view.md#L56-L61) Requirement 4 ("Without the permission it shows that input is withheld, where the answer says so"), plus internal contradiction with [§3.10 P17](design-r1.md#L557-L567) and [§8.1 T5](design-r1.md#L810). P16 states "`i` **and the transport row's input word** appear only when `Me.permissions` holds `recording.input`", which would hide `input withheld · N frames` from principals who lack `recording.input`.
   - **Fix:** Change §3.10 line 534 so only the `i` toggle (key, Menu entry, and clickability of the input word) is gated on `recording.input` in `Me.permissions`; the `input withheld · N frames` indicator in the transport row must always appear whenever an end record reports `withheld: true`.

2. **H2 — `drive` `replay` `step: "seek"` contradicts itself and Ruling OQ-6(b) on 409 (`recording_initial_size_unknown`)**
   - **Where:** [design-r1.md](design-r1.md#L657) vs [#L685-L687](design-r1.md#L685-L687) and [#L701](design-r1.md#L701) (§5)
   - **Rule broken:** [rulings.md](rulings.md#L10) OQ-6(b) ("after a 409, play from frame 0 without pacing up to the point asked for, then at the chosen speed"), [phase-23-u7-replay-view.md](phase-23-u7-replay-view.md#L68-L69) Requirement 7 (`drive` uses the view's replay op), and internal consistency: line 657 defines `seek` returning `ok: true` with `"by": "frames"` when rebuilt from frame 0 on OQ-6, whereas lines 685–687 and line 701 return `ok: false, error: "recording_initial_size_unknown", status: 409, index: 0` ("The view plays it from the start"), and [§8.3 D2](design-r1.md#L841) requires testing every error in §5's table.
   - **Fix (open design choice — requires ruling):**
     - *Option A:* Align `drive` `seek` with OQ-6(b): on 409, rebuild unpaced from frame 0 up to the requested point and return `ok: true` with `"by": "frames"` (optionally adding a field/event indicating `seek_available: false` / `recording_initial_size_unknown`, and updating `#L685-L687` & `#L701`).
     - *Option B:* Return `ok: false, error: "recording_initial_size_unknown", status: 409` on the *first* 409 (either resetting to `index: 0` or after rebuilding), and `ok: true, by: "frames"` on subsequent seeks.
     - *Option C:* Keep `ok: false, error: "recording_initial_size_unknown", index: 0` in `drive` without rebuilding to the target, removing `"by": "frames"` from `#L657` (which makes `drive` diverge from the view's OQ-6(b) behavior).

3. **H3 — Malformed code-10 size-marker handling contradicts itself across §3.2/§5 and §2/§3.11/§8.2**
   - **Where:** [§3.2](design-r1.md#L356) and [§5](design-r1.md#L705) vs [§2 item 2.4](design-r1.md#L319), [§3.11](design-r1.md#L600), [§3.11 mockup](design-r1.md#L619), and [§8.2 S9](design-r1.md#L831)
   - **Rule broken:** [recording-playback.md](recording-playback.md#L26) ("readers MUST reject malformed markers") and [rulings.md](rulings.md#L13) OQ-9(a) ("a range applies only after its end record"). §3.2 (`#L356`) and §5 (`#L705`) validate code-10 grammar before applying any frame in the range (`answer_failed`, screen remains at `A−1`, retryable), whereas §2 (`#L319`), §3.11 (`#L600`, `#L619` showing frame `5 133` inside range `[5120, 5248)`), and S9 (`#L831`) apply valid frames `[A, N)` and stop permanently before frame `N` (`the screen before frame N`, `Esc Back`).
   - **Fix (open design choice — requires ruling):**
     - *Option A (whole-range rejection):* Check code-10 grammar before applying the range (`#L356`, `#L705`) so nothing in `[A, B)` applies, but mark it permanent (`Esc Back`, not `r Retry`) since a stored malformed marker won't change on retry, and update `#L319`, `#L600`, `#L619`, `#L831`.
     - *Option B (stop before frame `N`):* Keep whole-range rejection for `x-binary-layout` framing failures (`answer_failed`), and for a decoded frame with an invalid code-10 payload apply `[A, N)` and stop permanently before frame `N`; update `#L356` and remove `"or a malformed size marker"` from `#L705` (giving `drive` a distinct permanent error code if needed).

---

#### MEDIUM

4. **M1 — Interim OQ-1(b) seek-size scan breaks on `time` seeks and backward seeks**
   - **Where:** [§3.9](design-r1.md#L469-L473), [§8.1 T7](design-r1.md#L812), and [§10 OQ-1(b)](design-r1.md#L893)
   - **Rule broken:** [rulings.md](rulings.md#L5) OQ-1(b) ("it learns the size from the frames up to the seek point, keeping the last code 10") and [§3.2](design-r1.md#L359) (never use time boundaries on `getRecordingFrames`). For a `time` seek, the target frame index is unknown before `getRecordingScreen` returns `TSB-Frame-Index`, so reading frames "before a seek" is impossible. Also, "from the last index it knows up to the target" fails on a backward seek after an earlier forward jump left an unread prefix (e.g. jump to 5000, then seek back to 2000).
   - **Fix:** In `#L469-L473` and `#L893`, specify that under interim OQ-1(b) the view sends `getRecordingScreen` first and buffers its body, reads `TSB-Frame-Index`, scans any uncovered interval from the highest covered prefix `<= TSB-Frame-Index` (or `0`) up to `TSB-Frame-Index` using recorded `(index, cols, rows)` history from prior reads, opens the grid at the resolved code-10 size, and then feeds the buffered screen bytes. Note the extra `getRecordingFrames` scan in T7 (`#L812`) while OQ-1(b) is active.

5. **M2 — `target:` query filter and `drive` `list.target` pass target names where the protocol requires target IDs**
   - **Where:** [§1.6 P21](design-r1.md#L242), [§1.6 mockup](design-r1.md#L253), and [§5 transcript](design-r1.md#L664)
   - **Rule broken:** [openapi-recordings-paths.json](openapi-recordings-paths.json#L10-L16) (`target` query parameter uses `common.schema.json#/$defs/id` and `"Filter by target id."`) and [recording-playback.md](recording-playback.md#L53) ("A record identifies its target only by id."). While [§1.6](design-r1.md#L235) distinguishes target names from target IDs, `#L242` forwards `target:` tokens directly to TSB as `target`, and `#L253`/`#L664` send the display name `rtr-core-01`.
   - **Fix:** Resolve `target:<name>` to its target `id` from the TUI's already-loaded targets model before sending `listRecordings` (passing through raw IDs when no name matches, or rejecting unknown names), or document that `target:` / `drive` `list.target` takes a target ID and update `#L253` and `#L664`.

6. **M3 — Withheld hole counting misclassifies trailing walk-clipped indices when no end marker exists**
   - **Where:** [§3.2](design-r1.md#L357)
   - **Rule broken:** [recording-playback.md](recording-playback.md#L57) ("A range past the walk end is clipped to its end") and [recording-frames.schema.json](recording-frames.schema.json#L28-L30). Line 357 says only `"Indices after a served end marker are past the walk, not holes"`, which treats trailing indices `(last_served_index, to_index)` in recordings without a code 3/4 end marker (`unknown_suffix`, `unsettled`, `outside_scope`, `legacy`) as withheld holes—even when `end.withheld` is `false`.
   - **Fix:** Count holes only strictly before `last_served_index` (plus `[from_index, to_index)` if `served == 0` and `end.empty == false`), and force `0` whenever `end.withheld` is `false`.

7. **M4 — Post-seek `Time`, `Elapsed`, and timeline head are undefined while paused or after seeking past the end**
   - **Where:** [§1.4](design-r1.md#L118), [§3.5 P11](design-r1.md#L395-L397), and [§3.9](design-r1.md#L469-L474)
   - **Rule broken:** Internal consistency of the transport row (`#L118` and `#L395-L397` derive `Time`, `Elapsed`, and the timeline head solely from `"the stamp of the last output frame applied"`). `getRecordingScreen` returns attach-prefix bytes and `TSB-Frame-Index` with no timestamp; while paused after a seek (or after seeking past the end where the next read returns `empty`), no output frame is applied, leaving `Time`, `Elapsed`, and the timeline head at the pre-seek position.
   - **Fix:** Define the immediate post-seek clock before the next output frame applies (for example, using the clamped target time for time seeks or `record.end` when past end, and under OQ-1(b) the last output frame's timestamp before `TSB-Frame-Index` for index seeks, or a `--:--:--` placeholder until the next frame/`empty` arrives once OQ-1(a) lands).

8. **M5 — The `80×24` mockups violate §1.4's transport-row compaction order**
   - **Where:** [§1.5 `80×24` mockup](design-r1.md#L179), [§3.9 `Go to` mockup](design-r1.md#L518), and [§3.10 `Show typed input?` mockup](design-r1.md#L570)
   - **Rule broken:** [§1.4](design-r1.md#L115-L120) states `"at 80 columns or less the word goes (▶ ×1)"`, `Timeline` shrinks to 10 cells *first*, and `Size` drops *second*. All three `80×24` mockups keep the word `paused` (`▮▮ paused ×1`) and an 18-cell timeline while dropping `Size` (`132×40`).
   - **Fix:** Update the three `80×24` mockups to `▮▮ ×1` with a 10-cell timeline (making room for `132×40`), or adjust §1.4's drop table to match the mockups.

---

#### LOW

9. **L1 — §6.1 status-row threshold `"from 160 columns"` mismatches the `160×45` mockup**
   - **Where:** [§6.1](design-r1.md#L728) vs [§1.5 `160×45` mockup](design-r1.md#L149)
   - **Rule broken:** Internal consistency (`#L728` claims `Shift+←` `Shift+→`, `PgUp` `PgDn` show in the status row `"from 160 columns"`, yet `#L149` at 160 columns omits them with only 3 spare columns left).
   - **Fix:** Change `#L728` to `"—"` (Menu / `?`) or `"from 200 columns"`, or shorten the status row in `#L149` to include it.

10. **L2 — `,` (step back) can underflow `u64` at frame `0`**
    - **Where:** [§3.9 P12](design-r1.md#L481)
    - **Rule broken:** [openapi-recordings-paths.json](openapi-recordings-paths.json#L251) (`index` is `u64`, so `-1` causes `422`).
    - **Fix:** Specify that `,` is disabled / a no-op when `next_index == 0` (and note that stepping back onto a non-output frame yields an unchanged screen).

11. **L3 — §1.4 P4 description (`start and end`) vs `160×45` status row**
    - **Where:** [§1.4 P4](design-r1.md#L109) vs [§1.5](design-r1.md#L149)
    - **Rule broken:** Internal wording mismatch (`#L109` says `start and end`; `#L149` shows `10 Dec 14:02 · killed (idle)`, i.e. start time and end state/reason).
    - **Fix:** Reword `#L109` to `"start and end state (and reason)"`.

12. **L4 — `^\ p` vs `design-261010-tui-design.md` §2.4, and missing `r Retry` on Recordings tab list failures**
    - **Where:** [§1.1](design-r1.md#L75), [§6.1](design-r1.md#L655), [§9](design-r1.md#L858)
    - **Rule broken:** [design-261010-tui-design.md](design-261010-tui-design.md#L473) originally listed `n p` for next/previous session (`§9` notes `p` is free in the built `model/actions.py` because New session moved to `n`). Also `#L655` omits `r Retry` for Recordings tab list failures covered in [§3.11](design-r1.md#L581-L583).
    - **Fix:** Verify `p` is unallocated in `tsb-tui`'s `model/actions.py` (covered by U1), and add `r Retry` to the Recordings tab failure state/keys (`#L655`).

13. **L5 — Minor precision gaps (`since:`/`until:` date-only syntax, assumed-size wording, `replay.range_frames` bounds)**
    - **Where:** [§1.6](design-r1.md#L242) / [#L253](design-r1.md#L253), [§1.4](design-r1.md#L120) vs [§3.6](design-r1.md#L410)/[#L622](design-r1.md#L622), [§9](design-r1.md#L879)
    - **Rule broken:** Internal precision (`#L253` uses `since:2026-12-01` while `openapi-recordings-paths.json` expects RFC 3339 timestamps; `#L120` writes `80×24 assumed` while `#L410`/`#L622` write `size not recorded before the first output: shown at 80×24`; `#L879` omits OQ-3's `1–1000` range for `replay.range_frames`).
    - **Fix:** State local-midnight conversion for `YYYY-MM-DD` in `since:`/`until:`, clarify `80×24 assumed` as the compact label, and add `1 to 1000` to `replay.range_frames` in §9.

---

### Verification summary (checks 1–5)

- **Mockup widths & heights (check 4):** Verified by script across all 8 framed mockups (`#L130` `160×45`, `#L156` `80×24`, `#L187` `65×30`, `#L251` `160×45`, `#L276` `80×24`, `#L495` `80×24`, `#L547` `80×24`, `#L606` `160` cols). All inner widths, 4-column rails, and row counts (including `┆ N rows` placeholders) match their labels with zero display-width mismatches (subject to M5 on `80×24` transport-row content).
- **Phase 23 & Protocol (checks 1–2):** Requirements 1–7, `getRecording*` endpoints, half-open ranges, withheld-frame indexing, terminator checks, 404/409/422/429/503 handling, unknown HTTP/frame codes, `recording.input`, and `recording.replayed` are covered, except for H1, H2, H3, M1, M2, M3, and L2.
- **Rulings (check 5):** OQ-2(a), OQ-3, OQ-4(a), OQ-5(a), OQ-7(a), OQ-8(a), and OQ-9(a) are applied cleanly; OQ-1(b) has M1; OQ-6(b) has H2.

---

### PROPOSED items (§11) assessment

- **Sound as drafted (24 items):** **P1** (verify `p` free per L4), **P2**, **P3**, **P5**, **P6**, **P7**, **P8**, **P9**, **P10**, **P13**, **P15**, **P17** (with M3 hole-count fix), **P18**, **P19**, **P20**, **P22**, **P24**, **P25**, **P27**, **P28** (appropriately stops if live canvas has no max-size bound), **P29**, **P31**.
- **Sound with minor/medium clarifications (6 items):** **P4** (L3), **P11** (M4), **P12** (L2), **P14** (L5), **P23** (M4), **P30** (L1, L4).
- **Require revision before acceptance (3 items):** **P16** (H1), **P21** (M2, L5), **P26** (H2, H3).

---

### Status

**Changes requested (STOP before build on H2 and H3).** Resolve the open design choices in **H2** (`drive` `seek` on 409 under OQ-6(b)) and **H3** (malformed code-10 range vs frame handling), and fix **H1** and **M1–M5** before implementation starts.
lane: session=b792b754-035c-425e-8a9b-756709524ee0
