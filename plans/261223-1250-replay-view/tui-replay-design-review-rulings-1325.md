# Rulings — the replay-view design's cross-family review (agy Gemini, 13:2x), 2026-12-23 13:2x

The orchestrator's DEFAULTs, veto by line. Review: 0 BLOCKER, 3 HIGH, 5 MEDIUM, 5 LOW; every finding checked against the draft and accepted. The 31 PROPOSED items are accepted as drafted, P16, P21 and P26 as revised below.

- **H1:** only the `i` toggle (key, Menu entry, the input word's clickability) is gated on `recording.input`; the `input withheld · N frames` indicator always shows whenever an end record reports `withheld: true` (phase 23 requirement 4).
- **H2 (A):** drive's `seek` mirrors the view (OQ-6 (b)): on 409 it rebuilds unpaced from frame 0 up to the requested point and answers `ok: true`, `"by": "frames"`, with `"seek_refused": "recording_initial_size_unknown"` (TSB's code) so a rig sees the refusal; §5's table and D2 follow.
- **H3 (A):** a malformed code-10 marker fails its whole range (OQ-9 (a); "readers MUST reject malformed markers"): nothing in the range applies; it is permanent (`Esc Back`, no `r Retry`), since a stored marker does not change; §2, §3.11 (and its mockup), S9 follow.
- **M1:** under OQ-1's interim (b) the view sends `getRecordingScreen` first and buffers its body, reads `TSB-Frame-Index`, scans only the uncovered interval from the highest covered prefix at or below it (or 0) using its recorded `(index, cols, rows)` history, opens the grid at the resolved size, then feeds the buffered bytes; T7 notes the extra frames read while (b) is active. Once the size headers land, no scan.
- **M2:** `target:` tokens and drive's `list.target` take a name or an id: a name resolves to its id from the TUI's loaded targets; a token matching no name passes through as an id; the request always sends the id.
- **M3:** withheld holes are counted only before the last served index (and the whole range when nothing was served and the answer is not empty), and are 0 whenever `end.withheld` is false.
- **M4:** after a seek and before the next output frame: a time seek shows the clamped target time; an index seek shows the last applied output stamp before the index when known, else `--:--:--`; a seek past the end shows the record's end. The timeline head follows the same value.
- **M5:** the three 80×24 mockups follow §1.4's compaction order (`▮▮ ×1`, a 10-cell timeline, the size kept).
- **L1–L5:** fix as the review says (the 160-column threshold; `,` a no-op at index 0; P4's wording; confirm `p` is free in `model/actions.py` and add `r Retry` on list failures; date-only `since:`/`until:` as local midnight, the `80×24 assumed` label, `replay.range_frames` 1–1000 in §9).

Fold these into revision 2 of the design, list each change in a short "Changes in revision 2" section at the top, keep the PROPOSED numbering, and mark §10's questions with the 13:0x rulings (`tui-replay-design-rulings-1300.md`).
