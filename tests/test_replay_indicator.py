"""The replay's withheld-input words below the width where the transport row holds them whole (tsb-tui #228, option
(c), the designer's verdict and the 12-28 rulings): they move to the status row, after `keys → replay ·`, in the muted
role, never cut; the transport row is laid out again without them. And the ruled LOWs of the same pass: `Esc Back`
whenever it fits, the rows range when only the rows pan, and a blank cell between a Go to… well and its note.

The view plays the replay states gallery's `fixture-states` recording (an 80x24 screen, input withheld), held just past
its gap."""

from __future__ import annotations

import asyncio

import pytest
from test_replay_states_gallery import (
    FAILS_FROM,
    FRAMES,
    PAST_THE_GAP,
    app_for,
    hold_at,
    open_states,
    serve_states,
)
from textual.widgets import Input

from tsb_tui.screens.replay_view import GoToDialog, InputConsentDialog
from tsb_tui.widgets.status_row import INDICATOR

WITHHELD = "input withheld"


async def held(app, pilot, wait_until, *, paused: bool = False):
    screen, view = await open_states(app, pilot, wait_until, play=True)
    await wait_until(pilot, lambda: view.player.position == PAST_THE_GAP and view.player.playing,
                     "playing, held past the gap")
    if paused:
        await pilot.press("space")
        await wait_until(pilot, lambda: not view.player.playing, "paused")
    await settled(pilot)
    return screen, view


async def settled(pilot) -> None:
    for _ in range(4):
        await pilot.pause()


def rows(screen, view) -> tuple[str, str, int]:
    return view.transport.text, screen.status.text, view.transport.size.width


@pytest.mark.parametrize("paused", (False, True), ids=("playing", "paused"))
@pytest.mark.parametrize("width", (40, 46, 47, 48))
def test_the_withheld_words_are_whole_in_exactly_one_row(serve, wait_until, monkeypatch, width, paused):
    """Either `input withheld` is whole in the transport row and the row is at most the cells it is drawn in, or it is
    absent there and whole in the status row; the transport row never ends in `input`. With today's frame the row is
    drawn in 8 cells fewer than the window, so the words move below a 48-column window (a drawn row under 40)."""
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, (width, 24))
        async with app.run_test(size=(width, 24)) as pilot:
            screen, view = await held(app, pilot, wait_until, paused=paused)
            transport, status, drawn = rows(screen, view)
            assert not transport.rstrip().endswith("input"), transport
            assert (WITHHELD in transport) != (WITHHELD in status), (transport, status)
            if WITHHELD in transport:
                assert len(transport) <= drawn, (transport, drawn)
            assert (WITHHELD in status) == (width < 48), (width, transport, status)

    asyncio.run(check())


def test_a_press_of_space_never_moves_the_indicator(serve, wait_until, monkeypatch):
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, (47, 24))
        async with app.run_test(size=(47, 24)) as pilot:
            screen, view = await held(app, pilot, wait_until)
            # At 47 the words are on the status row while it plays: the test fails when nothing moves.
            assert WITHHELD in screen.status.text and WITHHELD not in view.transport.text
            await pilot.press("space")
            await wait_until(pilot, lambda: not view.player.playing, "paused")
            await settled(pilot)
            assert WITHHELD in screen.status.text and WITHHELD not in view.transport.text

    asyncio.run(check())


@pytest.mark.parametrize("width, expected", (
    (40, "input withheld     Space Pause   F1 Menu"),
    (46, "input withheld           Space Pause   F1 Menu"),
))
def test_below_the_width_the_status_row_starts_with_the_indicator(serve, wait_until, monkeypatch, width, expected):
    """No `keys →…` fragment: `keys → replay ·` gives way whole; Space Pause and F1 Menu stay."""
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, (width, 24))
        async with app.run_test(size=(width, 24)) as pilot:
            screen, view = await held(app, pilot, wait_until)
            assert screen.status.text == expected
            assert "keys →" not in screen.status.text
            assert view.transport.text.startswith(" ▶ ×1   ") and WITHHELD not in view.transport.text

    asyncio.run(check())


def test_an_open_sidebar_moves_the_indicator_on_a_window_that_holds_it(serve, wait_until, monkeypatch):
    """The move is measured in the cells the transport row is drawn in, never the window: at 70 columns the row holds
    the words with the sidebar closed, and an open sidebar narrows it below 40 cells, so they move to the status row,
    after `keys → replay ·`."""
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, (70, 24))
        async with app.run_test(size=(70, 24)) as pilot:
            screen, view = await held(app, pilot, wait_until)
            assert WITHHELD in view.transport.text and WITHHELD not in screen.status.text
            screen.open_sidebar(focus=False)
            await wait_until(pilot, lambda: view.transport.size.width < 40 and "keys → replay · input withheld"
                             in screen.status.text, "the sidebar open, the words on the status row")
            assert WITHHELD not in view.transport.text
            # The full form, its note (the cols range at 80 columns or less) cut with `…` while `keys → replay ·` stays:
            # the note gives way before the prefix, and the words never.
            status = screen.status.text
            assert status.startswith("keys → replay · input withheld · cols 1-") and "…" in status, status
            assert status.rstrip().endswith("Space Pause   F1 Menu"), status

    asyncio.run(check())


def test_above_80_columns_the_status_row_carries_the_words_the_transport_row_would_draw(serve, wait_until,
                                                                                         monkeypatch):
    """At 84 columns with the sidebar open the transport row is drawn in 36 cells, under the 51 that `input withheld ·
    2 frames` needs in its tightest form: the status row carries those words, the long form, not the short."""
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, (84, 24))
        async with app.run_test(size=(84, 24)) as pilot:
            screen, view = await held(app, pilot, wait_until)
            screen.open_sidebar(focus=False)
            await wait_until(pilot, lambda: "keys → replay · input withheld · 2 frames" in screen.status.text,
                             "the long form on the status row")
            assert WITHHELD not in view.transport.text

    asyncio.run(check())


@pytest.mark.parametrize("word, window, words", (
    ("withheld", 102, "input withheld · 2 frames"),
    ("withheld_by_tsb", 118, "input withheld by TSB for this recording"),
))
def test_above_80_columns_a_sidebar_narrowed_row_never_crops_the_words(serve, wait_until, monkeypatch, word, window,
                                                                       words):
    """Above 80 columns with the sidebar open the transport row is drawn in the cells between the 2-cell head's tightest
    width and the drawn head's: the words are whole in exactly one row, never cropped (the 23:50 ruling, A)."""
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, (window, 24))
        async with app.run_test(size=(window, 24)) as pilot:
            screen, view = await held(app, pilot, wait_until)
            if word == "withheld_by_tsb":
                monkeypatch.setattr(view.player, "input_word", lambda: "withheld_by_tsb")
            screen.open_sidebar(focus=False)
            await settled(pilot)
            view.changed()
            await settled(pilot)
            transport, status, drawn = rows(screen, view)
            assert len(transport) <= drawn, (drawn, transport)
            assert (words in transport) != (words in status), (drawn, transport, status)

    asyncio.run(check())


def test_a_dialog_owns_the_status_row_so_the_moved_words_wait_for_it_to_close(serve, wait_until, monkeypatch):
    """Ruling 3: below the width the words are on the status row; a dialog's keys take the row as everywhere (D14), so
    they are not shown while it is open, and they come back when it closes. The transport row never takes them."""
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, (40, 24))
        async with app.run_test(size=(40, 24)) as pilot:
            screen, view = await held(app, pilot, wait_until)
            assert screen.status.text.startswith(WITHHELD)
            await pilot.press("g")
            await wait_until(pilot, lambda: isinstance(app.screen, GoToDialog), "Go to…")
            await settled(pilot)
            assert WITHHELD not in screen.status.text and WITHHELD not in view.transport.text, screen.status.text
            await pilot.press("escape")
            await wait_until(pilot, lambda: not isinstance(app.screen, GoToDialog), "Go to… closed")
            await wait_until(pilot, lambda: screen.status.text.startswith(WITHHELD), "the words back")
            assert WITHHELD not in view.transport.text

    asyncio.run(check())


def test_the_moved_words_are_muted_and_click_to_input_only_with_the_permission(serve, wait_until, monkeypatch):
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, (40, 24))
        async with app.run_test(size=(40, 24)) as pilot:
            screen, view = await held(app, pilot, wait_until)
            status = screen.status
            pieces = [p for p in status._line if p.text == WITHHELD]
            assert len(pieces) == 1 and pieces[0].role == INDICATOR
            assert status._styles[INDICATOR] == status._styles["muted"] != status._styles["warn"]
            assert pieces[0].action == "replay:replay_input"
            await pilot.click(type(status), offset=(2, 0))
            await wait_until(pilot, lambda: isinstance(app.screen, InputConsentDialog), "the input dialog")
            await pilot.press("escape")
            await wait_until(pilot, lambda: not isinstance(app.screen, InputConsentDialog), "the dialog closed")
            view.permissions = frozenset()
            view.changed()
            await settled(pilot)
            pieces = [p for p in status._line if p.text == WITHHELD]
            assert len(pieces) == 1 and pieces[0].action is None
            await pilot.click(type(status), offset=(2, 0))
            await settled(pilot)
            assert not isinstance(app.screen, InputConsentDialog)

    asyncio.run(check())


def test_in_pan_the_indicator_stays(serve, wait_until, monkeypatch):
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, (40, 24))
        async with app.run_test(size=(40, 24)) as pilot:
            screen, view = await held(app, pilot, wait_until)
            await pilot.press("v")
            await wait_until(pilot, lambda: view.pan_mode, "pan mode")
            await settled(pilot)
            status = screen.status.text
            assert status.startswith("keys → pan") and WITHHELD in status and WITHHELD not in view.transport.text, status
            assert view.keys_target().replay, "the replay's pan target carries the replay flag"
            await pilot.press("escape")
            await wait_until(pilot, lambda: not view.pan_mode, "pan done")
            assert view.keys_target().replay, "the replay's own target carries the replay flag"

    asyncio.run(check())


def test_esc_back_shows_when_it_fits_below_120_columns(serve, wait_until, monkeypatch):
    """The 12-28 ruling on #228: `Esc Back` shows whenever it fits, at 80 columns too."""
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, (80, 24))
        async with app.run_test(size=(80, 24)) as pilot:
            screen, _ = await held(app, pilot, wait_until)
            assert "Esc Back" in screen.status.text, screen.status.text

    asyncio.run(check())


def test_when_only_the_rows_pan_the_status_row_names_their_range(serve, wait_until, monkeypatch):
    """A window wide enough for the recording's 80 columns but not its 24 rows: the rows range takes the cols range's
    place in the note."""
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, (160, 20))
        async with app.run_test(size=(160, 20)) as pilot:
            screen, view = await held(app, pilot, wait_until)
            range_ = view.canvas.view_range
            assert range_.label == "" and range_.row_last < range_.rows, range_
            assert f"rows 1-{range_.row_last} of 24" in screen.status.text, screen.status.text

    asyncio.run(check())


def test_at_80_columns_or_less_the_rows_range_takes_the_facts_place(serve, wait_until, monkeypatch):
    """A recording narrower than the canvas and taller than it, at 80 columns or less: only the rows pan, and their
    range stands in the facts' place, by the cols range's rule."""
    import test_replay_states_gallery as gallery
    frames = list(gallery.FRAMES)
    frames[0] = (0.0, 10, b"\r\n[TSB: size 60x30]\r\n")
    monkeypatch.setattr(gallery, "FRAMES", tuple(frames))
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, (80, 20))
        async with app.run_test(size=(80, 20)) as pilot:
            screen, view = await held(app, pilot, wait_until)
            range_ = view.canvas.view_range
            assert range_.label == "" and range_.rows == 30 and range_.row_last < 30, range_
            assert screen.status.text.startswith(f"keys → replay · rows 1-{range_.row_last} of 30"), screen.status.text

    asyncio.run(check())


@pytest.mark.parametrize("case", ("below 120", "a stop below 120", "160, not a stop"))
def test_esc_back_leaves_first_below_120_and_keeps_its_place_elsewhere(serve, wait_until, monkeypatch, case):
    """The 12-28 ruling on #228: below 120 columns `Esc Back` is the first hint to leave, before `v Pan`; at 120 columns
    and over, and wherever it is a stop's way on, it keeps today's place (it stays while an ordinary hint leaves)."""
    from tsb_tui.model.replay_player import Notice

    size = (160, 45) if case.startswith("160") else (70, 24)
    if case.startswith("160"):
        monkeypatch.setenv("TSB_TUI_REPLAY_RANGE_FRAMES", str(FAILS_FROM))
        hold_at(monkeypatch, len(FRAMES) + 1)
    else:
        hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server, fail_from=FAILS_FROM if case.startswith("160") else None)
        app = app_for(url, size)
        async with app.run_test(size=size) as pilot:
            if case.startswith("160"):
                screen, view = await open_states(app, pilot, wait_until, play=True)
                await wait_until(pilot, lambda: "TSB cannot read recordings now" in view.transport.text, "the failure")
                await settled(pilot)
                status = screen.status.text
                assert "Esc Back" in status and "g Go to…" not in status, status
                return
            screen, view = await held(app, pilot, wait_until)
            if case == "a stop below 120":
                view.player.notice = Notice(text="the recording is gone", error="recording_not_found", back=True)
                view.changed()
                await settled(pilot)
                assert "Esc Back" in screen.status.text and "v Pan" not in screen.status.text, screen.status.text
            else:
                assert "v Pan" in screen.status.text and "Esc Back" not in screen.status.text, screen.status.text

    asyncio.run(check())


def test_a_go_to_well_and_its_note_are_a_cell_apart(serve, wait_until, monkeypatch):
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, (160, 45))
        async with app.run_test(size=(160, 45)) as pilot:
            await held(app, pilot, wait_until)
            await pilot.press("g")
            await wait_until(pilot, lambda: isinstance(app.screen, GoToDialog), "Go to…")
            await settled(pilot)
            for field in ("#goto-time", "#goto-frame"):
                well = app.screen.query_one(field, Input)
                note = next(w for w in well.parent.children if "note" in w.classes)
                assert note.region.x - well.region.right == 1, (field, well.region, note.region)

    asyncio.run(check())


def _indicator(screen) -> list:
    return [p for p in screen.status._line if p.role == INDICATOR]


def test_with_the_keys_label_off_the_moved_words_are_the_status_rows_left_alone(serve, wait_until, monkeypatch):
    """`status.keys_indicator` off (the 12-29 02:00 ruling on #243, (a)): the moved words are drawn all the same, the
    row's left alone, muted, never cut, with their click; the `keys → …` label stays off."""
    hold_at(monkeypatch, PAST_THE_GAP)
    monkeypatch.setenv("TSB_TUI_STATUS_KEYS_INDICATOR", "false")

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, (40, 24))
        async with app.run_test(size=(40, 24)) as pilot:
            screen, view = await held(app, pilot, wait_until)
            transport, status, _ = rows(screen, view)
            assert WITHHELD not in transport, transport
            assert status.startswith(WITHHELD) and "keys →" not in status, status
            pieces = _indicator(screen)
            assert [p.text for p in pieces] == [WITHHELD] and pieces[0].action == "replay:replay_input", pieces

    asyncio.run(check())


@pytest.mark.parametrize("label", (False, True), ids=("label off", "label on"))
def test_where_the_keys_label_fits_the_setting_alone_decides_it_beside_the_moved_words(serve, wait_until, monkeypatch,
                                                                                      label):
    """#244: at 40 columns `keys → replay ·` gives way anyway, so the case above cannot see `status.keys_indicator`.
    At 70 columns with the sidebar open but not focused, the transport row is drawn under 40 cells, so the words move
    to the status row, and that row has room for the label: off, it starts with the words and has no `keys →`; on, it
    starts `keys → replay · input withheld`."""
    hold_at(monkeypatch, PAST_THE_GAP)
    monkeypatch.setenv("TSB_TUI_STATUS_KEYS_INDICATOR", "true" if label else "false")

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, (70, 24))
        async with app.run_test(size=(70, 24)) as pilot:
            screen, view = await held(app, pilot, wait_until)
            screen.open_sidebar(focus=False)
            await wait_until(pilot, lambda: view.transport.size.width < 40 and WITHHELD in screen.status.text,
                             "the sidebar open, the words on the status row")
            await settled(pilot)
            transport, status, _ = rows(screen, view)
            assert WITHHELD not in transport, transport
            assert [p.text for p in _indicator(screen)] == [WITHHELD], status
            if label:
                assert status.startswith(f"keys → replay · {WITHHELD}"), status
            else:
                assert status.startswith(WITHHELD) and "keys →" not in status, status

    asyncio.run(check())


def test_with_the_sidebar_focused_the_status_row_keeps_the_replays_moved_words(serve, wait_until, monkeypatch):
    """At 70 columns an open sidebar narrows the transport row below 40 cells, so the words move; when the sidebar
    takes the keys its target holds the row, and the replay's words ride on it with the replay's click (the 12-29 02:00
    ruling on #243, (a)): never in no row."""
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, (70, 24))
        async with app.run_test(size=(70, 24)) as pilot:
            screen, view = await held(app, pilot, wait_until)
            screen.open_sidebar(focus=True)
            await wait_until(pilot, lambda: screen._sidebar_has_keys() and view.transport.size.width < 40
                             and screen.status.text.startswith("keys → ") and "keys → replay" not in screen.status.text,
                             "the sidebar open with the keys")
            await settled(pilot)
            transport, status, _ = rows(screen, view)
            assert WITHHELD not in transport, transport
            assert f" · {WITHHELD}" in status, status
            pieces = _indicator(screen)
            assert len(pieces) == 1 and pieces[0].text.startswith(WITHHELD), pieces
            assert pieces[0].action == "replay:replay_input", pieces

    asyncio.run(check())


def test_with_the_status_row_hidden_the_words_stay_on_the_transport_row(serve, wait_until, monkeypatch):
    """`status.show` off (the 12-29 02:00 ruling on #243, (a)): no status row is composed, so the words never move; they
    stay on the transport row, as before #228."""
    hold_at(monkeypatch, PAST_THE_GAP)
    monkeypatch.setenv("TSB_TUI_STATUS_SHOW", "false")

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, (47, 24))
        async with app.run_test(size=(47, 24)) as pilot:
            screen, view = await held(app, pilot, wait_until)
            assert screen.status is None
            assert view.moved_indicator() == ""
            assert "input" in view.transport.text, view.transport.text

    asyncio.run(check())


# -- CodeRabbit round 3 on #243 (the 12-29 07:01 rulings): the last corners, and the rule that closes the class --


def _row(inputs, width: int = 40) -> list:
    from tsb_tui.widgets.status_row import build_pieces

    return build_pieces(inputs, width, keys_only=True)


def _words_in(pieces) -> list[str]:
    return [p.text for p in pieces if p.role == INDICATOR]


def _behind(kind: str) -> dict:
    from tsb_tui.widgets.status_row import EndedStatus, Hint, ReattachStatus

    if kind == "ended":
        return {"ended": EndedStatus("✕ ended · rtr-core-01 · killed", False,
                                     (Hint("n", "New session here", "new_session_here"),))}
    if kind == "reattaching":
        return {"reattach": ReattachStatus(2, 3.0, "the connection dropped")}
    return {}


def test_with_nothing_holding_the_keys_the_replays_own_target_takes_the_row(serve, wait_until, monkeypatch):
    """Ruling 1: a focused sidebar closed leaves no keys target; with the replay open the replay's target takes the
    status row, and its moved words with it."""
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, (40, 24))
        async with app.run_test(size=(40, 24)) as pilot:
            screen, view = await held(app, pilot, wait_until)
            screen.open_sidebar(focus=True)
            await wait_until(pilot, lambda: screen._sidebar_has_keys(), "the sidebar with the keys")
            screen.close_sidebar()
            await wait_until(pilot, lambda: screen._keys_target() is None, "nothing holding the keys")
            await settled(pilot)
            transport, status, _ = rows(screen, view)
            assert WITHHELD not in transport, transport
            assert _words_in(screen.status._line) == [WITHHELD], status

    asyncio.run(check())


def test_a_sidebar_target_over_an_ended_session_keeps_the_moved_words(serve, wait_until, monkeypatch):
    """Ruling 2: the target the words ride on is marked the replay's, so the row of a session behind it that ended is
    not drawn in its place; the sidebar's own hints stay."""
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        from dataclasses import replace

        server, url = serve()
        serve_states(server)
        app = app_for(url, (40, 24))
        async with app.run_test(size=(40, 24)) as pilot:
            screen, _view = await held(app, pilot, wait_until)
            monkeypatch.setattr(screen, "_replay_has_keys", lambda: False)
            monkeypatch.setattr(screen, "_sidebar_has_keys", lambda: True)
            inputs = screen.status_inputs()
            assert inputs.target.name in ("sessions", "targets") and inputs.target.indicator == WITHHELD
            for kind in ("ended", "reattaching"):
                pieces = _row(replace(inputs, **_behind(kind)))
                assert _words_in(pieces) == [WITHHELD], (kind, "".join(p.text for p in pieces))

    asyncio.run(check())


HOLDERS = ("none", "replay", "sidebar", "rail", "leader", "Menu", "dialog")


def test_below_the_move_width_the_words_are_in_exactly_one_row_but_under_a_dialog(serve, wait_until, monkeypatch):
    """The rule that closes the class (the 12-29 07:01 ruling): at 40x24, with the status row shown, the moved words
    are whole in exactly one row whatever holds the keys, whatever the session behind the replay is doing, with or
    without a login status, an input notice or the keys label; only a dialog, which owns the row (ruling 3 of 12-28),
    leaves them in no row until it closes. One replay, held past its gap with the words moved, walks all 168 states."""
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        import itertools
        from dataclasses import replace

        from tsb_tui.widgets.status_row import Hint, KeysTarget

        class Dialog:
            def status_target(self):
                return KeysTarget("dialog", (Hint("Esc", "Cancel", None),))

        server, url = serve()
        serve_states(server)
        app = app_for(url, (40, 24))
        async with app.run_test(size=(40, 24)) as pilot:
            screen, view = await held(app, pilot, wait_until)
            moved = view.moved_indicator()
            assert moved == WITHHELD and WITHHELD not in view.transport.text
            wrong = []
            states = itertools.product(HOLDERS, ("live", "ended", "reattaching"), (False, True), (False, True),
                                       (True, False))
            for holder, behind, login, notice, label in states:
                monkeypatch.setattr(screen, "_replay_has_keys", lambda h=holder: h == "replay")
                monkeypatch.setattr(screen, "_sidebar_has_keys", lambda h=holder: h == "sidebar")
                monkeypatch.setattr(screen, "_rail_has_keys", lambda h=holder: h == "rail")
                monkeypatch.setattr(screen, "_leader_pending", holder == "leader")
                monkeypatch.setattr(screen, "_menu_open", holder == "Menu")
                monkeypatch.setattr(screen, "dialogs", [Dialog()] if holder == "dialog" else [])
                inputs = replace(screen.status_inputs(), keys_indicator=label,
                                 login_status="◐ logging in to rtr-core-01" if login else "",
                                 input_notice="2 keys not sent while reattaching" if notice else "", **_behind(behind))
                pieces = _row(inputs)
                text = "".join(p.text for p in pieces)
                expected = [] if holder == "dialog" else [moved]
                # Where the replay's target owns the row, no hint of the session behind it is on it (round 4, ruled):
                # neither the reattach row's `Esc stops` nor the ended row's hints.
                session_hint = inputs.target is not None and inputs.target.replay and any(
                    p.text == " stops" or p.action == "new_session_here" for p in pieces)
                if (_words_in(pieces) != expected or len(text) != 40 or (holder == "dialog" and WITHHELD in text)
                        or session_hint):
                    wrong.append((holder, behind, f"login={login}", f"notice={notice}", f"label={label}", text))
            assert not wrong, f"{len(wrong)} of 168 states break the rule:\n" + "\n".join(map(str, wrong))

    asyncio.run(check())


def test_below_40_columns_the_words_are_whole_on_the_status_row_alone(serve, wait_until, monkeypatch):
    """tsb-tui #227's known limit (ruled 12-29 11:45): below 40 columns, where the transport row keeps its smallest
    form and is cut at its right edge, `input withheld` is whole in exactly one row, the status row, and the transport
    row does not hold it, playing and paused. 20 and 21 columns are left out: there the status row runs the words into
    its Menu hint (tsb-tui #247)."""
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, (39, 24))
        async with app.run_test(size=(39, 24)) as pilot:
            screen, view = await held(app, pilot, wait_until)
            for paused in (False, True):
                if paused:
                    await pilot.press("space")
                    await wait_until(pilot, lambda: not view.player.playing, "paused")
                for width in (39, 33, 32, 31, 28, 24):
                    await pilot.resize_terminal(width, 24)
                    await settled(pilot)
                    await settled(pilot)
                    transport, status, _ = rows(screen, view)
                    where = (width, "paused" if paused else "playing")
                    assert WITHHELD not in transport, (where, transport)
                    words = [p.text for p in _indicator(screen)]
                    assert status.count(WITHHELD) == 1 and words == [WITHHELD], (where, status)

    asyncio.run(check())


def test_at_20_to_23_columns_the_menu_hint_gives_way_to_the_words(serve, wait_until, monkeypatch):
    """tsb-tui #247 test 2: at 20 to 23 columns, playing and paused, `input withheld` is whole in exactly one row, the
    status row; `F1 Menu` is absent at 20 to 22, where it cannot keep two cells from the words, and the row reads
    `input withheld  F1 Menu` at 23."""
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, (23, 24))
        async with app.run_test(size=(23, 24)) as pilot:
            screen, view = await held(app, pilot, wait_until)
            for paused in (False, True):
                if paused:
                    await pilot.press("space")
                    await wait_until(pilot, lambda: not view.player.playing, "paused")
                for width in (23, 22, 21, 20):
                    await pilot.resize_terminal(width, 24)
                    await settled(pilot)
                    await settled(pilot)
                    transport, status, _ = rows(screen, view)
                    where = (width, "paused" if paused else "playing")
                    assert WITHHELD not in transport and status.count(WITHHELD) == 1, (where, transport, status)
                    if width == 23:
                        assert status == "input withheld  F1 Menu", (where, status)
                    else:
                        assert "F1" not in status and status.rstrip() == WITHHELD, (where, status)

    asyncio.run(check())


def test_at_20_columns_f1_opens_the_menu_with_no_hint_drawn(serve, wait_until, monkeypatch):
    """tsb-tui #247 test 3: the Menu hint has given way at 20 columns, and F1 still opens the Menu."""
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, (20, 24))
        async with app.run_test(size=(20, 24)) as pilot:
            screen, _view = await held(app, pilot, wait_until)
            assert "F1" not in screen.status.text, screen.status.text
            await pilot.press("f1")
            await wait_until(pilot, lambda: screen._menu_open, "the Menu open")

    asyncio.run(check())
