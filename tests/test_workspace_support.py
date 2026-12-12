"""The shared `login` helper: a login that does not land says why (#187). From outside, a click that missed, a login
still in flight and a refused login all leave the Login screen up; the helper's failure tells them apart."""

from __future__ import annotations

import asyncio
import threading

import pytest
from textual.pilot import Pilot
from tsbc import _serve
from workspace_support import login

from tsb_tui.app import TsbTuiApp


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
