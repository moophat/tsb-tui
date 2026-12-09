# data-socket-redial — re-dial a session's data socket that ended alone

| | |
|---|---|
| **ID** | data-socket-redial |
| **Purpose** | When a session's data socket ends alone, re-dial it once and re-run the handshake, refusing input meanwhile and telling clients the data path was lost and restored. |
| **Status** | built (E1) |
| **Seams** | C2 |
| **Schemas** | `ws-frames.schema.json#/$defs/data_path`, `#/$defs/input_refused` |

**Words used here.**

- **control-side end**: an end reported on the connection's control socket:
  `channel_closed` or `connection_lost` naming the session, or that socket's own EOF.
- **the wait**: the moment the core gives a control-side end to arrive before it calls a loss alone.
- **keyboard holder**: the one attached client that holds the control token and may type.

## Steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | SF-CO | SF → CO | WebSocket | binary: input bytes, at any time from the loss until reattach-handshake's `live` | keyboard holder (a non-holder's input is typing-ownership's) | The core MUST NOT forward it to the worker and MUST NOT hold it for later (`hello`; C2/stream-input-refused-replaying, whose named core test covers `hello` to `live`; the window from the loss to `hello` is owed). | `input_refused` `replaying` (C2/stream-input-refused-replaying) | the sending client |
| 2 | SF-CO | CO → SF | WebSocket | `data_path` `lost` | the core | Outside a recording hold, the core MUST send it only once the wait has passed with no control-side end; a recording hold sends it at the hold (`data_path`; C2/data-path-marker). It says input may not reach the target and output may not come back. | — | every client attached to the session |
| 3 | SF-CO | CO → SF | WebSocket | `data_path` `restored` | the core | The core MUST send it when the re-dial's handshake reaches `live` (reattach-handshake step 2; `data_path`; C2/data-path-marker). The gate of step 1 opens at the same `live`. A handshake that ends in `release` (`hello_ack` `ended: true`) never reaches `live`, so no `restored` is sent; reattach-handshake step 3 takes the ended session (→ spooled-end-finalize) and closes every attached client, 4012 for an end from outside TSB, 4010 for `killed` (spooled-end-finalize step 2). Whether that end is audited as a spooled end or live (→ session-end-from-outside): Open items. | — | every client attached to the session |
| 4 | — | CO → CO | — | — | the core | When the core cannot restore the session's output and finds the session already ended, it closes every attached client as that end says: 4012 for an end from outside TSB, 4010 for `killed`. No `data_path` `restored` is sent. | — | — |
| 5 | — | CO → CO | — | — | the core | When the core cannot restore the session's output and no end is known, the session ends `terminated` with reason `worker_lost`, every attached client is closed 4012, and no `data_path` `restored` is sent. | — | every attached client, by 4012 (session-end-from-outside) |

## Refusals and who is told

- **Input during the loss.** One gate, two ends, as in reattach-handshake: the core refuses client input on C2 from the loss
  until `live` (step 1), and the worker delivers no input frame before `replay_done`. The
  core holds nothing for later.
- **An input frame lost in flight.** The core records an input frame before it sends it (ttyrec `x-sidecar`, input
  rule; byte-relay), so a frame sent into a peer that died, or the frame refused `too_large`, is in the recording and
  never reached the target. tsbc `recordings-match-frames-in` allows one such frame per lone re-dial. No C2 message names it: C3's `input_refused` reasons are never C2's (byte-relay). Clients learn only
  `data_path` `lost`.
- **A silent target is not a lost data path.** `data_path` reports what the core observed of its socket to the
  worker; input delivered to a target that does not answer is quiet-prompt's (`data_path`; C2/data-path-marker).
- **Not data-socket-redial.** A VT worker's death breaks no data socket, so it runs no handshake and sends no
  `data_path`.

## Security considerations

- **Who may type.** No byte reaches the target from the loss until `live`: keystrokes typed while the screen still
  replays are how you type into the wrong prompt. Input
  refused here is gone; nothing sends it later.

## Open items

- **The wait.** No knob, range or bound for it. Unspecified.
- **Successive losses.** A loss of the re-dialled peer is a new loss with its own one re-dial ("once for each such
  loss"). No bound on successive losses, and no rule on a second `lost` before `restored`. Unspecified.
- **What a surface shows.** The contract says what `lost` and `restored` mean, not what a surface does with them;
  no corpus clause gives a surface freedom here, so this document grants none. Unspecified.

## Picture

**Recording hold.** When a recording sync failure holds a session, the core closes that session's data peer and suppresses its redial until the next core start; it keeps the shared control peer and heartbeats. [owed]
