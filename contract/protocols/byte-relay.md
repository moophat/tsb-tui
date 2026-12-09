# byte-relay — a live session's terminal bytes, both ways

| | |
|---|---|
| **ID** | byte-relay |
| **Purpose** | Carry a live session's terminal bytes both ways — the keyboard holder's input to the target, the target's output to every attached client — recording input before it is sent. |
| **Status** | built (E0–E1); grows E2 |
| **Seams** | C2 |
| **Schemas** | `ws-frames.schema.json` (top: binary frames), `ws-frames.schema.json#/$defs/input_refused`; `session-record.schema.json#/properties/recording` |

## Steps

Words used below:

- **keyboard holder**: the one attached client holding the control token, the right to type. Who it
  is and how the token moves is typing-ownership's.
- **seq**: a frame's number, per session and per direction, from 1. Output's is the worker's;
  input's is the core's own counter.

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | SF-CO | SF → CO | WebSocket | binary: input bytes (conventions V15) | keyboard holder (→ typing-ownership) | the core takes the bytes in the order the client sent them (`ws-frames.schema.json` top) | not forwarded, never held: `ws-frames.schema.json#/$defs/input_refused` (reasons below) | the client that sent them |
| 2 | SF-CO | CO → SF | WebSocket | binary: output bytes (conventions V15) | every attached client, view-only included | each client receives the payload, envelope stripped, through its own output queue | a queue that will not drain: close 4011 → session-detach | every attached client |

- **Step 1.**
  - The core MUST forward input only from the keyboard holder, the owner's
    take-over by typing being typing-ownership's. Graded by `C2/owner-takeover-by-typing`.
  - The core MUST answer every input it does not forward with `input_refused`, and MUST NOT hold it for later
    (`ws-frames.schema.json#/$defs/input_refused`). Graded by `C2/stream-input-refused-unreachable`, `C2/stream-input-refused-replaying`, `C2/stale-flow`, `C2/owner-takeover-by-typing`.
  - A surface MAY prefilter operator input before it reaches the broker. The recording then holds
    what reached the broker.
- **Step 2.**
  - The core MUST send each attached client the output bytes unchanged, in `seq` order, none repeated and none
    skipped, view-only clients included (`ws-frames.schema.json#/$defs/prefix`). Graded
    by `C2/attach-ok-bytes-roundtrip`, `C2/attach-prefix-mid-session`.
  - **Status E2:** each attached client MUST have its own output state, so a client that stops reading delays no other
    (C2 decisions 3 and 5, as `C2/per-client-output` states them). Graded by `C2/per-client-output`.

## Refusals and who is told

Client input the core does not forward (step 1) is answered on the WebSocket, to the client that sent it
(`ws-frames.schema.json#/$defs/input_refused`). The reasons, and the protocol that owns each trigger:

| reason | when | owner |
|---|---|---|
| `not_typist` | the sender does not hold the control token | → typing-ownership |
| `stale` | a stale-screen choice is pending: every client's input is refused until one is chosen | → stale-screen |
| `replaying` | the data path is being restored, from `hello` or a lone data-socket loss until `live` | → reattach-handshake, → data-socket-redial |
| `unreachable` | the session is `unreachable` (a v0.1 worker, or a peer whose version the core does not know) | → core-restart |

A receiver reads a reason it does not know as "input was refused" (conventions V5).

A client whose output queue will not drain is detached with close 4011, the session living on
(`ws-frames.schema.json#/x-close-codes`; → session-detach). A session's end closes every client 4010 or 4012 (→ session-end-by-tsb,
→ session-end-from-outside).

## Security considerations

- **Typed secrets are recorded.** Operator-typed input, passwords included, is recorded verbatim. Every surface warns before attach when recording is active
  (`session-record.schema.json#/properties/recording`; → session-open, → session-attach). A deployment may switch recording off
  (the policy's `recording`); the recording's input and output frames are then not written.
- **Who may type** is typing-ownership's. byte-relay forwards only the keyboard holder's input (step 1).
- **A prefilter is not automatically a control.** A surface's prefilter (step 1) is enforceable where a surface
  backend holds the broker credential and proxies for the operator, and advisory where the operator's client holds
  its own. The core never parses, classifies or interprets a command.

## Open items

2\. **The non-holder's input and the owner's typing, already ruled**. The core answers a non-holder's input `not_typist`, and the owner's typing takes the
   keyboard (ws-frames `attached`, `input_refused`). A surface's own filter is a guardrail (conventions
   V9). The consumer rule is typing-ownership's.

5\. **Unspecified:** a zero-length binary input message. It is not event E1, no data
   frame can carry it, and no `input_refused` reason names it.

6\. **Unspecified:** which `input_refused` reason the core sends when more than one applies, for
   example a non-holder typing while a stale choice is pending.

## Picture

**Recording hold.** A sync failure serializes the input gate, writes and closure of this session's data peer. Input forwarded before the barrier was recorded before send; admitted but unforwarded input is refused, never reported delivered. While held, refuse input with `recording_unavailable`. [owed]
