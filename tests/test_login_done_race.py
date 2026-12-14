"""A login's completion can run after the login screen was replaced (a 401 elsewhere, a sign-out, a second screen):
clearing the password must not need the screen to still be mounted, and must still happen on the ordinary path."""

from __future__ import annotations

import asyncio

from textual.screen import Screen
from textual.widgets import Input
from tsbc._serve import PASSWORD, USER

from tsb_tui.app import TsbTuiApp
from tsb_tui.screens.login import LoginScreen

PRINCIPAL = {"username": "fixture-account", "locks": None}


def test_a_login_completing_after_the_screen_was_replaced_does_not_crash(serve, wait_until) -> None:
    async def check() -> None:
        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(80, 24)) as pilot:
            await wait_until(pilot, lambda: isinstance(app.screen, LoginScreen), "the login screen")
            login = app.screen
            login.query_one("#password", Input).value = "FIXTURE-NOT-A-PASSWORD"
            await app.switch_screen(Screen())
            await wait_until(pilot, lambda: not login.is_attached, "the login screen gone")
            # The login itself succeeded (so the follow-up /auth/me does too); only the screen is gone.
            principal = await asyncio.to_thread(app.client.login, USER, PASSWORD)
            login._on_login_done(principal)  # NoMatches on #password before the fix
            await pilot.pause(0.2)
            assert app.username == USER

    asyncio.run(check())


def test_a_login_completing_on_the_screen_clears_the_password(serve, wait_until) -> None:
    async def check() -> None:
        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(80, 24)) as pilot:
            await wait_until(pilot, lambda: isinstance(app.screen, LoginScreen), "the login screen")
            login = app.screen
            box = login.query_one("#password", Input)
            box.value = "FIXTURE-NOT-A-PASSWORD"
            login._on_login_done(PRINCIPAL)
            assert box.value == ""

    asyncio.run(check())


def test_a_login_error_arriving_after_the_screen_was_replaced_does_not_crash(serve, wait_until) -> None:
    async def check() -> None:
        from tsb_contract_client import ApiError

        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(80, 24)) as pilot:
            await wait_until(pilot, lambda: isinstance(app.screen, LoginScreen), "the login screen")
            login = app.screen
            await app.switch_screen(Screen())
            await wait_until(pilot, lambda: not login.is_attached, "the login screen gone")
            login._on_login_error(ApiError(500, "internal", "me failed"))  # NoMatches before the fix
            login._on_file_login_error(ApiError(401, "unauthenticated", "refused"))
            await pilot.pause()

    asyncio.run(check())
