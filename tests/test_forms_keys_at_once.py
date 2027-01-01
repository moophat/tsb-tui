"""Each form with several fields, filled through Tab in one burst (tsb-tui #270, the race #218 fixed on the login).

Textual's own Tab and Shift+Tab move the focus only once the key has gone through the focused field, and the app has by
then handed the keys read with it to that same field: typed at once (a paste, drive, a check's keys, or keys a busy TUI
reads together), everything after the first Tab went into the first field. Each form binds Tab and Shift+Tab as
priority bindings (`screens/tab_keys.py`), so the focus moves before the next key is handed on.

Why these matter (Rule 9): a form is where an operator or a script types several things in a row, and a field that
takes the next field's text (a password in a user box, a port in a host) fails or, worse, is saved. Each test reads the
fields as the form holds them after the burst. The losing order is forced as in `test_login_keys_at_once.py`: every
field holds the keys handed to it until the app has handed on the last one.
"""

from __future__ import annotations

import asyncio

import pytest
from device_login_support import opened, shape_frames, start
from import_support import open_import
from test_device_login_pane import _use_list_stub
from test_login_keys_at_once import _held_until_typed, _keys, _tab, _typed_at_once
from textual.widgets import Input, RadioButton
from workspace_support import fixture_login

from tsb_tui.app import TsbTuiApp
from tsb_tui.screens.accounts import AccountFormScreen
from tsb_tui.screens.credentials import KeyField, SaveLoginScreen
from tsb_tui.screens.new_session import NewSessionScreen
from tsb_tui.screens.replay_view import GoToDialog
from tsb_tui.screens.target_form import TargetFormScreen
from tsb_tui.screens.vault_prompts import InitScreen

SIZE = (160, 45)


def _text_field(widget) -> bool:
    return isinstance(widget, (Input, KeyField))


async def _fill_through_tab(app, pilot, monkeypatch, wait_until, first, scope=None) -> None:
    """Focus `first`, then type a text of its own into each text field of the focus chain from it to the last one,
    with a Tab after each field and past every other control, as one burst with the losing order forced. Each field
    must then hold its own text. The fields are emptied first: a field with text selects it all when it takes the
    focus, so what is typed replaces it, and these tests are about where each key lands. `scope` keeps the chain to one
    container's widgets."""
    chain = [widget for widget in first.screen.focus_chain
             if scope is None or widget is scope or scope in widget.ancestors]
    chain = chain[chain.index(first):]
    for widget in chain:
        if isinstance(widget, KeyField):
            widget.clear()
        elif isinstance(widget, Input):
            widget.value = ""
    first.focus()
    await wait_until(pilot, lambda: app.focused is first, f"{first.id or first!r} focused")
    last = max(index for index, widget in enumerate(chain) if _text_field(widget))
    fields: list[tuple[str, object, str]] = []  # (name, field, the text it must hold)
    keys = []
    for index, widget in enumerate(chain[:last + 1]):
        if _text_field(widget):
            text = str(len(fields) + 1) * 2
            fields.append((widget.id or f"{type(widget).__name__}[{index}]", widget, text))
            keys += _keys(text)
        if index < last:
            keys.append(_tab())
    assert len(fields) >= 2, f"fewer than two text fields from {first!r}: {chain}"
    _held_until_typed(monkeypatch, keys)
    _typed_at_once(app, keys)
    total = sum(len(wanted) for _, _, wanted in fields)
    try:
        await wait_until(pilot, lambda: sum(len(field.value) for _, field, _ in fields) == total, "every key typed")
    except AssertionError:
        raise AssertionError(f"not every key was typed; the fields: {({n: f.value for n, f, _ in fields})}, "
                             f"focused: {app.focused!r}") from None
    held = {name: field.value for name, field, _ in fields}
    assert held == {name: wanted for name, _, wanted in fields}, f"the fields after the burst: {held}"


def _logged_in(serve, body) -> None:
    async def check() -> None:
        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=SIZE) as pilot:
            workspace = await fixture_login(app, pilot)
            await body(app, pilot, workspace)

    asyncio.run(check())


def test_the_target_form_fields_typed_at_once_each_hold_their_own(serve, monkeypatch, wait_until) -> None:
    async def body(app, pilot, _workspace) -> None:
        app.push_screen(TargetFormScreen())
        await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen) and bool(app.screen.query("#target-name")),
                         "the new target form")
        await _fill_through_tab(app, pilot, monkeypatch, wait_until, app.screen.query_one("#target-name", Input))

    _logged_in(serve, body)


@pytest.mark.parametrize("kind", ["password", "key"])
def test_the_save_login_form_fields_typed_at_once_each_hold_their_own(serve, monkeypatch, wait_until, kind) -> None:
    """Both kinds: a password, and a key with the masked key field among the fields."""

    async def body(app, pilot, _workspace) -> None:
        app.push_screen(SaveLoginScreen(["normal"]))
        await wait_until(pilot, lambda: isinstance(app.screen, SaveLoginScreen) and bool(app.screen.query("#save-send")),
                         "the save login form")
        form = app.screen
        if kind == "key":
            form.query_one("#kind-key", RadioButton).value = True
            await wait_until(pilot, lambda: form.query_one("#save-key-group").display, "the key fields")
        await _fill_through_tab(app, pilot, monkeypatch, wait_until, form.query_one("#save-targets", Input))

    _logged_in(serve, body)


def test_the_target_import_fields_typed_at_once_each_hold_their_own(serve, monkeypatch, wait_until) -> None:
    async def body(app, pilot, _workspace) -> None:
        screen = await open_import(app, pilot, wait_until, login=False)
        await _fill_through_tab(app, pilot, monkeypatch, wait_until, screen.query_one("#import-path", Input))

    _logged_in(serve, body)


def test_the_new_session_fields_typed_at_once_each_hold_their_own(serve, monkeypatch, wait_until) -> None:
    async def body(app, pilot, workspace) -> None:
        workspace._new_session_dialog(None, "ssh")
        await wait_until(pilot, lambda: isinstance(app.screen, NewSessionScreen) and bool(app.screen.query("#login-user")),
                         "the New session dialog")
        await _fill_through_tab(app, pilot, monkeypatch, wait_until, app.screen.query_one("#new-session-filter", Input))

    _logged_in(serve, body)


def test_the_device_login_answers_typed_at_once_each_hold_their_own(monkeypatch, wait_until) -> None:
    """A round of several prompts: one box per prompt, filled through Tab."""
    round_ = next(frame for frame in shape_frames("device_login_prompt", method="keyboard-interactive")
                  if len(frame["prompts"]) >= 2)

    async def check() -> None:
        _use_list_stub(monkeypatch)
        async with opened(wait_until, rounds=[round_]) as (app, pilot, _screen, dialog, _stub):
            pane = await start(dialog, pilot, wait_until)
            await wait_until(pilot, lambda: len(pane.query(".device-answer")) == len(round_["prompts"]), "the boxes")
            first = next(iter(pane.query(".device-answer").results(Input)))
            await _fill_through_tab(app, pilot, monkeypatch, wait_until, first, scope=pane)

    asyncio.run(check())


def test_the_account_form_fields_typed_at_once_each_hold_their_own(serve, monkeypatch, wait_until) -> None:
    async def body(app, pilot, _workspace) -> None:
        app.push_screen(AccountFormScreen("new", "subject"))
        await wait_until(pilot, lambda: isinstance(app.screen, AccountFormScreen)
                         and bool(app.screen.query("#account-confirm")), "the new account form")
        await _fill_through_tab(app, pilot, monkeypatch, wait_until, app.screen.query_one("#account-username", Input))

    _logged_in(serve, body)


def test_the_vault_passphrase_fields_typed_at_once_each_hold_their_own(serve, monkeypatch, wait_until) -> None:
    """The first passphrase and its confirmation (`InitScreen`, the two-field form of `PassphraseScreen`)."""

    async def body(app, pilot, _workspace) -> None:
        app.push_screen(InitScreen())
        await wait_until(pilot, lambda: isinstance(app.screen, InitScreen)
                         and bool(app.screen.query("#vault-passphrase-again")), "the passphrase form")
        await _fill_through_tab(app, pilot, monkeypatch, wait_until, app.screen.query_one("#vault-passphrase", Input))

    _logged_in(serve, body)


def test_the_go_to_fields_typed_at_once_each_hold_their_own(serve, monkeypatch, wait_until) -> None:
    async def body(app, pilot, workspace) -> None:
        app.push_screen(GoToDialog(workspace, {"start": "2027-01-15T08:00:00Z", "end": "2027-01-15T09:00:00Z"}))
        await wait_until(pilot, lambda: isinstance(app.screen, GoToDialog) and bool(app.screen.query("#goto-frame")),
                         "Go to…")
        await _fill_through_tab(app, pilot, monkeypatch, wait_until, app.screen.query_one("#goto-time", Input))

    _logged_in(serve, body)
