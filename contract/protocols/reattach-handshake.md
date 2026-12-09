# reattach-handshake — bring a session's data path to live

| | |
|---|---|
| **ID** | reattach-handshake |
| **Purpose** | Bring one session's data path to live so that no output is lost, repeated or silently spliced, declaring any loss as a gap. |
| **Status** | built (E1); grows E2 |
| **Seams** | C2 |
| **Schemas** | `ws-frames.schema.json#/$defs/input_refused` |

**Words used here.**

- **keyboard holder**: the one attached client that holds the control token and may type.

## Steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | SF-CO | SF → CO | WebSocket | binary: input bytes, at any time from `hello` until step 2 | keyboard holder (a non-holder's input is typing-ownership's) | The core MUST NOT forward it to the worker and MUST NOT hold it for later (`hello`; a core test grades it; tsbc `control-reattach`). | `input_refused` `replaying` (C2/stream-input-refused-replaying) | the sending client |
| 2 | — | CO → CO | — | — | the core | Input stays refused `replaying` until the session's output is restored. From then on output flows live again and the `replaying` refusal ends, but every other input rule still applies: a client that may not type is still refused, and while a stale-screen choice is pending, whether restoring the output found lost output and raised it or it was pending already, every client's input, the keyboard holder's included, stays refused `stale` until that choice is answered. | — | the caller: session-open offers the session northbound only now (`live`); data-socket-redial sends `data_path` `restored` |
| 3 | — | CO → CO | — | — | the core | A session found ended while its output was being restored never resumes: the core closes every attached client, 4012 for an end from outside TSB, 4010 for `killed`. | — | as spooled-end-finalize says; under a running core every attached client, by its close |

## Refusals and who is told

- **Input during the handshake.** The gate is two checks in two processes: the core refuses client input on C2 from
  `hello` (or the loss) until `live` (step 1), and the worker delivers no input frame that arrives before
  `replay_done`. A worker's `input_refused` `replaying` is a core defect; tsbc `control-reattach` fails a
  capture that shows one.
- **A worker the core cannot speak to.** `unsupported_proto` or `unknown_cmd` in answer to `hello` makes the
  session unreachable / protocol: never killed, input refused `unreachable`, the operator drains
  it.

## Security considerations

- **Who may type.** No byte reaches the target from `hello` (or the loss) until `live`: keystrokes typed while the
  screen still replays are how you type into the wrong prompt. The core holds no refused input for later.

## Open items

- **OPEN, the contract against itself — the scope of `unreachable`.** common `session_state`: "at this tag only a v0.1
  worker under a v0.2 core"; C1/session-unreachable: "locally, only a v0.1 worker". The local IPC seam reads it wider:
  `unsupported_proto` or `unknown_cmd` from any peer whose version the core does not know makes its sessions
  `unreachable` / `protocol`. Not in the queue or the review log; conventions open item 17
  carries it.
