# grid-restore — keep every grid through a VT worker's death or a core restart

| | |
|---|---|
| **ID** | grid-restore |
| **Purpose** | Keep every grid through a VT worker's death or a core restart: learn what the VT worker holds, restore from the last snapshot, re-feed, and hand a grid that cannot be rebuilt to stale-screen. |
| **Status** | E2 (the VT worker and its seam, C4, are new at contract-v0.3) |
| **Seams** | — |
| **Schemas** | `ws-frames.schema.json#/$defs/input_refused`, `#/$defs/data_path`; `common.schema.json#/$defs/alert_kind`, `#/$defs/alert_subjects` |

**Words used here.**

- **grid**: a session's terminal state, held by the VT worker behind `VTParser`.
  PTY `shell` sessions only: no other session type is opened.

## Steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | — | CO → CO | — | — | the core | When a session's screen state cannot be rebuilt after a restart, the core raises the stale flow with cause `grid_lost`, unless a choice is already pending. A restart that lost nothing and rebuilt the screen raises none. | — | every attached client (stale-screen) |
| 2 | SF-CO | CO → SF | WebSocket | → session-attach: `prefix` + binary: dump (conventions V15) | the core | After a core or a VT worker restart, the next attach's dump MUST yield the screen the rebuilt grid holds [C2/prefix-after-restart]. | no VT worker holds the grid: session-attach step 9 (4011) | the attaching client |

## Refusals and who is told

- **Clients while a grid is rebuilt.** After a VT worker's death the data path never broke: no handshake runs, no
  `data_path` is sent and input is not gated. At a core restart input is refused `replaying` from `hello`
  until `live` (reattach-handshake step 1; ws-frames `input_refused`).
- **While no VT worker holds a session's grid.** No snapshot can be taken, so the commit point does not advance and
  `vt_unavailable` stands (→ operator-alerts step 5). The
  recording keeps every frame meanwhile and the restore re-feeds them (common `alert_kind`); a session that
  must reattach meanwhile waits for a snapshot at most `snapshot.wait_sec`, then gives the grid up.
  An attach is held, then closed 4011
  (session-attach step 9).
- **Who is told.** Every attached client learns a `grid_lost` from stale-screen's `stale` frame; `broker.health` holders
  learn `vt_unavailable` on the alert stream. No other message names a VT worker's death.

## Security considerations

- **Who may type.** During a core restart's rebuild no byte reaches the target from `hello` until `live`
  (reattach-handshake step 1). A VT worker's death replays nothing to anyone,
  so it gates no input. A grid that cannot be rebuilt refuses all input until the keyboard holder
  chooses a remedy (stale-screen).

## Open items

5\. **Closed — queue A1.** The VT worker being down while the core runs loses no recorded output: the recording keeps
   every frame and the restore re-feeds them. A grid can still be lost: a session that is not recorded, a
   size change that missed its snapshot, or a grid given up after `snapshot.wait_sec` — each
   cause `grid_lost`. Lost output is only ever a declared gap, cause `gap`.

7\. **Unspecified:**
   - whether replayed frames the attached clients already received go to them again;
