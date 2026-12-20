"""Focused compact inputs keep their geometry and do not displace a pointer click."""

import asyncio

import pytest
from import_support import open_import
from textual.widgets import Checkbox, Input, RadioButton
from workspace_support import fixture_login

from tsb_tui.app import TsbTuiApp
from tsb_tui.screens.chrome_dialogs import SearchPrompt
from tsb_tui.screens.new_session import NewSessionScreen


@pytest.mark.parametrize("field", ["import-path", "new-session-filter", "login-user", "login-password"])
def test_focused_input_height_and_click(field, serve, wait_until):
    async def check():
        _, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            if field == "import-path":
                screen = await open_import(app, pilot, wait_until)
                target = "#import-resume-open"
            else:
                terminal = await fixture_login(app, pilot)
                terminal._new_session_dialog(None, "ssh")
                await wait_until(pilot, lambda: isinstance(app.screen, NewSessionScreen)
                                 and bool(app.screen.query("#login-user")), "new session")
                screen = app.screen
                target = "#conn-reuse" if field == "new-session-filter" else "#login-remember"
            inp = screen.query_one(f"#{field}", Input)
            inp.focus()
            await pilot.pause()
            height = inp.region.height
            await pilot.click(target)
            await pilot.pause()
            if field == "import-path":
                reached = screen.query_one("#import-resume-view").display
            elif field == "new-session-filter":
                reached = screen.query_one(target, RadioButton).value
            else:
                reached = screen.query_one(target, Checkbox).value
            assert height == 1 and reached, f"{field}: height={height}, click reached={reached}"
    asyncio.run(check())


def test_search_prompt_height_and_keys(serve):
    async def check():
        _, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            terminal = await fixture_login(app, pilot)
            results = []
            app.push_screen(SearchPrompt(terminal), results.append)
            await pilot.pause()
            inp = app.screen.query_one("#search-query", Input)
            height = inp.region.height
            await pilot.press(*"needle", "enter")
            await pilot.pause()
            app.push_screen(SearchPrompt(terminal), results.append)
            await pilot.pause()
            await pilot.press("escape")
            await pilot.pause()
            assert height == 1 and results == ["needle", None], (height, results)
    asyncio.run(check())
