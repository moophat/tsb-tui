"""The login form's keys typed at once (tsb-tui #218): the username, Tab, the password and Enter as one read of the
terminal delivers them, as a script's keys do when a busy TUI reads them together (FM01's check right after a cold core
start). Textual hands each key to the field focused when it reads it, and the screen's Tab moved the focus only after
the key had gone through that field, so the password keys were already on their way to the username field: the
password went in after the username and the login was refused.

Why these matter (Rule 9): a person who types ahead, a paste, and every script that drives the TUI send keys faster
than the TUI reads them whenever it is busy, and the login form is the first thing each of them types into. Each test
reads what a person reads: whether the workspace opened, or the form's fields as they were left.
"""

from __future__ import annotations

import asyncio

import pytest
from textual import events
from textual.widgets import Input
from tsbc._serve import PASSWORD, USER

from tsb_tui.app import TsbTuiApp
from tsb_tui.screens.login import LoginScreen
from tsb_tui.screens.terminal import TerminalScreen


def _keys(text: str) -> list[events.Key]:
    return [events.Key("space" if char == " " else char, char) for char in text]


def _tab() -> events.Key:
    return events.Key("tab", "\t")


def _shift_tab() -> events.Key:
    return events.Key("shift+tab", None)


def _enter() -> events.Key:
    return events.Key("enter", "\r")


def _held_until_typed(monkeypatch, keys: list[events.Key]) -> None:
    """A busy TUI, every run: each field holds the keys handed to it until the app has handed on the last of `keys`.
    Whatever moves the focus only once a field has handled its key then moves it after every key typed after that
    one was handed to the same field, as when they are read together. Without the hold it depends on scheduling: at
    80x24 the plain burst lost the race and at 160x45 it did not."""
    gate, last = asyncio.Event(), keys[-1]
    dispatch = Input._dispatch_message

    async def held(self, message) -> None:
        if isinstance(message, events.Key):
            await gate.wait()
        await dispatch(self, message)

    monkeypatch.setattr(Input, "_dispatch_message", held)
    on_event = TsbTuiApp.on_event

    async def handing_on(self, event) -> None:
        await on_event(self, event)
        if event is last:
            gate.set()

    monkeypatch.setattr(TsbTuiApp, "on_event", handing_on)


def _typed_at_once(app: TsbTuiApp, keys: list[events.Key]) -> None:
    """Every key posted at once, none awaited, as one read of the terminal delivers them. Pilot's `press` waits for the
    app to go idle after each key, so the focus has always moved before the next key, and the race never shows."""
    for key in keys:
        app.post_message(key)


def _form(app: TsbTuiApp) -> str:
    logins = [screen for screen in app.screen_stack if isinstance(screen, LoginScreen)]
    if not logins:
        return f"no login screen: {[type(screen).__name__ for screen in app.screen_stack]}"
    login = logins[-1]
    focused = login.focused.id if login.focused is not None else None
    return (f"username={login.query_one('#username', Input).value!r} "
            f"password={login.query_one('#password', Input).value!r} focused={focused}")


async def _logged_in(app: TsbTuiApp, pilot, wait_until) -> None:
    """The workspace is up and settled, as `workspace_support.login` waits for it."""
    try:
        await wait_until(pilot, lambda: isinstance(app.screen, TerminalScreen) and app.screen.is_mounted
                         and app.screen.sidebar is not None, "the workspace")
    except AssertionError:
        raise AssertionError(f"the login did not open the workspace; the form: {_form(app)}") from None
    await pilot.pause()


@pytest.mark.parametrize("size", [(80, 24), (160, 45)])
def test_the_username_tab_the_password_and_enter_typed_at_once_log_in(serve, monkeypatch, wait_until, size) -> None:
    async def check() -> None:
        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=size) as pilot:
            await wait_until(pilot, lambda: isinstance(app.screen, LoginScreen)
                             and getattr(app.focused, "id", None) == "username", "Login, the username focused")
            keys = [*_keys(USER), _tab(), *_keys(PASSWORD), _enter()]
            _held_until_typed(monkeypatch, keys)
            _typed_at_once(app, keys)
            await _logged_in(app, pilot, wait_until)

    asyncio.run(check())


def test_the_login_keys_typed_before_the_login_screen_is_up_log_in(serve, monkeypatch, wait_until) -> None:
    """The keys already waiting when the form appears, as when they are typed while the TUI is still starting: each
    lands where it would have landed with the form up."""
    keys = [*_keys(USER), _tab(), *_keys(PASSWORD), _enter()]
    _held_until_typed(monkeypatch, keys)

    class TypedAhead(TsbTuiApp):
        def on_mount(self) -> None:  # Textual runs TsbTuiApp.on_mount, which pushes Login, after this one
            _typed_at_once(self, keys)

    async def check() -> None:
        _serve_app, url = serve()
        app = TypedAhead(url)
        async with app.run_test(size=(80, 24)) as pilot:
            await _logged_in(app, pilot, wait_until)

    asyncio.run(check())


def test_shift_tab_typed_at_once_moves_back_before_the_next_keys(serve, monkeypatch, wait_until) -> None:
    """Tab, the password, Shift+Tab, the username, Enter: Shift+Tab moves back to the username before the keys after
    it, as Tab moves on."""

    async def check() -> None:
        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(80, 24)) as pilot:
            await wait_until(pilot, lambda: isinstance(app.screen, LoginScreen)
                             and getattr(app.focused, "id", None) == "username", "Login, the username focused")
            keys = [_tab(), *_keys(PASSWORD), _shift_tab(), *_keys(USER), _enter()]
            _held_until_typed(monkeypatch, keys)
            _typed_at_once(app, keys)
            await _logged_in(app, pilot, wait_until)

    asyncio.run(check())
