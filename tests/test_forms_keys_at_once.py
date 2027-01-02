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
import inspect

import pytest
from device_login_support import opened, pane_for, shape_frames, start
from import_support import open_import
from test_accounts_screen import AccountServe
from test_device_login_pane import _use_list_stub
from test_login_keys_at_once import _held_until_typed, _keys, _tab, _typed_at_once
from test_new_session_login import _creates, _open_dialog
from test_target_form import (
    back_on,
    last_body,
    open_editor,
    open_targets,
    posted,
    seed_shared,
    serve_one_vendor,
    vendor_ready,
)
from textual import events
from textual.widgets import Button, Checkbox, Input, RadioButton
from tsb_contract_client import Client
from workspace_support import fixture_login, open_new_session

from tsb_tui.app import TsbTuiApp
from tsb_tui.screens import (
    credentials,
    device_login,
    field_keys,
    replay_view,
    target_import,
    vault_prompts,
)
from tsb_tui.screens.accounts import AccountFormScreen
from tsb_tui.screens.credentials import KeyField, SaveLoginScreen
from tsb_tui.screens.field_keys import STILL_BUSY
from tsb_tui.screens.new_session import HALF_LOGIN, NEW_CONNECTION, NewSessionScreen
from tsb_tui.screens.replay_view import GoToDialog
from tsb_tui.screens.target_form import TargetFormScreen
from tsb_tui.screens.terminal import TerminalScreen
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

            def boxes_in_the_focus_chain() -> bool:
                # A box just mounted is in the focus chain before it is laid out, sorted by an empty region ahead of
                # the first box, so the chain read from the first box would miss it (tsb-tui #275).
                boxes = list(pane.query(".device-answer").results(Input))
                in_chain = [widget for widget in app.screen.focus_chain if widget in boxes]
                return len(boxes) == len(round_["prompts"]) and in_chain == boxes

            await wait_until(pilot, boxes_in_the_focus_chain, "every answer box in the focus chain, in its order")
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



# -- a submit that comes before a field has handled its keys: the three forms where a wrong read is silent --


HOLD_AT_MOST_S = 30.0


def _release_at_the_latest(gate: asyncio.Event) -> None:
    """A hold nothing released (the test failed first, or its releasing method is no longer called) is released after
    `HOLD_AT_MOST_S`: a held field blocks the app's shutdown, and the run would otherwise wait on it for ever."""
    asyncio.get_running_loop().call_later(HOLD_AT_MOST_S, gate.set)


def _hold_keys_until(monkeypatch, field_id: str | tuple[str, ...], form_class, submit: str) -> None:
    """The field `field_id` (or each of several) holds the keys handed to it until the form's `submit` method starts:
    a submit that comes right after the last key, before the field has handled it, every run. A submit that read, or
    decided, at once would see the field as it was."""
    gate = asyncio.Event()
    _release_at_the_latest(gate)
    held_ids = {field_id} if isinstance(field_id, str) else set(field_id)
    dispatch = Input._dispatch_message

    async def held(self, message) -> None:
        if isinstance(message, events.Key) and self.id in held_ids:
            await gate.wait()
        await dispatch(self, message)

    monkeypatch.setattr(Input, "_dispatch_message", held)
    real = getattr(form_class, submit)

    async def submitting(self, *args, **kwargs):
        gate.set()
        result = real(self, *args, **kwargs)
        return await result if inspect.isawaitable(result) else result

    monkeypatch.setattr(form_class, submit, submitting)


async def _append(app, pilot, wait_until, field: Input, before: str, typed: str) -> None:
    """The field holds `before` with the cursor at its end, focused, then `typed` is typed on after it."""
    field.focus()
    await wait_until(pilot, lambda: app.focused is field, f"{field.id} focused")
    field.value = before
    field.cursor_position = len(before)
    await pilot.pause()
    for char in typed:
        app.post_message(events.Key(char, char))


def test_the_target_form_tab_and_enter_typed_with_the_pattern_save_the_typed_pattern(serve, wait_until, monkeypatch):
    """The pattern edited to `^lab#$`, then Tab to Save and Enter, in one burst with the field late: the write carries
    `^lab#$`. With Tab moving the focus at once, Enter reached Save before the field had the text, and the write
    read `old#`, the pattern the form opened with, and sent no change (issue 197, item 1)."""
    serve_one_vendor(monkeypatch)

    async def check():
        server, url = serve()
        seed_shared(url, "t", vendor="fixture-vendor", prompt_pattern="old#")
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, view = await open_targets(app, pilot, wait_until)
            form = await open_editor(app, pilot, wait_until, view, "t")
            await vendor_ready(form, pilot, wait_until)
            field = form.query_one("#target-prompt-pattern", Input)
            field.focus()
            await wait_until(pilot, lambda: form.focused is field, "the pattern field focused")
            chain = form.focus_chain
            tabs = chain.index(form.query_one("#target-save", Button)) - chain.index(field)
            _hold_keys_until(monkeypatch, "target-prompt-pattern", TargetFormScreen, "save")
            for key in [*_keys("^lab#$"), *[_tab() for _ in range(tabs)], events.Key("enter", "\r")]:
                app.post_message(key)
            await back_on(app, pilot, wait_until, screen, form, "the save from Tab and Enter")
            body = last_body(server, "PUT", "/targets/t")
            assert body.get("prompt_pattern") == "^lab#$", f"the write sent {body}"
            assert len(posted(server, "PUT", "/targets/t")) == 1

    asyncio.run(check())


def test_save_login_saves_the_password_as_typed_when_save_comes_before_the_field_has_it(serve, wait_until,
                                                                                         monkeypatch) -> None:
    """The password typed on after `pass`, and Save pressed before the field has the rest: the login saved carries
    `password`. Read at once, it carried `pass`."""
    sent: list[dict] = []

    def recording(app, targets, username, **kwargs):
        sent.append({"targets": targets, "username": username, "password": kwargs.get("password")})

        async def saving():
            await asyncio.Event().wait()  # what is saved is what was handed here; the rest is not this test's

        return saving()

    monkeypatch.setattr(credentials, "save_login", recording)

    async def body(app, pilot, _workspace) -> None:
        app.push_screen(SaveLoginScreen(["normal"]))
        await wait_until(pilot, lambda: isinstance(app.screen, SaveLoginScreen) and bool(app.screen.query("#save-send")),
                         "the save login form")
        form = app.screen
        form.query_one("#save-username", Input).value = "oper"
        form.query_one("#save-reference", Input).value = "mine"
        _hold_keys_until(monkeypatch, "save-password", SaveLoginScreen, "_save")
        await _append(app, pilot, wait_until, form.query_one("#save-password", Input), "pass", "word")
        form.query_one("#save-send", Button).press()
        await wait_until(pilot, lambda: bool(sent), "the login handed to save")
        assert sent == [{"targets": ["normal"], "username": "oper", "password": "password"}], sent

    _logged_in(serve, body)


def test_the_account_form_creates_the_account_with_the_password_as_typed_when_confirm_comes_first(serve, wait_until,
                                                                                                   monkeypatch) -> None:
    """The new account's password typed on after `correct-horse-battery-`, and Confirm pressed before the field has the
    rest: the account is created with `correct-horse-battery-staple`, and logs in with it. Read at once, it was
    created with the first part alone, long enough for the core to take."""

    async def check() -> None:
        _server, url = serve(AccountServe())
        app = TsbTuiApp(url)
        async with app.run_test(size=SIZE) as pilot:
            await fixture_login(app, pilot)
            app.push_screen(AccountFormScreen("new", ""))
            await wait_until(pilot, lambda: isinstance(app.screen, AccountFormScreen)
                             and bool(app.screen.query("#account-confirm")), "the new account form")
            form = app.screen
            form.query_one("#account-username", Input).value = "typed-late"
            _hold_keys_until(monkeypatch, "account-password", AccountFormScreen, "submit")
            await _append(app, pilot, wait_until, form.query_one("#account-password", Input), "correct-horse-battery-",
                          "staple")
            form.query_one("#account-confirm", Button).press()
            try:
                await wait_until(pilot, lambda: app.screen is not form, "the account created and the form closed")
            except AssertionError:
                raise AssertionError(f"the form stayed open: {form.query_one('#account-form-status').render()!r}, "
                                     f"busy={form.busy}") from None
        Client(url).login("typed-late", "correct-horse-battery-staple")  # raises unless created with all of it

    asyncio.run(check())



def _type_into(field: Input, text: str) -> None:
    """Keys handed straight to `field`, as the app hands keys to the focused field."""
    for char in text:
        field.post_message(events.Key(char, char))


@pytest.mark.parametrize("path", ["row", "choice"])
def test_new_session_opens_with_the_login_as_typed_when_the_open_comes_before_the_fields_have_it(
        serve, wait_until, monkeypatch, path) -> None:
    """A login typed into both fields, and the row opened (Enter on it), or the ask's new-connection option chosen,
    before the fields have the keys: the create carries the typed login. Decided and read at once, the fields were
    empty, and the session opened with no login: TSB's stored one, not the one typed."""

    async def check() -> None:
        serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            dialog = await _open_dialog(app, pilot, wait_until, target="normal", target_type="ssh")
            if path == "choice":  # the ask an open on a target with a live session raises
                dialog._ask, dialog._ask_sel, dialog._ask_target = [(NEW_CONNECTION, ("new", None))], 0, "normal"
            _hold_keys_until(monkeypatch, ("login-user", "login-password"), NewSessionScreen, "action_act_row")
            _type_into(dialog.query_one("#login-user", Input), "oper")
            _type_into(dialog.query_one("#login-password", Input), "secret")
            opened = dialog.action_act_row()  # Enter on the row or the option: the action the binding runs
            if inspect.isawaitable(opened):
                await opened
            await wait_until(pilot, lambda: bool(_creates(serve_app)), "the create")
            body = _creates(serve_app)[-1]
            assert body.get("login") == {"user": "oper", "auth": {"kind": "password", "password": "secret"}}, body

    asyncio.run(check())


def test_enter_in_the_new_session_password_decides_on_the_login_as_typed(serve, wait_until, monkeypatch) -> None:
    """The user name typed, and Enter in the empty password field before the user field has the keys: the login is
    half typed, and the form says so. Decided at once, both fields looked empty, and Enter did nothing at all."""

    async def check() -> None:
        serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            dialog = await _open_dialog(app, pilot, wait_until, target="normal", target_type="ssh")
            password = dialog.query_one("#login-password", Input)
            password.focus()
            await wait_until(pilot, lambda: app.focused is password, "the password focused")
            _hold_keys_until(monkeypatch, "login-user", NewSessionScreen, "action_field_enter")  # the Enter key's entry
            _type_into(dialog.query_one("#login-user", Input), "oper")
            app.post_message(events.Key("enter", "\r"))  # through the app, as a typed key: its binding submits
            error = dialog.query_one("#new-session-error")
            await wait_until(pilot, lambda: HALF_LOGIN in str(error.render()), "the half-login refusal")
            assert not _creates(serve_app), "half a login reached the core"

    asyncio.run(check())


def test_add_target_from_new_session_prefills_the_address_as_typed(serve, wait_until, monkeypatch) -> None:
    """An address typed into the filter, and `a` before the filter has the keys: the target form opens with that
    address. Decided at once, the filter's text was still empty, and the form opened without it."""

    async def check() -> None:
        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            dialog = await _open_dialog(app, pilot, wait_until, target=None, target_type=None)
            _hold_keys_until(monkeypatch, "new-session-filter", NewSessionScreen, "action_add_target")
            _type_into(dialog.query_one("#new-session-filter", Input), "10.0.0.9")
            added = dialog.action_add_target()
            if inspect.isawaitable(added):
                await added
            await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen)
                             and bool(app.screen.query("#target-host")), "the target form")
            form = app.screen
            await vendor_ready(form, pilot, wait_until)
            assert form.query_one("#target-host", Input).value == "10.0.0.9"

    asyncio.run(check())


def test_create_session_acts_on_the_target_the_filter_typed_before_it_finds(serve, wait_until, monkeypatch) -> None:
    """The filter at `ns-`, with `ns-alpha` highlighted, then `beta` typed on and Create session pressed before the
    filter has the keys: the session is created on `ns-beta`, the one the filter now finds. After the wait the filter
    field had the text, but its change event still sat in the screen's queue behind the Create itself, so the create
    took the row highlighted before, `ns-alpha`."""

    async def check() -> None:
        serve_app, url = serve()
        for name in ("ns-alpha", "ns-beta"):
            seed_shared(url, name)
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await fixture_login(app, pilot)
            await open_new_session(app, pilot, wait_until)  # the Menu's own New session: it loads the inventory
            dialog = app.screen
            await wait_until(pilot, lambda: {"ns-alpha", "ns-beta"} <= {row.id for row in dialog._matched_rows()},
                             "the targets listed")
            await _append(app, pilot, wait_until, dialog.query_one("#new-session-filter", Input), "ns-", "")
            await wait_until(pilot, lambda: dialog._selected_id() == "ns-alpha", "ns-alpha highlighted by the filter")
            _hold_keys_until(monkeypatch, "new-session-filter", NewSessionScreen, "on_button_pressed")
            _type_into(dialog.query_one("#new-session-filter", Input), "beta")
            dialog.query_one("#create-button", Button).press()
            await wait_until(pilot, lambda: bool(_creates(serve_app)), "the create")
            assert _creates(serve_app)[-1]["target_id"] == "ns-beta", (
                f"created on {_creates(serve_app)[-1]['target_id']}, the filter `ns-beta` finds ns-beta")

    asyncio.run(check())


async def _new_session_filtered(app, pilot, wait_until, seeded: tuple[str, ...], text: str) -> NewSessionScreen:
    """New session opened as the Menu opens it, with `seeded` listed and the filter at `text`, handled."""
    await fixture_login(app, pilot)
    await open_new_session(app, pilot, wait_until)
    dialog = app.screen
    await wait_until(pilot, lambda: set(seeded) <= {row.id for row in dialog._matched_rows()}, "the targets listed")
    await _append(app, pilot, wait_until, dialog.query_one("#new-session-filter", Input), text, "")
    await wait_until(pilot, lambda: dialog._filter_text == text, f"the filter at {text!r}")
    return dialog


async def _run(action) -> None:
    result = action()
    if inspect.isawaitable(result):
        await result


def test_the_device_login_button_opens_the_target_the_filter_typed_before_it_finds(serve, wait_until, monkeypatch):
    """The filter at `ns-`, `ns-alpha` highlighted, then `beta` typed on and Device login pressed before the filter has
    the keys: the device login opens for `ns-beta`. Read at once, it opened for `ns-alpha`."""
    opened: list[str] = []
    monkeypatch.setattr(TerminalScreen, "open_device_login", lambda self, target, *args, **kwargs: opened.append(target))

    async def check() -> None:
        _serve_app, url = serve()
        for name in ("ns-alpha", "ns-beta"):
            seed_shared(url, name)
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            dialog = await _new_session_filtered(app, pilot, wait_until, ("ns-alpha", "ns-beta"), "ns-")
            await wait_until(pilot, lambda: dialog._selected_id() == "ns-alpha" and dialog.me_ready
                             and bool(dialog.query("#device-login-start")), "ns-alpha highlighted, the button up")
            _hold_keys_until(monkeypatch, "new-session-filter", NewSessionScreen, "on_button_pressed")
            _type_into(dialog.query_one("#new-session-filter", Input), "beta")
            dialog.query_one("#device-login-start", Button).press()
            await wait_until(pilot, lambda: bool(opened), "the device login opened")
            assert opened == ["ns-beta"], f"the device login opened for {opened}, the filter finds ns-beta"

    asyncio.run(check())


def test_esc_after_a_filter_typed_clears_it_and_keeps_new_session_open(serve, wait_until, monkeypatch) -> None:
    """A filter typed into an empty box, and Esc before the filter has the keys: Esc clears the filter, and New
    session stays. Decided at once, the filter looked empty, and Esc closed New session."""

    async def check() -> None:
        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await fixture_login(app, pilot)
            await open_new_session(app, pilot, wait_until)
            dialog = app.screen
            box = dialog.query_one("#new-session-filter", Input)
            await _append(app, pilot, wait_until, box, "", "")
            cancelled = _record_runs(monkeypatch, NewSessionScreen, "_cancel")
            _hold_keys_until(monkeypatch, "new-session-filter", NewSessionScreen, "action_cancel")
            _type_into(box, "norm")
            await _run(dialog.action_cancel)
            await wait_until(pilot, lambda: bool(cancelled), "the queued Esc to run")  # not only queued
            await pilot.pause()
            assert app.screen is dialog, "Esc closed New session with a filter typed"
            assert box.value == "" and dialog._filter_text == "", "Esc did not clear the filter"

    asyncio.run(check())


def test_a_row_move_after_a_filter_typed_moves_in_the_rows_the_filter_finds(serve, wait_until, monkeypatch) -> None:
    """The filter at `qq`, then `-x` typed on and Down pressed before the filter has the keys: the typed filter puts
    the highlight on its first match, `qq-x1`, and Down moves it to the next row the filter finds, `qqq-x3`. Moved
    at once, Down went through the rows `qq` found, to `qq-y2`, and the filter then put the highlight back on its
    first match: Down was lost. (Up from a typed filter's first match goes nowhere either way, so no test tells its
    two orders apart; it is settled the same way.)"""
    seeded = ("qq-x1", "qq-y2", "qqq-x3")

    async def check() -> None:
        _serve_app, url = serve()
        for name in seeded:
            seed_shared(url, name)
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            dialog = await _new_session_filtered(app, pilot, wait_until, seeded, "qq")
            assert [row.id for row in dialog._matched_rows()] == list(seeded), "the rows `qq` finds"
            await wait_until(pilot, lambda: dialog._selected_id() == "qq-x1", "the first row highlighted")
            _hold_keys_until(monkeypatch, "new-session-filter", NewSessionScreen, "action_row_down")
            _type_into(dialog.query_one("#new-session-filter", Input), "-x")
            await _run(dialog.action_row_down)
            await wait_until(pilot, lambda: dialog._filter_text == "qq-x", "the filter applied")
            await pilot.pause()
            assert dialog._selected_id() == "qqq-x3", f"the highlight is on {dialog._selected_id()}: Down was lost"

    asyncio.run(check())


# -- New session's actions: the fields as they stood when each came, one at a time, in order --


def test_a_key_typed_after_create_never_reaches_what_create_sends(serve, wait_until, monkeypatch) -> None:
    """The login typed, then Create session, then one more key typed into the password: the create carries the password
    as it stood at Create. Read once the fields had caught up, it carried the later key too."""
    real = NewSessionScreen.on_button_pressed

    def pressed_then_typed(self, event) -> None:
        real(self, event)
        if event.button.id == "create-button":
            _type_into(self.query_one("#login-password", Input), "X")  # typed after the action came

    monkeypatch.setattr(NewSessionScreen, "on_button_pressed", pressed_then_typed)

    async def check() -> None:
        serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            dialog = await _open_dialog(app, pilot, wait_until, target="normal", target_type="ssh")
            dialog.query_one("#login-user", Input).value = "oper"
            dialog.query_one("#login-password", Input).value = "secret"
            await pilot.pause()
            dialog.query_one("#create-button", Button).press()
            await wait_until(pilot, lambda: bool(_creates(serve_app)), "the create")
            assert _creates(serve_app)[-1]["login"]["auth"]["password"] == "secret"

    asyncio.run(check())


def test_enter_in_the_password_then_esc_creates_then_closes(serve, wait_until, monkeypatch) -> None:
    """Enter in the password, then Esc, both before the user field has its keys: the create runs first, with the login
    as typed, then Esc. Esc overtook it: the create Enter asked for was never made."""

    async def check() -> None:
        serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            dialog = await _open_dialog(app, pilot, wait_until, target="normal", target_type="ssh")
            password = dialog.query_one("#login-password", Input)
            password.value = "secret"
            password.focus()
            await wait_until(pilot, lambda: app.focused is password, "the password focused")
            _hold_keys_until(monkeypatch, "login-user", NewSessionScreen, "action_field_escape")  # the Esc key's entry
            _type_into(dialog.query_one("#login-user", Input), "oper")
            app.post_message(events.Key("enter", "\r"))
            app.post_message(events.Key("escape", "\x1b"))
            await wait_until(pilot, lambda: bool(_creates(serve_app)), "the create Enter asked for")
            assert [body["login"]["user"] for body in _creates(serve_app)] == ["oper"]

    asyncio.run(check())


def test_down_then_enter_back_to_back_open_the_row_down_moved_to_once(serve, wait_until) -> None:
    """Down and Enter typed together: Down moves the highlight, then Enter opens the row it moved to, once."""

    async def check() -> None:
        serve_app, url = serve()
        for name in ("ns-alpha", "ns-beta"):
            seed_shared(url, name)
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            dialog = await _new_session_filtered(app, pilot, wait_until, ("ns-alpha", "ns-beta"), "ns-")
            await wait_until(pilot, lambda: dialog._selected_id() == "ns-alpha", "ns-alpha highlighted")
            app.post_message(events.Key("down", None))
            app.post_message(events.Key("enter", "\r"))
            await wait_until(pilot, lambda: bool(_creates(serve_app)), "the create")
            await pilot.pause()
            assert [body["target_id"] for body in _creates(serve_app)] == ["ns-beta"]

    asyncio.run(check())


# -- a submit pressed, then Esc or Back before it has read its fields: the submit completes, Esc waits --


def _held(monkeypatch, *field_ids: str) -> asyncio.Event:
    """The fields hold the keys handed to them until the event returned is set."""
    gate = asyncio.Event()
    _release_at_the_latest(gate)
    dispatch = Input._dispatch_message

    async def held(self, message) -> None:
        if isinstance(message, events.Key) and self.id in field_ids:
            await gate.wait()
        await dispatch(self, message)

    monkeypatch.setattr(Input, "_dispatch_message", held)
    return gate


def _waiting(monkeypatch, module) -> list:
    """Filled once the form's submit is in its wait for the fields (`module.keys_handled` called)."""
    started: list = []
    wait = module.keys_handled

    async def waiting(fields):
        started.append(True)
        return await wait(fields)

    monkeypatch.setattr(module, "keys_handled", waiting)
    return started


async def _until(predicate, what: str, timeout_s: float = 10.0) -> None:
    """Bounded polling of the event loop alone: while a field is held, Pilot's pause waits on it."""
    deadline = asyncio.get_running_loop().time() + timeout_s
    while not predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError(f"timed out after {timeout_s:g}s waiting for {what}")
        await asyncio.sleep(0.01)


def test_save_login_back_while_save_waits_keeps_the_save(serve, wait_until, monkeypatch) -> None:
    """Save pressed, then Back before the password field has its keys: Back waits, the form stays, and the save goes
    on with the password as typed. Back went first and closed the form under the save still reading it."""
    sent: list[dict] = []

    def recording(app, targets, username, **kwargs):
        sent.append({"username": username, "password": kwargs.get("password")})

        async def saving():
            await asyncio.Event().wait()

        return saving()

    monkeypatch.setattr(credentials, "save_login", recording)

    async def body(app, pilot, _workspace) -> None:
        app.push_screen(SaveLoginScreen(["normal"]))
        await wait_until(pilot, lambda: isinstance(app.screen, SaveLoginScreen) and bool(app.screen.query("#save-send")),
                         "the save login form")
        form = app.screen
        form.query_one("#save-username", Input).value = "oper"
        form.query_one("#save-reference", Input).value = "mine"
        gate, started = _held(monkeypatch, "save-password"), _waiting(monkeypatch, credentials)
        try:
            _type_into(form.query_one("#save-password", Input), "secret")
            form.query_one("#save-send", Button).press()
            await _until(lambda: started, "the save waiting for its fields")
            form.action_back()
        finally:
            gate.set()
        await wait_until(pilot, lambda: bool(sent), "the login handed to save")
        assert sent == [{"username": "oper", "password": "secret"}]
        assert app.screen is form, "Back closed the form while its Save waited"

    _logged_in(serve, body)


def test_import_esc_while_preview_waits_keeps_the_preview(serve, wait_until, monkeypatch) -> None:
    """Preview pressed, then Esc before the path field has its keys: the preview runs and answers. Esc went first and
    closed the import, and the preview was dropped."""

    async def body(app, pilot, _workspace) -> None:
        screen = await open_import(app, pilot, wait_until, login=False)
        screen.query_one("#import-format RadioButton", RadioButton).value = True
        await wait_until(pilot, lambda: not screen.query_one("#import-preview", Button).disabled, "Preview enabled")
        answers = screen.answers
        gate, started = _held(monkeypatch, "import-path"), _waiting(monkeypatch, target_import)
        try:
            _type_into(screen.query_one("#import-path", Input), "/nonexistent/export.csv")
            screen.query_one("#import-preview", Button).press()
            await _until(lambda: started, "the preview waiting for its fields")
            screen.action_leave()
        finally:
            gate.set()
        await wait_until(pilot, lambda: screen.answers == answers + 1, "the preview answered")
        assert app.screen is screen, "Esc closed the import while a preview waited"

    _logged_in(serve, body)


def test_the_vault_passphrase_esc_while_continue_waits_keeps_continue(serve, wait_until, monkeypatch) -> None:
    """Continue pressed, then Esc before the fields have their keys: the passphrase typed is the answer. Esc went
    first, and the prompt answered nothing."""
    phrase = "correct horse battery staple"

    async def body(app, pilot, _workspace) -> None:
        screen = InitScreen()
        app.push_screen(screen)
        await wait_until(pilot, lambda: app.screen is screen and bool(screen.query("#vault-passphrase-again")),
                         "the passphrase form")
        answer = asyncio.ensure_future(screen.submitted())
        await pilot.pause()
        gate, started = _held(monkeypatch, "vault-passphrase", "vault-passphrase-again"), _waiting(monkeypatch,
                                                                                                vault_prompts)
        try:
            _type_into(screen.query_one("#vault-passphrase", Input), phrase)
            _type_into(screen.query_one("#vault-passphrase-again", Input), phrase)
            screen.query_one("#vault-continue", Button).press()
            await _until(lambda: started, "Continue waiting for its fields")
            screen.action_cancel()
        finally:
            gate.set()
        assert await asyncio.wait_for(answer, 10.0) == phrase

    _logged_in(serve, body)


def test_go_to_esc_while_go_waits_keeps_go(serve, wait_until, monkeypatch) -> None:
    """Enter in the time, then Esc before the frame field has its keys: Go to goes to the frame typed. Esc went first,
    closed the dialog with nothing, and Go then dismissed it a second time."""

    async def body(app, pilot, workspace) -> None:
        chosen: list = []
        dialog = GoToDialog(workspace, {"start": "2027-01-15T08:00:00Z", "end": "2027-01-15T09:00:00Z"})
        app.push_screen(dialog, chosen.append)
        await wait_until(pilot, lambda: app.screen is dialog and bool(dialog.query("#goto-frame")), "Go to…")
        field = dialog.query_one("#goto-time", Input)
        field.focus()
        await wait_until(pilot, lambda: app.focused is field, "the time field focused")
        gate, started = _held(monkeypatch, "goto-frame"), _waiting(monkeypatch, replay_view)
        try:
            _type_into(dialog.query_one("#goto-frame", Input), "4")  # held: Enter comes from the time field
            app.post_message(events.Key("enter", "\r"))
            await _until(lambda: started, "Go waiting for its fields")
            dialog.action_close()
        finally:
            gate.set()
        await wait_until(pilot, lambda: bool(chosen), "Go to answered")
        await pilot.pause()
        assert chosen == [("index", 4)], chosen

    _logged_in(serve, body)


@pytest.mark.parametrize("then", ["esc", "login_ended"])
def test_the_device_login_user_submitted_keeps_its_place_or_sends_nothing_once_ended(wait_until, monkeypatch, then):
    """The user submitted before the field has its keys. Esc meanwhile waits: the login goes on, and Esc works once it
    has. If the login ends meanwhile (the core can end it), nothing is sent. Esc went first and cancelled, and the
    user was still sent; and an ended login was sent the user too, its state checked only before the wait."""
    round_ = next(frame for frame in shape_frames("device_login_prompt", method="keyboard-interactive")
                  if frame["prompts"])

    async def check() -> None:
        _use_list_stub(monkeypatch)
        async with opened(wait_until, rounds=[round_]) as (_app, pilot, _screen, dialog, _stub):
            pane = await pane_for(dialog, pilot, wait_until)
            gate, started = _held(monkeypatch, "device-user"), _waiting(monkeypatch, device_login)
            try:
                _type_into(pane.query_one("#device-user", Input), "fixture-account")
                submitting = asyncio.ensure_future(pane.submit_user())
                await _until(lambda: started, "the user waiting for its field")
                if then == "esc":
                    pane.post_message(events.Key("escape", "\x1b"))
                    await asyncio.sleep(0.05)
                else:
                    monkeypatch.setattr(pane, "_live", lambda: False)  # the core ended the login meanwhile
            finally:
                gate.set()
            await asyncio.wait_for(submitting, 10.0)
            if then == "esc":
                assert not pane.cancelled, "Esc cancelled the login while the user it was sent waited"
                assert pane._login_task is not None, "the user was not sent"
            else:
                assert pane._login_task is None, "an ended login was sent the user"

    asyncio.run(check())


def test_a_filter_key_after_two_queued_actions_waits_its_turn(serve, wait_until, monkeypatch) -> None:
    """Down and Create queued (the user field still catching up), then a filter key: both act on the selection the keys
    before them left, so the session is created on `ns-beta`, where Down moved. Applied at once, the later filter key
    reset the highlight between the two, and Create took `ns-alpha`."""
    changes: list[str] = []
    changed = NewSessionScreen.on_input_changed

    def recorded(self, event) -> None:
        changes.append(event.input.id)
        changed(self, event)

    monkeypatch.setattr(NewSessionScreen, "on_input_changed", recorded)

    async def check() -> None:
        serve_app, url = serve()
        for name in ("ns-alpha", "ns-beta"):
            seed_shared(url, name)
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            dialog = await _new_session_filtered(app, pilot, wait_until, ("ns-alpha", "ns-beta"), "ns-")
            await wait_until(pilot, lambda: dialog._selected_id() == "ns-alpha", "ns-alpha highlighted")
            dialog.query_one("#login-password", Input).value = "secret"
            await pilot.pause()
            gate = _held(monkeypatch, "login-user")
            try:
                _type_into(dialog.query_one("#login-user", Input), "oper")  # held: the actions' snapshots wait
                dialog.action_row_down()
                dialog.on_button_pressed(Button.Pressed(dialog.query_one("#create-button", Button)))
                changes.clear()
                _type_into(dialog.query_one("#new-session-filter", Input), "x")  # after both actions
                await _until(lambda: "new-session-filter" in changes, "the filter key's change handled")
            finally:
                gate.set()
            await wait_until(pilot, lambda: bool(_creates(serve_app)), "the create")
            assert [body["target_id"] for body in _creates(serve_app)] == ["ns-beta"]

    asyncio.run(check())


# -- every exit clears the busy flag: an error in the wait, and in the work --


def _raising(*args, **kwargs):
    raise RuntimeError("raised for the test")


async def _raising_async(*args, **kwargs):
    raise RuntimeError("raised for the test")


@pytest.mark.parametrize("where", ["wait", "work"])
def test_import_preview_frees_the_screen_on_an_error(serve, wait_until, monkeypatch, where) -> None:
    async def body(app, pilot, _workspace) -> None:
        screen = await open_import(app, pilot, wait_until, login=False)
        if where == "wait":
            monkeypatch.setattr(target_import, "keys_handled", _raising_async)
        else:
            monkeypatch.setattr(screen, "_format", _raising)
        screen.busy = True  # as the Preview press sets it
        with pytest.raises(RuntimeError):
            await screen.preview()
        assert screen.busy is False, "the import stayed busy after an error"

    _logged_in(serve, body)


@pytest.mark.parametrize("where", ["wait", "work"])
def test_save_login_frees_the_form_on_an_error(serve, wait_until, monkeypatch, where) -> None:
    async def body(app, pilot, _workspace) -> None:
        app.push_screen(SaveLoginScreen(["normal"]))
        await wait_until(pilot, lambda: isinstance(app.screen, SaveLoginScreen) and bool(app.screen.query("#save-send")),
                         "the save login form")
        form = app.screen
        if where == "wait":
            monkeypatch.setattr(credentials, "keys_handled", _raising_async)
        else:
            monkeypatch.setattr(credentials, "check_login", _raising)
        form._submitting = True  # as the Save press sets it
        with pytest.raises(RuntimeError):
            await form._save()
        assert form._submitting is False, "Save login stayed busy after an error"

    _logged_in(serve, body)


@pytest.mark.parametrize("where", ["wait", "work"])
def test_the_vault_passphrase_frees_the_prompt_on_an_error(serve, wait_until, monkeypatch, where) -> None:
    async def body(app, pilot, _workspace) -> None:
        screen = InitScreen()
        app.push_screen(screen)
        await wait_until(pilot, lambda: app.screen is screen and bool(screen.query("#vault-continue")), "the prompt")
        answer = asyncio.ensure_future(screen.submitted())
        await pilot.pause()
        if where == "wait":
            monkeypatch.setattr(vault_prompts, "keys_handled", _raising_async)
        else:
            monkeypatch.setattr(screen, "_entry", _raising)
        with pytest.raises(RuntimeError):
            await screen._submit()
        assert screen._pending is False, "the prompt stayed pending after an error"
        answer.cancel()

    _logged_in(serve, body)


@pytest.mark.parametrize("where", ["wait", "work"])
def test_go_to_frees_the_dialog_on_an_error(serve, wait_until, monkeypatch, where) -> None:
    async def body(app, pilot, workspace) -> None:
        dialog = GoToDialog(workspace, {"start": "2027-01-15T08:00:00Z", "end": "2027-01-15T09:00:00Z"})
        app.push_screen(dialog)
        await wait_until(pilot, lambda: app.screen is dialog and bool(dialog.query("#goto-frame")), "Go to…")
        if where == "wait":
            monkeypatch.setattr(replay_view, "keys_handled", _raising_async)
        else:
            monkeypatch.setattr(replay_view, "parse_goto", _raising)
        with pytest.raises(RuntimeError):
            await dialog._go()
        assert dialog._pending is False, "Go to stayed pending after an error"

    _logged_in(serve, body)


@pytest.mark.parametrize("where", ["wait", "work"])
def test_the_device_login_pane_frees_itself_on_an_error(wait_until, monkeypatch, where) -> None:
    round_ = next(frame for frame in shape_frames("device_login_prompt", method="keyboard-interactive")
                  if frame["prompts"])

    async def check() -> None:
        _use_list_stub(monkeypatch)
        async with opened(wait_until, rounds=[round_]) as (_app, pilot, _screen, dialog, _stub):
            pane = await pane_for(dialog, pilot, wait_until)
            pane.query_one("#device-user", Input).value = "fixture-account"
            if where == "wait":
                monkeypatch.setattr(device_login, "keys_handled", _raising_async)
            else:
                monkeypatch.setattr(pane, "_submit_user_read", _raising)
            with pytest.raises(RuntimeError):
                await pane.submit_user()
            assert pane._pending is False, "the pane stayed pending after an error"

    asyncio.run(check())


# -- New session's queue: choices at the press, nothing kept, the bound from the queueing, Esc's clear in order --


def _record_runs(monkeypatch, cls, name: str) -> list:
    """Filled each time `cls.name` has run to its end."""
    ran: list = []
    real = getattr(cls, name)

    def recorded(self, *args, **kwargs):
        result = real(self, *args, **kwargs)
        ran.append(True)
        return result

    monkeypatch.setattr(cls, name, recorded)
    return ran


async def _queue_behind_a_held_filter(monkeypatch, dialog) -> asyncio.Event:
    """The filter holds `normal` typed into it (it still finds the prefilled target), so the actions queued next wait
    for it; set the event returned to let it go."""
    gate = _held(monkeypatch, "new-session-filter")
    _type_into(dialog.query_one("#new-session-filter", Input), "normal")
    return gate


def _create_pressed(dialog) -> None:
    dialog.on_button_pressed(Button.Pressed(dialog.query_one("#create-button", Button)))


def test_a_create_queued_on_reuse_reuses_though_a_login_typed_after_it_switches_the_radio(serve, wait_until,
                                                                                          monkeypatch) -> None:
    """Reuse chosen and no login, Create queued, then a login typed, which switches the radio to New: the create
    reuses, as chosen when it came. Read live, the radio said New, and the create opened a new connection."""

    async def check() -> None:
        serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            dialog = await _open_dialog(app, pilot, wait_until, target="normal", target_type="ssh")
            dialog.query_one("#conn-new", RadioButton).value = False
            dialog.query_one("#conn-reuse", RadioButton).value = True
            await pilot.pause()
            gate = await _queue_behind_a_held_filter(monkeypatch, dialog)
            try:
                _create_pressed(dialog)
                _type_into(dialog.query_one("#login-user", Input), "oper")
                _type_into(dialog.query_one("#login-password", Input), "secret")
                await _until(lambda: dialog.query_one("#conn-new", RadioButton).value, "the radio switched to New")
            finally:
                gate.set()
            await wait_until(pilot, lambda: bool(_creates(serve_app)), "the create")
            body = _creates(serve_app)[-1]
            assert body["connection"] == "reuse" and "login" not in body, body

    asyncio.run(check())


def test_remember_ticked_after_create_changes_nothing_for_it(serve, wait_until, monkeypatch) -> None:
    """The login typed, Create queued, then Remember ticked: the create does not remember the login. Read live, the
    later tick made it remember."""
    remembered: list = []
    done = NewSessionScreen._on_create_done

    def recording(self, created, login=None):
        remembered.append(login)
        return done(self, created, login)

    monkeypatch.setattr(NewSessionScreen, "_on_create_done", recording)

    async def check() -> None:
        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            dialog = await _open_dialog(app, pilot, wait_until, target="normal", target_type="ssh")
            dialog.query_one("#login-user", Input).value = "oper"
            dialog.query_one("#login-password", Input).value = "secret"
            await pilot.pause()
            gate = await _queue_behind_a_held_filter(monkeypatch, dialog)
            try:
                _create_pressed(dialog)
                await asyncio.sleep(0)
                dialog.query_one("#login-remember", Checkbox).value = True  # after the press
            finally:
                gate.set()
            await wait_until(pilot, lambda: bool(remembered), "the create answered")
            assert remembered == [None], "a Remember ticked after Create was taken for it"

    asyncio.run(check())


def test_the_runner_keeps_no_snapshot_once_its_action_is_done(serve, wait_until) -> None:
    """A password typed, then an action: once it is done the runner holds nothing of the fields as they stood, the
    password among them, until the next action."""

    async def check() -> None:
        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            dialog = await _open_dialog(app, pilot, wait_until, target="normal", target_type="ssh")
            dialog.query_one("#login-password", Input).value = "a-secret-typed"
            await pilot.pause()
            moved: list = []
            row_down = dialog._row_down
            dialog._row_down = lambda: (row_down(), moved.append(True))
            dialog.action_row_down()
            await wait_until(pilot, lambda: bool(moved), "the action done")
            await pilot.pause()
            runner = next(worker for worker in app.workers if worker.group == "new-session-actions")
            held = _frame_locals(runner, "_run_actions")
            assert dialog._snap is None
            assert "a-secret-typed" not in repr(held), f"the runner still holds the snapshot: {held}"

    asyncio.run(check())


def _frame_locals(worker, function: str) -> dict:
    """The locals of `function`'s frame in the worker's coroutine chain."""
    coro = worker._task.get_coro()
    while coro is not None:
        frame = getattr(coro, "cr_frame", None)
        if frame is not None and frame.f_code.co_name == function:
            return dict(frame.f_locals)
        coro = getattr(coro, "cr_await", None)
    raise AssertionError(f"no {function} frame in the worker")


def test_actions_queued_behind_a_late_field_read_nothing_past_the_bound_from_their_queueing(serve, wait_until,
                                                                                            monkeypatch) -> None:
    """Down and Create queued behind a held field, which resumes after the bound: neither acts and nothing is sent,
    each past its bound counted from when it was queued. Counted from the await, Create behind the timed-out Down got
    a bound of its own, and sent once the field resumed."""
    monkeypatch.setattr(field_keys, "KEYS_HANDLED_WITHIN_S", 0.5)

    async def check() -> None:
        serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            dialog = await _open_dialog(app, pilot, wait_until, target="normal", target_type="ssh")
            gate = await _queue_behind_a_held_filter(monkeypatch, dialog)
            try:
                dialog.action_row_down()
                _create_pressed(dialog)
                await asyncio.sleep(0.75)  # past both bounds from the queueing, inside the second counted from its await
            finally:
                gate.set()
            await _until(lambda: dialog._actions.empty(), "the queue worked through")
            await pilot.pause()
            await asyncio.sleep(0.3)
            assert not _creates(serve_app), "a Create past its bound sent"
            assert STILL_BUSY in str(dialog.query_one("#new-session-error").render())

    asyncio.run(check())


def test_a_second_queued_esc_closes_new_session(serve, wait_until, monkeypatch) -> None:
    """A filter typed, then Esc twice, both queued: the first clears the filter, the second closes New session. The
    second saw the text its snapshot held and cleared it again."""

    async def check() -> None:
        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await fixture_login(app, pilot)
            workspace = app.screen
            await open_new_session(app, pilot, wait_until)
            dialog = app.screen
            await _append(app, pilot, wait_until, dialog.query_one("#new-session-filter", Input), "xq", "")
            await wait_until(pilot, lambda: dialog._filter_text == "xq", "the filter at xq")
            gate = _held(monkeypatch, "login-user")
            try:
                _type_into(dialog.query_one("#login-user", Input), "o")  # held: both Esc wait for it
                dialog.action_cancel()
                dialog.action_cancel()
            finally:
                gate.set()
            await wait_until(pilot, lambda: app.screen is workspace, "the second Esc to close New session")

    asyncio.run(check())


def test_a_create_whose_fields_caught_up_only_after_its_bound_sends_nothing(serve, wait_until, monkeypatch) -> None:
    """Down queued with a long bound, then Create with a short one, both behind a held field that resumes after the
    short bound but before Down is done: Create's fields have caught up by its turn, but past its deadline, so it
    reads nothing and sends nothing. Checked only while a field still waited, the deadline was skipped, and it sent."""

    async def check() -> None:
        serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            dialog = await _open_dialog(app, pilot, wait_until, target="normal", target_type="ssh")
            gate = await _queue_behind_a_held_filter(monkeypatch, dialog)
            try:
                monkeypatch.setattr(field_keys, "KEYS_HANDLED_WITHIN_S", 5.0)
                dialog.action_row_down()  # waits for the field within its long bound
                monkeypatch.setattr(field_keys, "KEYS_HANDLED_WITHIN_S", 0.3)
                _create_pressed(dialog)
                await asyncio.sleep(0.6)  # past Create's deadline; the field resumes now, before Down is done
            finally:
                gate.set()
            await _until(lambda: dialog._actions.empty(), "the queue worked through")
            await pilot.pause()
            await asyncio.sleep(0.3)
            assert not _creates(serve_app), "a Create that reached its turn past its deadline sent"
            assert STILL_BUSY in str(dialog.query_one("#new-session-error").render())

    asyncio.run(check())


def test_an_edit_back_to_the_same_text_between_two_esc_is_cleared_again(serve, wait_until, monkeypatch) -> None:
    """`xq` typed, Esc queued, then an edit to `xqz` and back to `xq`, then Esc again: the second Esc clears the text
    typed after the first, and New session stays. Told apart by the text alone, the second Esc's `xq` read as the
    first's, and it closed."""

    async def check() -> None:
        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await fixture_login(app, pilot)
            await open_new_session(app, pilot, wait_until)
            dialog = app.screen
            box = dialog.query_one("#new-session-filter", Input)
            await _append(app, pilot, wait_until, box, "xq", "")
            await wait_until(pilot, lambda: dialog._filter_text == "xq", "the filter at xq")
            cancelled = _record_runs(monkeypatch, NewSessionScreen, "_cancel")
            gate = _held(monkeypatch, "login-user")
            try:
                _type_into(dialog.query_one("#login-user", Input), "o")  # held: both Esc wait for it
                # In one step, as keys read together: Esc, an edit to `xqz` and back to `xq` in the filter's own order
                # (queued on the field, as its keys are), then Esc. The second Esc's snapshot reads `xq` after the
                # edit; the edit's changes reach the queue only after it.
                dialog.action_cancel()
                box.call_later(setattr, box, "value", "xqz")
                box.call_later(setattr, box, "value", "xq")
                dialog.action_cancel()
                edited = asyncio.Event()
                box.call_later(edited.set)  # after the edit and the second Esc's snapshot, in the field's order
                await asyncio.wait_for(edited.wait(), 10.0)
            finally:
                gate.set()
            await wait_until(pilot, lambda: len(cancelled) == 2 or app.screen is not dialog, "both Esc to run")
            assert app.screen is dialog, "the second Esc closed New session over the text typed after the first"
            assert box.value == "", "the second Esc did not clear the text typed after the first"

    asyncio.run(check())


def test_text_typed_after_a_queued_esc_stays_and_applies(serve, wait_until, monkeypatch) -> None:
    """`xq` typed, Esc queued behind a held field, then the filter edited to `xqz` before the Esc runs: the Esc clears
    only what it saw, so `xqz` stays in the field and filters the list, and New session stays. Cleared live whatever
    came after, the later text was wiped."""

    async def check() -> None:
        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await fixture_login(app, pilot)
            await open_new_session(app, pilot, wait_until)
            dialog = app.screen
            box = dialog.query_one("#new-session-filter", Input)
            await _append(app, pilot, wait_until, box, "xq", "")
            await wait_until(pilot, lambda: dialog._filter_text == "xq", "the filter at xq")
            cancelled = _record_runs(monkeypatch, NewSessionScreen, "_cancel")
            gate = _held(monkeypatch, "login-user")
            try:
                _type_into(dialog.query_one("#login-user", Input), "o")  # held: the Esc waits for it
                dialog.action_cancel()  # its snapshot of the filter, `xq`, is read in the filter's order, first
                box.call_later(setattr, box, "value", "xqz")  # the edit after it, in the filter's own order
                await _until(lambda: box.value == "xqz", "the edit after the Esc")
            finally:
                gate.set()
            await wait_until(pilot, lambda: len(cancelled) == 1, "the Esc to run")
            await pilot.pause()  # any change the Esc made to the field is queued behind it by now
            done = asyncio.Event()
            dialog._settled(done.set)  # runs after everything queued before it
            await asyncio.wait_for(done.wait(), 10.0)
            assert app.screen is dialog, "the Esc closed New session"
            assert box.value == "xqz", "the Esc wiped the text typed after it"
            assert dialog._filter_text == "xqz", "the text typed after the Esc was not applied"

    asyncio.run(check())
