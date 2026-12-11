"""409 connection_choice_required in New Session.

Why this matters (Rule 9): error.schema.json is explicit that the broker never picks a connection
to reuse itself when more than one candidate exists (Contract §12) — a surface that just showed
the raw error text and left the operator to guess a `connection_id` blind would defeat the whole
point of the choice being the operator's. The picker offers the broker's listed ids in order,
preselects none, and retries the exact create with whichever one is chosen.
"""

from __future__ import annotations

import asyncio
import contextlib

import pytest
from stub_server import SlowChunkedApp, StubServer
from textual.widgets import Button, Input, Select
from textual.widgets.select import InvalidSelectValueError
from tsb_contract_client import ApiError
from workspace_support import login, open_new_session

from tsb_tui.app import TsbTuiApp
from tsb_tui.screens.attach_confirm import AttachConfirmScreen
from tsb_tui.screens.new_session import NewSessionScreen

TARGET_ID = "stub-target"


class _ListStub(SlowChunkedApp):
    """`SlowChunkedApp` with a `GET /targets` list route, so the New session screen has a row to load."""

    def http(self, method, path, headers, body):
        if method == "GET" and path.split("?", 1)[0] == "/targets":
            record = {"id": TARGET_ID, "type": "ssh", "name": TARGET_ID, "group": "stub", "tags": [],
                      "discovered_by": "manual", "last_seen": "2026-09-23T12:00:00Z",
                      "host": "192.0.2.20", "port": 22}
            return 200, [], {"targets": [record]}
        return super().http(method, path, headers, body)


async def _login_and_open_new_session(app: TsbTuiApp, pilot, wait_until) -> None:
    await login(app, pilot)
    screen = await open_new_session(app, pilot)
    await wait_until(pilot, lambda: any(row.id == TARGET_ID for row in app.workspace().targets.rows),
                     "the inventory")
    screen.query_one("#new-session-filter", Input).value = TARGET_ID
    await pilot.pause()


def test_connection_choice_required_offers_candidates_and_retries_with_the_chosen_one(wait_until) -> None:
    async def _check() -> None:
        stub = _ListStub(connection_choice_candidates=["stub-conn-a", "stub-conn-b"],
                         recording_on_create=False)
        with StubServer(stub) as url:
            app = TsbTuiApp(url, target=TARGET_ID)
            async with app.run_test(size=(120, 40)) as pilot:
                await _login_and_open_new_session(app, pilot, wait_until)
                await pilot.click("#conn-reuse")
                await pilot.click("#create-button")
                await pilot.pause()

                # Still on New Session — the 409 is not shown as a bare error, it is turned into
                # a picker.
                assert isinstance(app.screen, NewSessionScreen)
                picker = app.screen.query_one("#connection-picker", Select)
                for _ in range(200):
                    if not picker.disabled:
                        break
                    await pilot.pause(0.01)
                assert not picker.disabled, "the picker was never populated from the 409"
                assert picker.value is Select.NULL, "a candidate must never be preselected"
                offered = {value for _, value in picker._options if value is not Select.NULL}
                assert offered == {"stub-conn-a", "stub-conn-b"}

                picker.value = "stub-conn-b"
                await pilot.pause()
                for _ in range(200):
                    if isinstance(app.screen, AttachConfirmScreen):
                        break
                    await pilot.pause(0.01)
                assert isinstance(app.screen, AttachConfirmScreen), (
                    "the retry with the chosen connection_id never completed")
                assert app.screen._session["connection_id"] == "stub-conn-b"
                assert stub.creates[-1]["connection_id"] == "stub-conn-b"

    asyncio.run(_check())


def test_connection_choice_offers_only_this_principals_own_candidates_for_the_target(wait_until) -> None:
    """GET /sessions can list sessions this principal did not create; the picker must never offer
    one of those as if it were this principal's own to reuse."""

    async def _check() -> None:
        stub = _ListStub(connection_choice_candidates=["stub-conn-a"], recording_on_create=False)
        with StubServer(stub) as url:
            app = TsbTuiApp(url, target=TARGET_ID)
            async with app.run_test(size=(120, 40)) as pilot:
                await _login_and_open_new_session(app, pilot, wait_until)
                # A session on the same target, owned by someone else, with its own connection —
                # never a candidate for this principal to pick.
                stub.sessions["stub-other-owner"] = {
                    "id": "stub-other-owner", "target_id": TARGET_ID, "connection_id": "stub-conn-x",
                    "session_type": "shell", "state": "detached", "tier": 1, "owner": "someone-else",
                    "control_holder": None, "created_at": "2026-09-23T12:00:00Z",
                    "term": "xterm-256color", "cols": 80, "rows": 24, "recording": {"active": False},
                }
                await pilot.click("#conn-reuse")
                await pilot.click("#create-button")
                await pilot.pause()
                picker = app.screen.query_one("#connection-picker", Select)
                for _ in range(200):
                    if not picker.disabled:
                        break
                    await pilot.pause(0.01)
                offered = {value for _, value in picker._options if value is not Select.NULL}
                assert offered == {"stub-conn-a"}

    asyncio.run(_check())


def test_connection_choice_uses_broker_ids_in_order_even_without_a_session_record(wait_until) -> None:
    async def _check() -> None:
        stub = _ListStub(connection_choice_candidates=["stub-conn-z", "stub-conn-a"],
                         recording_on_create=False)
        del stub.sessions["stub-existing-stub-conn-a"]
        extra = dict(stub.sessions["stub-existing-stub-conn-z"])
        extra.update(id="stub-extra", connection_id="stub-conn-extra")
        stub.sessions["stub-extra"] = extra
        with StubServer(stub) as url:
            app = TsbTuiApp(url, target=TARGET_ID)
            async with app.run_test(size=(120, 40)) as pilot:
                await _login_and_open_new_session(app, pilot, wait_until)
                await pilot.click("#conn-reuse")
                await pilot.click("#create-button")
                picker = app.screen.query_one("#connection-picker", Select)
                await wait_until(pilot, lambda: not picker.disabled, "connection choices")
                assert [(str(label), value) for label, value in picker._options if value is not Select.NULL] == [
                    ("stub-conn-z", "stub-conn-z"), ("stub-conn-a", "stub-conn-a")]
                picker.value = "stub-conn-a"
                await wait_until(pilot, lambda: len(stub.creates) == 2, "chosen connection retry")
                assert stub.creates[-1]["connection_id"] == "stub-conn-a"

    asyncio.run(_check())


@pytest.mark.parametrize("detail", [{}, {"connection_ids": "abc"}, {"connection_ids": ["ok", 3]},
                                   {"connection_ids": None}, "not a mapping"])
def test_malformed_connection_choices_show_the_core_message(detail, wait_until, screen_text) -> None:
    async def _check() -> None:
        stub = _ListStub(recording_on_create=False)
        with StubServer(stub) as url:
            app = TsbTuiApp(url, target=TARGET_ID)
            async with app.run_test(size=(120, 40)) as pilot:
                await _login_and_open_new_session(app, pilot, wait_until)
                screen = app.screen
                exc = ApiError(409, "connection_choice_required", "core says invalid choices", detail=detail)
                screen._on_create_error(exc)
                await pilot.pause()
                assert "core says invalid choices" in screen_text(app)
                picker = screen.query_one("#connection-picker", Select)
                assert picker.disabled
                assert not [value for _, value in picker._options if value is not Select.NULL]
                assert not screen.query_one("#create-button", Button).disabled
                assert len(stub.creates) == 0

    asyncio.run(_check())


class _MalformedLaterChoiceStub(_ListStub):
    """The first reuse create is answered with the broker's choices; every later create with the 409 again, its
    `connection_ids` malformed as given."""

    def __init__(self, malformed: dict, **kwargs) -> None:
        super().__init__(**kwargs)
        self.malformed = malformed

    def http(self, method, path, headers, body):
        if method == "POST" and path == "/sessions" and self.creates:
            self.creates.append(body)
            return 409, [], {"error": {"code": "connection_choice_required", "message": "core says invalid choices",
                                       **self.malformed}}
        return super().http(method, path, headers, body)


@pytest.mark.parametrize("malformed", [{}, {"connection_ids": "stub-conn-a"}, {"connection_ids": ["stub-conn-a", 3]},
                                      {"connection_ids": None}])
def test_a_malformed_choice_after_a_valid_one_clears_the_old_picker(malformed, wait_until, screen_text) -> None:
    """A valid 409 fills the picker; a second create answered 409 with a malformed list must not leave the first
    answer's choices on screen: a choice still shown and selectable would send another create for a connection the
    broker no longer offered."""

    async def _check() -> None:
        stub = _MalformedLaterChoiceStub(malformed, connection_choice_candidates=["stub-conn-a", "stub-conn-b"],
                                         recording_on_create=False)
        with StubServer(stub) as url:
            app = TsbTuiApp(url, target=TARGET_ID)
            async with app.run_test(size=(120, 40)) as pilot:
                await _login_and_open_new_session(app, pilot, wait_until)
                await pilot.click("#conn-reuse")
                await pilot.click("#create-button")
                screen = app.screen
                picker = screen.query_one("#connection-picker", Select)
                await wait_until(pilot, lambda: not picker.disabled, "connection choices")
                assert [value for _, value in picker._options if value is not Select.NULL] == [
                    "stub-conn-a", "stub-conn-b"]

                # Textual's Button drops a click while its press effect from the first create still shows (`-active`,
                # 0.2 s); the stub answers faster than that, so the second click waits for Create to take a click again.
                create = screen.query_one("#create-button", Button)
                await wait_until(pilot, lambda: not create.has_class("-active"), "Create to take a click again")
                await pilot.click("#create-button")
                await wait_until(pilot, lambda: "core says invalid choices" in screen_text(app), "the core's message")
                assert len(stub.creates) == 2
                assert not screen.query_one("#reuse-box").display, "the old choices are still shown"
                assert picker.disabled
                assert not [value for _, value in picker._options if value is not Select.NULL]
                # Selecting an old choice sends nothing: none is left to select.
                with contextlib.suppress(InvalidSelectValueError):
                    picker.value = "stub-conn-a"
                await pilot.pause(0.2)
                assert len(stub.creates) == 2

    asyncio.run(_check())


def test_a_non_mapping_detail_after_a_valid_choice_clears_the_old_picker(wait_until, screen_text) -> None:
    """A 409 whose detail is no mapping at all, so it holds no list to read, clears an earlier answer's choices as a
    malformed list does: the core's message shows, and no old choice is left to select."""

    async def _check() -> None:
        stub = _ListStub(connection_choice_candidates=["stub-conn-a", "stub-conn-b"], recording_on_create=False)
        with StubServer(stub) as url:
            app = TsbTuiApp(url, target=TARGET_ID)
            async with app.run_test(size=(120, 40)) as pilot:
                await _login_and_open_new_session(app, pilot, wait_until)
                await pilot.click("#conn-reuse")
                await pilot.click("#create-button")
                screen = app.screen
                picker = screen.query_one("#connection-picker", Select)
                await wait_until(pilot, lambda: not picker.disabled, "connection choices")
                assert [value for _, value in picker._options if value is not Select.NULL] == [
                    "stub-conn-a", "stub-conn-b"]

                screen._on_create_error(ApiError(409, "connection_choice_required", "core says invalid choices",
                                                 detail="not a mapping"))
                await pilot.pause()
                assert "core says invalid choices" in screen_text(app)
                assert not screen.query_one("#reuse-box").display, "the old choices are still shown"
                assert picker.disabled
                assert not [value for _, value in picker._options if value is not Select.NULL]
                assert len(stub.creates) == 1

    asyncio.run(_check())


class _ChoiceSequenceStub(_ListStub):
    """Each reuse create that names no connection takes the next of `answers`: None for the broker's valid choices,
    a mapping for the 409 with that malformed list in it."""

    def __init__(self, answers: list[dict | None], **kwargs) -> None:
        super().__init__(**kwargs)
        self.answers = list(answers)

    def http(self, method, path, headers, body):
        if (method == "POST" and path == "/sessions" and body.get("connection") == "reuse"
                and body.get("connection_id") is None and self.answers):
            malformed = self.answers.pop(0)
            if malformed is not None:
                self.creates.append(body)
                return 409, [], {"error": {"code": "connection_choice_required",
                                           "message": "core says invalid choices", **malformed}}
        return super().http(method, path, headers, body)


def test_a_valid_choice_after_a_malformed_one_fills_the_picker_again(wait_until, screen_text) -> None:
    """Clearing is for the malformed answer only: valid choices, then a malformed list (cleared), then valid choices
    again fill the picker with the broker's list, shown and enabled with none selected, and the one chosen is sent."""

    async def _check() -> None:
        stub = _ChoiceSequenceStub([None, {"connection_ids": "stub-conn-a"}, None],
                                   connection_choice_candidates=["stub-conn-a", "stub-conn-b"],
                                   recording_on_create=False)
        with StubServer(stub) as url:
            app = TsbTuiApp(url, target=TARGET_ID)
            async with app.run_test(size=(120, 40)) as pilot:
                await _login_and_open_new_session(app, pilot, wait_until)
                await pilot.click("#conn-reuse")
                await pilot.click("#create-button")
                screen = app.screen
                picker = screen.query_one("#connection-picker", Select)
                create = screen.query_one("#create-button", Button)
                await wait_until(pilot, lambda: not picker.disabled, "connection choices")

                # Create takes a click again only once its press effect from the last click is gone (see above).
                await wait_until(pilot, lambda: not create.has_class("-active"), "Create to take a click again")
                await pilot.click("#create-button")
                await wait_until(pilot, lambda: "core says invalid choices" in screen_text(app), "the core's message")
                assert picker.disabled and not screen.query_one("#reuse-box").display

                await wait_until(pilot, lambda: not create.has_class("-active"), "Create to take a click again")
                await pilot.click("#create-button")
                await wait_until(pilot, lambda: len(stub.creates) == 3 and not picker.disabled,
                                 "the broker's choices again")
                assert screen.query_one("#reuse-box").display, "the new choices are not shown"
                assert picker.value is Select.NULL
                assert [value for _, value in picker._options if value is not Select.NULL] == [
                    "stub-conn-a", "stub-conn-b"]
                picker.value = "stub-conn-b"
                await wait_until(pilot, lambda: isinstance(app.screen, AttachConfirmScreen), "the chosen create")
                assert stub.creates[-1]["connection_id"] == "stub-conn-b"

    asyncio.run(_check())


# -- the size a new session is created with (terminal-size §4: "session open — the creator's size") --


def test_the_create_carries_the_canvas_the_window_gives_when_auto_size_is_on(wait_until) -> None:
    """Terminal-size §4 and size-control step 15: session creation carries the creator's size, and the creator's size is
    the canvas — the window minus the rail (4 columns) and the status row (1 row), as an explicit request asks for
    (mockup F4: "size 116×39 · this window" at 120×40). A create that sent the whole window would start the session
    wider than the creator's own screen shows."""

    async def _check() -> None:
        stub = _ListStub(recording_on_create=False)
        with StubServer(stub) as url:
            app = TsbTuiApp(url, target=TARGET_ID)
            async with app.run_test(size=(100, 30)) as pilot:
                await login(app, pilot)
                await wait_until(pilot, lambda: any(row.id == TARGET_ID for row in app.workspace().targets.rows),
                                 "the inventory")
                await open_new_session(app, pilot, auto_size=True)
                await pilot.click("#create-button")
                await wait_until(pilot, lambda: len(stub.sessions) == 1, "the session to be created")
                created = next(iter(stub.sessions.values()))
                assert (created["cols"], created["rows"]) == (84, 27)  # the window less the rail, the frame and the status row

    asyncio.run(_check())


@pytest.mark.parametrize("profile", ["default", "phone", "drive", "harness"])
def test_with_auto_size_off_each_profile_creates_with_the_window_size(
        monkeypatch, wait_until, profile) -> None:
    """Opening carries the creator's size in every profile; auto size governs later resizes."""
    monkeypatch.setenv("TSB_TUI_PROFILE", profile)
    monkeypatch.setenv("TSB_TUI_SIZE_AUTO_REQUEST", "false")

    async def _check() -> None:
        stub = _ListStub(recording_on_create=False)
        with StubServer(stub) as url:
            app = TsbTuiApp(url, target=TARGET_ID)
            async with app.run_test(size=(100, 30)) as pilot:
                await login(app, pilot)
                assert app.cfg["size.auto_request"] is False and app.cfg.profile == profile
                await open_new_session(app, pilot, auto_size=None)
                await pilot.click("#create-button")
                await wait_until(pilot, lambda: len(stub.sessions) == 1, "the session to be created")
                created = next(iter(stub.sessions.values()))
                assert (created["cols"], created["rows"]) == (84, 27)  # the window less the rail, the frame and the status row

    asyncio.run(_check())
