# Rulings — the TUI replay view design's open questions (E5 phase 23), 2026-12-23 13:0x

The orchestrator's DEFAULTs, veto by line, on `design-261223-tui-replay-view.md` §10 (drafted 12:4x by a native Opus designer, O78 (a)). The 31 PROPOSED items (§11) wait for the designer review and are not ruled here.

- **OQ-1 (the seek answer names no size): (a), a contract change, asked of the operator.** `getRecordingScreen` at v0.37.0 answers the dump and `TSB-Frame-Index` only; the dump is made at the seek grid's size (C4 `prefix_ready` carries `cols`/`rows`; C2's `prefix` frame passes them to a live client; the HTTP answer drops them). A released-contract gap, so it is a tsb-program PR on the operator's go: two required response headers beside `TSB-Frame-Index`, the dump's columns and rows (u16, 1..65535, `common#/$defs/cols`/`rows`), with `C1/recording-screen` asserting them and recording-playback step 12 naming them. No provider builds the operation before phase 22, so required is safe; an older consumer ignores them. **Until it lands, the view builds (b)** (it learns the size from the frames up to the seek point, keeping the last code 10), never (c) a guessed size; phase 22's brief carries the headers once released.
- **OQ-2: (a) output only.** The seek grid is fed output frames and resizes (recording-playback step 11: "open, frames, resize, prefix, close"; C4 `vt-seek-prefix`); gap, broker, incomplete and size lines are recording metadata, never bytes in the grid, as live (a C3 gap frame carries no payload). The view's grid gets code 0 only, and TSB's lines are chrome. Phase 22's brief states it.
- **OQ-3: as recommended.** 128 frames per request (`replay.range_frames`, a TUI setting 1–1000), one range read ahead while playing, at most one frames request and one seek in flight per view, no read after the end marker; an empty answer ends play.
- **OQ-4: (a)** re-read from the next frame not yet applied when input is turned on.
- **OQ-5: (a)** send the seek and let the 409 decide, once per recording per open.
- **OQ-6: (b)** after a 409, play from frame 0 without pacing up to the point asked for, then at the chosen speed; forward jumps play ahead unpaced (P13).
- **OQ-7: (a)** re-read `GET /auth/me` when the view opens.
- **OQ-8: (a)** no polling and no automatic retry at E5; `r Retry`; the 404 sentence says a just-ended recording may not be finalized yet.
- **OQ-9: (a)** nothing from a failed answer applies; a range applies only after its end record.
