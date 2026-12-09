# stale-screen — the screen is stale: refuse input, let the keyboard holder choose

| | |
|---|---|
| **ID** | stale-screen |
| **Purpose** | When output was lost, or a grid cannot be rebuilt, tell every client the screen is stale, refuse input, and let the keyboard holder choose the remedy; record the choice as broker-originated. |
| **Status** | E2. PTY `shell` sessions only: no other session type has a grid |
| **Seams** | C2 |
| **Schemas** (`contract/schemas/` at contract-v0.3) | `ws-frames.schema.json#/$defs/stale`, `#/$defs/stale_prompt`, `#/$defs/stale_answer`, `#/$defs/stale_choice`, `#/$defs/stale_choice_text`, `#/$defs/request_refused`, `#/$defs/input_refused`, `#/x-attach-order` |

**Words used here.**

- **Stale**: the grid, the core's copy of the session's screen, may not match the target's, because output was lost
  (a declared gap) or the grid could not be rebuilt though no byte was lost.
- **Pending**: a stale choice is waiting for an answer. It is durable: it is kept on the core's stored
  session record, present exactly while pending.
- **Keyboard holder**: the one attached client holding the control token, the right to type and request a size.
  **Escrow**: the core holds the token because no attached client may take it.
- **Prompt**: the `stale_prompt` frame; its `prompt_id` names one question. **Void**: a prompt the core no longer
  accepts an answer to.
- **Wiggle**: a resize one column narrower, then back, which a full-screen program answers by redrawing.

## Steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | SF-CO | CO → SF | WebSocket | `stale`, state `pending` | the core | pending begins: steps 4–7 apply | — | every attached client |
| 2 | SF-CO | CO → SF | WebSocket | `stale_prompt` | the core | a new `prompt_id`, outstanding until step 9 or void (steps 6, 7) | — | the holder's client only; nobody while the token is in escrow |
| 3 | SF-CO | CO → SF | WebSocket | `stale`, state `pending`, at attach (→ session-attach) | the core | to each client attaching while pending, after `clients`; no attach wiggle. A client that takes the token from escrow at attach gets step 2 | — | the attaching client |
| 4 | SF-CO | SF → CO | WebSocket | binary: input bytes (conventions V15) | any attached client | not forwarded, never held. The owner typing while not the holder still takes the token (→ typing-ownership), then step 6 | `input_refused` `stale` (a non-holder's reason: byte-relay open item 6) | the sender |
| 5 | SF-CO | SF → CO | WebSocket | → size-control: `resize` | keyboard holder | still answered with `size`; whether it is applied to the target is unspecified (→ size-control open items). A non-holder's is answered `not_typist` as always | as size-control | as size-control |
| 6 | — | CO → CO | — | — | the core | Any move of the control token while a choice is pending voids the outstanding prompt; a client that receives the token gets `stale_prompt` with a new `prompt_id`, and while the token is in escrow nobody is asked. | — | as typing-ownership |
| 7 | — | CO → CO | — | — | the core | A new gap while a choice is pending voids the outstanding prompt: every attached client gets `stale` `pending` again and the holder's client a new prompt, and one answer covers every gap since the staleness began. | — | every attached client |
| 8 | — | CO → CO | — | — | the core | A choice pending when the broker restarts stays pending and its gap is not declared again: each client attaching afterwards gets `stale` `pending`, and the client that takes the token gets a prompt. | — | — |
| 9 | SF-CO | SF → CO | WebSocket | `stale_answer` | keyboard holder | accepted: pending ends, whatever the choice | `request_refused`, request `stale_answer`: `not_pending` or `not_allowed` | the sender |
| 10 | — | CO → CO | — | — | the core | On an accepted `ctrl_l` the broker sends the target one Ctrl-L (`0x0C`) on its own behalf, attributed to no client; it does not count as a client's keystroke or activity. | the worker's `input_refused` | — |
| 11 | — | CO → CO | — | — | the core | On an accepted `wiggle` the broker resizes the target one column narrower and then back, so a full-screen program redraws. What the wiggle does when the session is already at its narrowest width, at the target's floor or at a pinned size, and whether clients are sent `size` for it, is not specified. | — | — |
| 12 | SF-CO | CO → SF | WebSocket | `stale`, state `chosen` | the core | carries the choice and `by`, the answering client | — | every attached client |
| 13 | — | SF → SF | — | → session-open, `fresh_session` only | the surface | the surface calls `POST /sessions` itself; the old session keeps running until closed | as session-open | as session-open |

### Rules for these steps

The core:

2\. **Step 1.** The core MUST send `stale` `pending` to every attached client, with `gap_seq` exactly when the cause
   is `gap`. `C2/stale-flow`.

3\. **Step 2.** The core MUST send `stale_prompt` to the holder's client and to no other, with the fixed prompt text
   and the choices the session's protocol supports, each with its fixed text: all four for `ssh` and `echo` at this
   tag (ws-frames `stale_prompt`). `C2/stale-flow` grades the prompt text and the four choices; the four choice
   texts are owed, because `stale_choice_text.text` is any non-empty string in the schema.

4\. **Step 3.** The core MUST send `stale` `pending` to each client attaching while pending, after `clients`
   (ws-frames `stale`), and MUST NOT fire the attach wiggle while any choice is pending (`x-attach-order`).
   The frame: owed.

5\. **Step 4.** While pending the core MUST refuse every client's input, the holder's included, with `input_refused`
   (the holder's `stale`; a non-holder's reason is byte-relay's open item 6), and MUST NOT forward or hold it (ws-frames
   `input_refused`). `C2/stale-flow`. The
   owner's take-over by typing still moves the token, and the keystroke that caused it is refused `stale`. Owed.

6\. **Step 5.** The core MUST still answer the holder's size request (ws-frames `resize`). Owed. Whether it is applied to the target is unspecified
   (size-control open items).

7\. **Step 6.** A token move while pending MUST void the outstanding prompt, and the client that receives the token
   MUST get a new `prompt_id` (ws-frames `stale_prompt`). Owed.

8\. **Step 7.** A new gap while pending MUST NOT move `stale_seq`: it is "where the session's staleness began".
   The core MUST void the prompt and send
   `stale` `pending` and a new prompt (Open item 3). Owed. Which `gap_seq` goes out:
   Open item 16.

9\. **Step 8.** After a restart the core MUST resume a pending choice from the record and MUST NOT declare its gap
   again.

10\. **Step 9.** The core MUST accept `stale_answer` only from the current holder's client for the outstanding
    `prompt_id`, and answer any other with `request_refused` (ws-frames `stale_answer`). `C2/stale-flow` (shapes).
    Any accepted answer MUST end the pending state, `fresh_session` included. Owed.

12\. **The Ctrl-L.** For `ctrl_l` the core MUST send exactly one input frame of `0x0C`, recorded as a code-1 frame
    after the marker and before it is sent (ttyrec `x-sidecar` code 5). That byte comes from no client, so it is not event E1 and
    MUST NOT move `t_in`, `client_touch` or `activity`: neither `quiet_prompt` nor `unattended` is touched. Owed.

14\. For `continue` and `fresh_session` the core MUST send nothing to the target (ttyrec `x-sidecar` code 5). For
    `fresh_session` it MUST NOT open the new session and MUST NOT end the old one. Owed.

16\. **Clearing, and `chosen`.** The core MUST clear `stale_seq` and `stale_cause` on the answer and send `stale` `chosen` to
    every attached client. The frame: `C2/stale-flow`.

17\. From the write that sets `stale_seq` until the answer the core MUST NOT send the target anything on its own: no attach wiggle, no redraw,
    no Ctrl-L. Whether the holder's size request (step 5) reaches the target is unspecified: the corpus forbids only what TSB sends on its own, and the request is the operator's.
    Owed, but for the wiggle.

A consumer (surface, any API client):

18\. A surface that renders text MUST show the `stale` notice line, and MUST show the prompt's text and each choice's
    text as sent, so no surface softens the warning (ws-frames `stale`, `stale_prompt`).
    Owed; no fixture grades a consumer.

19\. A surface that answers `fresh_session` MUST open the new session itself with `POST /sessions`, choosing reuse or a
    new connection as for any session (→ session-open). Owed.

## Refusals and who is told

- **`stale_answer`** (ws-frames `request_refused`): `not_pending` when no stale choice is outstanding; `not_allowed`
  when the answer is not from the current holder's client for the outstanding prompt, which covers a view-only
  client, any non-holder, and a former holder answering a voided prompt. A view-only client (session.join.ro) never
  holds the token, so it is never asked (ws-frames `attached`).
- **Input** is refused `stale` to the client that sent it, every client alike. Which reason wins when another also
  applies (`not_typist`, `replaying`) is byte-relay's open item 6.
- **Told:** every attached client gets `stale` at steps 1, 3, 12; only the holder's client gets a prompt; the
  recording gets the marker and the audit log the event. The northbound session record has no stale field
  (session-record schema), so a principal reading it with → session-list is not told.
- **The cost of `continue` and `fresh_session`, stated**: `continue` and `fresh_session` reopen input on a screen still
  stale, and a client attaching after the answer gets no `stale` frame, since one goes only while pending.

## Security considerations

- **Who may type.** From step 1 to the answer nobody's bytes reach the target, the holder's included. A take-over moves the right, never the byte that caused it (step 4).
- **Who may choose.** Only the current holder's client, for the outstanding `prompt_id`. The owner chooses only after
  taking the keyboard, a move every client sees in a `token` frame (→ typing-ownership). After an owner's revoke to escrow
  nobody is asked and nobody types until the owner reassigns the token or takes it (S-2, below).
- **Broker-originated bytes.** The core sends `0x0C` or a resize pair only on the holder's answer, never on its own. The recording marks the act as the broker's, before the `0x0C` frame, so the byte is never
  attributed to a client; who chose is on the audit event only (ttyrec `broker_marker`). Ctrl-L is
  typed input the target's program interprets: the choice text says "no guarantee".
- **The host boundary.** No stale-screen frame carries host detail (conventions V11).

## Open items

1\. **S-2, wording only.** ws-frames `stale_prompt` says "Token in escrow: the next eligible attach gets
   it", while `handoff` says an attach does not take a revoked token. Behaviour, as written above: after an owner's
   revoke no attach is eligible; when the owner reassigns or takes the token, that move (step 6) gives the new holder
   a new prompt, and input stays refused meanwhile. Text to fix: `ws-frames.schema.json#/$defs/stale_prompt`, as the
   verifier proposes ("the client that next receives it gets the prompt: the next eligible attach under the
   no-clients rule; after an owner revoke, whoever the owner reassigns it to").

2\. **A new session after `fresh_session`, already ruled**. The surface calls `POST /sessions` after
   `fresh_session`. The published contract never says so: the sentence belongs
   in `stale_prompt` or `stale_answer`, or in contract `README.md` "Senders and receivers".

4\. **OPEN**: joining while the VT worker is down, (a) wait then refuse or (b) join with
   the stale flow. Under (b) stale-screen gains a third trigger. Not decided; nothing here assumes either.

6\. **Unspecified:** the reason for an answer from the current holder carrying an outdated
   `prompt_id` while a newer one is outstanding. Neither reason's text fits; the shipped `tsbc serve` stub answers
   `not_pending`.

7\. **Unspecified:** how a surface learns its prompt is void (no frame withdraws one); and where
   `stale_prompt` falls in the attach order: `x-attach-order` names neither `stale` nor `stale_prompt`, only that the
   wiggle does not fire while a choice is pending; `stale`'s place, after `clients`, is ws-frames `stale`'s.

11\. **Unspecified:** the stale wiggle at the `cols` minimum, a floor or a pinned target, and whether it is announced with `size`.

12\. **Unspecified:** what `stale.at` means, and its value after a restart (not durable).

14\. **Unspecified:** whether the holder's size request while a choice is pending reaches the target
    (step 5). The contract says only that it "is still answered"; size-control's open items
    carry the same question.

15\. **Answered for telnet; the serial half stays open with serial.** A resizable telnet session is offered all four
    choices. A non-resizable one is offered three, without `wiggle`: its `resize` pair never reaches a target that
    refused NAWS (size-control step 3). A choice not offered is answered `request_refused`, request `stale_answer`,
    code `not_allowed`, and the prompt stays pending [C2/stale-flow; owed].

16\. **OPEN — a second gap while pending**. ws-frames `stale`: "gap_seq names where it began".
    So `stale_seq` keeps the first gap (step 7, rule 8). The v0.3 plan moves it to
    the newer gap and names the newest in the audit. Which `gap_seq` the re-sent `stale` `pending`, the `chosen` frame
    and `session.stale_choice` carry after a second gap is not settled: the first gap's seq (where staleness began),
    or the newest. Queue K10 logs only that the new-gap
    rule lacks a contract sentence, not that the published text contradicts the plan.
