"""The leader and the Menu (design §2.4; D10, D15, D16, D17).

Why these matter (Rule 9): a terminal is only useful if every key reaches it. A router's `?`, an
editor's Esc and a shell's Ctrl-C are the whole job, and TSB takes exactly one key, Ctrl-\\, which a
router never expects (D17). Everything else the chrome does is reached by that one key and a letter,
by a click, or from the Menu, which lists every action so no key needs remembering (D40). A leader that
swallowed a letter, a Menu that missed an action, or a doubled Ctrl-\\ that sent nothing would each
leave the operator with a screen they cannot drive. Servers: the contract's in-process fixture server,
recording what each client sends (`input_server.py`, DT7).
"""

from __future__ import annotations

import asyncio
import time

import pytest
from input_server import InputRecordingApp, attached, flushed
from stub_server import create_owner_session
from textual import events
from textual.command import CommandList, CommandPalette, SearchIcon
from textual.content import Content
from textual.css.query import NoMatches
from textual.widgets import Input, OptionList
from textual.worker import Worker, WorkerCancelled
from tsbc import _serve
from workspace_support import fixture_login, rail_row

from tsb_tui.app import MenuPalette, MenuProvider, TsbTuiApp
from tsb_tui.model import actions as A
from tsb_tui.screens.login import LoginScreen
from tsb_tui.screens.size_dialog import SizeDialog
from tsb_tui.screens.terminal import TerminalScreen
from tsb_tui.screens.whos_here import WhosHereScreen
from tsb_tui.widgets.rail import ACT_MENU, Rail

LEADER = "ctrl+backslash"
# The pinned environment (conftest) holds the Menu's timer at 10 s, so `^\ <letter>` never races it;
# the tests that want the Menu from the leader alone set a short one.
MENU_AFTER = "TSB_TUI_MENU_OPEN_ON_LEADER_AFTER_MS"


def _env(monkeypatch, **extra: str) -> None:
    for name, value in extra.items():
        monkeypatch.setenv(name, value)


async def _open(pilot, app, serve_app, wait_until):
    session_id = create_owner_session(app, _serve.TARGET, 80, 24)
    app.permissions = frozenset(app.client.me().get("permissions", ()))
    screen = await attached(pilot, app, session_id, wait_until)
    return screen, screen.pump.state.client_id


def _detached(screen: TerminalScreen) -> bool:
    """Detach left the only session: the workspace is empty and shows the sidebar (design §2.5)."""
    return not screen.slots and screen.sidebar_open


async def _label_at_rest(pilot, app, screen_text, wait_until, label: str) -> tuple[int, int]:
    """Where the screen shows `label` once it stays there for a turn, as (column, row). The Menu's first frame is not
    always its last: its list wraps its entries again a turn later, for the scrollbar it then shows (at 65 columns
    Who's here takes two lines, so Size moves down a row), and a click lands on what is there when it arrives."""
    seen: list[tuple[int, int] | None] = [None]

    def at_rest() -> bool:
        rows = screen_text(app).splitlines()
        y = next((i for i, row in enumerate(rows) if label in row), None)
        at = None if y is None else (rows[y].index(label), y)
        same, seen[0] = at is not None and at == seen[0], at
        return same

    await wait_until(pilot, at_rest, f"{label} to stay where the Menu shows it")
    assert seen[0] is not None
    return seen[0]


def _menu_texts(palette: CommandPalette) -> list[str]:
    """The Menu's entries as the operator reads them (name, then its help line), or [] before the list exists."""
    try:
        options = palette.query_one(CommandList).options
    except NoMatches:
        return []
    return [str(getattr(option.prompt, "plain", option.prompt)) for option in options]


def test_leader_then_a_letter_runs_the_action_and_sends_nothing_to_the_session(
        serve, monkeypatch, wait_until) -> None:
    """D15: `^\\ d` detaches. The leader and its letter are the operator's, so neither the 0x1c nor the
    `d` may reach the target (a `d` typed into a router's CLI is a real keystroke), and `^\\ w` opens
    Who's here the same way."""
    _env(monkeypatch)

    async def _check() -> None:
        serve_app, url = serve(InputRecordingApp())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 24)) as pilot:
            screen, client_id = await _open(pilot, app, serve_app, wait_until)

            await pilot.press(LEADER, "w")
            await wait_until(pilot, lambda: isinstance(app.screen, WhosHereScreen), "Who's here to open")
            app.screen.dismiss(None)
            await wait_until(pilot, lambda: app.screen is screen, "the dialog to close")

            await pilot.press(LEADER, "d")
            await wait_until(pilot, lambda: _detached(screen), "Detach to leave")
            assert serve_app.received(client_id) == []

    asyncio.run(_check())


def test_the_leader_alone_opens_the_menu_immediately(serve, monkeypatch, wait_until) -> None:
    """The menu opens immediately even with a configured legacy delay; Esc returns to the session."""
    _env(monkeypatch, **{MENU_AFTER: "1500"})

    async def _check() -> None:
        serve_app, url = serve(InputRecordingApp())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 24)) as pilot:
            screen, client_id = await _open(pilot, app, serve_app, wait_until)
            await pilot.press(LEADER)
            await wait_until(pilot, lambda: isinstance(app.screen, CommandPalette), "the Menu to open")
            await pilot.press("escape")
            await wait_until(pilot, lambda: app.screen is screen and "keys →" not in screen.status.text,
                             "the Menu to close")
            await flushed(pilot, screen, serve_app, wait_until)
            assert serve_app.received(client_id) == []

    asyncio.run(_check())


def test_a_doubled_leader_sends_exactly_one_0x1c_and_opens_nothing(
        serve, monkeypatch, wait_until) -> None:
    """D15: `^\\ ^\\` is how the operator sends Ctrl-\\ (SIGQUIT) to the session on purpose. Exactly one
    byte 0x1c, no Menu, and the leader is not left pending for the next key."""
    _env(monkeypatch)

    async def _check() -> None:
        serve_app, url = serve(InputRecordingApp())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 24)) as pilot:
            screen, client_id = await _open(pilot, app, serve_app, wait_until)
            await pilot.press(LEADER, LEADER)
            await wait_until(pilot, lambda: serve_app.received(client_id) == [b"\x1c"],
                             "exactly 0x1c to reach the server")
            await pilot.press("x")  # an ordinary key right after: the leader is not pending
            await wait_until(pilot, lambda: serve_app.received(client_id) == [b"\x1c", b"x"],
                             "the next key to be an ordinary one")
            assert app.screen is screen, "nothing opened"

    asyncio.run(_check())


def test_the_leader_works_while_the_attach_is_still_starting_and_other_keys_go_to_the_app(
        serve, monkeypatch, wait_until) -> None:
    """D15, D40: the status row offers `^\\ d Detach` while attaching (an attach to a slow or dead worker
    must be cancellable), so the leader has to work before there is a session. A key that is not the
    leader has nowhere to go yet and is left to the app (the next test). The attach is held by replacing
    the worker that makes it."""
    _env(monkeypatch)

    async def never_attaches(self, slot, cols: int, rows: int) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(TerminalScreen, "_attach_and_pump", never_attaches)

    async def _check() -> None:
        _serve_app, url = serve(InputRecordingApp())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 24)) as pilot:
            session_id = create_owner_session(app, _serve.TARGET, 80, 24)
            app.push_screen(TerminalScreen(session_id))
            screen = app.screen
            await wait_until(pilot, lambda: screen.status is not None and "attaching" in screen.status.text,
                             "the row to say it is attaching")
            assert screen.pump is None and "Ctrl+] detach" in screen.status.text

            await pilot.press(LEADER, "d")
            await wait_until(pilot, lambda: _detached(screen), "Detach to leave")

    asyncio.run(_check())


def test_ctrl_q_still_quits_while_the_attach_is_starting(serve, monkeypatch, wait_until) -> None:
    """The leader is the only key the screen takes before there is a session; every other key is left to
    the app, so an operator stuck on a slow attach can still quit with the app's own key."""
    _env(monkeypatch)

    async def never_attaches(self, slot, cols: int, rows: int) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(TerminalScreen, "_attach_and_pump", never_attaches)

    async def _check() -> None:
        _serve_app, url = serve(InputRecordingApp())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 24)) as pilot:
            session_id = create_owner_session(app, _serve.TARGET, 80, 24)
            app.push_screen(TerminalScreen(session_id))
            screen = app.screen
            await wait_until(pilot, lambda: screen.status is not None and "attaching" in screen.status.text,
                             "the row to say it is attaching")
            await pilot.press("ctrl+q")
            await wait_until(pilot, lambda: app._exit, "the app to quit")

    asyncio.run(_check())


# Every key except Ctrl-\ (D17), with the bytes a terminal sends for it: the printable keys a router's
# CLI uses (`?`, `|`, `:`, `/`), the leader-map letters themselves typed without the leader, Esc, Tab,
# the F-keys, and Ctrl keys including readline's, tmux's and Textual's own reserved ones.
NEVER_TAKEN = [
    ("a", b"a"), ("?", b"?"), ("|", b"|"), (":", b":"), ("/", b"/"),
    ("d", b"d"), ("w", b"w"), ("r", b"r"), ("R", b"R"), ("f", b"f"), ("x", b"x"), ("c", b"c"),
    ("escape", b"\x1b"), ("tab", b"\t"), ("f9", b"\x1b[20~"),
    ("ctrl+a", b"\x01"), ("ctrl+b", b"\x02"), ("ctrl+d", b"\x04"), ("ctrl+p", b"\x10"),
    ("ctrl+q", b"\x11"), ("ctrl+z", b"\x1a"),
]  # Ctrl+] is not here: it detaches the front session (test_redesign_focus)


def test_every_key_but_the_leader_reaches_the_session(serve, monkeypatch, wait_until) -> None:
    """D17, design §3.4 test 1 ("every accelerator checked to reach the session when it does not follow
    the leader"): printable keys (including the letters the leader uses), Esc, Tab, F-keys and every Ctrl
    key but Ctrl-\\ are sent, in order, as the bytes the session's terminal would see."""
    _env(monkeypatch)

    async def _check() -> None:
        serve_app, url = serve(InputRecordingApp())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 24)) as pilot:
            login = app.screen
            await pilot.press("f1")
            await pilot.pause()
            assert app.screen is login
            screen, client_id = await _open(pilot, app, serve_app, wait_until)
            for key, _ in NEVER_TAKEN:
                await pilot.press(key)
            wanted = [data for _, data in NEVER_TAKEN]
            await wait_until(pilot, lambda: serve_app.received(client_id) == wanted,
                             f"every key to reach the server, got {serve_app.received(client_id)!r}")
            assert app.screen is screen, "a key opened something it must not"
            await pilot.press("f1")
            await wait_until(pilot, lambda: isinstance(app.screen, CommandPalette), "F1 Menu")
            assert serve_app.received(client_id) == wanted
            await pilot.press("escape", LEADER, "L")
            from tsb_tui.screens.lock import LockScreen

            await wait_until(pilot, lambda: isinstance(app.screen, LockScreen), "lock")
            locked = app.screen
            await pilot.press("f1")
            await pilot.pause()
            assert app.screen is locked
            assert serve_app.received(client_id) == wanted

    asyncio.run(_check())


def test_a_key_after_the_leader_without_a_binding_stays_in_the_menu(
        serve, monkeypatch, wait_until) -> None:
    """An unbound key neither runs an action nor enters the session."""
    _env(monkeypatch)

    async def _check() -> None:
        serve_app, url = serve(InputRecordingApp())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 24)) as pilot:
            _screen, client_id = await _open(pilot, app, serve_app, wait_until)
            await pilot.press(LEADER, "z")
            await pilot.pause()
            assert serve_app.received(client_id) == []
            assert isinstance(app.screen, CommandPalette)

    asyncio.run(_check())


def test_the_menu_lists_every_action_of_the_table_with_its_key_and_is_searchable(
        serve, monkeypatch, wait_until) -> None:
    """Design §3.4 test 5, D10: every action in the table appears in the Menu (but the Menu itself and
    the dialogs' own buttons), each with its description and key; typing narrows the list and Enter runs
    the match. Ctrl-P stays the session's: the Menu opens only from the leader, `F1 Menu` or its click."""
    _env(monkeypatch, **{MENU_AFTER: "100"})

    async def _check() -> None:
        serve_app, url = serve(InputRecordingApp())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            _screen, _client_id = await _open(pilot, app, serve_app, wait_until)
            await pilot.press("ctrl+p")  # the session's key, never the Menu's
            assert not CommandPalette.is_open(app)

            await pilot.press(LEADER)
            await wait_until(pilot, lambda: isinstance(app.screen, CommandPalette), "the Menu to open")
            palette = app.screen
            wanted = [a.label for a in A.menu_actions()]
            await wait_until(pilot, lambda: len(_menu_texts(palette)) == len(wanted),
                             f"the Menu to list {len(wanted)} actions")
            listed = " ".join(_menu_texts(palette))
            for action in A.menu_actions():
                assert action.label in listed, f"{action.id} is not in the Menu"
                option = next(o for o in palette.query_one(CommandList).options if o.hit.text == action.label)
                assert option.disabled or action.description[:8] in option.prompt.plain
            leader = A.leader_label(LEADER)
            assert f"{leader} w" in listed and "Ctrl+]" in listed  # Detach is listed under its own key

            await pilot.press("/", *"size")
            await wait_until(pilot, lambda: _menu_texts(palette) and "Size…" in _menu_texts(palette)[0]
                             and len(_menu_texts(palette)) < len(wanted), "the Menu to narrow to Size")
            await pilot.press("enter")
            await wait_until(pilot, lambda: isinstance(app.screen, SizeDialog),
                             "Size to open from the Menu")

    asyncio.run(_check())


def test_menu_search_off_keeps_the_whole_list_whatever_is_typed(serve, monkeypatch, wait_until) -> None:
    """`menu.search`: the knob is read. Off, the Menu is the complete list and a query narrows nothing;
    on, a query that matches no action returns none. (The provider is asked directly: the palette
    feeds it every keystroke, and "nothing narrowed" is not something a test can wait for.)"""
    _env(monkeypatch, TSB_TUI_MENU_SEARCH="false")

    async def _check() -> None:
        _serve_app, url = serve(InputRecordingApp())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, _ = await _open(pilot, app, _serve_app, wait_until)
            provider = MenuProvider(screen)
            wanted = len(A.menu_actions())
            assert len([hit async for hit in provider.search("qqqq")]) == wanted
            app.cfg.set_runtime("menu.search", True)
            assert [hit async for hit in provider.search("qqqq")] == []

    asyncio.run(_check())


def test_keys_indicator_off_keeps_the_pill_while_a_dialog_has_the_keys(
        serve, monkeypatch, wait_until) -> None:
    """`status.keys_indicator` (D14): off, `keys → …` never replaces the pill, whatever has the keys."""
    _env(monkeypatch, TSB_TUI_STATUS_KEYS_INDICATOR="false")

    async def _check() -> None:
        _serve_app, url = serve(InputRecordingApp())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 24)) as pilot:
            screen, _ = await _open(pilot, app, _serve_app, wait_until)
            await pilot.press(LEADER, "w")
            await wait_until(pilot, lambda: isinstance(app.screen, WhosHereScreen), "Who's here to open")
            await wait_until(pilot, lambda: "Esc close" in screen.status.text, "the row to show the dialog's hints")
            # The pill's facts moved to the session frame's title (P2a); the row never says `keys →`.
            assert "you type" in str(screen.query_one("#canvases").border_title)
            assert "keys →" not in screen.status.text

    asyncio.run(_check())


def test_the_menu_runs_an_action_that_is_available_and_says_why_one_is_not(
        serve, monkeypatch, wait_until) -> None:
    """D40: the Menu is the complete list, so an action that cannot run now is still listed, says so, and
    explains itself when chosen (a toast), instead of vanishing. Here: Who's here before the attach has
    nothing to show."""
    _env(monkeypatch)

    async def _check() -> None:
        serve_app, url = serve(InputRecordingApp())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, _ = await _open(pilot, app, serve_app, wait_until)
            screen.pump.state.client_id = None  # as before the first `attached`
            await pilot.press(LEADER, "w")
            await wait_until(pilot, lambda: any("not attached" in n.message for n in app._notifications._notifications.values()),
                             "the toast saying why Who's here is not available")
            assert app.screen is screen

    asyncio.run(_check())


def test_the_menu_names_a_key_only_where_there_is_one_mutes_what_is_unavailable_and_searches_with_a_slash(
        serve, monkeypatch, wait_until) -> None:
    """Mockup F3. `^\\` alone opens the Menu, so printing it as the key of Settings… or About sends the operator to
    press the key they are already pressing; an action that cannot run now must look unlike one that can (it is listed
    so the Menu is complete, D40, and its reason is kept), in the theme's muted colour; and the search icon is a `/`,
    which every font has, not an emoji that a terminal font without it draws as a hole."""
    _env(monkeypatch, **{MENU_AFTER: "100"})

    async def _check() -> None:
        serve_app, url = serve(InputRecordingApp())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, _ = await _open(pilot, app, serve_app, wait_until)
            screen.pump.state.client_id = None  # as before the first `attached`: Who's here has nothing to show
            muted = app.cfg["theme.text_muted"]
            hits = {hit.text: hit async for hit in MenuProvider(screen).discover()}
            entries = screen.menu_entries()
            assert any(why is not None for _, _, why in entries) and any(not keys for _, keys, _ in entries)
            for action, keys, why in entries:
                hit = hits[action.label]
                if keys:
                    assert keys in hit.help, f"{action.id} lost its key"
                else:
                    assert "Ctrl+\\" not in hit.help, f"{action.id} has no key but its help names one"  # fails today
                styled = [span for span in hit.display.spans if span.style == muted]
                assert bool(styled) is (why is not None), f"{action.id}: muted exactly when it is unavailable"
                if why is not None:
                    assert f"not available: {why}" in Content.from_markup(hit.help).plain

            await pilot.press(LEADER)
            await wait_until(pilot, lambda: isinstance(app.screen, CommandPalette), "the Menu to open")
            # The palette composes its children after it opens; wait for the icon rather than query at once.
            await wait_until(pilot, lambda: [i.icon for i in app.screen.query(SearchIcon)] == ["/"],
                             "the search icon to be the ASCII slash")  # fails today: Textual's emoji

    asyncio.run(_check())


@pytest.mark.parametrize("width", [65, 80, 120])
def test_every_menu_entry_is_one_line_and_the_first_frame_is_the_settled_one(
        serve, monkeypatch, wait_until, screen_text, width) -> None:
    """#176, option (a): each Menu entry is sized to the list's width less its padding and the vertical scrollbar's 2
    columns, whether the scrollbar shows or not. No entry wraps, and the frame drawn before the 28 entries' scrollbar
    exists is the one the Menu settles on (the list's first Resize, once filled, comes in the pass that drew it)."""
    _env(monkeypatch)
    first: list[list[str]] = []
    original = OptionList._on_resize

    def list_rows(command_list: CommandList) -> list[str]:
        """The list's rows on the screen, across its content and the scrollbar's columns."""
        region = command_list.content_region
        rows = screen_text(command_list.app).splitlines()[region.y:region.bottom]
        return [row[region.x:region.right] for row in rows]

    def first_frame(self) -> None:
        if isinstance(self, CommandList) and not first and len(self.options) == len(A.menu_actions()):
            first.append(list_rows(self))
        original(self)

    monkeypatch.setattr(OptionList, "_on_resize", first_frame)

    async def _check() -> None:
        serve_app, url = serve(InputRecordingApp())
        app = TsbTuiApp(url)
        async with app.run_test(size=(width, 40)) as pilot:
            screen, _ = await _open(pilot, app, serve_app, wait_until)
            await wait_until(pilot, lambda: screen.status.hit_x("scroll") is not None, "the row to fill")
            await pilot.click(Rail, offset=(1, rail_row(screen, ACT_MENU)))
            await wait_until(pilot, lambda: isinstance(app.screen, CommandPalette), "the Menu to open")
            await wait_until(pilot, lambda: len(_menu_texts(app.screen)) == len(A.menu_actions()), "the Menu to fill")
            await wait_until(pilot, lambda: bool(first), "the list's first frame")
            command_list = app.screen.query_one(CommandList)
            await wait_until(pilot, lambda: len(command_list._line_cache.heights) == len(command_list.options),
                             "the list's lines rebuilt after its first frame")
            await pilot.pause()
            assert command_list.show_vertical_scrollbar, "28 entries in 60% of 40 rows: the list scrolls"
            lines = [command_list._line_cache.heights[index] for index in range(len(command_list.options))]
            assert lines == [1] * len(lines), f"lines per entry at {width} columns: {lines}"
            # Both frames read within the entries' columns: the scrollbar draws its own column, absent at first.
            columns = command_list.scrollable_content_region.width
            before, after = ([row[:columns].rstrip() for row in rows] for rows in (first[0], list_rows(command_list)))
            assert before == after, ("the first frame and the settled one differ", before, after)

    asyncio.run(_check())


def test_keys_leader_map_rebinds_a_letter_and_the_old_letter_runs_nothing(
        serve, monkeypatch, wait_until) -> None:
    """Rebinding Detach to q leaves d unbound and the menu open, while q detaches."""
    _env(monkeypatch, TSB_TUI_KEYS_LEADER_MAP_DETACH="q")

    async def _check() -> None:
        serve_app, url = serve(InputRecordingApp())
        app = TsbTuiApp(url)
        async with app.run_test(size=(200, 24)) as pilot:
            screen, client_id = await _open(pilot, app, serve_app, wait_until)
            # Detach's key is Ctrl+], which the row prints; its leader letter is unadvertised but still rebindable.
            await wait_until(pilot, lambda: "Ctrl+] detach" in screen.status.text, "the row to print Detach's key")
            assert "Ctrl+\\ q" not in screen.status.text and "Ctrl+\\ d" not in screen.status.text

            await pilot.press(LEADER, "d")
            await pilot.pause()
            assert serve_app.received(client_id) == []
            assert isinstance(app.screen, CommandPalette)
            await pilot.press("q")
            await wait_until(pilot, lambda: _detached(screen), "q to detach")

    asyncio.run(_check())


def test_keys_leader_chooses_the_key_and_the_row_prints_it(serve, monkeypatch, wait_until) -> None:
    """`keys.leader`: the key and the label the row prints are one knob. Ctrl-] as the leader prints `^]`,
    runs `^] d`, and Ctrl-\\ is then an ordinary key that reaches the session (D17: only the leader is taken)."""
    _env(monkeypatch, TSB_TUI_KEYS_LEADER="ctrl+right_square_bracket")

    async def _check() -> None:
        serve_app, url = serve(InputRecordingApp())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 24)) as pilot:
            screen, client_id = await _open(pilot, app, serve_app, wait_until)
            await wait_until(pilot, lambda: "^] ? keys" in screen.status.text, "the row to print the leader")

            await pilot.press(LEADER)
            await wait_until(pilot, lambda: serve_app.received(client_id) == [b"\x1c"],
                             "Ctrl-\\ to reach the session")
            await pilot.press("ctrl+right_square_bracket", "d")
            await wait_until(pilot, lambda: _detached(screen), "^] d to detach")

    asyncio.run(_check())


@pytest.mark.parametrize("width", [65, 120, 200])
def test_every_menu_action_is_reachable_by_a_click_alone(
        serve, monkeypatch, wait_until, screen_text, width) -> None:
    """Design §3.4 test 5, success criteria: at 65, 120 and 200 columns the Menu opens from a click on
    `F1 Menu`, and an entry runs from a click on it, with no key pressed: here Who's here and then, from the
    Menu again, Size."""
    _env(monkeypatch)

    async def _check() -> None:
        serve_app, url = serve(InputRecordingApp())
        app = TsbTuiApp(url)
        async with app.run_test(size=(width, 40)) as pilot:
            screen, client_id = await _open(pilot, app, serve_app, wait_until)
            await wait_until(pilot, lambda: screen.status.hit_x("scroll") is not None, "the row to fill")

            for action_id, expected in (("who", WhosHereScreen), ("size", SizeDialog)):
                await pilot.click(Rail, offset=(1, rail_row(screen, ACT_MENU)))
                await wait_until(pilot, lambda: isinstance(app.screen, CommandPalette), "the Menu to open")
                await wait_until(pilot, lambda: len(_menu_texts(app.screen)) == len(A.menu_actions()),
                                 "the Menu to fill")
                # Find the entry's name on the screen, as a person would, and click there.
                x, y = await _label_at_rest(pilot, app, screen_text, wait_until, A.BY_ID[action_id].label)
                await pilot.click(offset=(x + 2, y))
                await wait_until(pilot, lambda expected=expected: isinstance(app.screen, expected),
                                 f"{action_id} to open from a click in the Menu")
                app.screen.dismiss(None)
                await wait_until(pilot, lambda: app.screen is screen and "keys →" not in screen.status.text,
                                 "the dialog to close")
            assert serve_app.received(client_id) == [], "a click reached the session"

    asyncio.run(_check())


# -- Enter right after the text: it runs what the text finds --


def _typed_at_once(app: TsbTuiApp, text: str) -> None:
    """`text` then Enter as one read of the terminal delivers them (a paste, or a script's `send-keys`): every key
    posted at once, none awaited. Pilot's `press` waits for the app to go idle after each key, so the Menu's search
    has always answered before the Enter, and the race never shows."""
    for char in text:
        app.post_message(events.Key("space" if char == " " else char, char))
    app.post_message(events.Key("enter", "\r"))


def _hold_the_menu_search(monkeypatch, *, first_list_too: bool, until_enter: bool = True) -> tuple[asyncio.Event, list]:
    """A slow search, as on a cold first run: the Menu's search (with `first_list_too`, its first, unfiltered list too)
    answers nothing until the Menu takes the Enter. It is released as the Menu takes it, before it acts on it, so the
    Menu decides what Enter runs with the search not yet answered, every run. Without `until_enter` it is held until the
    test sets the event returned; the list returned holds the Enter once the Menu has taken it."""
    gate, taken = asyncio.Event(), []
    for name in ("search", "discover") if first_list_too else ("search",):
        real = getattr(MenuProvider, name)

        def held(real=real):
            async def method(self, *args):
                await gate.wait()
                async for hit in real(self, *args):
                    yield hit

            return method

        monkeypatch.setattr(MenuProvider, name, held())
    dispatch = MenuPalette._dispatch_message

    async def releasing(self, message) -> None:
        if isinstance(message, Input.Submitted):
            taken.append(message)
            if until_enter:
                gate.set()
        await dispatch(self, message)

    monkeypatch.setattr(MenuPalette, "_dispatch_message", releasing)
    return gate, taken


async def _until(predicate, what: str, timeout_s: float = 10.0) -> None:
    """`wait_until` for the moments the Menu's Enter is held on purpose. Pilot's pause waits for every widget on the
    screen to take a callback, which the held Menu cannot do until it is released, so this polls the event loop alone,
    bounded the same way."""
    deadline = time.monotonic() + timeout_s
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out after {timeout_s:g}s waiting for {what}")
        await asyncio.sleep(0.01)


def _record_actions(monkeypatch) -> list[str]:
    ran: list[str] = []
    run_action_id = TerminalScreen.run_action_id

    async def recorded(self, action_id, *args, **kwargs):
        ran.append(action_id)
        return await run_action_id(self, action_id, *args, **kwargs)

    monkeypatch.setattr(TerminalScreen, "run_action_id", recorded)
    return ran


async def _sign_out_typed_at_once(serve, monkeypatch, wait_until, size, *, first_list_too: bool) -> None:
    ran = _record_actions(monkeypatch)
    _serve_app, url = serve()
    app = TsbTuiApp(url)
    async with app.run_test(size=size) as pilot:
        await fixture_login(app, pilot)
        _hold_the_menu_search(monkeypatch, first_list_too=first_list_too)
        await pilot.press("f1")
        await wait_until(pilot, lambda: isinstance(app.screen, MenuPalette), "the Menu")
        if not first_list_too:
            await wait_until(pilot, lambda: len(_menu_texts(app.screen)) > 1, "the Menu's unfiltered list")
        _typed_at_once(app, "Sign out")
        await wait_until(pilot, lambda: ran, "Enter to run an action")  # the Menu closes just before it runs it
        assert ran == ["sign_out"], f"Enter ran {ran}, not Sign out"
        await wait_until(pilot, lambda: isinstance(app.screen, LoginScreen), "Login after Sign out")


@pytest.mark.parametrize("size", [(80, 24), (160, 45)])
def test_enter_right_after_the_text_runs_it_before_the_menu_has_listed_anything(
        serve, monkeypatch, wait_until, size) -> None:
    """tsb-tui #191, as staging showed it at 80x24 on a day's first run: F1, then `Sign out` and Enter at once, with
    the Menu's first list and its search both unanswered. Enter ran nothing, and the Menu stayed open on its one row,
    Sign out. Enter runs what the text finds once its search answers, at any size."""
    _env(monkeypatch)
    asyncio.run(_sign_out_typed_at_once(serve, monkeypatch, wait_until, size, first_list_too=True))


@pytest.mark.parametrize("size", [(80, 24), (160, 45)])
def test_enter_right_after_the_text_never_runs_a_row_from_the_list_before_it(
        serve, monkeypatch, wait_until, size) -> None:
    """With the Menu's unfiltered list up and the search for the text not yet answered, Enter ran that list's top row
    (Auto size), not Sign out. Enter runs the row the text finds."""
    _env(monkeypatch)
    asyncio.run(_sign_out_typed_at_once(serve, monkeypatch, wait_until, size, first_list_too=False))



def test_esc_while_enter_waits_for_the_search_closes_the_menu_and_runs_nothing(serve, monkeypatch, wait_until) -> None:
    """Enter taken before the search for the text has answered, then Esc: the Menu closes, and nothing runs, not even
    once the search answers. Esc closes the Menu, whatever it was about to do."""
    _env(monkeypatch)

    async def _check() -> None:
        ran = _record_actions(monkeypatch)
        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(80, 24)) as pilot:
            workspace = await fixture_login(app, pilot)
            gate, taken = _hold_the_menu_search(monkeypatch, first_list_too=False, until_enter=False)
            await pilot.press("f1")
            await wait_until(pilot, lambda: isinstance(app.screen, MenuPalette), "the Menu")
            menu = app.screen
            await wait_until(pilot, lambda: len(_menu_texts(menu)) > 1, "the Menu's unfiltered list")
            _typed_at_once(app, "Sign out")
            try:
                await _until(lambda: taken, "the Menu to take the Enter")
                app.post_message(events.Key("escape", "\x1b"))
                await wait_until(pilot, lambda: app.screen is workspace, "Esc to close the Menu")
            finally:
                gate.set()  # never left held: Enter would wait on it for ever
            await wait_until(pilot, lambda: not any(worker.node is menu for worker in app.workers),
                             "the Menu's search to end")
            await pilot.pause()
            assert ran == [], f"Esc closed the Menu, then {ran} ran"
            assert app.screen is workspace

    asyncio.run(_check())


def _cancelled_wait_ends(monkeypatch, how: str) -> list[bool]:
    """How the wait on the Menu's cancelled search ends, pinned to one of the two ways Textual's `Worker.wait` can end
    for a cancelled worker: `raising` WorkerCancelled (the task itself was cancelled), or `returning` with
    `is_cancelled` set (the search caught the cancellation and returned early, as Textual's own search does). The
    search is still really cancelled; only the way its wait ends is chosen. Returns, per wait, whether the search was
    cancelled when it ended."""
    seen: list[bool] = []
    wait = Worker.wait

    async def ending(self):
        if self.group != MenuPalette._GATHER_COMMANDS_GROUP:
            return await wait(self)
        try:
            result = await wait(self)
        except WorkerCancelled:
            seen.append(self.is_cancelled)
            if how == "returning":
                return None
            raise
        seen.append(self.is_cancelled)
        if how == "raising" and self.is_cancelled:
            raise WorkerCancelled("Worker was cancelled, and did not complete.")
        return result

    monkeypatch.setattr(Worker, "wait", ending)
    return seen


@pytest.mark.parametrize("wait_ends", ["raising", "returning"])
def test_a_search_cancelled_while_enter_waits_for_it_runs_nothing(serve, monkeypatch, wait_until, wait_ends) -> None:
    """Enter taken while the search for the text has not answered, then that search is cancelled with the Menu still
    open: its list never comes, the one up is an earlier text's, and Enter runs nothing from it. The Menu stays open.
    Either way the wait on the cancelled search ends, raising or returning with the search marked cancelled."""
    _env(monkeypatch)

    async def _check() -> None:
        ran = _record_actions(monkeypatch)
        seen = _cancelled_wait_ends(monkeypatch, wait_ends)
        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(80, 24)) as pilot:
            await fixture_login(app, pilot)
            gate, taken = _hold_the_menu_search(monkeypatch, first_list_too=False, until_enter=False)
            await pilot.press("f1")
            await wait_until(pilot, lambda: isinstance(app.screen, MenuPalette), "the Menu")
            menu = app.screen
            await wait_until(pilot, lambda: len(_menu_texts(menu)) > 1, "the Menu's unfiltered list")
            _typed_at_once(app, "Sign out")
            try:
                await _until(lambda: taken, "the Menu to take the Enter")
                menu._cancel_gather_commands()  # as anything that cancels the search would, the Menu still open
            finally:
                gate.set()  # never left held: Enter would wait on it for ever
            await wait_until(pilot, lambda: not any(worker.node is menu for worker in app.workers),
                             "the Menu's search to end")
            await pilot.pause()
            assert seen and all(seen), f"Enter never waited on a cancelled search: {seen}"
            assert ran == [], f"the search for the text was cancelled, and Enter ran {ran} from the list before it"
            assert app.screen is menu, "the Menu closed"

    asyncio.run(_check())


def test_a_key_typed_after_enter_while_it_waits_never_changes_what_enter_runs(serve, monkeypatch, wait_until) -> None:
    """Enter commits the text as it stood when Enter was pressed. A key typed after it, while it waits for the search,
    is applied after it, as it was typed: the submitted text's match runs, once."""
    _env(monkeypatch)

    async def _check() -> None:
        ran = _record_actions(monkeypatch)
        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(80, 24)) as pilot:
            await fixture_login(app, pilot)
            gate, taken = _hold_the_menu_search(monkeypatch, first_list_too=False, until_enter=False)
            await pilot.press("f1")
            await wait_until(pilot, lambda: isinstance(app.screen, MenuPalette), "the Menu")
            menu = app.screen
            await wait_until(pilot, lambda: len(_menu_texts(menu)) > 1, "the Menu's unfiltered list")
            _typed_at_once(app, "Sign out")
            try:
                await _until(lambda: taken, "the Menu to take the Enter")
                app.post_message(events.Key("x", "x"))  # typed after Enter: `Sign outx` finds nothing
                await _until(lambda: menu.query_one(Input).value == "Sign outx", "the key after Enter typed")
            finally:
                gate.set()  # never left held: Enter would wait on it for ever
            await wait_until(pilot, lambda: ran, "Enter to run an action")
            await wait_until(pilot, lambda: isinstance(app.screen, LoginScreen), "Login after Sign out")
            await pilot.pause()
            assert ran == ["sign_out"], f"Enter ran {ran}, not Sign out once"

    asyncio.run(_check())
