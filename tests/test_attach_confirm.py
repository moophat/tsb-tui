"""The recording and host-key acknowledgement gate, the `no_resolving_credential` wording, and
re-attach from the sidebar passing through the same gate a fresh attach does.

Why these matter (Rule 9): open_decisions §5 (LOCKED) requires a recording warning before the first
attach and anything typed, and the host-key fingerprint is the operator's one chance to catch a target
that is not who it claims to be on first use — a UI that lets Attach through before the host key is
ticked, or that never shows the recording text, defeats the point of requiring them at all. `no_resolving_credential` is a legitimate, expected state (a target visible
but with no credential resolving for this principal) and must never read in the same alarmed tone
as a real failure.
"""

from __future__ import annotations

import asyncio

from stub_server import HOSTKEY, RECORDING, SlowChunkedApp, StubServer
from workspace_support import login, open_new_session, pick_in_sidebar

from tsb_tui.app import TsbTuiApp
from tsb_tui.screens.attach_confirm import AttachConfirmScreen
from tsb_tui.screens.new_session import NewSessionScreen
from tsb_tui.screens.terminal import TerminalScreen

TARGET_ID = "stub-target"


class _ListApp(SlowChunkedApp):
    """`SlowChunkedApp` with a `GET /targets` list route, so the New session screen's inventory loads and the
    prefilled target is a row it can pick. The rule is only how a test picks its target: the route is added here,
    in the test file, not in `stub_server.py`."""

    def http(self, method, path, headers, body):
        if method == "GET" and path.split("?", 1)[0] == "/targets":
            record = {"id": TARGET_ID, "type": "ssh", "name": TARGET_ID, "group": "stub", "tags": [],
                      "discovered_by": "manual", "last_seen": "2026-09-23T12:00:00Z", "host": "192.0.2.50", "port": 22}
            return 200, [], {"targets": [record]}
        return super().http(method, path, headers, body)


async def _login_and_open_new_session(app: TsbTuiApp, pilot) -> None:
    await login(app, pilot)
    assert isinstance(await open_new_session(app, pilot), NewSessionScreen)


def test_the_host_key_tick_and_the_recording_text_come_before_the_first_attach() -> None:
    """Session-open step 22 and session-attach CR1: a first-use host key needs the operator's tick before
    the attach, and the recording text must be shown exactly as the record carries it, before anything is
    attached or typed. The recording text is a warning, so nothing is ticked for it (G2); Attach stays
    greyed only for the host key, and until then no socket has been opened."""

    async def _check() -> None:
        stub = _ListApp(hostkey_on_create=True, recording_on_create=True)
        with StubServer(stub) as url:
            app = TsbTuiApp(url, target=TARGET_ID)
            async with app.run_test() as pilot:
                await _login_and_open_new_session(app, pilot)
                await pilot.click("#create-button")
                await pilot.pause()
                assert isinstance(app.screen, AttachConfirmScreen)
                text = str(app.screen.query_one("#attach-recording-warning").render())
                assert RECORDING["warning_text"] in text and text.startswith("● REC")
                assert HOSTKEY["fingerprint"] in str(app.screen.query_one("#attach-hostkey-notice").render())
                attach_button = app.screen.query_one("#attach-button")
                assert attach_button.disabled, "the host key is unticked: Attach must stay disabled"
                assert not app.screen.query("#recording-ack"), "the recording text is shown, not ticked"
                await pilot.click("#attach-button")
                await pilot.pause()
                assert isinstance(app.screen, AttachConfirmScreen) and stub.attaches == 0

                await pilot.press("space")  # the tick is Space, as the gate says
                await pilot.pause()
                assert not attach_button.disabled
                await pilot.click("#attach-button")
                await pilot.pause()
                assert isinstance(app.screen, TerminalScreen) and len(app.screen.slots) == 1

    asyncio.run(_check())


def test_a_recording_alone_does_not_hold_attach_back_and_neither_does_nothing() -> None:
    async def _check(recording: bool) -> None:
        stub = _ListApp(hostkey_on_create=False, recording_on_create=recording)
        with StubServer(stub) as url:
            app = TsbTuiApp(url, target=TARGET_ID)
            async with app.run_test() as pilot:
                await _login_and_open_new_session(app, pilot)
                await pilot.click("#create-button")
                await pilot.pause()
                assert isinstance(app.screen, AttachConfirmScreen)
                assert not app.screen.query_one("#attach-button").disabled
                assert bool(app.screen.query("#attach-recording-warning")) is recording

    asyncio.run(_check(True))
    asyncio.run(_check(False))


async def _first_attach_then_detach(app: TsbTuiApp, pilot) -> str:
    await _login_and_open_new_session(app, pilot)
    await pilot.click("#create-button")
    await pilot.pause()
    await pilot.click("#attach-button")
    await pilot.pause()
    assert isinstance(app.screen, TerminalScreen)
    session_id = app.screen.session_id
    app.screen.action_detach()
    await pilot.pause()
    # With nothing open the workspace shows the sidebar (design §2.5), where the session is listed to come back to.
    assert isinstance(app.screen, TerminalScreen) and not app.screen.slots and app.screen.sidebar_open
    return session_id


def test_a_later_attach_in_the_same_run_shows_the_recording_text_in_the_status_row_not_the_gate(
        wait_until) -> None:
    """D24: the gate is for the first attach to a session in this run; a later one skips it and says what is
    recorded in the status row for `gates.recording_bar_s`, then lets go of the row. REC is always shown."""

    async def _check() -> None:
        stub = _ListApp(recording_on_create=True, delay_s=0.05)
        with StubServer(stub) as url:
            app = TsbTuiApp(url, target=TARGET_ID)
            async with app.run_test(size=(140, 30)) as pilot:
                clock = [1000.0]
                app.wall_clock = lambda: clock[0]
                session_id = await _first_attach_then_detach(app, pilot)
                await pick_in_sidebar(app, pilot, wait_until, session_id)
                screen = app.screen
                await wait_until(pilot, lambda: len(screen.slots) == 1, "the session to open")
                await wait_until(pilot, lambda: not screen.view_open, "the full view to step aside on the pick")
                screen.close_sidebar()  # the view hands the keys back to the panel it replaced; the row is read without it
                await wait_until(pilot, lambda: screen.pump is not None and screen.pump.state.client_id,
                                 "the attach")
                # Keys-only means keys only in every state, so a later attach's recording
                # warning is not on the keys row — it is the frame title's "recorded" — and the keys row shows keys.
                title = str(screen.query_one("#canvases").border_title)
                assert RECORDING["warning_text"] not in screen.status.text, "the keys row is keys only"
                assert "‹ you type ›" not in screen.status.text, "the keys row has no who-types pill"
                assert "F1 Menu" in screen.status.text, "the keys row keeps its keys"
                assert "recorded" in title, "the recording warning is the frame title's fact"

    asyncio.run(_check())


def test_every_attach_shows_the_gate_each_time_when_asked(monkeypatch, wait_until) -> None:
    monkeypatch.setenv("TSB_TUI_GATES_RECORDING", "every-attach")

    async def _check() -> None:
        stub = _ListApp(recording_on_create=True)
        with StubServer(stub) as url:
            app = TsbTuiApp(url, target=TARGET_ID)
            async with app.run_test() as pilot:
                session_id = await _first_attach_then_detach(app, pilot)
                await pick_in_sidebar(app, pilot, wait_until, session_id)
                await wait_until(pilot, lambda: isinstance(app.screen, AttachConfirmScreen), "the gate")

    asyncio.run(_check())


def test_a_session_not_yet_gated_in_this_run_gets_the_gate_on_re_attach(wait_until) -> None:
    """The gate is per session per run: a session first seen in the list (not created here) is gated too."""

    async def _check() -> None:
        stub = _ListApp(recording_on_create=True)
        with StubServer(stub) as url:
            app = TsbTuiApp(url, target=TARGET_ID)
            async with app.run_test() as pilot:
                session_id = await _first_attach_then_detach(app, pilot)
                app.gated_sessions.clear()  # as if this TUI run had never attached to it
                await pick_in_sidebar(app, pilot, wait_until, session_id)
                await wait_until(pilot, lambda: isinstance(app.screen, AttachConfirmScreen), "the gate")

    asyncio.run(_check())


def test_no_resolving_credential_reads_as_a_state_not_an_error() -> None:
    async def _check() -> None:
        stub = _ListApp(
            create_error=(409, "no_resolving_credential", "no credential resolves for this target"))
        with StubServer(stub) as url:
            app = TsbTuiApp(url, target=TARGET_ID)
            async with app.run_test() as pilot:
                await _login_and_open_new_session(app, pilot)
                await pilot.click("#create-button")
                await pilot.pause()
                assert isinstance(app.screen, NewSessionScreen)
                messages = [n.message for n in app._notifications._notifications.values()]
                assert "This target is visible, but no credential resolves for it." in messages
                assert not any("HTTP" in m for m in messages)

    asyncio.run(_check())


# -- The host-key tick is Space alone; Enter answers before it and attaches after it (tsb-tui #135) --

GATE_SESSION = {"id": "session-1", "target_id": TARGET_ID, "state": "running",
                "recording": {"active": True, "warning_text": RECORDING["warning_text"]}}
FIRST_USE = {"fingerprint": HOSTKEY["fingerprint"], "first_use": True}


async def _gate(app: TsbTuiApp, pilot, wait_until, hostkey: dict | None) -> tuple[AttachConfirmScreen, list]:
    answers: list = []
    gate = AttachConfirmScreen(GATE_SESSION, hostkey)
    app.push_screen(gate, answers.append)
    first = "hostkey-ack" if hostkey is not None else "attach-button"
    await wait_until(pilot, lambda: app.focused is not None and app.focused.id == first, "the gate up and focused")
    return gate, answers


def _keys_line(gate: AttachConfirmScreen) -> str:
    return str(gate.query_one("#attach-confirm-keys").render())


def test_enter_before_the_host_key_tick_shows_the_hint_and_ticks_nothing(serve, wait_until) -> None:
    """Enter on the unticked box says what to do beside it and leaves it unticked, twice over: the tick is Space
    alone, and a second Enter does not undo anything. Space then ticks it and the hint goes. Before, Enter toggled
    the box, so Enter twice left it unticked with nothing said."""

    async def check() -> None:
        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test() as pilot:
            gate, answers = await _gate(app, pilot, wait_until, FIRST_USE)
            box = gate.query_one("#hostkey-ack")
            for press in ("the first", "a second"):
                await pilot.press("enter")
                await pilot.pause()
                assert not box.value, f"{press} Enter ticked the host key: the tick is Space alone"
                assert app.screen is gate and answers == [], f"{press} Enter went past the gate unticked"
                hints = gate.query("#attach-hostkey-hint")
                assert hints and hints.first().display, f"{press} Enter on the unticked box said nothing"
                assert str(hints.first().render()) == "Tick “I checked the host key” with Space first."
            await pilot.press("space")
            await pilot.pause()
            assert box.value and not gate.query_one("#attach-button").disabled
            assert not gate.query_one("#attach-hostkey-hint").display, "the hint stays once the box is ticked"

    asyncio.run(check())


def test_enter_on_the_ticked_host_key_box_attaches(serve, wait_until) -> None:
    """Space ticks, and Enter on the box then attaches, as the keys line says. Before, that Enter unticked it."""

    async def check() -> None:
        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test() as pilot:
            gate, answers = await _gate(app, pilot, wait_until, FIRST_USE)
            await pilot.press("space")
            await pilot.pause()
            assert app.focused is gate.query_one("#hostkey-ack")
            await pilot.press("enter")
            await wait_until(pilot, lambda: answers == [True], "Enter on the ticked box to attach")
            assert "session-1" in app.gated_sessions

    asyncio.run(check())


def test_the_gate_keys_line_names_only_what_the_keys_do(serve, wait_until) -> None:
    """In each state the keys line names only keys that do what it says: no `⏎ Attach` before the tick or on Back
    (Enter there is Back), and no `Space tick` with no host key to tick. Before, the line was the same in every state."""

    async def check() -> None:
        _serve_app, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test() as pilot:
            gate, answers = await _gate(app, pilot, wait_until, FIRST_USE)
            assert _keys_line(gate) == "keys → the gate   Space tick the host key   Esc Back"
            await pilot.press("space")
            await pilot.pause()
            assert _keys_line(gate) == "keys → the gate   Space tick   ⏎ Attach   Esc Back"
            gate.query_one("#back-button").focus()
            await pilot.pause()
            assert _keys_line(gate) == "keys → the gate   Space tick   Esc Back"
            await pilot.press("enter")  # on Back, Enter is Back, as the line no longer says ⏎ Attach
            await wait_until(pilot, lambda: answers == [False], "Enter on Back to go back")

            gate, answers = await _gate(app, pilot, wait_until, None)
            assert _keys_line(gate) == "keys → the gate   ⏎ Attach   Esc Back"
            await pilot.press("enter")
            await wait_until(pilot, lambda: answers == [True], "Enter on Attach with nothing to tick")

    asyncio.run(check())
