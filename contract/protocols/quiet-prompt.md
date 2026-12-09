# quiet-prompt — ask the owner when typed input goes unanswered

| | |
|---|---|
| **ID** | quiet-prompt |
| **Purpose** | When typed input goes unanswered on a live link, ask the owner "Kill the session?" and act only on the owner's answer. |
| **Status** | built (E1) |
| **Seams** | C2 |
| **Schemas** (contract-v0.3) | `contract/schemas/ws-frames.schema.json#/$defs/quiet_prompt`, `#/$defs/quiet_prompt_answer`; `contract/schemas/common.schema.json#/$defs/ticket`. Read, owned elsewhere: `contract/schemas/session-record.schema.json` `owner`, `clients` |

- **E1**: the core forwards at least one byte from the keyboard holder's client to the worker as an input data frame.
  **E2**: the core receives an output data frame of at least one byte for the session.
  `t_in(s)` is the time of the latest E1, `sender(s)` the client that sent it.
- **`unanswered(s)`** is `t_in(s) > last(E2(s))`: you typed, and the program has printed nothing since. Only an E2
  answers input, never a TCP ACK, a keepalive reply or a window adjust.
- **`link_alive(conn)`**: the last E3 (any SSH packet, a keepalive answer included) came less than `link_timeout`
  ago; always true with no liveness signal. It turns false only as `link_timeout` fires or the connection goes,
  ending every session on it.
- The **`quiet_prompt` timer** is a knob, 180 s by default, a target's own value overriding it
  (conventions V7); the core's alone, never sent to a worker. No
  range is fixed: it crosses no wire, and the configuration has no contract shape yet.
- The **owner** is the principal in the record's `owner`, holding the owner token; its **attached
  clients** are the record's `clients` whose `user` it is (session-record). A prompt is **outstanding** from the
  moment it is sent until the first valid answer to it.

Why it exists: no signal shows whether a quiet task works or hangs, and reading output to guess is forbidden, so TSB
asks. It only asks, since some input is never echoed, such as a password prompt: the session's fate is the owner's, never the broker's.

## Steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | SF-CO | SF → CO | WebSocket | → byte-relay: binary: input bytes | keyboard holder (→ typing-ownership) | the core takes the bytes | input the core refuses (`input_refused`, any reason) is never forwarded, so never an E1 (→ byte-relay) | — |
| 2 | — | CO → CO | — | — | the core | Input from the keyboard holder that the core forwards to the target arms the quiet-prompt timer, counting from that input, while its sender stays attached and the link is alive; each new forwarded input re-arms it. Refused input never arms it. | — | — |
| 3 | — | CO → CO | — | — | the core | Any output of at least one byte for the session answers the input and disarms the timer; a declared gap, a keepalive or a link signal does not. | — | — |
| 4 | — | CO → CO | — | — | the core | When the sending client detaches, misses its pongs or is removed, the timer disarms. | — | — |
| 5 | — | CO → CO | — | — | the core | The timer fires once per unanswered input, after the configured quiet period. It asks the sender's client when the sender's principal is the owner, otherwise every attached client of the owner, and nobody when the owner has none attached. | — | — |
| 6 | SF-CO | CO → SF | WebSocket | `quiet_prompt` | the core | the prompt is outstanding | — | step 5's clients, no other |
| 7 | SF-CO | SF → CO | WebSocket | `quiet_prompt_answer` | an asked client | the first valid answer ends the prompt | from a client not sent that `prompt_id`, or once the prompt is not outstanding: ignored, no reply | — |
| 8 | — | CO → CO | — | — | the core | An answer with `kill` true ends the session `killed` / `owner`, on the owner's authority, as `DELETE /sessions/{id}` by the owner ends it. | — | → session-end-by-tsb: every client, close 4010 |
| 9 | — | CO → CO | — | — | the core | An answer with `kill` false changes nothing; the question comes again at the next unanswered input or attach. | — | — |
| 10 | SF-CO | SF → CO | WebSocket | → session-attach: `attach` | the sender, attaching again | re-arms the timer, still counted from `t_in(s)`; T8: "no → stays, asked again next attach". Whose attach: Open item 2 | — | — |

### Rules for these steps

2\. The core MUST count input as answered only by an E2 of the same session, never by step 3's non-events or output on
   another session of the connection, and MUST NOT read output's content to judge. Fixture: owed.

3\. The core MUST arm, disarm and re-arm the timer as steps 2–4 and 10 say, and as the link's death disarms it,
   firing at most once per unanswered input. Fixture: owed; `C2/quiet-prompt-owner-only` grades
   who is asked, not when.

4\. The core MUST send `quiet_prompt` to step 5's clients and no other (ws-frames `quiet_prompt`).
   Fixture: `C2/quiet-prompt-owner-only` (required-green e1, reference).

5\. The core MUST send the fixed `code` and `text` and an unguessable `prompt_id` of the ticket's shape, so no answer
   can be forged (ws-frames `quiet_prompt`; common `ticket`). Fixtures: `C2/quiet-prompt-owner-only` refuses another
   text and the id `"1"`; `C2/ws-frames-shape-v0.2` (e1). Unguessable beyond the shape: owed.

6\. The core MUST accept `quiet_prompt_answer` only from a client it sent that `prompt_id` to, only while the prompt
   is outstanding, end the prompt at the first valid answer, and ignore every other answer (ws-frames
   `quiet_prompt_answer`). Fixture: `C2/quiet-prompt-owner-only` (reference).

7\. On `kill` true the core MUST end the session `killed` / `owner` (→ session-end-by-tsb); on `kill` false it MUST change
   nothing (ws-frames `quiet_prompt_answer`). Fixture: `C2/quiet-prompt-owner-only`.

8\. The core MUST NOT end a session through quiet-prompt without a valid `kill` true: not when the timer fires, nobody is
   asked or nobody answers. Fixture:
   `C2/quiet-prompt-owner-only` grades "no leaves it"; a prompt never answered: owed.

9\. A surface MUST answer with the `prompt_id` it received in exactly the closed shape, with no delivered position, and
   MUST NOT raise the question on its own timer: the core alone computes it (ws-frames top, `quiet_prompt_answer`). Fixture: the shape, `C2/quiet-prompt-owner-only` (`seq` invalid); a surface's behaviour: owed.

## Refusals and who is told

- Only step 7 refuses, silently: an answer the core does not accept gets no frame and touches nothing.
- Only the asked clients learn of the question; the keyboard holder, when not the owner's, and every other attached
  client never see it.
- A surface that does not know `quiet_prompt` ignores it (conventions V2); since quiet-prompt never ends a session by itself
  (rule 8), the session lives on. The contract lets a surface show a translation keyed on `code` (ws-frames
  `quiet_prompt`); no corpus clause grants that freedom, so this document states no MAY for it (reported).

## Open items

1\. **Unspecified — when a prompt stops being outstanding** other than by its first valid answer: an
   E2, the asked or the sending client detaching, a newer prompt, the session ending. No frame withdraws a question,
   so the owner's other asked clients are not told that it was answered or became moot.

2\. **Unspecified — whose attach re-arms the timer.** "The sender attaching again", "next attach" (T8), "the next unanswered input or attach" (ws-frames `quiet_prompt_answer`). A client is one
   attachment (rules page, "Terms"), so the sender attaching again must mean its principal or its surface; neither is
   said. Nor is where `quiet_prompt` falls in `x-attach-order`: unspecified.

3\. **Unspecified — a fire with nobody asked** (step 5): whether the owner's later attach brings the
   question. The corpus re-arms only on a new E1 or the sender's attach.

4\. **Unspecified — across a core restart.** `sender(s)` and any outstanding prompt are in no durable
   record, and the core's stop closes every client 4011
   (→ core-restart). Whether a question is asked after the restart is not said.
