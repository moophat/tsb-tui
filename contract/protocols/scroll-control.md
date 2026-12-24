# scroll-control — older output on request

| | |
|---|---|
| **ID** | scroll-control |
| **Purpose** | Give one client older output when it asks: whole raw output frames before a seq, starting where the terminal parser was clean, never across a gap, touching nothing else. |
| **Status** | E5: published at E2 (an E2 core answers 501 `not_implemented`), required at E5 |
| **Seams** | C1, C2 |
| **Schemas** (contract-v0.3) | `openapi/tsb.openapi.json`: `GET /sessions/{id}/output` (`outputPage`), `#/components/parameters/SessionId`, `#/components/parameters/BeforeSeq`, `#/components/parameters/MaxBytes`, `#/components/responses/Unauthenticated`, `#/components/responses/Forbidden`, `#/components/responses/SessionNotFound`, `#/components/responses/InvalidRequest`, `#/components/responses/NotImplemented`; `schemas/ws-frames.schema.json#/$defs/prefix/properties/scrollback`; `schemas/common.schema.json#/$defs/u64`; `schemas/error.schema.json` `x-codes` (`unauthenticated`, `forbidden`, `session_not_found`, `invalid_request`, `not_implemented`) |

Words used below:

- **seq** is the per-session output sequence number the worker gives each output frame. A page
  is addressed by seq and sized in bytes, never in rows. Any "read row N" or cell-content endpoint is forbidden, and rows shift with width.
- **The ring** is the core's in-memory buffer of a session's recent raw output. Its size is a knob. It is not the worker's ring. No core has one before E5.
- **Ground** is the VT parser's state outside any escape sequence. A **ground start** is a frame boundary where the
  parser was at ground, so a page that starts there never begins mid-escape. A session's output
  starts at ground, so the boundary before its first frame is a ground start. A boundary no ground mark covers, other
  than the one before the session's first frame, is not a ground start (rule 7).
- **The page cap** is the knob bounding how far back a page may reach for a ground start (`MaxBytes`; conventions V7).
  It is also the most a page holds when it is asked for without `max_bytes` (rule 5).
- A **gap** is output declared lost (→ reattach-handshake).

Why it exists: a browser stores parsed cells and cannot hold long history, while the core holds raw bytes cheaply. So a web client keeps a few thousand lines and asks for more as its user scrolls up. Pagination is
"a hard requirement for web mode". Each client asks on its own, and a page is a rendering request.
Tu: "scrolling UP doesnt affect new frame or act as new input on the shell, it's a RENDERING request".

## Steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | SF-CO | CO → SF | WebSocket | `→ session-attach: prefix` (`scrollback`) | the core | the attaching client learns `first_seq`, the oldest seq the ring holds, and `bytes`, what the ring holds up to `through_seq` | — | that client |
| 2 | SF-CO | SF → CO | HTTPS | `GET /sessions/{id}/output` (`before_seq`, `max_bytes`) | a principal that may attach to the session | none | no valid login cookie: 401 `unauthenticated`; a parameter outside `u64`: 422 `invalid_request` | the caller |
| 3 | — | CO → CO | — | — | the core | The core checks that the session exists and the principal may see it, that the principal may attach to it, and that the broker keeps output to page; an E2 core keeps none. | no such session, or one the principal may not see: 404 `session_not_found`, never an empty page; may see it but may not attach: 403 `forbidden`; no ring (an E2 core): 501 `not_implemented` | the caller |
| 4 | — | CO → CO | — | — | the core | A page is whole output frames: the newest below `before_seq` (absent: the newest held), with older whole frames added up to `max_bytes`. It starts where the terminal parser was at ground and never spans a gap; with no such start within `max_bytes` it reaches back to the nearest one, at most the broker's page cap. | — | — |
| 5 | SF-CO | CO → SF | HTTPS | 200 `application/octet-stream` + `TSB-Page-First-Seq`, `TSB-Page-Last-Seq`, `TSB-Page-More`, `TSB-Page-Gap` | the core | none on the session (rule 10) | — | the caller only |
| 6 | SF-CO | CO → SF | HTTPS | 200, empty body + `TSB-Page-No-Ground`, `TSB-Page-Next-Before-Seq` | the core | none. Sent instead of step 5 when no ground start lies within the page cap | — | the caller only |

### Rules for these steps

Providers:

1\. **No ring, no pages.** A core that keeps no ring for any session MUST answer every page request 501 `not_implemented` (`outputPage`;
   `NotImplemented`; `error.schema.json` `x-codes`). Fixture: owed. `C1/output-page-501` grades only the 200 branch
   of an E5 provider, and says no fixture forces the 501.

2\. **Login.** The core MUST answer a request without a valid login cookie 401 `unauthenticated` and serve no page.
   Fixture: `C1/output-page-401` (live, required e5).

3\. **Unknown session.** The core MUST answer a session that does not exist, or one the principal may not see, 404
   `session_not_found`, never an empty page. Fixture: `C1/output-page-404` (live, e5) grades the unknown session.
   The session that exists but is not visible is owed.

4\. **The right to page is the right to attach.** The core MUST serve a page exactly when the principal may mint an
   attach ticket (→ session-attach, `mintWsTicket`): a `session.join.ro` or `.rw` holder, or the owner. Anyone else who may see
   the session MUST get 403 `forbidden` (`outputPage`). Fixture: owed.

5\. **Whole frames.** The body MUST be the raw output of whole frames first..last, none split, with last the newest
   available frame below `before_seq`, from the ring or the live recording. Asked for without `max_bytes`, a page holds at most the page cap.
   `TSB-Page-First-Seq` and `TSB-Page-Last-Seq` MUST name first and last, and MUST be sent only with a body. Every 200
   answer MUST carry `TSB-Page-More`, `TSB-Page-Gap` and `TSB-Page-No-Ground`, each true or false, except the
   no-ground answer, which leaves `TSB-Page-More` out (rule 8). `TSB-Page-More` MUST say whether older output remains:
   false means this core serves nothing older for this session. A client that sends the first seq of one page as the
   next `before_seq` walks backwards through available history. Fixtures: `C1/output-page`, `C1/output-page-headers` (live, e5).

6\. **Never across a gap.** A page MUST NOT span a gap. When output was lost right before its first byte,
   `TSB-Page-Gap` MUST be true (`outputPage`). Fixture: `C1/output-page-gap` (reference; test owed).

7\. **Ground start.** A page MUST start at a ground start by the VT's marks. It holds at most `max_bytes`
   unless no ground start lies within. Then it reaches back to the nearest one, bounded by the page cap (`outputPage`;
   `MaxBytes`). A boundary no ground mark covers, other than the one before the session's first frame, MUST NOT be
   taken as a ground start, so a page never starts there: one after the newest mark, or one whose mark was lost on restart, including between previously applied frames. The boundary before a session's first frame is a ground
   start. Fixture: `C1/output-page-ground-start` (reference; test
   owed).

8\. **No ground within the cap.** The core MUST then send an empty body with no first or last seq header,
   `TSB-Page-No-Ground` true, `TSB-Page-Gap` false and `TSB-Page-Next-Before-Seq`, and MUST leave `TSB-Page-More` out:
   it MUST NOT send an explicit false end of history (`outputPage`). Fixture: `C1/output-page-ground-start`
   (reference; test owed).

9\. **An ended session, and a session with no ring.** An ended session's ring is released. The core MUST answer
   its page 200 with an empty body, no first or last seq header, and `TSB-Page-More`, `TSB-Page-Gap` and
   `TSB-Page-No-Ground` false (`outputPage`). It MUST give the same answer for a session whose `prefix` carries no
   `scrollback`, which has no ring (rule 13). Fixture: `C1/output-page-headers` (live, e5) grades the ended session.
   The session with no `prefix` is owed until such a session can be opened.

10\. **Nothing else.** A page MUST NOT touch the session, the PTY, input or another client. It sends no byte to the
    target, no resize, and no frame to any attached client (`outputPage`). It
    resets no timer, because a REST call is not an E1 event.
    Fixture: owed.

11\. **The scrollback amount.** From E5, every `prefix` the core sends MUST carry `scrollback` (→ session-attach): `first_seq`
    the oldest seq the ring holds, `bytes` what it holds up to `through_seq` (ws-frames `prefix`).
    Fixture: `C2/attach-scrollback-amount` (live, e5); that `bytes` equals the frames' payload bytes is owed.

Consumers:

13\. A consumer MUST NOT page a session whose `prefix` carried no `scrollback` (`outputPage`, receiver rule). So a
    session type with no `prefix`, which is every type but a PTY `shell` (ws-frames `prefix`), is never paged, and an E2 core, with no ring
    to report, is never asked. Fixture: owed; no fixture grades a consumer.

14\. A consumer that continues past a no-ground answer MUST send `TSB-Page-Next-Before-Seq` as its next `before_seq`.
    It MUST NOT read the empty body as the end of history (`outputPage`, `TSB-Page-No-Ground`). Fixture: owed.

15\. A consumer MAY keep as much scrollback as it chooses, and page as far back and as often as its user asks. The
    client renders and owns its scrollback, and on the desktop the amount is the operator's.
    How the client renders a page above what it already holds is up to its own terminal.

## Refusals and who is told

- Only the caller learns of a page or a refusal. No attached client is told, and nothing is audited (rule 10).
- A consumer handles an error code it does not know, `not_implemented` included, by its HTTP status (conventions V4).
- 422: `InvalidRequest` and `x-codes` `invalid_request` speak of a request body; this operation has none, so here a
  422 means `before_seq` or `max_bytes` lies outside `u64`.

## Open items

1\. **Resolved — the restart sentence.** From E5 the ring is not rebuilt across a core restart: afterwards pages reach
   back only to the worker's replay, and not into the frames the VT had applied before the restart (rule 7). Older
   history comes from recordings.

2\. **Resolved — older history from recordings, meanwhile.** `TSB-Page-More: false` means this core serves nothing
   older for this session (rule 5). This definition stays in force when older pages come from recordings.

3\. **Resolved — `max_bytes` absent.** A page asked for without it holds at most the page cap (rule 5; `MaxBytes`).

4\. **Resolved — header presence.** Every 200 answer carries `TSB-Page-More`, `TSB-Page-Gap` and `TSB-Page-No-Ground`,
   each true or false, except the no-ground answer, which leaves `TSB-Page-More` out (rules 5, 8, 9). This item once
   said only the first and last seq headers had an absence rule; rule 8 already gave `TSB-Page-More` one.

5\. **Resolved — a page of a session with no `prefix`.** It is answered as an ended session's page (rule 9).
