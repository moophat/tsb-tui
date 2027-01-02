"""The shared `login` helper: a login that does not land says why (#187). From outside, a click that missed, a login
still in flight and a refused login all leave the Login screen up; the helper's failure tells them apart."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest
from textual.pilot import Pilot
from tsbc import _serve
from workspace_support import fixture_login, login

from tsb_tui.app import TsbTuiApp
from tsb_tui.screens.login import LoginScreen
from tsb_tui.screens.terminal import TerminalScreen


class HeldLogin(_serve.ServeApp):
    """`POST /auth/login` is answered only once `release` is set: a login in flight."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.release = threading.Event()

    def http(self, method, path, headers, body):
        if (method, path) == ("POST", "/auth/login"):
            self.release.wait(30)
        return super().http(method, path, headers, body)


async def _click_that_misses(self, *args, **kwargs) -> bool:
    return False        # what `Pilot.click` answers when the widget under the click is not the one aimed at


CASES = {   # the password sent, and the three facts the failure must give
    "refused": ("not-the-password", True, False, "unknown user or wrong password"),
    "in flight": (_serve.PASSWORD, True, True, ""),
    "missed": (_serve.PASSWORD, False, False, ""),
}


@pytest.mark.parametrize("case", list(CASES))
def test_a_login_that_does_not_land_says_whether_the_click_landed_a_login_is_in_flight_and_what_the_form_says(
        serve, wait_until, monkeypatch, case) -> None:
    password, clicked, in_flight, error = CASES[case]
    facts = (f"the click landed on Log in: {clicked}; a login in flight (Log in disabled): {in_flight}; "
             f"the error line: {error!r}")
    server = HeldLogin() if case == "in flight" else _serve.ServeApp()
    if case == "missed":
        monkeypatch.setattr(Pilot, "click", _click_that_misses)

    async def check() -> None:
        _, url = serve(server)
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await wait_until(pilot, lambda: bool(app.screen.query("#login-button")), "the Login form")
            try:
                with pytest.raises(AssertionError) as failed:
                    await login(app, pilot, _serve.USER, password)
            finally:
                if isinstance(server, HeldLogin):
                    server.release.set()
            assert str(failed.value) == f"login did not reach the workspace: LoginScreen(); {facts}"

    asyncio.run(check())


HOLD_S = 0.5


def test_a_second_sign_in_waits_until_log_in_is_laid_out_under_the_click(serve, wait_until, monkeypatch) -> None:
    """A Login screen shown again after a sign-out can be mounted before it is laid out, as under load (#187). Its
    layout is held back here until HOLD_S after the test has seen the Log in button without a region: the helper,
    called then, waits until the button is under its click point, clicks only then, and the sign-in lands. Without the
    wait the click is aimed at the empty region and the sign-in never happens."""
    real_layout = LoginScreen._refresh_layout
    hold: dict = {}  # the held screen's layout: the size it asked with, and when it ran

    def held_layout(self, size=None, scroll=False):
        if "ran" not in hold:
            if size is not None:
                hold["size"] = size
            return None
        return real_layout(self, size, scroll)

    def released(screen) -> None:
        hold["ran"] = time.monotonic()
        real_layout(screen, hold.get("size"), False)

    clicks: list[float] = []
    real_click = Pilot.click

    async def timed_click(self, *args, **kwargs):
        clicks.append(time.monotonic())
        return await real_click(self, *args, **kwargs)

    async def check() -> None:
        _, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await fixture_login(app, pilot)
            monkeypatch.setattr(LoginScreen, "_refresh_layout", held_layout)
            monkeypatch.setattr(Pilot, "click", timed_click)
            await app.sign_out()
            await wait_until(pilot, lambda: isinstance(app.screen, LoginScreen) and app.screen.is_mounted,
                             "the Login screen shown again")
            assert not app.screen.query_one("#login-button").region.area, "the layout was not held back"
            # The hold ends HOLD_S from here, not from the layout's first ask inside `sign_out`: the logout's answer can
            # take longer than HOLD_S under load, and the hold would end before this check (tsb-tui #280).
            screen = app.screen
            screen.set_timer(HOLD_S, lambda: released(screen))
            await login(app, pilot, _serve.USER, _serve.PASSWORD)
            assert isinstance(app.screen, TerminalScreen), "the second sign-in did not land"
            assert clicks and clicks[0] >= hold["ran"], "Log in was clicked before the Login screen was laid out"

    asyncio.run(check())
