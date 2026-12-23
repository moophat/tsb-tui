# The TUI's replay view: a design draft

**For:** the designer agent and the orchestrator, who review it before a builder starts (O78 (a)) · **Date:** 2026-12-23 (Asia/Saigon) · **By:** claude-opus-5-5, ui-ux-designer sub · **Step:** E5 phase 23 (U7)

**Status:** a draft for review. Phase 23's requirements are its floor.

- Each choice of layout, keys or look is marked **PROPOSED (for review)**, numbered P1 to P31, with one line of why. §11 lists them all.
- Each question about behaviour against the core (what is fetched, sent, refused, recorded or audited) that the protocol, the contract or phase 23 leave open is an **open question** in §10, with options and a recommendation. This draft decides none of them.

**Read against:**

- phase 23 (`phase-23-u7-replay-view.md`), the floor;
- `recording-playback` at v0.37.0: the operations `listRecordings`, `getRecording`, `getRecordingFrames`, `getRecordingScreen` and `exportRecording`, and `recording-frames.schema.json` and `recording-manifest.schema.json`;
- `RecordingRecord`, `RecordingList`, `Me` and the sidecar codes in `ttyrec.schema.json`. The staged inputs do not include them, so they were read from a tsb-program working copy that carries the recordings work;
- the C1 fixtures `recording-frames-gap`, `recording-frames-input-withheld`, `recording-frames-empty`, `recording-screen`, `recording-screen-no-initial-size`, `recording-seek-limit-429` and `recording-list-paged`, and C4 `vt-seek-prefix`. A builder rechecks every schema and fixture at phase 17's pin;
- the TUI's design (`design-261010-tui-design.md`, Revision 4): the rail, the status row, `keys →`, the full Fleet view, the Menu and the theme. Also §2.4 and §2.6 for mouse, touch and phone, and D3, D4, D13, D14, D22, D33, D36, D37, D40, D43 and D44;
- phase 15 ("Load older"), for form and reuse, and `track-tui.md`;
- the TUI's code, read only: `model/actions.py`, `model/older.py`, `widgets/canvas.py`, `widgets/older_rows.py`, `widgets/stale_banner.py`, `screens/fleet_view.py`, `screens/terminal.py` (the scroll view, Pan and `bring_forward`), `screens/prompts.py` (the end dialog), `drive/commands.py` and `drive/GUIDE.md`;
- the asciinema player's shortcuts (`docs.asciinema.org/manual/player/shortcuts/`), the nearest terminal-replay precedent for keys.

**Mockup legend.** It is the TUI design's legend:

- `╔═╗` is the operator's terminal window, labelled with its size. The inner width is that size, checked by script.
- The rail is the left 4 columns, and the status row is the bottom row.

New here:

- the **transport row**, just above the status row (§1.4);
- `▕███░░░▏`, the timeline: the part played, then the part not yet played;
- `╳`, a gap on the timeline;
- `▶` playing, `▮▮` paused, `■` stopped or at the end, `◐` waiting for TSB;
- `▁`, the replay's cursor.

Names, ids and times are examples.

---

## 0. In one page

1. **Where it sits.** The replay view is a full view beside the rail, like the full Fleet view. Three entries reach it (§1.1):
    - a new Recordings tab in the full Fleet view;
    - an ended session's row (`⏎ Replay`);
    - the Menu (`Recordings…`, `^\ p`).
2. **Its shape.** It keeps the session view's shape: the recording on the canvas, the rail, and one status row. It adds one row, the transport row: the play state, the speed, the time, a timeline you can click, the frame, the size and the input state. A second row, the input tape, appears only while input is on. (§1.4)
3. **How it plays.** It reads half-open index ranges, each starting where the last one ended. It renders them in its own muted libghostty-vt grid, paced by the output timestamps. (§3.2, §3.3)
4. **Wide recordings.** A recording wider or taller than the window pans, as the live view does, and the status row names the range. (§3.6)
5. **Gaps.** A gap shows as a TSB line over the top of the canvas, where the live view puts its stale banner, and as a `╳` on the timeline. The grid never gets bytes the target did not send (pending OQ-2). (§3.7)
6. **Seek.** The view asks TSB for the screen at a time or a frame, renders it, and reads on from the index TSB names. The seek answer carries no size: that is open question 1, and it blocks a correct seek on a recording that was resized. (§3.9, §10)
7. **Typed input.** Input is off by default. Only a login whose `Me.permissions` holds `recording.input` sees the toggle, and turning it on says that each read leaves `recording.replayed`. Withheld input is shown wherever TSB's answer says so. (§3.10)
8. **Refusals.** Every refusal says what happened and what stays on screen. An answer without its end record is failed, and nothing from it is shown. (§3.11)
9. **Export** stays out of the TUI at E5. (§4)
10. **drive** gains one op, `replay`, with the steps `list`, `frames` and `seek`. They run the view's own actions headless. (§5)
11. **What is left for review:** nine open questions (§10) and 31 PROPOSED items (§11).

---

## 1. The view's place, and its layout

### 1.1 How it is reached

**PROPOSED (for review) P1:** three entries.

| Entry | Where | What it does | Contract call |
|---|---|---|---|
| **Recordings tab** | the full Fleet view, after Alerts; `Tab` cycles to it | lists the recordings this login may see (§1.6) | `listRecordings` |
| **An ended session's row** | the ended rows behind `e show ended`, in the sidebar and in the full view's Sessions tab | `⏎ Replay` opens that session's recording, since a session's id is its recording's id | `getRecording`, then frames |
| **Menu ▸ Recordings…** | the group Targets and sessions; `^\ p` | opens the Recordings tab | `listRecordings` |

*Why:* phase 23 names the list and the ended session. The full view is the TUI's place for long lists (D7). A Menu entry keeps D40: no key exists without a visible way in.

**PROPOSED (for review) P29:** today, `⏎` on an ended row only says "This session has ended. Start a new one with + New session." (`screens/terminal.py`, `bring_forward`). With this change it opens the replay instead, and New session stays among the row's hints. *Why:* phase 23 says an ended session in the session list leads to its recording.

### 1.2 The flow

```text
 sidebar or full view ── e show ended ── an ended row ── ⏎ Replay ── getRecording ──┐
 full view ── Tab ── Recordings tab ── a row ── ⏎ Replay ────────────────────────────┤
 ≡ Menu ── Recordings… (^\ p) ── Recordings tab ─────────────────────────────────────┤
                                                                                     ▼
                       Replay view (rail · canvas · input tape · transport row · status row)
                         ├── Go to… · Show typed input? · a non-shell notice   (dialogs)
                         ├── Esc ──▶ back where it came from
                         └── a rail chip, ▦ full view, or another view ──▶ closes the replay
```

### 1.3 What the view is

**PROPOSED (for review) P2:** one replay at a time, as a full view beside the rail.

- Opening another recording replaces the one shown.
- Leaving the view closes it: Esc, a rail chip, or another full view. Playback stops, reads in flight are dropped, and the replay's grid is freed.
- Live sessions keep running in the background, parsed but not painted (D33), and the rail's chips keep updating.

*Why:* the TUI shows one terminal at a time (D28). A replay kept in the background would hold a grid and reads for nothing.

### 1.4 Regions

| Region | 160×45 | 80×24 | Phone 65×30 |
|---|---|---|---|
| Rail | 4 columns | 4 columns | 4 columns |
| Canvas | 156×43 | 76×22 | 61×28 |
| Canvas, input on | 156×42 | 76×21 | 61×27 |
| Input tape (input on only) | 1 row | 1 row | 1 row |
| Transport row | 1 row | 1 row | 1 row |
| Status row | 1 row | 1 row | 1 row |

**PROPOSED (for review) P3:** the transport row is the one row the view adds, beside the rail and just above the status row. *Why:* the play state, the time and a timeline are this view's main control, and a timeline needs a row to be tapped on a phone. The row exists only in this view, which is opened on purpose, so the live terminal keeps every row (TUI design §2.6).

**PROPOSED (for review) P4:** the status row starts `keys → replay`, then the recording's target, id, owner, start and end. Hints follow, ending `≡ Menu ^\` and `▦ Fleet ^\ f`. Hints drop from the right by priority as width shrinks, and `≡ Menu ^\` goes last (D43). *Why:* D14 puts `keys →` in place of the keyboard pill whenever the keys go somewhere other than a session, and a replay has no typist.

**The transport row**, in order. The last column says what drops first as width shrinks.

| Part | Example | Drops |
|---|---|---|
| Play state and speed | `▶ playing ×1`, `▮▮ paused ×1`, `■ end`, `◐ loading` | never; at 80 columns or less the word goes (`▶ ×1`) |
| Time | `14:14:40`: the stamp of the last output applied, local | never |
| Timeline | `▕███╳░░░▏` | shrinks to 10 cells first |
| Elapsed | `+12:33 of 29:33`, compact `+12:33/29:33` | third |
| Frame | `at frame 4 812`: the next frame not yet applied | first |
| Size | `132×40`, or `80×24 assumed` | second |
| Input | `input withheld · 3 frames`, `input on · audited` | never while input is withheld (phase 23, requirement 4) |

**PROPOSED (for review) P18:** a failure's sentence takes the place of the timeline and what follows it (§3.11). It also raises a 5 s toast and an event-log line (D22). The view never retries by itself; `r Retry` is the user's (OQ-8). *Why:* the transport row is where the view's state lives, so its failures live there too.

### 1.5 The mockups

**160×45: playing, just past a gap.** The TSB line covers the canvas's top row; the grid underneath is unchanged.

```text
╔═ 160×45 · replay, playing ×1, just past a gap · the recording is 132×40 and fits beside the rail ══════════════════════════════════════════════════════════════╗
║ ≡ │▲ output lost here (a gap TSB declared) · 1 204 bytes from 14:14:30.204 to 14:14:38.880 · the screen may be wrong until the target redraws it               ║
║ ▦▸│rtr-core-01#show interfaces status                                                                                                                          ║
║▲1 │                                                                                                                                                            ║
║┄┄┄│Port      Name               Status       Vlan       Duplex  Speed Type                                                                                     ║
║1● │Gi1/0/1   uplink-a           connected    trunk        full    10G 10GBase-SR                                                                               ║
║2◆•│Gi1/0/2   uplink-b           notconnect   trunk        auto   auto 10GBase-SR                                                                               ║
║ + │Gi1/0/3   srv-rack4-01       connected    120          full     1G 10/100/1000BaseTX                                                                        ║
║   │Gi1/0/4   srv-rack4-02       connected    120          full     1G 10/100/1000BaseTX                                                                        ║
║   │%LINK-3-UPDOWN: Interface GigabitEthernet1/0/2, changed state to down                                                                                       ║
║   │%LINEPROTO-5-UPDOWN: Line protocol on Interface GigabitEthernet1/0/2, changed state to down                                                                 ║
║   │rtr-core-01#show clock                                                                                                                                      ║
║   │*14:14:39.912 ICT Thu Dec 10 2026                                                                                                                           ║
║   │rtr-core-01#▁                                                                                                                                               ║
║   │                                                                                                                                                            ║
║   │                                                                                                                                                            ║
║   │                                                                                                                                                            ║
║  ┆  27 rows of the same kind                                                                                                                                   ║
║   │ ▶ playing ×1   14:14:40   ▕███████████████████████╳░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░▏   +12:33 of 29:33   at frame 4 812   132×40   input withheld · 3 frames ║
║ keys → replay · rtr-core-01 · s.7f3a2c · tu · 10 Dec 14:02 · killed (idle)   Space Pause   ←→ 5 s   < > Speed   g Go to…   Esc Back   ≡ Menu ^\   ▦ Fleet ^\ f ║
╚════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════╝
```

**80×24: paused.** The 132×40 recording is wider and taller than the 76×22 canvas, so the window pans and follows the cursor (§3.6).

```text
╔═ 80×24 · paused; the 132×40 recording pans, rows 19-40 shown ══════════════════╗
║ ≡ │%SYS-5-CONFIG_I: Configured from console by tu on vty0 (198 bytes changed in║
║ ▦▸│rtr-core-01#show logging | include UPDOWN                                   ║
║▲1 │*Dec 10 14:09:12.004: %LINK-3-UPDOWN: Interface GigabitEthernet1/0/2, change║
║┄┄┄│*Dec 10 14:09:12.010: %LINEPROTO-5-UPDOWN: Line protocol on Interface Gigabi║
║1● │*Dec 10 14:11:40.551: %LINK-3-UPDOWN: Interface GigabitEthernet1/0/2, change║
║2◆•│*Dec 10 14:11:41.552: %LINEPROTO-5-UPDOWN: Line protocol on Interface Gigabi║
║ + │rtr-core-01#show interfaces GigabitEthernet1/0/2 | include rate|errors      ║
║   │  5 minute input rate 18000 bits/sec, 21 packets/sec                        ║
║   │  5 minute output rate 9000 bits/sec, 12 packets/sec                        ║
║   │     0 input errors, 0 CRC, 0 frame, 0 overrun, 0 ignored                   ║
║   │     0 output errors, 0 collisions, 2 interface resets                      ║
║   │rtr-core-01#show clock                                                      ║
║   │*14:14:39.912 ICT Thu Dec 10 2026                                           ║
║   │rtr-core-01#▁                                                               ║
║   │                                                                            ║
║   │                                                                            ║
║   │                                                                            ║
║   │                                                                            ║
║   │                                                                            ║
║   │                                                                            ║
║   │                                                                            ║
║   │                                                                            ║
║   │ ▮▮ paused ×1  14:14:40  ▕████████░░░░░░░░░░▏  +12:33/29:33  input withheld ║
║ keys → replay · rtr-core-01 · cols 1-76 of 132 ▸        Space Play   ≡ Menu ^\ ║
╚════════════════════════════════════════════════════════════════════════════════╝
```

**Phone, 65×30 (`--profile phone`): playing with input on.** The input tape shows what was typed. The 80×24 recording pans across.

```text
╔═ 65×30 · phone · playing, input on; the 80×24 recording pans ═══╗
║ ≡ │sw-agg-02#show interfaces description                        ║
║ ▦▸│Interface                      Status         Protocol Descri║
║▲1 │Gi1/0/1                        up             up       uplink║
║┄┄┄│Gi1/0/2                        up             up       uplink║
║1● │Gi1/0/10                       admin down     down     spare ║
║2◆•│Gi1/0/11                       up             up       srv-ra║
║ + │Gi1/0/12                       down           down     srv-ra║
║   │Po1                            up             up       to rtr║
║   │sw-agg-02#conf t                                             ║
║   │Enter configuration commands, one per line.  End with CNTL/Z.║
║   │sw-agg-02(config)#interface Gi1/0/12                         ║
║   │sw-agg-02(config-if)#shutdown                                ║
║   │sw-agg-02(config-if)#no shutdown                             ║
║   │sw-agg-02(config-if)#^Z                                      ║
║   │sw-agg-02#▁                                                  ║
║   │                                                             ║
║   │                                                             ║
║   │                                                             ║
║   │                                                             ║
║   │                                                             ║
║   │                                                             ║
║   │                                                             ║
║   │                                                             ║
║   │                                                             ║
║   │                                                             ║
║   │                                                             ║
║   │                                                             ║
║   │ in 14:02:31 no shutdown↵ · 14:02:33 ^Z                      ║
║   │ ▶ ×1  14:02:33  ▕█░░░░░░░░░░░░░░░░░░░░░░░░░░░▏  +0:26/29:33 ║
║ keys → replay · cols 1-61 of 80 ▸       Space Pause   ≡ Menu ^\ ║
╚═════════════════════════════════════════════════════════════════╝
```

**The phone profile** is the same view at a smaller size:

- **Hints** shrink to `Space Pause   ≡ Menu ^\`.
- **The transport row** drops the frame, the size and the word "playing" first.
- **Taps** reach every control (§6.3). The canvas toggles play (P20), which matters most here, because the status row's hints are small targets.
- **Size.** `--profile phone` asks no size anywhere, and a replay has nothing to ask anyway.

### 1.6 The Recordings list

**PROPOSED (for review) P21:** the Recordings tab works like the Targets tab: TSB queries, and the tab renders what TSB says.

- **Columns:** START (local), LENGTH, TARGET, ID (the shortest unique prefix, D27), TYPE, OWNER, ENDED (the end state and reason), RECORD (the accounting state) and SEEK.
- **TARGET** is the target's name when the TUI's targets model already knows the id, and the id otherwise. No extra request is sent for it.
- **RECORD** reads:
    - `complete`;
    - `▲ end unknown` for `unknown_suffix`;
    - `▲ unsettled`;
    - `not a terminal` for `outside_scope`;
    - `legacy`.
- **SEEK** is `play only` when the record's `proven_initial_size` is false, and `·` otherwise.
- **Order** is TSB's: by start, then id, descending. The TUI does not sort.
- **The query.** `/` takes `target:`, `owner:`, `type:`, `since:` and `until:` words, and they go to TSB as `target`, `owner`, `session_type`, `from` and `to`. Times are local and sent in UTC. A word with no field is refused before anything is sent, as on the Targets tab.
- **`m Mine│all`** sends `owner` as this login, or nothing.
- **Paging.** Every request carries `limit`, 100 by default (`replay.list_limit`). A `▾ more` row at the end loads the next page with TSB's `next_cursor`. The tab's label counts the rows loaded, with `+` while more exist.
- **Freshness.** The list loads when the tab opens and when the query changes. It does not poll, because finalized recordings do not change.
- **Details.** A line under the table names the selected recording in full (as the Targets tab does).

*Why:* the same idioms as the Targets tab (F14), so nothing new is learned. Paging stays explicit, as Load older's does (phase 15).

```text
╔═ 160×45 · the Recordings tab of the full Fleet view · the list pages as TSB says ══════════════════════════════════════════════════════════════════════════════╗
║ ≡ │ ▦ Fleet · full view                                                    Esc back to 1 rtr-core-01                                                           ║
║ ▦▸│  Sessions 14   Targets 412   Alerts 1   [Recordings 100+]                    / target:rtr-core-01 since:2026-12-01▏          mine│all                      ║
║▲1 │                                                                                                                                                            ║
║┄┄┄│   START           LENGTH    TARGET          ID          TYPE    OWNER      ENDED                   RECORD              SEEK                                ║
║1● │▸  10 Dec 14:02    29m 33s   rtr-core-01     s.7f3a2c    shell   tu         killed · idle           complete            ·                                   ║
║2◆•│   10 Dec 09:40     2h 11m   rtr-core-01     s.9e014b    shell   linh       terminated · target     complete            ·                                   ║
║ + │   09 Dec 22:15        41s   rtr-core-01     s.40d9e3    shell   tu         killed · owner          legacy              play only                           ║
║   │   08 Dec 03:12     6h 02m   rtr-core-01     s.b2c771    shell   ci-agent   killed · admin          ▲ end unknown       ·                                   ║
║   │   07 Dec 18:30    12m 04s   rtr-core-01     s.c1180a    shell   tu         killed · connection     ▲ unsettled         ·                                   ║
║   │   ┆ 95 more rows of the same kind                                                                                                                          ║
║   │   ▾ more · ⏎ on this row loads the next 100                                                                                                                ║
║   │                                                                                                                                                            ║
║   │   ─ s.7f3a2c · rtr-core-01 · owner tu · 10 Dec 14:02:07 to 14:31:40 · killed (idle) · recording complete · seek available ──────────────                   ║
║   │                                                                                                                                                            ║
║   │                                                                                                                                                            ║
║   │                                                                                                                                                            ║
║  ┆  28 rows of the same kind                                                                                                                                   ║
║ keys → recordings                                                         ⏎ Replay   / Query   m Mine│all   Tab Next tab   Esc Back   ≡ Menu ^\   ▦ Fleet ^\ f ║
╚════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════╝
```

**The ended rows.** In this sketch only one thing changes from today's sidebar: `⏎` on an ended row says Replay (P29). The built sidebar's own layout stands.

```text
╔═ 80×24 · sketch: the sidebar with e show ended; ⏎ on an ended row replays it ══╗
║▦ Fleet  ◂ close ^\ f          │rtr-core-01#show clock                          ║
║/ filter          mine│all     │*14:40:02.118 ICT Thu Dec 10 2026               ║
║┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄ │rtr-core-01#▁                                   ║
║Open here · 1                  │                                                ║
║ 1● rtr-core-01  you       REC │                                                ║
║Yours and joinable · 3         │                                                ║
║    core-sw-11   linh          │                                                ║
║    ┆ 2 more · full view ▸     │                                                ║
║Ended · 2                      │                                                ║
║▸ ✕ rtr-core-01  killed  14:31 │                                                ║
║  ✕ sw-agg-02    termin. 09:12 │                                                ║
║┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄ │                                                ║
║+ New session                  │                                                ║
║                               │                                                ║
║                               │                                                ║
║                               │                                                ║
║                               │                                                ║
║                               │                                                ║
║                               │                                                ║
║                               │                                                ║
║                               │                                                ║
║                               │                                                ║
║                               │                                                ║
║ keys → fleet · ended s.7f3a2c              ⏎ Replay   e Hide ended   Esc Close ║
╚════════════════════════════════════════════════════════════════════════════════╝
```

An ended session's recording may not be finalized yet: TSB finalizes after a synced end marker and settled accounting. A list row already carries its record. From an ended row, the view first asks `getRecording`. A 404 keeps the list on screen and says: "TSB has no finalized recording of s.7f3a2c that you may see. It may not be finalized yet, or it was deleted." Nothing more is sent (OQ-8).

**PROPOSED (for review) P22:** recordings of other session types (`exec`, `sftp`, `netconf`, `forward`) are listed. Opening one first shows: "s.… is a `<type>` session: its bytes may not be a terminal's. [ Play it anyway ] [ Back ]". *Why:* the type list is open (an unknown type is opaque, never an error), and E5's recordings are shell sessions. A notice is honest without blocking anyone.

---

## 2. Every requirement of phase 23, mapped

| # | Requirement (phase 23) | Design element | Contract call | Refusal shown |
|---|---|---|---|---|
| 1.1 | List the recordings its principal may see, paging as the list says | Recordings tab; the `▾ more` row (P21) | `listRecordings` with `limit`, and `cursor` from `next_cursor`; `target`, `owner`, `session_type`, `from`, `to` from the query | 401: the app's login path. 422: "TSB refused this query: …". 503: "TSB cannot list recordings now (its index is unavailable)". An unknown code by its status (§3.11) |
| 1.2 | Open one by its id; an ended session leads to its recording | `⏎ Replay` on a list row or an ended row (P1, P29) | `getRecording` (from an ended row; a list row already has its record) | 404: "no finalized recording … may not be finalized yet, or it was deleted". 503 as above |
| 2.1 | Read half-open index ranges, each starting where the last ended | The range reader: the next `from_index` is the last `to_index`, never the last served index plus one | `getRecordingFrames(from_index, to_index[, include_input])` | §3.11 |
| 2.2 | Render through its own terminal, paced by timestamps | The replay canvas, on its own muted `VTBackend`; the pacer (P8, P9) | — | — |
| 2.3 | A withheld frame's index stays unused, so no frame repeats or is skipped at a boundary | Index checks: every served index lies in `[from, to)` and increases; each hole counts as a withheld frame | — | A frame outside the range or out of order fails the range ("TSB's answer for frames A to B was not whole …") |
| 2.4 | Follow each size marker | Code 10 resizes the grid at its place; the canvas pans (P15) | — | A malformed marker stops play before it (§3.11) |
| 2.5 | Draw a gap line where a gap frame stands; never splice the bytes around it | The TSB line over the canvas top, and `╳` on the timeline (P7, P11); the grid gets output only (P6, OQ-2) | — | — |
| 2.6 | An answer without its terminator is failed, said, and never shown as complete | A range applies only after its end record is read; a failed range is dropped whole (OQ-9) | — | "TSB's answer for frames A to B broke off before its end record; nothing from it is shown" |
| 3.1 | Ask for the screen at a point and render it: the screen as of the end of the frame before the named index | Go to…, `←` `→`, `Shift+←` `Shift+→`, `0`–`9`, the timeline, `,` (P12) | `getRecordingScreen(index)` or `getRecordingScreen(time)`; the size it was drawn at is OQ-1 | §3.11 |
| 3.2 | Then read frames from the named index | The reader restarts at `TSB-Frame-Index` | `getRecordingFrames(from_index = TSB-Frame-Index)` | — |
| 3.3 | On 409, say seek is not available, and play from the start | The transport sentence; how jumps go on is OQ-6 | — | "seek is not available for this recording (it has no proven initial size): playing from the start" |
| 3.4 | On 429 and 503, say so and keep what is shown | The transport sentence and a toast; screen, position and play state kept | — | §3.11 |
| 4.1 | Ask for input only when the principal holds the permission (`Me.permissions`) | `i` and the transport's input word appear only then (P16) | `GET /auth/me` (OQ-7) | — |
| 4.2 | Ask only when the user turns input on, since each such read leaves `recording.replayed` | `include_input=true` only while input is on; the dialog says so the first time | `getRecordingFrames(include_input=true)` | — |
| 4.3 | Without the permission, show that input is withheld where the answer says so | `input withheld · N frames` (P17), from the end record's `withheld` flag | — | — |
| 5 | Export is out unless the design puts it in | Out at E5 (§4) | — | — |
| 6.1 | Never attach to a live session to replay it | The view mints no ticket and opens no WebSocket | — | — |
| 6.2 | Send nothing on any session | No input, size request, hand-off or resize; the grid is muted | — | — |
| 6.3 | A code it does not know is handled by its HTTP status (V4) | "TSB refused …" for a 4xx, "TSB failed …" for a 5xx | — | §3.11 |
| 6.4 | An unknown frame code or alert kind is shown as TSB's own, never as an error (V2, V5) | A TSB line: "TSB marker (code 11) · 27 bytes"; the alert rule is unchanged | — | never an error |
| 7 | drive gains a replay op (list, frames, seek) that the view uses | `replay`, with `step` `list`, `frames` or `seek` (§5) | the same three operations | TSB's error codes, `answer_failed`, `not_permitted` |

---

## 3. Playing, seeking and input

### 3.1 Opening

**PROPOSED (for review) P5:** a recording opens playing from frame 0 at ×1 (`replay.speed`). No seek is needed at frame 0. *Why:* a replay is watched like a video; opening paused would cost every open a second key.

**PROPOSED (for review) P27:** for two accounting states, a TSB line shows at open for 5 s:

- `unknown_suffix`: "▲ the end of this recording is unknown: output after a point was not confirmed";
- `unsettled`: "▲ TSB quarantined part of this recording; what it could not confirm is not in the replay".

`legacy` and `outside_scope` show in the list's RECORD column only. *Why:* the record says it, and a viewer should know before trusting the end of a replay.

### 3.2 Reading ranges

- **The reader** asks `getRecordingFrames` for `[from_index, to_index)`. The next request starts at the previous `to_index`, which is how a withheld frame at a boundary is never asked for twice and never jumped over.
- **A range applies only once its end record has been read.** Before that its frames sit in a buffer (OQ-9).
- **The view keeps one range ahead** while playing, and never holds a whole recording (OQ-3).
- **The view checks every served frame** before it applies the range. The index lies in `[from, to)` and increases. Code-10 data matches `x-size-line`. Records and flags match `x-binary-layout`. A range that breaks any of these fails, like an unterminated one.
- **Holes count as withheld.** An index the answer skips is a withheld frame, the only reason TSB leaves a hole. Indices after a served end marker are past the walk, not holes. The view counts holes for the input word (P17); the end record's `withheld` flag stays the authority.
- **The end** is the end marker (code 3 or 4) or an answer whose end record says `empty`, whichever comes first.
- **Time boundaries.** The view never uses the frames operation's time boundaries (`from`, `to`). It seeks by time through the screen operation, then reads by index.

### 3.3 Pacing by timestamps

**PROPOSED (for review) P8:** pace by output frames only.

- **Before each output frame (code 0)** the pacer waits for that frame's stamp minus the stamp of the last output frame applied, divided by the speed.
- **Every other frame** (codes 1 to 10, and any code the TUI does not know) applies at its place in index order with no wait.
- **A zero or negative difference** waits nothing.

*Why:* output frames carry the worker's clock, while input frames, size markers and TSB's own markers carry the core's input clock. `ttyrec.schema` says "a reader never assumes timestamps increase across directions", so pacing on one clock never waits a cross-clock or negative time. A gap line shows at once after the last output before it, and the silence that follows passes with the line on screen.

**PROPOSED (for review) P9:** a silence longer than `replay.idle_cap_s` (5 s by default; 0 turns it off) is shortened to that cap, after the speed is applied. While it waits, the transport row says "idle 41 m 12 s shortened to 5 s". The time shown is always the recording's own stamp, never a shortened clock. *Why:* network sessions sit idle for hours, and ×16 of a two-hour silence is still seven minutes. asciinema's idle time limit is the precedent.

### 3.4 Play, pause and speed

- **Space** plays or pauses. At the end it plays again from frame 0 (P19).
- **PROPOSED (for review) P10:** the speeds are ×¼, ×½, ×1, ×2, ×4, ×8 and ×16. `<` slows down and `>` speeds up (`-` and `+` work too). A click on the speed steps up and wraps round. *Why:* `<` and `>` are YouTube's speed keys and sit beside `,` and `.`, asciinema's frame step. Powers of two read at a glance.
- **Pause** stops the pacer. The view keeps its one range ahead.
- **`.`**, while paused (as in asciinema), applies the next output frame and any frames before it, with no request beyond the reading play does.

### 3.5 The time and the timeline

**PROPOSED (for review) P11** and **P23:**

- **The time** is the stamp of the last output frame applied, in the TUI's local zone, as the sidebar shows times.
- **Elapsed** is that stamp minus the record's `start`. The length is `end` minus `start`, the connect and disconnect audit times.
- **The timeline** spans the record's start to its end. A stamp outside that span puts the head at the nearer end: the worker's clock and the audit clock may differ.
- **`╳`** marks each gap the view has read. The record carries no gap list, so the view cannot mark a gap it has not read yet.
- **A click or tap on the timeline** seeks by time to that point.
- **`at frame N`** names the next frame not yet applied, which is what an index means to a seek. It shows from 120 columns.

*Why:* times are the record's own facts, and the frame count shows only where width allows it.

### 3.6 Size markers, and a recording wider or taller than the window

**PROPOSED (for review) P15:** pan, as the live view does.

- **The grid has the recording's size** (D3), from its code-10 markers. The first marker opens the grid, and each later one resizes it at its place in index order.
- **The canvas pans** when the grid is wider or taller than it (D4):
    - the window follows the recording's cursor (`view.follow_cursor`);
    - `v` enters Pan, where the arrows move the window and Esc or Enter ends it;
    - the wheel pans rows over a taller grid.
- **The status row** shows `cols 1-76 of 132 ▸`, as the live view does. When rows are panned too and there is room, `rows 19-40 of 40` follows it.
- **The sidebar** narrows the canvas and pans it when opened. Nothing resizes the grid (D44).

*Why pan rather than anything else:* a terminal cannot scale its text. Re-wrapping would show lines the target never drew and would break full-screen programs. There is nobody to ask for a size. That is the live view's rule (D4), and it keeps the two views alike.

**PROPOSED (for review) P14:** before any size marker, the grid opens at 80×24.

- In a recording with a proven initial size, only the login head comes before the first marker, and the login head is input, not drawn. So this case rarely shows there.
- In a recording without one, the transport row says "size not recorded before the first output: shown at 80×24". A later marker resizes the grid.

*Why:* 80×24 is the classic terminal size. Any choice is a guess, so the view says it is one.

**PROPOSED (for review) P28:** a marker larger than the bound the live view accepts for a session's grid stops play with "this recording's size (W×H) is beyond what this TUI draws". The builder takes the bound from the live canvas, and if there is none, stops and reports it as a design gap. *Why:* a marker may name up to 65535×65535, and a grid that size would exhaust memory.

**PROPOSED (for review) P24:** the replay's cursor is drawn as the viewer's underline, in `steel`. *Why:* nobody types in a replay, and the filled terracotta cursor means "you type" (D21).

### 3.7 The gap line, and TSB's other frames

**PROPOSED (for review) P6:** the grid gets code 0 only. Every other frame is TSB's own and is drawn as TSB chrome, never fed to the grid. OQ-2 asks the core to confirm this matches its seek grid.

| Code | Frame | In the view | Into the grid |
|---|---|---|---|
| 0 | output | the terminal | yes |
| 1 | input | the input tape while input is on; otherwise withheld | never |
| 2 | gap | the gap line (`warn`) and `╳` on the timeline | never |
| 3, 4 | end: killed, terminated | `■ end · killed (idle) at 14:31:40`; the reason comes from the record | never |
| 5 | broker marker (a stale choice) | a TSB line (`steel`): "TSB: stale screen after lost output - wiggle chosen" | never |
| 6, 7, 8 | login prompt, login answer, TSB's own prompt | the input tape while input is on, as their recorded text after the tag | never |
| 9 | output incomplete | a TSB line (`warn`): "▲ output incomplete after this point (reason core_stop); what followed is unknown" | never |
| 10 | size | resizes the grid | a resize only |
| any other | a code this TUI does not know | a TSB line (`steel`): "TSB marker (code 11) · 27 bytes" | never |

**PROPOSED (for review) P7:** TSB's lines appear over the canvas's top row, in the place and style of the live view's stale banner (`widgets/stale_banner.py`).

- **The gap line reads:** "▲ output lost here (a gap TSB declared) · `<lost>` bytes from `<start>` to `<end>` · the screen may be wrong until the target redraws it". The times are local, to the millisecond. The opening words are Load older's `GAP_LINE`.
- **A gap line that fails `x-gap-line`'s grammar** still shows: "▲ output lost here (a gap TSB declared; its line could not be read)".
- **A line holds** from its frame until 5 s of the recording's time later (`replay.line_hold_s`), and for as long as play is paused inside that window. A newer line replaces it.

*Why:* an overlay keeps the canvas rows (the stale banner's own reason), and a line held for good would hide the top row for good.

**Never spliced.** The bytes before and after a gap are never shown as one stretch:

- the gap line stands at the moment the gap applies;
- the timeline keeps its `╳`;
- drive's answer lists the gap (§5).

### 3.8 The end

**PROPOSED (for review) P19:** at the end marker, or at an empty answer, the transport row says `■ end · killed (idle) at 14:31:40`. The last screen stays, not dimmed, and Space plays the recording again from frame 0. *Why:* someone at the end wants to read the screen. The live view dims an ended session to say it is over (D36), and here the transport row already says so.

### 3.9 Seek

**Ways in:**

| Key or control | Jump | Request |
|---|---|---|
| Go to… (`g`, or a click on the time) | a time or a frame | `time`, or `index` |
| `←` `→` | back or forward 5 s (`replay.jump_s`) | `time` |
| `Shift+←` `Shift+→`, or `PgUp` `PgDn` | back or forward a tenth of the length | `time` |
| `0` to `9` | to 0 %, 10 % … 90 % | `time` |
| a click or tap on the timeline | to that point | `time` |
| `,` | one output frame back | `index` |

These are asciinema's keys, with `PgUp` and `PgDn` added for keyboards without an easy Shift.

**What a seek does:**

1. The view sends `getRecordingScreen`.
2. It opens a fresh grid at the size in effect at that point (that size is OQ-1).
3. It feeds the answer's bytes to the grid, muted.
4. It sets the next index to `TSB-Frame-Index`, and reads frames from there.
5. Play goes on in the state it was in: playing stays playing, paused stays paused.

A seek past the end is answered with the end, and the next read says `empty`: the transport row says end.

**PROPOSED (for review) P12:**

- Presses within 300 ms add up into one seek (`replay.coalesce_ms`).
- Only one seek is in flight at a time. A newer jump waits, and replaces any jump already waiting (OQ-3).
- `,` seeks to the index of the last output frame applied, which gives the screen before it. When the view holds none since the last seek, it seeks to one less than where it stands.

*Why:* holding `→` would otherwise send a seek per key repeat and meet 429 at once, since staging allows two concurrent seeks.

**PROPOSED (for review) P13:** once the view knows TSB cannot seek a recording (a 409), forward jumps play ahead without pacing. They read the frames play would read anyway, and never send a seek again. How a backward jump goes on is OQ-6.

**Go to….**

- **The time field** takes a local `HH:MM:SS` (the first such time within the recording), `+M:SS` or `+H:MM:SS` from the start, or a full local date and time.
- **The frame field** takes a frame number.
- **A time outside the recording** goes to its start or its end, since TSB maps a time past the end to the end.
- **The dialog shows the recording's span,** the only range a time can land in.

```text
╔═ 80×24 · Go to…, from g, the time on the transport row, or the Menu ═══════════╗
║ ≡ │%SYS-5-CONFIG_I: Configured from console by tu on vty0 (198 bytes changed in║
║ ▦▸│rtr-core-01#show logging | include UPDOWN                                   ║
║▲1 │*Dec 10 14:09:12.004: %LINK-3-UPDOWN: Interface GigabitEthernet1/0/2, change║
║┄┄┄│*Dec 10 14:09:12.010: %LINEPROTO-5-UPDOWN: Line protocol on Interface Gigabi║
║1● │*Dec 10 14:11:40.551: %LINK-3-UPDOWN: Interface GigabitEthernet1/0/2, change║
║2◆•│      ╭─ Go to ─────────────────────────────────────────── Esc closes ─╮    ║
║ + │      │ time    14:20:00▏         local time, or +12:31 from the start │    ║
║   │      │ frame                     or a frame number                    │    ║
║   │      │                                                                │    ║
║   │      │ Recording 14:02:07 to 14:31:40 local · 29 m 33 s               │    ║
║   │      │ TSB rebuilds the screen at that point, and play goes on.       │    ║
║   │      │                                                                │    ║
║   │      │ [ Go ]  Enter                                     [ Cancel ]   │    ║
║   │      ╰────────────────────────────────────────────────────────────────╯    ║
║   │                                                                            ║
║   │                                                                            ║
║   │                                                                            ║
║   │                                                                            ║
║   │                                                                            ║
║   │                                                                            ║
║   │                                                                            ║
║   │                                                                            ║
║   │ ▮▮ paused ×1  14:14:40  ▕████████░░░░░░░░░░▏  +12:33/29:33  input withheld ║
║ keys → go to                                Tab Next field   ⏎ Go   Esc Cancel ║
╚════════════════════════════════════════════════════════════════════════════════╝
```

**Refusals:**

- **409:** the transport row says "seek is not available for this recording (it has no proven initial size): playing from the start". Phase 23's words; OQ-5 and OQ-6 cover what follows.
- **429:** says so. The screen, position and play state stay.
- **503 `seek_worker_unavailable`:** says so, play goes on, and `r` retries the seek.
- **503 `recordings_index_unavailable`:** says so, and the screen stays.

### 3.10 Typed input

**PROPOSED (for review) P16:**

- **Who sees the toggle.** `i` and the transport row's input word appear only when `Me.permissions` holds `recording.input`. A core whose `Me` has no `permissions` counts as not holding it.
- **The dialog.** Turning input on for the first time on a recording in a TUI run opens the dialog below. Cancel leaves input off.
- **The requests.** While input is on, every frames request carries `include_input=true`. Turning input on mid-play is OQ-4. Turning it off sends nothing, and the view stops showing input at once.
- **The input tape** is one row above the transport row, newest at the right. Each input frame shows its local time and its text:
    - CR as `↵`;
    - other control bytes in caret notation (`^C`, `^[`) and DEL as `^?`;
    - bytes that are not UTF-8 as `\xNN`.
- **Login frames** (6, 7 and 8) show their recorded text after the tag: `login as:`, then the answer.
- **Input shows as recorded**, passwords included.

*Why, for the dialog:* each read that serves input leaves `recording.replayed`, and the operator should know before the first one, as the recording gate says before the first attach (D24). *Why, for showing input as recorded:* `recording.input` exposes input by TSB's own rule. A password typed at a device's hidden prompt cannot be told apart from other input, so masking would hide some secrets and not others.

```text
╔═ 80×24 · i, the first time per recording in a run: what input means ═══════════╗
║ ≡ │%SYS-5-CONFIG_I: Configured from console by tu on vty0 (198 bytes changed in║
║ ▦▸│rtr-core-01#show logging | include UPDOWN                                   ║
║▲1 │*Dec 10 14:09:12.004: %LINK-3-UPDOWN: Interface GigabitEthernet1/0/2, change║
║┄┄┄│     ╭─ Show typed input? ───────────────────────────────────────────────╮  ║
║1● │     │ rtr-core-01 · s.7f3a2c                                            │  ║
║2◆•│     │                                                                   │  ║
║ + │     │ This shows what was typed in this session, and the login answers  │  ║
║   │     │ TSB recorded. A password typed at a hidden prompt shows as typed. │  ║
║   │     │                                                                   │  ║
║   │     │ TSB records each read that serves typed input, with your login,   │  ║
║   │     │ as recording.replayed.                                            │  ║
║   │     │                                                                   │  ║
║   │     │ [ Show input ]  Enter                               [ Cancel ]    │  ║
║   │     ╰───────────────────────────────────────────────────────────────────╯  ║
║   │                                                                            ║
║   │                                                                            ║
║   │                                                                            ║
║   │                                                                            ║
║   │                                                                            ║
║   │                                                                            ║
║   │                                                                            ║
║   │                                                                            ║
║   │ ▮▮ paused ×1  14:14:40  ▕████████░░░░░░░░░░▏  +12:33/29:33  input withheld ║
║ keys → input                                         ⏎ Show input   Esc Cancel ║
╚════════════════════════════════════════════════════════════════════════════════╝
```

**PROPOSED (for review) P17:** the input word reads exactly what TSB's answers say.

| State | Input word |
|---|---|
| Input off; an end record said `withheld` | `input withheld · N frames`, where N counts the holes so far |
| Input on; TSB served input | `input on · audited` |
| Input on; TSB still withheld (its filters do not cover this target) | `input withheld by TSB for this recording` |
| No input in what was read | nothing |

*Why:* `Me.permissions` lists permission names whatever their target filters, so holding the name does not promise the frames. The answer's own flag is the only truth.

### 3.11 Failures and refusals

| Answer | On | Shown (the transport row, plus a 5 s toast) | What stays | Then |
|---|---|---|---|---|
| 404 `recording_not_found` | `getRecording` | the list's status: "TSB has no finalized recording of s.… that you may see. It may not be finalized yet, or it was deleted." | the list | nothing is sent again |
| 404 `recording_not_found` | frames or seek, mid-play | "■ stopped · this recording is no longer available to you (deleted, or no longer visible)" | the last screen | Esc Back |
| 409 `recording_initial_size_unknown` | seek | "seek is not available for this recording (it has no proven initial size): playing from the start" | — | OQ-6 |
| 422 `invalid_request` | any | "TSB refused the request as malformed (422): a defect in this TUI; please report it" | the screen | Esc Back |
| 429 `rate_limited` | seek | "TSB is running too many recording operations (rate limited); what is shown stays · try again shortly" | the screen, position and play state | the user jumps again |
| 503 `recordings_index_unavailable` | list, record, frames, seek | "TSB cannot read recordings now (its index is unavailable); what is shown stays · r Retry" | the screen; play pauses once it runs out of frames | `r` sends the same request again |
| 503 `seek_worker_unavailable` | seek | "TSB's seek worker is unavailable, so seek is off for now; play goes on from frame N · r Retry the seek" | the screen and play | `r` retries the seek |
| 502, 503 or 504 without TSB's JSON | any | "the front answered while TSB did not (TSB may be restarting); what is shown stays · r Retry" | the screen | `r` |
| 401 | any | the app's one login-error path, as everywhere | — | Login |
| An answer without its end record, a cut record, an unknown record kind, a bad flag, data after the end, or an index outside the range or out of order | frames | "■ stopped · TSB's answer for frames A to B broke off before its end record; nothing from it is shown · r Retry" (for the other cases, "was not whole" in place of "broke off before its end record") | the screen as of frame A−1 | `r` reads `[A, B)` again |
| A malformed code 10 | frames | "■ stopped · TSB sent a size marker this TUI cannot read at frame N; playback stops before it (please report it)" | the screen before frame N | Esc Back |
| A code this TUI does not know | any | a 4xx: "TSB refused: `<code>` (`<status>`) · `<message>`"; a 5xx: "TSB failed: `<code>` (`<status>`) · `<message>`" | the screen | a 4xx: Esc Back; a 5xx: `r` |

The transport row in each state, at 160 columns. Each state's name is to the right of the frame.

```text
╔═ 160 columns · the transport row in each state; the status row below it keeps its hints ═══════════════════════════════════════════════════════════════════════╗
║   │ ▶ playing ×1   14:14:40   ▕███████████████████████╳░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░▏   +12:33 of 29:33   at frame 4 812   132×40   input withheld · 3 frames ║  playing; input off
║   │ ▮▮ paused ×1   14:14:40   ▕█████████████████████████╳░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░▏   +12:33 of 29:33   at frame 4 812   132×40   input on · audited ║  paused; input on
║   │ ▶ playing ×4   14:16:10 · idle 41 m 12 s shortened to 5 s   ▕████████████████████╳██░░░░░░░░░░░░░░░░░░░░░░░░░▏   +14:03 of 29:33   at frame 5 020   132×40 ║  a long silence, shortened
║   │ ◐ loading frames 5 120 to 5 248   14:16:31   ▕████████████████████████████╳███░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░▏   +14:24 of 29:33   play waits for them ║  waiting for the next range
║   │ ◐ going to 14:20:00   ▕█████████████████████████████████████╳░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░▏   asking TSB for the screen at that time ║  a seek in flight
║   │ ■ end · killed (idle) at 14:31:40   ▕████████████████████████████████╳███████████████████████████████████████████▏   29:33 of 29:33   Space plays it again ║  the end marker
║   │ ▶ playing ×1 · seek is not available for this recording (it has no proven initial size): playing from the start                                            ║  409 on a seek
║   │ ▮▮ paused · TSB is running too many recording operations (rate limited); what is shown stays · try again shortly                                           ║  429 on a seek
║   │ ▶ playing ×1 · TSB's seek worker is unavailable, so seek is off for now; play goes on from frame 4 812   r Retry the seek                                  ║  503 seek_worker_unavailable
║   │ ▮▮ paused · TSB cannot read recordings now (its index is unavailable); what is shown stays   r Retry                                                       ║  503 recordings_index_unavailable
║   │ ▮▮ paused · the front answered while TSB did not (TSB may be restarting); what is shown stays   r Retry                                                    ║  a front's 502, 503 or 504
║   │ ■ stopped · TSB's answer for frames 5 120 to 5 248 broke off before its end record; nothing from it is shown   r Retry                                     ║  an unterminated answer
║   │ ■ stopped · TSB sent a size marker this TUI cannot read at frame 5 133; playback stops before it (please report it)                                        ║  a malformed code 10
║   │ ■ stopped · this recording is no longer available to you (deleted, or no longer visible)   Esc Back                                                        ║  404 recording_not_found
║   │ ■ stopped · TSB refused: some_new_code (409) · its message, verbatim   Esc Back                                                                            ║  a code this TUI does not know
║   │ ▶ playing ×1   14:02:09   ▕░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░▏   +0:02 of 29:33   size not recorded before the first output: shown at 80×24 ║  no proven initial size
╚════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════════╝
```

---

## 4. Export: out of the view at E5

**PROPOSED (for review) P25:** no export in the TUI at E5: no Menu entry, no key, and no greyed button. Phase 23's default stands, for four reasons.

1. **Where the file would land is OPEN-8.** Export writes a tar archive that holds recorded input, passwords included, onto the machine the TUI runs on. Whether a file may land there is the TUI design's OPEN-8. On the phone path the TUI runs on the integration node, so the file would land in an account on the broker host, close to Contract §4's line. Export should follow OPEN-8's ruling, not run ahead of it.
2. **The TUI has no way to save a file yet.** Export alone would bring a new pattern: choosing a path, overwriting, and the partial file left by a failed archive (one that lacks its end blocks).
3. **Others already cover it.** Phase 23 says the API and phase 24's rig cover export.
4. **It is a different right with different refusals.** `recording.export` stands on its own, with its own refusals (403, 404, 429) and an audit line synced before the first byte. Leaving it out keeps the view's refusals to the replay ones.

Nothing on screen does nothing. Revisit export with OPEN-8's ruling and the files view.

---

## 5. drive: the `replay` op

**PROPOSED (for review) P26:** one op, `replay`, with a `step` field, in the form of `target_import`'s steps.

- **Each step is the view's own action,** run headless (honesty rule 1):
    - `list` is the Recordings tab's load, and `cursor` is its `▾ more` row;
    - `frames` plays one range to its end with no pacing;
    - `seek` is Go to….
- **`snapshot`** shows the view, because the view is on screen.
- **drive never paces.** The screen after a range is the same whatever the pace, and drive's answers must not depend on a clock.
- **Position.** `frames` always goes on from where the view stands: frame 0 when the recording opens, or where the last `frames` or `seek` left it. To read from anywhere else, `seek`.

**The guide's row:**

| `op` | Fields | Answers |
|---|---|---|
| `replay` | `step`: `list`, with optional `target`, `owner`, `session_type`, `from`, `to` (RFC 3339 UTC, as TSB takes them), `limit` (1 to 500; default `replay.list_limit`) and `cursor`; `frames`, with `recording` and optional `count` (frames in the range; default `replay.range_frames`) and `include_input` (bool); `seek`, with `recording` and exactly one of `index` or `time` | `list`: `recordings`, each with `recording`, `target`, `owner`, `type`, `start`, `end`, `end_state`, `end_reason`, `accounting` and `seek` (the record's `proven_initial_size`); `next_cursor` only when TSB gave one. `frames`: `recording`, `from_index`, `to_index`, `served`, `withheld` (the end record's flag), `withheld_frames` (the holes), `empty`, `end` (`killed`, `terminated` or null), `size` and `size_known`, `gaps` (each with `index`, `lost_bytes`, `from`, `to`), `markers` (each with `index`, `code`, `what`: `size`, `broker`, `incomplete`, `unknown`, and its fields), `input` (only when served: `index`, `code`, `text`), and the `screen` block of the replay grid at its full size (as `read screen`, D50), with `truncated`. `seek`: `recording`, `by` (`tsb` for TSB's screen; `frames` when the view rebuilt it from frame 0 because TSB cannot seek this recording, OQ-6), `index` (the next frame to apply), `size` and `screen`. A first `frames` or `seek` on a recording opens the view on it. With `include_input`, each call that serves input leaves `recording.replayed` on TSB's audit. Nothing is sent on any session |

**A transcript.** `>` is a line the agent sends, and `<` is a line drive writes.

```text
> {"id":1,"op":"replay","step":"list","target":"rtr-core-01","limit":2}
< {"id":1,"ok":true,"recordings":[
    {"recording":"s.7f3a2c","target":"rtr-core-01","owner":"tu","type":"shell","start":"2026-12-10T07:02:07Z","end":"2026-12-10T07:31:40Z",
     "end_state":"killed","end_reason":"idle","accounting":"complete","seek":true},
    {"recording":"s.9e014b","target":"rtr-core-01","owner":"linh","type":"shell","start":"2026-12-10T02:40:12Z","end":"2026-12-10T04:51:30Z",
     "end_state":"terminated","end_reason":"target_closed","accounting":"complete","seek":true}],
  "next_cursor":"<opaque>"}
> {"id":2,"op":"replay","step":"frames","recording":"s.7f3a2c"}
< {"id":2,"ok":true,"recording":"s.7f3a2c","from_index":0,"to_index":128,"served":121,"withheld":true,"withheld_frames":7,"empty":false,"end":null,
   "size":"132x40","size_known":true,"gaps":[],"markers":[{"index":2,"code":10,"what":"size","size":"132x40"}],
   "screen":{"lines":["rtr-core-01#show clock","*14:02:09.311 ICT Thu Dec 10 2026","rtr-core-01#"],"cursor":[2,12],"cols":132,"rows":40,"alt":false},"truncated":false}
> {"id":3,"op":"replay","step":"seek","recording":"s.7f3a2c","time":"2026-12-10T07:14:30Z"}
< {"id":3,"ok":true,"recording":"s.7f3a2c","by":"tsb","index":4790,"size":"132x40","screen":{"lines":["..."],"cursor":[30,12],"cols":132,"rows":40,"alt":false}}
> {"id":4,"op":"replay","step":"frames","recording":"s.7f3a2c","count":64}
< {"id":4,"ok":true,"recording":"s.7f3a2c","from_index":4790,"to_index":4854,"served":64,"withheld":false,"withheld_frames":0,"empty":false,"end":null,
   "size":"132x40","size_known":true,
   "gaps":[{"index":4801,"lost_bytes":1204,"from":"2026-12-10T07:14:30.204000Z","to":"2026-12-10T07:14:38.880000Z"}],"markers":[],
   "screen":{"lines":["..."],"cursor":[12,12],"cols":132,"rows":40,"alt":false},"truncated":false}
```

**Refusals,** in the same style:

```text
> {"id":5,"op":"replay","step":"seek","recording":"s.40d9e3","index":300}
< {"id":5,"ok":false,"error":"recording_initial_size_unknown","status":409,
   "why":"TSB cannot seek this recording: it has no proven initial size. The view plays it from the start.","index":0}
> {"id":6,"op":"replay","step":"frames","recording":"s.7f3a2c","include_input":true}
< {"id":6,"ok":false,"error":"not_permitted","sent":false,
   "why":"typed input needs recording.input, which this login does not hold; nothing was sent"}
> {"id":7,"op":"replay","step":"frames","recording":"s.7f3a2c"}
< {"id":7,"ok":false,"error":"answer_failed","from_index":4854,"to_index":4982,
   "why":"TSB's answer for frames 4854 to 4982 ended without its end record; nothing from it was applied, and the next frames asks for the same range"}
```

**Errors.** A refusal answers TSB's own error code, as the account and target ops already do.

| `error` | Means |
|---|---|
| `recording_not_found` | 404: TSB has no finalized recording by that id that you may see: unknown, not finalized yet, deleted, or not visible |
| `recording_initial_size_unknown` | 409 on `seek`: TSB cannot seek this recording. The view plays it from the start (`index` 0) |
| `rate_limited` | 429 on `seek`: too many recording operations. Nothing changed |
| `recordings_index_unavailable`, `seek_worker_unavailable` | 503: nothing changed; try again |
| `invalid_request` | 422: TSB refused the request as malformed |
| `answer_failed` | TSB's answer was not whole: no end record, a cut record, an unknown record kind, a bad flag, data after the end, an index outside the range or out of order, or a malformed size marker. Nothing from it was applied, and the next `frames` asks for the same range |
| `not_permitted` | `include_input` without `recording.input` in this login's permissions. Nothing was sent |
| `request_failed` | any other failure, with `status` and TSB's `code` when it sent one; a front's 502, 503 or 504 is named as the front's, as `new` already does |
| `bad_request` | a malformed command: both `index` and `time`, neither, or a `count` out of range |

---

## 6. Keys, the Menu, mouse and touch

### 6.1 Keys

**PROPOSED (for review) P30:**

- **The view takes plain keys** while it has the keys, as the full view does (k9s keys, D16). Nothing reaches a session from it, so D17 (never take a key a session needs) does not bind here.
- **The leader** still opens the Menu (`^\`), the sidebar (`^\ f`) and the full view (`^\ F`).
- **In the action table,** the actions are new rows in `model/actions.py` under a new scope, `replay`, read like Who's here's buttons. One table still feeds the Menu, the status row and drive.

| Key | Action | Menu label | Shown in the status row |
|---|---|---|---|
| `^\ p` | open the Recordings tab | Recordings… | — |
| Space | play or pause; at the end, play again | Play / Pause | always |
| `<` `>` (`-` `+`) | slower, faster | Slower / Faster | from 120 columns |
| `←` `→` | back or forward 5 s | Back 5 s / Forward 5 s | from 120 columns |
| `Shift+←` `Shift+→`, `PgUp` `PgDn` | back or forward a tenth | Back / Forward a tenth | from 160 columns |
| `0` to `9` | to 0 % … 90 % | Jump to 0–90 % | — |
| `,` `.` | one frame back, one frame forward (while paused) | Step back / Step forward | — |
| `g` | Go to… | Go to… | from 120 columns |
| `i` | show or hide typed input (only with `recording.input`) | Show typed input… / Hide typed input | from 160 columns, when permitted |
| `v` | Pan: the arrows move the window | Pan | while panned |
| `r` | retry what failed (only after a failure) | Retry | in a failure state |
| Esc | back where the view came from | Back | from 120 columns |
| `?` | every key | All keys | — |

*Why these keys:* asciinema's Space, `←` `→`, `Shift+←` `Shift+→`, `0`–`9` and `,` `.`; YouTube's `<` `>`; the live view's `v` for Pan. asciinema uses `k` for its keystroke overlay. Here the word on screen is "input", so the key is `i`, key first as every hint is.

**In the Recordings tab:** `⏎ Replay`, `/ Query`, `m Mine│all`, `Tab` for the next tab, `↑` `↓` or `j` `k` to move, and Esc to go back.

### 6.2 The Menu

- **Targets and sessions** gains "Recordings… · finalized recordings you may watch: list and replay · `^\ p`".
- **A group "This recording · rtr-core-01 · s.7f3a2c"** heads the Menu while the replay view is in front. It lists the actions in §6.1, each with a description and its key, and greys an unavailable one with its reason: for example, "seek is not available for this recording" after a 409. *Why:* D40.

### 6.3 Mouse and touch

Every target takes a single click or tap (D13).

| Target | Click or tap |
|---|---|
| `▶` or `▮▮` | play or pause |
| the speed (`×1`) | the next speed, wrapping round |
| the time | Go to… |
| the timeline | seek by time to that point |
| `input …` | show or hide input, when permitted |
| every status-row hint, `r Retry` included | its action |
| the canvas | play or pause (P20); Shift passes the mouse through for selection |
| the wheel over the canvas | pans rows over a taller grid |
| a Recordings tab row | selects it; the `⏎ Replay` hint opens it, as in the Sessions tab |
| the `▾ more` row | loads the next page |

**PROPOSED (for review) P20:** a click or tap on the canvas plays or pauses. *Why:* on a phone the canvas is the largest target. Since the view sends nothing to any session, the recording's own mouse modes mean nothing here.

**PROPOSED (for review) P31: colours and glyphs.** These are the theme's roles (TUI design §2.8), each used only for what it already means:

- `text` for the transport row;
- `steel` for the played part of the timeline, info lines, `input on` and the replay cursor;
- `border` for the part not yet played (`░` and `█` also differ by shape, so colour is never the only cue);
- `warn` for `╳`, the gap line and code 9;
- `danger` for failure sentences;
- `text-muted` for the input tape and `input withheld`.

The gap line uses the stale banner's knobs. The ASCII fallbacks (D37) are: `▶` `>`, `▮▮` `||`, `■` `#`, `◐` `~`, `█` `#`, `░` `-`, `╳` `x`, `▕▏` `[]`, `↵` `^M`, `▾` `v`. Every glyph comes from the geometric-shapes, block-elements, box-drawing or arrows blocks.

---

## 7. What the view never does

1. **It never attaches to a live session** to replay one. It mints no ticket and opens no WebSocket. A live session's recording is not finalized, so it is not listed either.
2. **It sends nothing on any session:** no input, no size request, no hand-off and no resize. Its grid is muted (`VTBackend.muted()`), so a terminal query inside a recording is never answered anywhere.
3. **It never reads a whole recording.** It reads bounded ranges, one ahead (OQ-3).
4. **It never shows an answer that lacks its end record,** and never shows a frame twice or skips one at a range boundary.
5. **It never feeds the grid** with bytes the target did not send (P6, OQ-2), and never splices the bytes around a gap without the gap line.
6. **It never treats an unknown frame code as an error.** It shows it as TSB's own. An unknown alert kind keeps the TUI's existing rule.
7. **It never guesses a code.** A code it does not know is handled by its HTTP status (V4).
8. **It never asks for input** without `recording.input` in `Me.permissions`, and never with input turned off.
9. **It never retries or polls by itself** (OQ-8).
10. **It never writes a recording, or any part of one, to disk,** and never exports (§4).
11. **It never draws a seek at a guessed size** (OQ-1).
12. **It never touches the session or resets a timer.** TSB's reads do not, and the view sends nothing else.

---

## 8. Tests a builder writes

Each test is shown red first (phase 23, Validation).

### 8.1 Against `tsbc serve`'s replay answers (phase 16)

The C1 fixtures name `fixture-recording` and `fixture-no-initial-size`. The builder uses what `tsbc serve` answers.

| # | Test | Passes when |
|---|---|---|
| T1 | A list | With `limit` 1: one row and `▾ more`. `⏎` on `more` sends the `next_cursor` and the next row is a different id. Every request carries `limit` |
| T2 | An ended row leads to its recording | `⏎ Replay` on an ended session's row asks `getRecording` with that session's id and opens the view |
| T3 | Play to the end across range boundaries | With `replay.range_frames` 2, each request's `from_index` equals the last `to_index`. Every served frame applies once, in index order. The final grid equals the grid of one whole read fed at once |
| T4 | A gap line | The gap line shows the gap's bytes and span, and the timeline shows `╳`. The grid holds only output bytes (as OQ-2 is answered) |
| T5 | Input withheld | A default read sends no `include_input`. The end record's `withheld` shows as `input withheld · N frames`, N equals the holes, and nothing repeats or is skipped around them |
| T6 | An empty range | A read at the end gets the end record with `empty`. The view says end and sends nothing more |
| T7 | A seek and its continuation | Go to frame N sends `getRecordingScreen(index=N)`, renders its bytes, and the next frames request starts at `TSB-Frame-Index` |
| T8 | The no-initial-size refusal | A seek on that recording gets 409. The sentence shows, play goes on as OQ-6 rules, and no second seek is sent |
| T9 | Input served, if `tsbc serve` has a principal with `recording.input` | With input on, `include_input=true` is sent and the tape shows the input frames. With it off, nothing about input is sent |
| T10 | No permission, no toggle | Without `recording.input` in `Me.permissions`, `i` is absent from the status row and the Menu. drive answers `not_permitted` with `sent: false` |

### 8.2 Against a small controllable HTTP stub

The stub is built from the OpenAPI description, as phase 15's was (rulings-261217, ruling 2).

| # | Test | Passes when |
|---|---|---|
| S1 | 429 on a seek | The sentence shows; the screen, position and play state are unchanged |
| S2 | 503 `recordings_index_unavailable` on frames | The sentence shows and the screen stays. `r` re-reads the same `[from, to)` |
| S3 | 503 `seek_worker_unavailable` on a seek | The sentence shows and play goes on |
| S4 | Failed answers: a body cut mid-record; frames and no end record; data after the end record; an unknown record kind; a bad flag bit | Each fails. Nothing from the range applies, and the sentence names the range |
| S5 | 404 mid-play | Stopped; the last screen stays |
| S6 | An unknown frame code (11) | A TSB line shows, no error, and play goes on. Its bytes never reach the grid |
| S7 | An unknown error code with a 4xx and with a 5xx | "TSB refused …" and "TSB failed …" |
| S8 | A front's 502, 503 or 504 without TSB's JSON | The front's sentence |
| S9 | A malformed code 10 | Stops before that frame |
| S10 | A size marker larger than the canvas, then one beyond the live bound | The first pans and labels the range; the second stops with its sentence |
| S11 | Stamps that go backwards, and equal stamps | No negative wait and no wait |
| S12 | Pacing with an injected clock | ×1, ×2 and ×¼ waits; the idle cap and its sentence. No real sleeps |
| S13 | An index outside `[from, to)` or out of order | The range fails |

### 8.3 The UI and drive

| # | Test | Passes when |
|---|---|---|
| U1 | The action table | Every replay key appears in the Menu's "This recording" group. `^\ p` opens the Recordings tab. `leader_keys()` reports no clash |
| U2 | Nothing is sent | The view opens no WebSocket and asks for no ticket. A device-status query inside a recording produces no bytes anywhere |
| U3 | Snapshots | SVG snapshots at 160×45, 80×24 and 65×30 are opened and reviewed by a person (the designer agent) |
| D1 | drive answers | `list`, `frames` and `seek` answer the fields of §5 |
| D2 | drive refusals | Each code in §5's table, from the stub |
| D3 | drive never paces | `frames` returns at once, whatever the stamps |
| D4 | drive walks on | Two `frames` calls read consecutive ranges, and a `seek` moves where the next one starts |

---

## 9. Reuse, and the knobs

tsb-tui's plan names the files. This is what exists to reuse.

- **The canvas** (`widgets/canvas.py`), over a replay `VTBackend` of its own and muted, as `older_rows.render_run` builds a fresh one. It brings `view_range` and its label, `follow_cursor`, `pan_to` and Pan.
- **The stale banner's place and style** (`widgets/stale_banner.py`), for TSB's lines.
- **The full view's tabs** (`screens/fleet_view.py`), for the Recordings tab, with a query entry like the Targets tab's.
- **The action table** (`model/actions.py`): the new actions, the `replay` scope, and the leader letter `p`. `p` is free; New session moved to `n`, and only `c` is kept as an alias.
- **The status row's `Hint` and `KeysTarget`,** for the transport row's hints and the failure hints.
- **drive's pieces:** `DriveError`, `screen_lines` and `trimmed` for `screen`, and `target_import`'s `step` form.
- **A model module with no Textual in it** (for example `model/replay.py`, as `model/older.py` is) holds:
    - the record;
    - the range reader, the end-record and index checks;
    - the `x-binary-layout` decoder, or phase 16's client decoder if it has one;
    - the line grammars (`x-gap-line`, `x-size-line`, `x-broker-line`, `x-terminal-incomplete-line`, `x-login-line`, `x-own-prompt-line`);
    - the pacer's arithmetic, with an injected clock;
    - the seek state, and the input text.
- **The contract calls** are named here by their OpenAPI operation ids. The client's names for them are phase 16's.

| Knob | Default | Says |
|---|---|---|
| `replay.speed` | 1 | the speed a replay opens at |
| `replay.idle_cap_s` | 5 | the longest silence; 0 turns the cap off (P9) |
| `replay.line_hold_s` | 5 | how long a TSB line holds, in the recording's time (P7) |
| `replay.jump_s` | 5 | `←` and `→` |
| `replay.coalesce_ms` | 300 | jump presses that add up into one seek (P12) |
| `replay.assumed_size` | `80x24` | the grid before any size marker (P14) |
| `replay.list_limit` | 100 | the Recordings tab's page, 1 to 500 (P21) |
| `replay.range_frames` | 128 | frames per request (OQ-3) |

---

## 10. Open questions

Each question is about behaviour against the core. Each has options and a recommendation, and none is decided here.

**OQ-1. The seek answer names no size. This blocks a correct seek.**

- **The question.** `getRecordingScreen` answers the prefix bytes and `TSB-Frame-Index`, nothing else. The bytes are a dump made at the grid's size at that index: C4's `prefix_ready` carries `cols` and `rows`, and C2's `prefix` frame passes them to a live client. The HTTP answer does not. To render the bytes the view must open its grid at that size first. At the wrong size the dump wraps and the screen is wrong.
- **Why it matters.** It affects every recording resized before the seek point. Play is unaffected.
- **Options:**
    - (a) tsb-program adds the dump's geometry to the screen answer, for example as two required headers beside `TSB-Frame-Index`. It is additive, and the core already holds `prefix_ready`'s `cols` and `rows`. A contract PR, then a pin.
    - (b) The view learns the size itself. Before a seek into a stretch it has not read, it reads frames from the last index it knows up to the target, keeping only the last code 10. Exact, but it reads that whole stretch, which is most of what a seek saves.
    - (c) The view assumes the last size it has seen, and says "size assumed until the next size marker". Cheap, and wrong whenever a resize falls in the unread stretch.
- **Recommendation:** (a). Until it lands, build (b), so no seek is ever drawn at a guessed size, and say so in tsb-tui's plan. If neither is ruled, the builder stops at seek.

**OQ-2. What the core's seek grid is fed.**

- **The question.** A seek rebuilds from the start on a seek-only VT, and each code-10 marker becomes `open` or `resize`. The protocol does not say whether the bytes of gap lines (2), broker lines (5) and incomplete lines (9) reach that grid, or only output (0). C4 `vt-seek-prefix` shows only output frames.
- **Why it matters.** The view's played screen at index N should equal TSB's seek screen at N, or a seek visibly changes the screen.
- **Options:**
    - (a) Output only. The view's grid gets code 0 only, and TSB's lines are chrome (this draft).
    - (b) TSB's lines too, as a classic ttyrec player prints them. The view feeds them into its grid as well.
- **Recommendation:** (a). It is what the live grid holds, and C4's fixture points that way. The orchestrator confirms it against the core's seek code or `tsbc serve`'s screen answer; whichever it is, the view matches it.

**OQ-3. Request discipline.**

- **The question.** Phase 23 says index ranges and never a whole recording. It names no range size, no read-ahead and no limit on requests in flight.
- **Options:** the range size (a fixed frame count, or a knob); one range read ahead or more; one request in flight or several; whether to send one more read after the end marker.
- **Recommendation:**
    - 128 frames per request (`replay.range_frames`, 1 to 1 000). 128 output chunks of 64 KiB stay under about 8 MiB;
    - one range read ahead while playing;
    - at most one frames request and one seek in flight per view;
    - stop at the end marker with no further read; an empty answer also ends play.
- **A note on audit volume.** With input on, TSB writes one `recording.replayed` per request that served input. A long recording read with input on writes one audit line per 128 frames, and a larger range writes fewer.

**OQ-4. Input turned on mid-play.**

- **Options:**
    - (a) Re-read from the next frame not yet applied, dropping the unplayed range read ahead, so input shows from where the user is. One extra request.
    - (b) Apply input from the next range not yet requested. No extra request, but up to two ranges play without input.
- **Recommendation:** (a). Turning input off sends nothing in either case.

**OQ-5. A seek on a recording whose record says `proven_initial_size: false`.**

- **Options:**
    - (a) Send it and let the 409 decide, as phase 23 reads. The list's SEEK column already says "play only".
    - (b) Never send it, and grey the jumps from the record.
- **Recommendation:** (a), once per recording per open. The 409 then sets the view's state (OQ-6), and no second seek is sent. It also keeps phase 23's refusal test live against `tsbc serve`.

**OQ-6. What "plays from the start" means for a 409 met mid-play.**

- **Options:**
    - (a) Every refused jump restarts play from frame 0 at the chosen speed.
    - (b) Play from frame 0 without pacing up to the point asked for, then go on at the chosen speed. The screen is rebuilt locally from the same frames TSB's seek would replay.
    - (c) Keep the position, grey backward jumps, and offer "Space at the end plays from the start".
- **Recommendation:** (b), for the first 409 and for every later backward jump or Go to… before the current point. Forward jumps play ahead without pacing and re-read nothing (P13). Legacy recordings, which predate size markers, all take this path, so going back in them has to work. The cost is re-reading from frame 0, which the user asked for.

**OQ-7. Fresh permissions.**

- **The question.** `Me.permissions` is read at login. Policy can change while the TUI runs.
- **Options:**
    - (a) Read `GET /auth/me` again when the replay view opens, and use that for the toggle.
    - (b) Use the value read at login.
- **Recommendation:** (a). It is one request per open, as drive already re-reads `Me` at attach for the locks. Either way TSB stays the control: input it does not serve comes back withheld.

**OQ-8. No polling, and no automatic retry.**

- **The question.** A just-ended session's recording answers 404 until it is finalized. A 503 or a failed answer can pass.
- **Options:**
    - (a) The view sends nothing again by itself. It says what happened and offers `r Retry` or Esc.
    - (b) It polls `getRecording` until the recording appears, and retries failed reads with backoff.
- **Recommendation:** (a) at E5. The 404 sentence says the recording may not be finalized yet.

**OQ-9. What is shown of a failed answer.**

- **The question.** A frames answer without its end record (or with a cut record, an unknown kind, or data after the end) fails. Phase 23 says the view "never shows it as a complete range". Should the frames received before the break play?
- **Options:**
    - (a) Nothing from a failed answer applies: a range applies only after its end record is read (this draft).
    - (b) The frames before the break play, under a line saying the range is incomplete.
- **Recommendation:** (a). Finding 3's consumer rule says such an answer is failed, and (a) needs no new state. The cost is buffering one range before it plays (OQ-3).

---

## 11. The PROPOSED items, for review

| # | Proposal | § |
|---|---|---|
| P1 | Three entries: the Recordings tab, `⏎ Replay` on ended rows, Menu ▸ Recordings… (`^\ p`) | 1.1 |
| P2 | One replay at a time, a full view beside the rail; leaving it closes it | 1.3 |
| P3 | The transport row: the one row the view adds | 1.4 |
| P4 | The status row starts `keys → replay` and names the recording | 1.4 |
| P5 | A recording opens playing from frame 0 at ×1 | 3.1 |
| P6 | The grid gets output (code 0) only; TSB's frames are chrome (pending OQ-2) | 3.7 |
| P7 | TSB's lines over the canvas top, in the stale banner's place, held 5 s of recording time | 3.7 |
| P8 | Pacing by output frames only; other frames apply without a wait | 3.3 |
| P9 | Silences capped at 5 s, said on screen; a knob | 3.3 |
| P10 | Speeds ×¼ to ×16; `<` `>`; a click steps the speed | 3.4 |
| P11 | The timeline spans the record's start to end; a click seeks by time; `╳` for each gap read | 3.5 |
| P12 | Jumps are seeks, coalesced over 300 ms, one in flight; `.` steps locally, `,` seeks back | 3.9 |
| P13 | After a 409, forward jumps play ahead without pacing | 3.9 |
| P14 | 80×24 before any size marker, said on screen | 3.6 |
| P15 | Pan as the live view does; the rows range added when there is room | 3.6 |
| P16 | Input: shown only with the permission, a dialog once per recording per run, the tape, shown as recorded | 3.10 |
| P17 | The input word's four states, from the answer's own flag | 3.10 |
| P18 | Failures replace the timeline, with a toast; no automatic retry; `r Retry` | 1.4 |
| P19 | At the end the screen stays, not dimmed; Space plays again | 3.8 |
| P20 | A click or tap on the canvas plays or pauses | 6.3 |
| P21 | The Recordings tab: its columns, query, mine│all, a `▾ more` row, limit 100, TSB's order, no polling | 1.6 |
| P22 | Non-shell recordings: a notice, then play | 1.6 |
| P23 | Local times, elapsed time from the record's start, and `at frame N` from 120 columns | 3.5 |
| P24 | The replay cursor drawn as the viewer's underline | 3.6 |
| P25 | No export at E5, and nothing on screen for it | 4 |
| P26 | drive: one op, `replay`, with steps `list`, `frames` and `seek`, run through the view, unpaced, answering TSB's codes | 5 |
| P27 | A TSB line at open for `unknown_suffix` and `unsettled` | 3.1 |
| P28 | A size beyond the live view's bound stops play | 3.6 |
| P29 | `⏎` on an ended row replays it, replacing today's notice | 1.1 |
| P30 | Plain keys in the view, a `replay` scope in the action table, and the Menu's "This recording" group | 6.1 |
| P31 | Colour roles and ASCII fallbacks | 6.3 |
