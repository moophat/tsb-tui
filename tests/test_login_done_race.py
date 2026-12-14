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
            await pilot.pause(0.2)  # no crash; the detached completion changes no app state (see the duplicate-login test)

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


def test_a_duplicate_login_completing_after_the_workspace_opened_leaves_the_active_login_alone(
        serve, wait_until) -> None:
    async def check() -> None:
        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(80, 24)) as pilot:
            await wait_until(pilot, lambda: isinstance(app.screen, LoginScreen), "the login screen")
            login = app.screen
            # Two submits before either completes: the first completion opens the workspace.
            first = await asyncio.to_thread(app.client.login, USER, PASSWORD)
            second = await asyncio.to_thread(app.client.login, USER, PASSWORD)
            login._on_login_done(first)
            await wait_until(pilot, lambda: not login.is_attached, "the login screen replaced by the workspace")
            await wait_until(pilot, lambda: bool(app.permissions), "the workspace's permissions")
            app.permissions = frozenset({"fixture.permission"})
            username, generation, permissions = app.username, app._login_gen, app.permissions
            calls: list[object] = []
            real_call_api = app.call_api
            app.call_api = lambda fn, *args, **kwargs: (calls.append(fn), real_call_api(fn, *args, **kwargs))[1]
            login._on_login_done(second)  # the duplicate's completion, on the replaced screen
            await pilot.pause(0.3)
            assert app.permissions == permissions
            assert app.username == username
            assert app._login_gen == generation
            assert calls == []

    asyncio.run(check())


def test_a_second_submit_while_a_login_is_in_flight_sends_no_second_login(serve, wait_until) -> None:
    async def check() -> None:
        import threading

        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(80, 24)) as pilot:
            await wait_until(pilot, lambda: isinstance(app.screen, LoginScreen), "the login screen")
            login = app.screen
            login.query_one("#username", Input).value = USER
            login.query_one("#password", Input).value = PASSWORD
            sent: list[str] = []
            release = threading.Event()
            real_login = app.client.login

            def held_login(username, password):
                sent.append(username)
                release.wait(10)  # the reply is held until both submits have happened
                return real_login(username, password)

            app.client.login = held_login
            login.on_input_submitted(Input.Submitted(login.query_one("#password", Input), PASSWORD))
            await wait_until(pilot, lambda: len(sent) == 1, "the first login request")
            login.on_input_submitted(Input.Submitted(login.query_one("#password", Input), PASSWORD))
            await pilot.pause(0.2)
            release.set()
            await wait_until(pilot, lambda: not login.is_attached, "the login screen replaced by the workspace")
            await wait_until(pilot, lambda: bool(app.permissions), "the workspace's permissions")
            await pilot.pause(0.3)
            assert len(sent) == 1
            assert app._login_gen == 1

    asyncio.run(check())


def test_a_submit_after_the_login_reply_but_before_the_me_reply_sends_no_second_login(serve, wait_until) -> None:
    async def check() -> None:
        import threading

        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(80, 24)) as pilot:
            await wait_until(pilot, lambda: isinstance(app.screen, LoginScreen), "the login screen")
            login = app.screen
            login.query_one("#username", Input).value = USER
            login.query_one("#password", Input).value = PASSWORD
            sent: list[str] = []
            me_asked = threading.Event()
            release_me = threading.Event()
            real_login, real_me = app.client.login, app.client.me

            def counted_login(username, password):
                sent.append(username)
                return real_login(username, password)

            def held_me(*args, **kwargs):
                me_asked.set()
                release_me.wait(10)  # the /auth/me reply is held: the login itself has already answered
                return real_me(*args, **kwargs)

            app.client.login = counted_login
            app.client.me = held_me
            password = login.query_one("#password", Input)
            login.on_input_submitted(Input.Submitted(password, PASSWORD))
            await wait_until(pilot, me_asked.is_set, "the /auth/me request after the login reply")
            password.value = PASSWORD  # refilled: only the in-flight guard can stop this second submit
            login.on_input_submitted(Input.Submitted(password, PASSWORD))
            await pilot.pause(0.2)
            release_me.set()
            await wait_until(pilot, lambda: not login.is_attached, "the login screen replaced by the workspace")
            await pilot.pause(0.3)
            assert len(sent) == 1

    asyncio.run(check())
