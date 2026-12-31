"""The one status row: who types, the session, what you can do now, and every hint a click (D11, D12, D43; F12).

Why these matter (Rule 9): the operator is never asked to remember a key (D40). The row is where a
person learns, at a glance, whether their next keystroke reaches the session or is refused, who has
the keyboard instead, and the one click that fixes it. A pill that says "you type" when the core
would refuse the keys, or hints that do not shrink in a fixed order and push `≡ Menu` off a phone's
65 columns, send the operator to guess. Layout tests read `build_pieces` at each width; click and
position tests drive the real widget under a Textual pilot against the contract's fixture server (DT7).
"""

from __future__ import annotations

import asyncio

import pytest
from input_server import InputRecordingApp, attached, make_session, other_client
from model_frames import state_of, token_frame
from model_frames import validated as validated_frame
from stub_server import create_owner_session, record_output
from textual import events
from textual.command import CommandPalette
from tsbc import _serve

from tsb_tui.app import TsbTuiApp
from tsb_tui.model import actions as A
from tsb_tui.screens.chrome_dialogs import ConfirmEndScreen
from tsb_tui.screens.size_dialog import SizeDialog
from tsb_tui.screens.whos_here import WhosHereScreen
from tsb_tui.widgets.status_row import (
    Hint,
    KeysTarget,
    StatusInputs,
    StatusRow,
    build_pieces,
)

ME, ME_USER = "client-me", "fixture-user"
PEER, PEER_USER = "client-peer", "fixture-peer"
VIEWER, VIEWER_USER = "client-viewer", "fixture-viewer"
THREE = ((ME, ME_USER, True), (PEER, PEER_USER, True), (VIEWER, VIEWER_USER, False))
# The packaged `status.hint_priority` (config_default.toml).
PRIORITY = ["menu", "answer", "take_back", "fleet", "who", "detach", "end", "size", "scroll", "inspector", "keys"]


def _inputs(state, **overrides) -> StatusInputs:
    values = {
        "state": state, "session": "rtr-core-01", "range_label": "", "keys_not_sent": False,
        "leader": "^\\", "leader_keys": A.leader_keys(), "hint_priority": PRIORITY,
        "keys_indicator": True, "target": None, "attaching": False,
    }
    values.update(overrides)
    return StatusInputs(**values)


def _text(state, width: int = 120, **overrides) -> str:
    return "".join(p.text for p in build_pieces(_inputs(state, **overrides), width))


def _hints(state, width: int, **overrides) -> list[str]:
    """The action ids whose hints are on the row at this width, left to right."""
    seen: list[str] = []
    for piece in build_pieces(_inputs(state, **overrides), width):
        if piece.action and not piece.role.startswith("pill") and piece.action not in seen:
            seen.append(piece.action)
    return seen


# -- F12: the pill and the words after it, by state --


def test_you_type_reads_as_a_filled_pill_the_session_its_state_and_rec() -> None:
    """D21, D43: the person who holds the keyboard is told so, with the session, that it is live and that
    it is being recorded (session record `recording`: the warning is never hidden once attached)."""
    state = state_of(me=(ME, ME_USER), owner=ME_USER, holder=(ME, ME_USER), clients=THREE)
    text = _text(state)
    assert text.startswith("‹ you type ›  rtr-…  ● live  ● REC")
    assert build_pieces(_inputs(state), 120)[0].role == "pill_type"


def test_keys_only_leaves_no_who_types_pill_when_a_recording_warning_is_present() -> None:
    """With `keys_only=True` the row still showed the who-types pill when a recording warning was
    present. keys-only means keys only in every state; the recording warning is the frame title's "recorded", and the
    keys row shows keys."""
    from stub_server import RECORDING

    state = state_of(me=(ME, ME_USER), owner=ME_USER, holder=(ME, ME_USER), clients=THREE)
    inputs = _inputs(state, recording_bar=RECORDING["warning_text"])
    row = "".join(p.text for p in build_pieces(inputs, 120, keys_only=True))
    assert "you type" not in row and "types" not in row, f"the keys row kept the pill: {row!r}"
    assert "recorded" not in row, f"the recording warning is on the keys row: {row!r}"


def test_view_only_while_an_agent_types_in_your_session_says_typing_takes_it() -> None:
    """F12 row 2, Frontend §9: the owner whose keyboard an agent holds must be told that typing takes it
    back (terminal-size §5, 5.53) - the owner's brake is useless if nobody knows it is there."""
    state = state_of(me=(ME, ME_USER), owner=ME_USER, holder=(PEER, PEER_USER), clients=THREE)
    text = _text(state)
    # Detach (Ctrl+]) never drops, so at 120 columns the name and the state word give way before the other hints.
    assert text.startswith("‹ view only ›  you own it: typing takes it  ● REC")
    assert build_pieces(_inputs(state), 120)[0].role == "pill_view"


def test_view_only_for_a_client_who_may_type_and_for_one_whose_right_is_read_only() -> None:
    """F12 rows 4 and 5, Frontend §9 "view-only mark": the two are different: one waits for the keyboard,
    the other cannot ever have it (session-record `may_control`), and the row must not suggest otherwise."""
    waits = state_of(me=(PEER, PEER_USER), owner=ME_USER, holder=(ME, ME_USER), clients=THREE)
    text = _text(waits)
    assert "‹ view only ›  fixture-user types · rtr-core-01" in text
    assert "read-only" not in text

    never = state_of(me=(VIEWER, VIEWER_USER), owner=ME_USER, holder=(ME, ME_USER), clients=THREE)
    assert "fixture-user types · your right is read-only  ● REC" in _text(never)


def test_nobody_types_names_who_put_the_keyboard_aside() -> None:
    """F12 row 6, typing-ownership step 6: after the owner's revoke the token sits in escrow (reason
    `owner`) until the owner hands it out, and the row says who did it; with no such move it says nobody
    has it (a session whose clients cannot type)."""
    state = state_of(me=(PEER, PEER_USER), owner=ME_USER, holder=(PEER, PEER_USER), clients=THREE)
    state.apply_frame(token_frame(None, "owner"))
    text = _text(state)
    assert text.startswith("‹ nobody types ›  fixture-user put the keyboard aside  ● live  ● REC")
    assert build_pieces(_inputs(state), 120)[0].role == "pill_none"

    escrow = state_of(me=(PEER, PEER_USER), owner=ME_USER, holder=None, clients=THREE)
    assert "nobody has the keyboard" in _text(escrow)


def test_a_take_over_reads_both_ways() -> None:
    """F12 rows 3 and 7, Frontend §9 auto-transfer notice: the owner who takes the keyboard sees whom it
    was taken from; the client it was taken from sees that the owner did, so a keyboard that vanished
    mid-command is explained, not mysterious."""
    owner = state_of(me=(ME, ME_USER), owner=ME_USER, holder=(PEER, PEER_USER), clients=THREE)
    owner.apply_frame(token_frame((ME, ME_USER), "takeover"))
    assert _text(owner).startswith("‹ you type ›  ● live  ● REC  you took the keyboard from fixture-peer")

    peer = state_of(me=(PEER, PEER_USER), owner=ME_USER, holder=(PEER, PEER_USER), clients=THREE)
    peer.apply_frame(token_frame((ME, ME_USER), "takeover"))
    assert _text(peer).startswith("‹ view only ›  fixture-user took the keyboard (owner)  ● live  ● REC")


def test_the_pan_range_and_the_unsent_keys_note_follow_the_state() -> None:
    """D4, DT4 (a): a canvas that pans says which columns it shows, and a person whose keys were held
    back (the guard, because they are not the typist) is told "your keys were not sent" instead of
    typing into a screen that does not answer."""
    state = state_of(me=(VIEWER, VIEWER_USER), owner=ME_USER, holder=(ME, ME_USER), clients=THREE)
    text = _text(state, 200, range_label="cols 1-76 of 132 ▸", keys_not_sent=True)
    assert "cols 1-76 of 132 ▸" in text
    assert "your keys were not sent" in text
    assert "cols" not in _text(state) and "not sent" not in _text(state)
    # The note outranks the range; backfill now lets both fit after other words leave.
    squeezed = _text(state, 140, range_label="cols 1-76 of 132 ▸", keys_not_sent=True)
    assert "your keys were not sent" in squeezed and "cols 1-76 of 132 ▸" in squeezed


def test_keys_arrow_replaces_the_pill_whenever_the_keys_go_elsewhere() -> None:
    """D14: while a dialog, the Menu or the leader has the keys, the row says where they go and shows that
    holder's own hints, not the session's. With `status.keys_indicator` off the pill stays."""
    state = state_of(me=(ME, ME_USER), owner=ME_USER, holder=(ME, ME_USER), clients=THREE)
    target = KeysTarget("who's here", (Hint("↑↓", "choose"), Hint("t", "Take it"), Hint("Esc", "close")))
    text = _text(state, target=target)
    assert text.startswith("keys → who's here")
    assert "you type" not in text
    assert text.rstrip().endswith("↑↓ choose   t Take it   Esc close")
    assert "‹ you type ›" in _text(state, target=target, keys_indicator=False)


def test_a_session_that_is_not_attached_yet_has_no_pill() -> None:
    """Before `attached` nobody knows who types, and a pill would be a guess. The row says it is
    attaching and still offers the way out, without the attached-session global hints."""
    text = _text(None, attaching=True)
    assert text.startswith("◐ attaching · rtr-core-01")
    assert "‹" not in text
    assert "Ctrl+] detach" in text
    assert "F1 Menu" not in text and "? keys" not in text


# -- the hints: key first, dropping by priority, the Menu last --


def test_hints_are_key_first_and_end_with_the_menu_and_the_fleet() -> None:
    """D11, D43: `Ctrl+] detach` reads key then label, and the row ends `F1 Menu   ▦ Targets ^\\ f`, the
    two universal entries, in that order."""
    state = state_of(me=(ME, ME_USER), owner=ME_USER, holder=(ME, ME_USER), clients=THREE)
    text = _text(state, 200)
    assert text.rstrip().endswith(
        "Ctrl+] detach   ^\\ w Who's here   ^\\ r Size   ^\\ [ Scroll   ^\\ x End…   ^\\ ? keys   F1 Menu   ▦ Targets ^\\ f")
    assert len(text) == 200


def test_a_hint_for_an_action_that_is_not_available_is_not_shown() -> None:
    """D11: the row lists the enabled actions. Who's here and Size have nothing to show before the attach."""
    assert _hints(None, 200) == ["detach", "fleet"]


def _drop_order(state, wide: bool, **overrides) -> list[str]:
    """The order in which hints leave the row as it narrows, within one chrome: from 200 down to 80
    columns (normal), or from 79 down (compact, whose pill is shorter, so the two sweeps are separate)."""
    widths = range(200, 79, -1) if wide else range(79, 30, -1)
    present = set(_hints(state, widths[0], **overrides))
    dropped: list[str] = []
    for width in widths:
        now = set(_hints(state, width, **overrides))
        assert now <= present, f"a hint came back at {width} columns"
        dropped += sorted(present - now)
        present = now
    return dropped


def test_ordinary_hints_drop_by_priority_while_scroll_stays() -> None:
    """D43, `status.hint_priority`: as the window narrows the hints leave in the knob's reverse order
    (lowest priority first), one at a time and never back. Amendment 3 protects Scroll and Take back
    regardless of the configured ordinary-hint order."""
    state = state_of(me=(ME, ME_USER), owner=ME_USER, holder=(ME, ME_USER), clients=THREE)
    in_order = [name for name in reversed(PRIORITY) if name not in {"take_back", "scroll", "menu", "keys", "detach"}]
    normal, compact = _drop_order(state, True), _drop_order(state, False)
    assert normal == ["size", "end", "who", "fleet"], "all seven fit at 200; Targets and the Menu outlast these; Detach never goes"
    assert compact == ["scroll", "keys", "detach"], "Targets is gone by 79; the protected hints leave Scroll, keys, Detach"
    for dropped in (normal,):
        assert dropped == sorted(dropped, key=in_order.index), "a hint left before a lower-priority one"
    for width in (65, 120, 200):
        row = _text(state, width)
        assert len(row) == width
        assert "F1 Menu" in row, f"the Menu is gone at {width}"


def test_a_different_priority_drops_a_different_hint_first() -> None:
    """`status.hint_priority` is a knob the operator owns: reversing it must reverse what drops first, or
    the knob is read nowhere (DT19)."""
    state = state_of(me=(ME, ME_USER), owner=ME_USER, holder=(ME, ME_USER), clients=THREE)
    reversed_priority = ["menu", "fleet", "scroll", "size", "end", "detach", "who"]
    assert _drop_order(state, True, hint_priority=reversed_priority) == ["who", "end", "size", "fleet"]
    assert _drop_order(state, False, hint_priority=reversed_priority) == ["scroll", "keys", "detach"]


def test_the_phone_row_is_compact_and_carries_the_pan_range_and_scroll() -> None:
    """Design T2: at 65 columns the pill loses its inner spaces and a live session says nothing about
    being live; what is left is the pill and the protected hints (Detach, Scroll, keys, Menu): the session name and
    REC give way to them (the frame's title carries both)."""
    state = state_of(me=(ME, ME_USER), owner=ME_USER, holder=(ME, ME_USER), clients=THREE)
    row = _text(state, 65, range_label="cols 1-61 of 116 ▸")
    assert row.startswith("‹you type›")
    assert "Ctrl+] detach" in row and "^\\ [ Scroll" in row
    assert "● live" not in row
    assert "cols 1-61 of 116 ▸" not in row
    assert row.endswith("F1 Menu") and len(row) == 65


def test_the_pan_range_stays_on_a_phone_row_while_there_is_room_for_it() -> None:
    """Mockup T2/F12: the range (`cols a-b of N ▸`) is how an operator on 65 columns knows the screen is wider than their
    window. After the owner took the keyboard the row holds a note on whom it was taken from; that note leaves first,
    so the range is not lost to it while the row still has room. Where the row is wide enough, both are there."""
    state = state_of(me=(ME, ME_USER), owner=ME_USER, holder=(PEER, PEER_USER), clients=THREE)
    state.apply_frame(token_frame((ME, ME_USER), "takeover"))
    row = _text(state, 65, range_label="cols 1-61 of 116 ▸")
    assert "cols 1-61 of 116 ▸" not in row, row
    assert "you took the keyboard" not in row
    assert row.endswith("F1 Menu") and len(row) == 65
    roomy = _text(state, 200, range_label="cols 1-61 of 116 ▸")
    assert "you took the keyboard from fixture-peer" in roomy and "cols 1-61 of 116 ▸" in roomy


def test_when_scroll_leaves_no_room_the_name_goes_whole() -> None:
    """Amendment 3: Scroll outlasts ordinary hints and a name whose five-cell minimum cannot fit."""
    state = state_of(me=(ME, ME_USER), owner=ME_USER, holder=(ME, ME_USER), clients=THREE)
    row = _text(state, 36, session="a-very-long-session-name-indeed")
    assert row.endswith("F1 Menu") and len(row) == 36
    assert "a-ver" not in row and "● REC" not in row
    assert row.startswith("‹you type›")


# -- the real widget: clicks, position, the pan range --


def _text_of(screen) -> str:
    return screen.status.text


def test_a_click_on_the_pill_opens_whos_here_and_a_click_on_a_hint_runs_its_action(
        serve, wait_until) -> None:
    """D11, D12, plan R5: every hint and the pill take a single click on Textual 8.2.8, from a pilot, no
    key. The pill opens Who's here; Size opens its dialog; Detach leaves for the sessions list."""

    async def _check() -> None:
        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(200, 30)) as pilot:
            session_id = create_owner_session(app, _serve.TARGET, 80, 24)
            screen = await attached(pilot, app, session_id, wait_until)
            await wait_until(pilot, lambda: "detach" in _text_of(screen), "the status row to fill")
            row = screen.status
            assert set(row.actions()) == {"who", "detach", "size", "scroll", "end", "keys", "menu", "fleet"}

            assert "you type" in str(screen.query_one("#canvases").border_title)
            await pilot.click("#canvases", offset=(6, 0))  # the frame's title took the pill's place as the control
            await wait_until(pilot, lambda: isinstance(app.screen, WhosHereScreen),
                             "Who's here to open from the frame's title")
            app.screen.dismiss(None)
            await wait_until(pilot, lambda: app.screen is screen and "keys →" not in _text_of(screen),
                             "the dialog to close and the row to take its hints back")

            await pilot.click(StatusRow, offset=(row.hit_x("who") + 1, 0))
            await wait_until(pilot, lambda: isinstance(app.screen, WhosHereScreen),
                             "Who's here to open from its hint")
            app.screen.dismiss(None)
            await wait_until(pilot, lambda: app.screen is screen and "keys →" not in _text_of(screen),
                             "the dialog to close and the row to take its hints back")

            await pilot.click(StatusRow, offset=(row.hit_x("size") + 1, 0))
            await wait_until(pilot, lambda: isinstance(app.screen, SizeDialog), "Size to open")
            app.screen.dismiss(None)
            await wait_until(pilot, lambda: app.screen is screen and "keys →" not in _text_of(screen),
                             "the dialog to close and the row to take its hints back")

            await pilot.click(StatusRow, offset=(row.hit_x("end") + 1, 0))
            await wait_until(pilot, lambda: isinstance(app.screen, ConfirmEndScreen), "End… to ask first")
            app.screen.dismiss(None)
            await wait_until(pilot, lambda: app.screen is screen and "keys →" not in _text_of(screen),
                             "the dialog to close and the row to take its hints back")

            await pilot.click(StatusRow, offset=(row.hit_x("detach") + 1, 0))
            await wait_until(pilot, lambda: not screen.slots and screen.sidebar_open,
                             "Detach to leave the session and open the sidebar")

    asyncio.run(_check())


def test_the_status_row_sits_where_status_position_says(serve, monkeypatch, wait_until) -> None:
    """`status.position`: bottom is the default (design §2.6), top moves the row above the canvas. The
    canvas gives up exactly one row either way (D43: one row)."""
    for position in ("bottom", "top"):
        monkeypatch.setenv("TSB_TUI_STATUS_POSITION", position)

        async def _check(position=position) -> None:
            _serve_app, url = serve()
            app = TsbTuiApp(url)
            async with app.run_test(size=(100, 20)) as pilot:
                session_id = create_owner_session(app, _serve.TARGET, 80, 24)
                screen = await attached(pilot, app, session_id, wait_until)
                row, canvas = screen.status, screen.canvas
                assert row.region.height == 1 and canvas.region.height == 17  # less the status row and the frame's two border rows
                if position == "top":
                    assert row.region.y == 0 and canvas.region.y == 2  # under the status row and the frame's top border
                else:
                    assert row.region.y == 19 and canvas.region.y == 1  # under the frame's top border

        asyncio.run(_check())


def test_status_show_off_removes_the_row_and_the_canvas_takes_its_line(
        serve, monkeypatch, wait_until) -> None:
    """`status.show`: off, there is no row, the canvas keeps the whole window, and the size a request
    asks for is the window minus the rail only. The leader still opens the Menu."""
    monkeypatch.setenv("TSB_TUI_STATUS_SHOW", "false")

    async def _check() -> None:
        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(100, 20)) as pilot:
            session_id = create_owner_session(app, _serve.TARGET, 80, 24)
            screen = await attached(pilot, app, session_id, wait_until)
            assert screen.status is None
            assert screen.canvas.region.height == 18  # less the frame's two border rows
            assert screen.fit_size() == (100 - 12 - 4, 20 - 2)  # the rail, the frame and its padding

    asyncio.run(_check())


def test_the_pan_range_shows_in_the_row_and_follows_a_pan(serve, wait_until) -> None:
    """D4: an 80-column window over a 132-column session shows 76 columns, the rail having four, says which
    columns it shows, and the row updates when the window moves, so the operator always knows what part of
    the screen they see."""

    async def _check() -> None:
        serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(100, 24)) as pilot:
            session_id = create_owner_session(app, _serve.TARGET, 132, 40)
            record_output(serve_app, session_id, b"\x1b[2J\x1b[1;1Hhello")
            screen = await attached(pilot, app, session_id, wait_until)
            await wait_until(pilot, lambda: "cols 1-84 of 132 ▸" in _text_of(screen),
                             "the status row to show the range")
            screen.canvas.pan_to(36, 0)
            await wait_until(pilot, lambda: "cols 37-120 of 132 ▸" in _text_of(screen),
                             "the status row to follow the pan")

    asyncio.run(_check())


def test_the_row_says_your_keys_were_not_sent_after_the_guard_holds_a_key_back(
        serve, wait_until) -> None:
    """DT4 (a): the guard drops a viewer's typing and the viewer must be told, in the row, why nothing
    happened - and told no more once the keyboard moves (the note describes a state, not an event)."""

    async def _check() -> None:
        _serve_app, url = serve(InputRecordingApp())
        session_id = make_session(url)
        with other_client(url, _serve.USER, session_id):
            app = TsbTuiApp(url)
            async with app.run_test(size=(120, 24)) as pilot:
                app.client.login(_serve.VIEWER, _serve.PASSWORD)
                screen = await attached(pilot, app, session_id, wait_until)
                assert "not sent" not in _text_of(screen)

                await pilot.press("x")
                await wait_until(pilot, lambda: "your keys were not sent" in _text_of(screen),
                                 "the status row to say so")
                assert " types" in str(screen.query_one("#canvases").border_title)  # who types is the frame's title

                screen.post_message(events.Paste("p"))  # paste goes through the same guard
                await wait_until(pilot, lambda: screen.suppressed_inputs == 2, "paste to be held back")

    asyncio.run(_check())


@pytest.mark.parametrize("width", [120, 200])
def test_the_menu_and_fleet_entries_are_on_the_row_and_clickable_at_wide_widths(
        serve, wait_until, width) -> None:
    """Design §3.4 test 5: `≡ Menu` and `▦ Fleet` are in the status row and clickable at 65, 120 and 200
    columns. (The rail's `≡` and `▦▸` are phase 7's.) At 65 the Fleet may have dropped for room; the
    Menu may not."""

    async def _check() -> None:
        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(width, 24)) as pilot:
            session_id = create_owner_session(app, _serve.TARGET, 80, 24)
            screen = await attached(pilot, app, session_id, wait_until)
            await wait_until(pilot, lambda: "Menu" in _text_of(screen), "the row to fill")
            actions = screen.status.actions()
            assert "menu" in actions
            if width >= 120:
                assert "fleet" in actions

            await pilot.click(StatusRow, offset=(screen.status.hit_x("menu") + 1, 0))
            await wait_until(pilot, lambda: isinstance(app.screen, CommandPalette),
                             "the Menu to open from a click")

    asyncio.run(_check())


def test_the_packaged_priority_is_the_one_these_tests_use() -> None:
    from pathlib import Path

    from tsb_tui import config

    cfg = config.load(config_file=Path("/nonexistent"), environ={}, overrides={"size.auto_request": "true"})
    assert list(cfg["status.hint_priority"]) == PRIORITY


def test_at_120_columns_the_answer_and_take_back_hints_come_ahead_of_detach_end_and_fleet_as_f12_draws_them() -> None:
    """Mockup F12, rows "view only, you own it" and "asks you". A state's own hint is the one click that fixes it, so
    at 120 columns it keeps its place and the general hints give way: with a question waiting the row offers Answer,
    Who's here and the Menu and not End or Targets (Detach, whose key leaves a session, never drops); while another
    client holds the keyboard of a session the person owns it offers Take back and the Menu. (The packaged `status.hint_priority` is the orchestrator's DEFAULT for
    the operator's veto; the mockup wins over the earlier default, which dropped these two first.)"""

    asking = state_of(me=(ME, ME_USER), owner=ME_USER, holder=(ME, ME_USER), clients=THREE)
    asking.apply_frame(validated_frame({"t": "quiet_prompt", "v": 1, "prompt_id": "q" * 32,
                                        "code": "quiet_prompt.kill", "text": "Kill the session?"}))
    hints = _hints(asking, 120)
    assert hints[0] == "answer" and {"scroll", "menu"} <= set(hints), hints
    assert not {"end"} & set(hints), f"general hints kept ahead of Answer at 120: {hints}"
    narrower = _hints(asking, 100)  # where the row must choose: Answer outlives End; Detach never goes
    assert narrower == ["detach", "scroll", "keys", "menu"], narrower
    assert "^\\ y Answer: kill the session?" in _text(asking, 120)

    owned = state_of(me=(ME, ME_USER), owner=ME_USER, holder=(PEER, PEER_USER), clients=THREE)
    hints = _hints(owned, 120)
    assert hints == ["take_back", "detach", "scroll", "keys", "menu"], hints
    assert not {"end"} & set(hints), hints
    assert "^\\ t Take back" in _text(owned, 120)


# -- the replay view's row (the replay design, revision 2, P4; the designer's note D1) --


REPLAY_HINTS = (Hint("Space", "Pause", "replay:replay_play"), Hint("←→", "5 s", "replay:replay_forward"),
                Hint("< >", "Speed", "replay:replay_faster"), Hint("g", "Go to…", "replay:replay_goto"),
                Hint("Esc", "Back", "replay:replay_close"))
REPLAY_NOTE = "fixture target · s.fixtur · fixture-user · 18 Dec 00:00 · killed (owner)"


def test_the_replay_row_ends_with_the_menu_hint_at_both_sizes():
    """P4: the replay row's hints end with the Menu hint, which goes last as the row narrows (D43). Its form is the
    TUI's protected one, `F1 Menu` (redesign P1, as every other row shows it)."""
    target = KeysTarget("replay", REPLAY_HINTS, REPLAY_NOTE)
    for width in (160, 80):
        assert _hints(None, width, target=target)[-1] == "menu", width
        assert _text(None, width, target=target).endswith("F1 Menu"), width
    compact = KeysTarget("replay", (Hint("Space", "Play", "replay:replay_play"), Hint("v", "Pan", "replay:replay_pan")),
                         "cols 1-72 of 80 ▸")
    assert _text(None, 80, target=compact).endswith("v Pan   F1 Menu")


def test_the_replay_rows_menu_hint_outlasts_every_other_hint():
    target = KeysTarget("replay", REPLAY_HINTS, REPLAY_NOTE)
    for width in (60, 40, 24):
        seen = _hints(None, width, target=target)
        assert seen and seen[-1] == "menu", (width, seen)
        assert len(_text(None, width, target=target)) == width


def test_the_replay_row_shows_no_session_hint_beside_the_menu():
    """A replay has no typist: the row takes the Menu hint from the session's hints, and nothing else of theirs."""
    target = KeysTarget("replay", REPLAY_HINTS, REPLAY_NOTE)
    attached = state_of(me=(ME, ME_USER), owner=ME_USER, holder=(ME, ME_USER), clients=THREE)
    assert set(_hints(attached, 160, target=target)) - {h.action for h in REPLAY_HINTS} == {"menu"}


FAILURE_HINTS = (Hint("Space", "Play", "replay:replay_play"), Hint("r", "Retry", "replay:replay_retry"),
                 Hint("←→", "5 s", "replay:replay_forward"), Hint("< >", "Speed", "replay:replay_faster"),
                 Hint("g", "Go to…", "replay:replay_goto"), Hint("Esc", "Back", "replay:replay_close"))


@pytest.mark.parametrize("width", [160, 120, 80, 65, 50])
def test_space_and_the_failures_way_on_stay_on_the_replay_row(width):
    """§6.1: Space always shows; ruling (a): the failure's action shows at every width. Less important hints go
    first."""
    target = KeysTarget("replay", FAILURE_HINTS, REPLAY_NOTE + " · cols 1-72 of 80 ▸")
    seen = _hints(None, width, target=target)
    assert {"replay:replay_play", "replay:replay_retry", "menu"} <= set(seen), (width, seen)
    assert len(_text(None, width, target=target)) == width


@pytest.mark.parametrize("width", [160, 80])
def test_the_replay_row_is_the_replays_even_when_the_session_behind_it_ended_or_reattaches(width):
    """The replay view in front takes the row: the session behind it, ended or reattaching, does not replace the
    replay's hints and its Menu hint with its own (`New session here`, `Esc stops`, which Esc would not do here)."""
    from tsb_tui.widgets.status_row import EndedStatus, ReattachStatus

    target = KeysTarget("replay", REPLAY_HINTS, REPLAY_NOTE)
    ended = EndedStatus("✕ ended · rtr-core-01 · killed", False, (Hint("n", "New session here", "new_session_here"),))
    for behind in ({"ended": ended}, {"reattach": ReattachStatus(2, 3.0, "the connection dropped")}):
        row = _text(None, width, target=target, **behind)
        assert row.endswith("F1 Menu") and "Space Pause" in row, (behind, row)
        assert "New session here" not in row and "stops" not in row and "reattaching" not in row, (behind, row)


PAN_HINTS = (Hint("←", "Left", "replay:pan_left"), Hint("→", "Right", "replay:pan_right"),
             Hint("↑", "Up", "replay:pan_up"), Hint("↓", "Down", "replay:pan_down"), Hint("Esc", "Done", "replay:pan_done"))
def _behind(kind: str) -> dict:
    from tsb_tui.widgets.status_row import EndedStatus, ReattachStatus

    if kind == "ended":
        return {"ended": EndedStatus("✕ ended · rtr-core-01 · killed", False,
                                     (Hint("n", "New session here", "new_session_here"),))}
    return {"reattach": ReattachStatus(2, 3.0, "the connection dropped")}


@pytest.mark.parametrize("behind", ["ended", "reattaching"])
def test_the_replays_pan_takes_the_row_and_keeps_the_moved_words_over_a_session_that_ended_or_reattaches(behind):
    """The 23:5x ruling on #243, (a): the replay's pan target carries the replay flag, so below the width its moved
    words stay on the status row over a session behind it that ended or is reattaching, as its `replay` target's do."""
    target = KeysTarget("pan", PAN_HINTS, "", indicator="input withheld", replay=True)
    row = _text(None, 40, target=target, **_behind(behind))
    assert row.startswith(("keys → pan · input withheld", "input withheld")), row
    assert "New session here" not in row and "reattaching" not in row and "stops" not in row, row


def test_the_live_pan_over_an_ended_session_still_shows_the_special_row():
    """A pin: the live terminal's pan target carries no replay flag, and the ended session's row is its, as today."""
    target = KeysTarget("pan", PAN_HINTS)
    row = _text(None, 80, target=target, **_behind("ended"))
    assert row.startswith("✕ ended · rtr-core-01 · killed") and "New session here" in row, row


@pytest.mark.parametrize("width", [24, 22, 20])
def test_on_a_very_narrow_stop_the_replays_words_go_before_esc_back_and_the_menu(width):
    """Ruling (a) of 12-24 15:45: a stop keeps Esc Back at every width, and the Menu goes last. Below 24 columns the
    row's words give way first: the row is exactly its width and both hints stay."""
    target = KeysTarget("replay", (Hint("Esc", "Back", "replay:replay_close"),), REPLAY_NOTE)
    row = _text(None, width, target=target)
    assert len(row) == width and row.endswith("Esc Back   F1 Menu"), (width, row)


@pytest.mark.parametrize("hints", [REPLAY_HINTS, FAILURE_HINTS], ids=["playing", "failure"])
def test_the_replay_rows_hints_drop_from_the_right(hints):
    """P4: the replay row's ordinary hints drop from the right as the row narrows, as the other rows' do: `g Go to…`
    leaves first, then `< > Speed`, then `←→ 5 s`. Space, `r Retry`, Esc Back and the Menu are not among them."""
    ordinary = ["replay:replay_forward", "replay:replay_faster", "replay:replay_goto"]
    target = KeysTarget("replay", hints, REPLAY_NOTE + " · cols 1-72 of 80 ▸")
    widths_seen = set()
    for width in range(60, 200):
        kept = [action for action in _hints(None, width, target=target) if action in ordinary]
        assert kept == ordinary[:len(kept)], (width, kept)
        widths_seen.add(len(kept))
    assert widths_seen == {0, 1, 2, 3}, widths_seen  # every step of the drop is reached



def test_the_rows_range_follows_the_cols_range_only_when_it_fits_whole():
    """§3.6: when the rows are panned too and there is room, `rows 19-40 of 40` follows the cols range. It takes only
    room the hints leave: it never pushes a hint off the row, and it shows whole or not at all (the designer's pick)."""
    hints = (Hint("Space", "Play", "replay:replay_play"), Hint("v", "Pan", "replay:replay_pan"))
    with_rows = KeysTarget("replay", hints, "cols 1-72 of 80 ▸", note_if_room="rows 5-24 of 24")
    without = KeysTarget("replay", hints, "cols 1-72 of 80 ▸")
    assert "cols 1-72 of 80 ▸ · rows 5-24 of 24" in _text(None, 90, target=with_rows)
    assert "rows" not in _text(None, 80, target=with_rows)  # 81 cells with the gap before the hints: no room
    for width in range(30, 161):
        row = _text(None, width, target=with_rows)
        assert len(row) == width, (width, row)
        assert _hints(None, width, target=with_rows) == _hints(None, width, target=without), width
        assert "rows 5-24 of 24" in row or "rows" not in row, (width, row)


def test_a_login_status_keeps_the_replays_moved_words_and_gives_way_first():
    """The 12-29 07:01 ruling 3 on #243: the moved words are a protected piece beside a login status too; the login
    text goes before them and gives way first, whole."""
    from tsb_tui.widgets.status_row import INDICATOR

    target = KeysTarget("replay", REPLAY_HINTS, REPLAY_NOTE, indicator="input withheld", replay=True)
    for width in (80, 40):
        pieces = build_pieces(_inputs(None, target=target, login_status="◐ logging in to rtr-core-01"), width)
        assert [p.text for p in pieces if p.role == INDICATOR] == ["input withheld"], (width, pieces)
    wide = _text(None, 80, target=target, login_status="◐ logging in to rtr-core-01")
    assert wide.startswith("◐ logging in to rtr-core-01 · input withheld"), wide


def test_an_input_notice_keeps_the_replays_moved_words_after_it():
    """The 12-29 07:01 ruling 4 on #243: the notice, then ` · `, then the moved words; the notice gives way first."""
    from tsb_tui.widgets.status_row import INDICATOR, ReattachStatus

    target = KeysTarget("replay", REPLAY_HINTS, REPLAY_NOTE, indicator="input withheld", replay=True)
    notice = "2 keys not sent while reattaching"
    for width in (120, 40):
        pieces = build_pieces(_inputs(None, target=target, input_notice=notice,
                                      reattach=ReattachStatus(2, 3.0, "the connection dropped")), width)
        assert [p.text for p in pieces if p.role == INDICATOR] == ["input withheld"], (width, pieces)
    wide = _text(None, 120, target=target, input_notice=notice, reattach=ReattachStatus(2, 3.0, "the connection dropped"))
    assert wide.startswith(f"{notice} · input withheld"), wide


@pytest.mark.parametrize("width, moved", ((120, ""), (40, "input withheld")))
def test_an_input_notice_behind_a_foreground_replay_keeps_the_replays_hints(width, moved):
    """CodeRabbit round 4 on #243, ruled (12-29 08:00): an input notice does not hand a foreground replay's row to the
    reattaching session behind it. The replay's hints stay (its Menu, and Esc Back where the row has room for it), the
    session's `Esc stops` is not there, and the notice and the moved words stand as ruling 4 composes them: the notice,
    ` · `, the words, the notice giving way first."""
    from tsb_tui.widgets.status_row import INDICATOR, ReattachStatus

    target = KeysTarget("replay", REPLAY_HINTS, REPLAY_NOTE, indicator=moved, replay=True)
    notice = "2 keys not sent while reattaching"
    pieces = build_pieces(_inputs(None, target=target, input_notice=notice,
                                  reattach=ReattachStatus(2, 3.0, "the connection dropped")), width)
    text = "".join(p.text for p in pieces)
    assert len(text) == width, text
    assert "stops" not in text and text.endswith("F1 Menu"), text
    if moved:
        assert [p.text for p in pieces if p.role == INDICATOR] == [moved], text
    else:
        assert text.startswith(notice) and "Esc Back" in text, text


# -- tsb-tui #247 (ruled 12-29 13:3x): on the replay row the Menu hint keeps a 2-cell gap from the withheld-input
# words or gives way; the words never go. Where the by-TSB words cannot be whole, the row shows `input withheld`. --

def _replay_row(words: str, width: int) -> list:
    target = KeysTarget("replay", REPLAY_HINTS, REPLAY_NOTE, indicator=words, indicator_action="replay:replay_input",
                        first_to_leave="replay_close", replay=True)
    return build_pieces(_inputs(None, target=target), width)


@pytest.mark.parametrize("words, menu_from", [("input withheld", 23), ("input withheld by TSB", 30)])
def test_the_replay_rows_menu_keeps_two_cells_from_the_words_or_gives_way(words, menu_from):
    """#247 test 1: from 14 to 40 columns (21 for the by-TSB words) the words lead the row, whole, once; `F1 Menu` is
    on the row only from the width where the words, two cells and the hint all fit; and the words are never followed
    by fewer than two spaces."""
    from tsb_tui.widgets.status_row import INDICATOR

    for width in range(14 if words == "input withheld" else 21, 41):
        pieces = _replay_row(words, width)
        row = "".join(p.text for p in pieces)
        assert len(row) == width, (width, row)
        assert [p.text for p in pieces if p.role == INDICATOR] == [words] and row.count(words) == 1, (width, row)
        assert row.startswith((words, f"keys → replay · {words}")), (width, row)
        assert ("F1 Menu" in row) == (width >= menu_from), (width, row)
        after = row[row.index(words) + len(words):]
        assert not after.strip() or after.startswith("  "), (width, row)


def test_where_the_by_tsb_words_cannot_be_whole_the_row_shows_input_withheld():
    """#247 test 5 (the sub-pick): at 20 columns `input withheld by TSB` (21 cells) cannot be whole, so the row reads
    `input withheld`; from 21 columns up the by-TSB words are whole."""
    narrow = "".join(p.text for p in _replay_row("input withheld by TSB", 20))
    assert narrow.startswith("input withheld") and "by TSB" not in narrow and len(narrow) == 20, narrow
    for width in range(21, 41):
        row = "".join(p.text for p in _replay_row("input withheld by TSB", width))
        assert "input withheld by TSB" in row, (width, row)


@pytest.mark.parametrize("name", ("targets", "rail"))
def test_the_targets_and_rail_rows_menu_keeps_two_cells_from_the_moved_words(name):
    """#248 (ruling 2): the targets and rail rows carry the replay's moved withheld-input words, with the Menu
    protected. From 14 to 40 columns the words lead the row, whole and once; `F1 Menu` is on the row only from 23
    columns, where the words, two cells and the hint all fit; and the words are never followed by fewer than two
    spaces."""
    from tsb_tui.widgets.status_row import INDICATOR

    hints = (Hint("⏎", "Open", "sidebar:pick"), Hint("/", "Filter", "sidebar:filter"), Hint("Esc", "Back", "sidebar:back"))
    target = KeysTarget(name, hints, "", indicator="input withheld", indicator_action="replay:replay_input",
                        replay=True)
    for width in range(14, 41):
        pieces = build_pieces(_inputs(None, target=target), width)
        row = "".join(p.text for p in pieces)
        assert len(row) == width, (width, row)
        assert [p.text for p in pieces if p.role == INDICATOR] == ["input withheld"], (width, row)
        assert row.count("input withheld") == 1, (width, row)
        assert ("F1 Menu" in row) == (width >= 23), (width, row)
        after = row[row.index("input withheld") + len("input withheld"):]
        assert not after.strip() or after.startswith("  "), (width, row)


@pytest.mark.parametrize("words", ("input withheld", "input withheld by TSB"))
def test_below_14_columns_the_moved_words_are_cut_at_the_rows_right_edge(words):
    """tsb-tui #251, ruled on #227's known limit: below 14 columns not even `input withheld` can be whole, so the row
    draws the words cut at its right edge to its width and nothing else: never wider than its width, no hint."""
    for width in range(1, 14):
        row = "".join(p.text for p in _replay_row(words, width))
        assert len(row) == width, (width, row)
        assert "input withheld".startswith(row), (width, row)


@pytest.mark.parametrize("name", ("targets", "rail", "replay"))
@pytest.mark.parametrize("words", ("input withheld", "input withheld by TSB"))
def test_below_14_columns_a_row_with_an_input_notice_draws_only_the_cut_words(name, words):
    """tsb-tui #251, Codex's finding on 99e0307: an input notice turns the row's protection off, and the row's `Esc`
    hint is never an ordinary one to drop, so below 14 columns the hint stayed beside the cut words, wider than the
    width. The below-14 rule comes before any hint is fitted: the row is the words cut to its width and nothing else,
    the notice and every hint gone."""
    from tsb_tui.widgets.status_row import ReattachStatus

    hints = (Hint("⏎", "Open", "sidebar:pick"), Hint("Esc", "Back", "sidebar:back"))
    target = KeysTarget(name, hints, "", indicator=words, indicator_action="replay:replay_input", replay=True)
    for width in range(1, 14):
        pieces = build_pieces(_inputs(None, target=target, input_notice="2 keys not sent while reattaching",
                                      reattach=ReattachStatus(2, 3.0, "the connection dropped")), width)
        row = "".join(p.text for p in pieces)
        assert len(row) == width, (width, row)
        assert "input withheld".startswith(row), (width, row)
        assert not [p for p in pieces if p.role in ("hint", "hint_key")], (width, pieces)


def _every_row_kind():
    """Every kind of status row with its states (tsb-tui #251's last rule): the session rows by who types, with and
    without a notice, attaching, reattaching or ended; and the target rows (replay, targets, rail, a dialog with an Esc
    hint), each with and without the moved withheld-input words and an input notice."""
    from tsb_tui.widgets.status_row import EndedStatus, ReattachStatus

    ended = EndedStatus("✕ ended · rtr-core-01 · killed", False, (Hint("n", "New session here", "new_session_here"),))
    reattach = ReattachStatus(2, 3.0, "the connection dropped")
    notice = "2 keys not sent while reattaching"
    holders = {"you type": (ME, ME_USER), "they type": (PEER, PEER_USER), "nobody types": None}
    for who, holder in holders.items():
        state = state_of(me=(ME, ME_USER), owner=ME_USER, holder=holder, clients=THREE)
        for name, extra in (("plain", {}), ("notice", {"input_notice": notice, "reattach": reattach}),
                            ("reattach", {"reattach": reattach}), ("ended", {"ended": ended})):
            for keys_only in (False, True):
                yield f"session/{who}/{name}/keys_only={keys_only}", _inputs(state, **extra), keys_only
    yield "session/attaching", _inputs(None, attaching=True), False
    yield "session/none", _inputs(None), False
    sidebar = (Hint("⏎", "Open", "sidebar:pick"), Hint("/", "Filter", "sidebar:filter"), Hint("Esc", "Back", "sidebar:back"))
    targets = {
        "replay": lambda words: KeysTarget("replay", REPLAY_HINTS, REPLAY_NOTE, indicator=words,
                                           indicator_action="replay:replay_input", first_to_leave="replay_close",
                                           replay=True),
        "targets": lambda words: KeysTarget("targets", sidebar, "", indicator=words, replay=bool(words)),
        "rail": lambda words: KeysTarget("rail", sidebar, "", indicator=words, replay=bool(words)),
        "dialog": lambda words: KeysTarget("who's here", (Hint("↑↓", "choose"), Hint("t", "Take it"),
                                                          Hint("Esc", "close")), indicator=words),
    }
    for kind, make in targets.items():
        for words in ("", "input withheld", "input withheld by TSB"):
            for name, extra in (("plain", {}), ("notice", {"input_notice": notice, "reattach": reattach})):
                yield f"{kind}/{words or 'no words'}/{name}", _inputs(None, target=make(words), **extra), False


def test_no_status_row_is_ever_wider_than_its_width():
    """tsb-tui #251, Codex's full review of 82d2b00, ruled on #227's precedent: after fitting, a row still wider than its
    width is cut at its right edge to the width, whatever row it is and whatever survived (at width 1 the pill, or an
    Esc hint no rule drops, stayed whole). Fitting is unchanged, so a row that fits is not touched."""
    from rich.cells import cell_len

    for kind, inputs, keys_only in _every_row_kind():
        for width in range(1, 31):
            row = "".join(p.text for p in build_pieces(inputs, width, keys_only=keys_only))
            assert cell_len(row) <= width, (kind, width, row)


def test_no_status_row_is_cut_at_80_columns_or_more(monkeypatch):
    """tsb-tui #251, the 16:05 ruling (A): the last cut applies only below the TUI's 80-column minimum, the #227
    precedent's own words. At 80 columns and more every row is what fitting made it, the drawn ones and the pill row
    alike (its 91 cells at 80-90 are tsb-tui #253's, not this rule's), so the ruled drop order holds there."""
    from tsb_tui.widgets import status_row

    def build(cut: bool, inputs, width: int, keys_only: bool) -> list:
        if not cut:
            monkeypatch.setattr(status_row, "_cut_at_the_right_edge", lambda pieces, width: pieces)
        try:
            return status_row.build_pieces(inputs, width, keys_only=keys_only)
        finally:
            monkeypatch.undo()

    owner = state_of(me=(ME, ME_USER), owner=ME_USER, holder=(PEER, PEER_USER), clients=THREE)
    rows = [*_every_row_kind(), ("session/they type/owner/pill", _inputs(owner, leader="Ctrl+\\"), False)]
    for kind, inputs, keys_only in rows:
        for width in range(80, 121):
            assert build(True, inputs, width, keys_only) == build(False, inputs, width, keys_only), (kind, width)


# tsb-tui #258: input refused recording_unavailable has two causes (ws-frames input_refused): a recording hold, which
# loses every attach's data path (terminal-output-accounting §5.3), or a failed input-seq reservation write.
HELD = ("your keys were not sent: TSB could not save the recording, so it holds this session until TSB's core starts "
        "again")
HELD_FORMS = (HELD, "input refused · held until TSB's core restarts", "input refused · held", "input refused")
NOT_RECORDED = "your keys were not sent: TSB could not record them"
NOT_RECORDED_FORMS = (NOT_RECORDED, "input refused")
RESTORING_NOTE = "◐ restoring the data path · input refused for now"


def _data_path(state, path: str, second: int = 0) -> None:
    state.apply_frame({"t": "data_path", "v": 1, "session_id": state.session_id, "state": path,
                       "at": f"2026-12-31T00:00:0{second}Z"})


def _refused(reason: str, data_path: str | None = None):
    state = state_of(me=(ME, ME_USER), owner=ME_USER, holder=(ME, ME_USER), clients=THREE)
    if data_path is not None:
        _data_path(state, data_path)
    state.apply_frame({"t": "input_refused", "v": 1, "reason": reason})
    return state


def test_recording_unavailable_while_the_data_path_is_lost_says_the_session_is_held():
    assert HELD in _text(_refused("recording_unavailable", "lost"), width=400)


def test_recording_unavailable_with_the_data_path_up_says_the_keys_could_not_be_recorded():
    text = _text(_refused("recording_unavailable"), width=400)
    assert NOT_RECORDED in text and "holds this session" not in text


def test_the_hold_line_follows_a_data_path_lost_after_the_refusal():
    state = _refused("recording_unavailable")
    assert NOT_RECORDED in _text(state, width=400)
    _data_path(state, "lost", 1)
    text = _text(state, width=400)
    assert HELD in text and NOT_RECORDED not in text, "the hold's line once the data path is lost"


def test_a_restore_clears_the_hold_and_a_later_refusal_reads_the_reservation_line():
    # A restore ends every refusal (the model's rule, this reason too); one that comes after it has the data path up.
    state = _refused("recording_unavailable", "lost")
    _data_path(state, "restored", 1)
    text = _text(state, width=400)
    assert HELD not in text and NOT_RECORDED not in text, "the hold line once the data path is restored"
    state.apply_frame({"t": "input_refused", "v": 1, "reason": "recording_unavailable"})
    text = _text(state, width=400)
    assert NOT_RECORDED in text and HELD not in text, "a refusal after the restore reads the reservation line"


def test_the_restoring_note_is_hidden_while_the_hold_line_shows():
    # Nothing is restored before TSB's core starts again, so "restoring the data path" would be false beside the hold.
    text = _text(_refused("recording_unavailable", "lost"), width=400)
    assert HELD in text and "restoring" not in text and "◐" not in text
    lost = state_of(me=(ME, ME_USER), owner=ME_USER, holder=(ME, ME_USER), clients=THREE)
    _data_path(lost, "lost")
    assert RESTORING_NOTE in _text(lost, width=400), "the data path lost with no such refusal: the note as today"
    assert RESTORING_NOTE in _text(_refused("not_typist", "lost"), width=400), "another refusal keeps the note"


@pytest.mark.parametrize(("data_path", "forms"), [("lost", HELD_FORMS), (None, NOT_RECORDED_FORMS)])
def test_a_recording_unavailable_row_never_overflows_and_shows_only_a_ruled_form(data_path, forms):
    """The row's survival order decides whether the refusal fits beside the protected hints and REC; wherever it
    shows, it is one of its ruled wordings, whole."""
    from rich.cells import cell_len

    state = _refused("recording_unavailable", data_path)
    shown = 0
    for width in range(20, 121):
        pieces = build_pieces(_inputs(state), width)
        text = "".join(p.text for p in pieces)
        assert sum(cell_len(p.text) for p in pieces) <= width, (width, text)
        if "refused" in text or "not sent" in text:
            shown += 1
            assert any(p.text in forms for p in pieces), (width, text)
            assert "restoring" not in text, (width, text)
    assert shown, "the refusal never showed between 20 and 120 columns"


# Where each wording takes over, in this row (you type, the session name, REC, the protected hints): at each form's
# narrowest width it is the one shown, and one column less the next shorter one is, so each is the longest that fits.
HOLD_STEPS = [(400, HELD), (185, HELD), (184, HELD_FORMS[1]), (118, HELD_FORMS[1]), (117, HELD_FORMS[2]),
              (92, HELD_FORMS[2]), (91, HELD_FORMS[3]), (85, HELD_FORMS[3]), (84, None)]
RESERVATION_STEPS = [(400, NOT_RECORDED), (122, NOT_RECORDED), (121, NOT_RECORDED_FORMS[1]),
                     (85, NOT_RECORDED_FORMS[1]), (84, None)]


@pytest.mark.parametrize(("data_path", "forms", "steps"),
                         [("lost", HELD_FORMS, HOLD_STEPS), (None, NOT_RECORDED_FORMS, RESERVATION_STEPS)])
def test_each_recording_unavailable_form_is_chosen_where_it_is_the_longest_that_fits(data_path, forms, steps):
    state = _refused("recording_unavailable", data_path)
    for width, expected in steps:
        pieces = build_pieces(_inputs(state), width)
        shown = next((p.text for p in pieces if p.text in forms), None)
        assert shown == expected, (width, "".join(p.text for p in pieces))


def test_an_unknown_refusal_reason_still_reads_input_was_refused():
    assert "input was refused" in _text(_refused("from_the_future"), width=400)
