"""The New session dialog's login fields reached by keys alone: Enter in the username moves to the password, and
Enter in the password presses Create session, the same press the button takes (same path, same refusals).
Every secret here is synthetic."""

from __future__ import annotations

import asyncio

from test_new_session_login import (
    HALF_LOGIN,
    PASSWORD,
    USER,
    _creates,
    _gate_up,
    _half_login_calls,
    _me_reads,
    _open_dialog,
    _text,
)
from textual.widgets import Button, Input, Static

from tsb_tui.app import TsbTuiApp
from tsb_tui.screens.new_session import NewSessionScreen


def test_a_login_typed_and_entered_by_keys_creates_like_the_button(serve, wait_until) -> None:
    async def check() -> None:
        serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            dialog = await _open_dialog(app, pilot, wait_until, target="normal", target_type="ssh")
            await wait_until(pilot, lambda: _me_reads(serve_app) == 2, "the read of /auth/me")
            dialog.query_one("#login-user", Input).focus()
            await pilot.press(*USER)
            await pilot.press("enter")
            assert app.focused is dialog.query_one("#login-password", Input)
            assert _creates(serve_app) == [], "Enter in the username must only move on"
            await pilot.press(*PASSWORD)
            await pilot.press("enter")
            await wait_until(pilot, lambda: bool(_creates(serve_app)), "the create")
            body = _creates(serve_app)[-1]
            assert body["target_id"] == "normal" and body["connection"] == "new"
            assert body["login"] == {"user": USER, "auth": {"kind": "password", "password": PASSWORD}}
            await _gate_up(app, pilot, wait_until)

    asyncio.run(check())


def test_half_a_login_entered_by_keys_is_refused_before_any_call(serve, wait_until) -> None:
    async def check() -> None:
        serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            dialog = await _open_dialog(app, pilot, wait_until, target="normal", target_type="ssh")
            await wait_until(pilot, lambda: _me_reads(serve_app) == 2, "the read of /auth/me")
            before = len(_half_login_calls(serve_app.requests))
            dialog.query_one("#login-user", Input).focus()
            await pilot.press(*USER)
            await pilot.press("enter")
            await pilot.press("enter")  # the password is still empty
            await wait_until(pilot, lambda: _text(dialog.query_one("#new-session-error", Static)) == HALF_LOGIN,
                             "the half-login refusal")
            assert not dialog.query_one("#create-button", Button).disabled
            await pilot.pause(0.05)
            assert len(_half_login_calls(serve_app.requests)) == before
            assert _creates(serve_app) == [] and isinstance(app.screen, NewSessionScreen)

    asyncio.run(check())
