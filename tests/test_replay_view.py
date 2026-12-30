"""The replay view and the Recordings tab against `tsbc serve`'s replay answers (the replay design, revision 2, §8.1:
T1 to T10; §8.3: U1, U2). The fixture server serves `fixture-recording` (frames: a size marker, output, a gap, input,
output, the end) and `fixture-no-initial-size` (the same without the size marker, which answers a seek with 409), plus
one recording per ended fixture session."""

from __future__ import annotations

import asyncio

from input_server import InputRecordingApp, attached, flushed, make_session
from textual import events
from tsb_contract_client import ApiError
from tsbc import _serve
from workspace_support import fixture_login

from tsb_tui.app import TsbTuiApp
from tsb_tui.screens.fleet_view import (
    CMD_PICK,
    GROUP_RECORDINGS,
    MORE_ROW,
    TAB_RECORDINGS,
)
from tsb_tui.screens.replay_view import GoToDialog, InputConsentDialog

LEADER = "ctrl+backslash"

# The bound on a wait for the Recordings tab or the replay view to open: the login, the list and the view's open run
# on the app's one event loop, which a loaded runner can hold for longer than wait_until's default 10 s. The waits key
# on the state, so the bound only decides how late a real fault is reported (the suite's heavy opens use 20 to 40 s).
OPEN_TIMEOUT_S = 30.0


def ended_session(server, url: str) -> str:
    """A session of the fixture user's that has ended: the fleet lists it under Ended, and TSB serves its recording."""
    from stub_server import record_output
    from workspace_support import named_sessions

    sid = named_sessions(url, server, "rtr-core-01")[0]
    record_output(server, sid, b"it was here\r\n")
    server.sessions[sid]["state"] = "killed"
    return sid


def recording_requests(server, kind: str = "") -> list[str]:
    return [path for method, path, _ in server.requests if method == "GET" and path.startswith("/recordings")
            and kind in path]


async def open_tab(app, pilot, wait_until):
    screen = await fixture_login(app, pilot)
    await pilot.press(LEADER, "P")
    await wait_until(pilot, lambda: screen.view_open and screen.fleet_view.tab == TAB_RECORDINGS
                     and screen.recordings.loaded, "the Recordings tab, loaded", timeout_s=OPEN_TIMEOUT_S)
    await pilot.pause()
    return screen


async def open_recording(app, pilot, wait_until, recording_id: str):
    screen = await open_tab(app, pilot, wait_until)
    view = screen.fleet_view
    view.selected = (GROUP_RECORDINGS, recording_id)
    view._relayout()
    # The Enter must reach the Recordings tab: a key sent before the view is the focused widget goes elsewhere, and the
    # replay never opens. So wait until keys are routed to it (the app's focused widget, which the view's own has_focus
    # can trail) with the row selected.
    await wait_until(pilot, lambda: app.focused is view and view.selected == (GROUP_RECORDINGS, recording_id),
                     "the Recordings tab to hold the keys", timeout_s=OPEN_TIMEOUT_S)
    await pilot.press("enter")
    await wait_until(pilot, lambda: screen.replay_open, "the replay view", timeout_s=OPEN_TIMEOUT_S)
    return screen


def test_the_recordings_tab_lists_and_pages_as_tsb_says(serve, wait_until, screen_text, monkeypatch):
    """T1: with `limit` 1, one row and `▾ more`; ⏎ on it sends TSB's `next_cursor`, and the next row is another
    recording. Every request carries `limit`."""
    monkeypatch.setenv("TSB_TUI_REPLAY_LIST_LIMIT", "1")

    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await open_tab(app, pilot, wait_until)
            view = screen.fleet_view
            # The tab's rows are laid out a refresh after the page lands, so the list being loaded is not yet the rows:
            # wait for the record row and the more row, and the tab's count, before reading them.
            await wait_until(pilot, lambda: len([key for key in view.layout.rows if key[1] != MORE_ROW]) == 1
                             and (GROUP_RECORDINGS, MORE_ROW) in view.layout.rows
                             and "Recordings 1+" in screen_text(app),
                             "the record row and the more row", timeout_s=OPEN_TIMEOUT_S)
            first = [key for key in view.layout.rows if key[1] != MORE_ROW]
            assert len(first) == 1 and (GROUP_RECORDINGS, MORE_ROW) in view.layout.rows
            assert "Recordings 1+" in screen_text(app)
            view.selected = (GROUP_RECORDINGS, MORE_ROW)
            view._relayout()
            # The Enter must reach the tab, as opening a recording's does: wait until keys are routed to the view.
            await wait_until(pilot, lambda: app.focused is view and view.selected == (GROUP_RECORDINGS, MORE_ROW),
                             "the Recordings tab to hold the keys", timeout_s=OPEN_TIMEOUT_S)
            await pilot.press("enter")
            await wait_until(pilot, lambda: len(screen.recordings.records) == 2, "the second page")
            lists = [p for p in recording_requests(server) if p.startswith("/recordings?")]
            assert all("limit=1" in p for p in lists)
            assert f"cursor={first[0][1]}" in lists[-1]
            ids = [r["id"] for r in screen.recordings.records]
            assert len(set(ids)) == 2
    asyncio.run(check())


def test_a_query_word_with_no_field_is_refused_before_anything_is_sent(serve, wait_until, screen_text):
    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            await open_tab(app, pilot, wait_until)
            before = len(recording_requests(server))
            await pilot.press("slash", *"rtr", "enter")
            await pilot.pause()
            assert len(recording_requests(server)) == before
            assert "'rtr': write field:value" in screen_text(app)
            await pilot.press("slash", *"\b\b\b", "backspace", "backspace", "backspace", *"owner:fixture-peer", "enter")
            await wait_until(pilot, lambda: len(recording_requests(server)) == before + 1, "the query sent")
            assert "owner=fixture-peer" in recording_requests(server)[-1]
    asyncio.run(check())


def test_play_runs_to_the_end_with_the_gap_line_and_input_withheld(serve, wait_until, screen_text):
    """T3, T4, T5, T6 at the view: frames read by range to the end, the gap line drawn, the grid holding output only,
    no input asked for, and `input withheld` from the end record's flag."""
    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await open_recording(app, pilot, wait_until, "fixture-recording")
            view = screen.replay_view
            await wait_until(pilot, lambda: "■ end · killed (owner)" in screen_text(app), "the end, drawn")
            text = screen_text(app)
            grid = "\n".join(view.canvas.backend.visible_rows())
            assert "hello" in grid and "done" in grid and "typed" not in grid and "TSB gap" not in grid
            assert view.player.input_word() == "withheld" and view.player.withheld_count == 1
            assert 2 in view.player.history.gaps
            frames = recording_requests(server, "/frames")
            assert frames and all("include_input" not in p for p in frames)
            assert "keys → replay" in text
    asyncio.run(check())


def test_esc_goes_back_to_the_recordings_tab_with_the_list_kept(serve, wait_until):
    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await open_recording(app, pilot, wait_until, "fixture-recording")
            lists = len([p for p in recording_requests(server) if p.startswith("/recordings?")])
            await pilot.press("escape")
            await wait_until(pilot, lambda: screen.view_open and not screen.replay_open, "back to the tab")
            assert screen.fleet_view.tab == TAB_RECORDINGS
            assert len([p for p in recording_requests(server) if p.startswith("/recordings?")]) == lists
    asyncio.run(check())


def test_an_ended_sessions_row_replays_its_recording(serve, wait_until):
    """T2 and P29: ⏎ on an ended session's row asks `getRecording` with that session's id and opens the view."""
    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        sid = ended_session(server, url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await fixture_login(app, pilot)
            await wait_until(pilot, lambda: (screen._record_for(sid) or {}).get("state") == "killed", "the ended row")
            screen.bring_forward(sid)
            await wait_until(pilot, lambda: screen.replay_open, "the replay view")
            assert f"/recordings/{sid}" in recording_requests(server)
            await wait_until(pilot, lambda: "it was here" in "\n".join(screen.replay_view.canvas.backend.visible_rows()),
                             "its output")
    asyncio.run(check())


def test_a_seek_reads_on_from_tsbs_index(serve, wait_until, screen_text):
    """T7: Go to frame 4 asks the screen at index 4, renders its bytes, scans the frames below it for the size (the
    interim, never with input), and reads on from TSB-Frame-Index."""
    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await open_recording(app, pilot, wait_until, "fixture-recording")
            view = screen.replay_view
            view.player.pause()
            await pilot.press("g")
            await wait_until(pilot, lambda: isinstance(app.screen, GoToDialog), "Go to…")
            await pilot.press("tab", *"4", "enter")
            await wait_until(pilot, lambda: view.player.position == 4 and not view.player.busy, "the seek")
            assert "/recordings/fixture-recording/screen?index=4" in recording_requests(server)
            grid = "\n".join(view.canvas.backend.visible_rows())
            assert "hello" in grid and "done" not in grid
            await wait_until(pilot, lambda: "input withheld · 1 frame" in screen_text(app), "the indicator, paused")
            view.player.play()
            await wait_until(pilot, lambda: view.player.at_end, "the end")
            assert "from_index=4" in recording_requests(server, "/frames")[-1]
    asyncio.run(check())


def test_a_recording_without_a_proven_size_plays_from_the_start_after_a_409(serve, wait_until, screen_text):
    """T8: the seek gets 409, the sentence shows, play runs from frame 0 unpaced, and no second seek is sent."""
    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await open_recording(app, pilot, wait_until, "fixture-no-initial-size")
            view = screen.replay_view
            view.player.pause()
            outcome = await view.player.seek("index", 3)
            assert outcome.ok and outcome.by == "frames" and outcome.asked
            await pilot.pause()
            assert "seek is not available for this recording (it has no proven initial size): playing from the start" \
                in screen_text(app)
            again = await view.player.seek("index", 1)
            assert again.ok and not again.asked
            assert len(recording_requests(server, "/screen")) == 1
    asyncio.run(check())


def test_input_needs_the_permission_and_says_each_read_is_audited(serve, wait_until):
    """T9: with `recording.input` (fixture-user holds it) the first `i` asks, then `include_input=true` goes and the
    tape shows the input; T10: without it, `i` does nothing and nothing about input is sent."""
    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await open_recording(app, pilot, wait_until, "fixture-recording")
            view = screen.replay_view
            await wait_until(pilot, lambda: view.player.at_end, "the end")
            await pilot.press("space")  # play it again from the start
            view.player.pause()
            await pilot.press("i")
            await wait_until(pilot, lambda: isinstance(app.screen, InputConsentDialog), "the input dialog")
            await pilot.press("enter")
            await wait_until(pilot, lambda: view.player.input_on, "input on")
            view.player.play()
            await wait_until(pilot, lambda: view.player.at_end, "the end again")
            assert any("include_input=true" in p for p in recording_requests(server, "/frames"))
            assert "typed↵" in str(view.input_tape.render())
    asyncio.run(check())


def test_without_the_permission_there_is_no_input_toggle(serve, wait_until, screen_text):
    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(220, 50)) as pilot:
            screen = await fixture_login(app, pilot, _serve.VIEWER)
            await pilot.press(LEADER, "P")
            await wait_until(pilot, lambda: screen.recordings.loaded, "the Recordings tab")
            screen.open_replay(screen.recordings.record("fixture-recording"), origin="recordings", play=False)
            view = screen.replay_view
            assert await view.player.step_forward()  # the range play reads: its end record says input was withheld
            await wait_until(pilot, lambda: "input withheld" in screen_text(app), "the indicator")
            await pilot.press("i")
            await pilot.pause()
            assert not isinstance(app.screen, InputConsentDialog)
            text = screen_text(app)
            assert "input withheld · 1 frame" in text and "i Input" not in text
            assert not any("include_input" in p for p in recording_requests(server, "/frames"))
            assert not any(a.id == "replay_input" for a, _, _ in screen.menu_entries())
    asyncio.run(check())


def test_the_view_opens_no_socket_and_answers_no_query(serve, wait_until):
    """U2: no ticket, no WebSocket; a device-status query inside a recording produces no bytes anywhere. A WebSocket
    upgrade never reaches the request log, so the fixture's WebSocket entry point is watched itself."""
    async def check():
        server, url = serve()
        upgrades = []
        entry = server.websocket
        server.websocket = lambda path, ws: (upgrades.append(path), entry(path, ws))[1]
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await open_tab(app, pilot, wait_until)
            before, upgraded = len(server.requests), len(upgrades)
            view = screen.fleet_view
            view.selected = (GROUP_RECORDINGS, "fixture-recording")
            view._relayout()
            await pilot.press("enter")
            await wait_until(pilot, lambda: screen.replay_open and screen.replay_view.player.at_end, "the replay played")
            view = screen.replay_view
            replies = []
            view.canvas.backend.set_reply_callback(replies.append)
            view.output(b"\x1b[6n\x1b[c")
            assert replies == []
            assert [p for m, p, _ in server.requests[before:] if p.split("?")[0] in ("/auth/ws-ticket", "/ws/attach")] == []
            assert upgrades[upgraded:] == []
    asyncio.run(check())


def test_a_click_on_the_speed_steps_it_and_a_click_on_the_play_state_plays_or_pauses(serve, wait_until):
    """§6.3 and P10: the speed and the play state are two click targets on the transport row."""
    async def check():
        _, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await open_tab(app, pilot, wait_until)
            screen.open_replay(screen.recordings.record("fixture-recording"), origin="recordings", play=False)
            await wait_until(pilot, lambda: screen.replay_open, "the replay view")
            view = screen.replay_view
            await wait_until(pilot, lambda: "▮▮ paused ×1" in view.transport.text and view.transport.region.width > 0,
                             "paused at ×1, laid out")
            await pilot.click(view.transport, offset=(view.transport.text.index("×1"), 0))
            await wait_until(pilot, lambda: view.player.speed == 2.0, "the next speed")
            assert not view.player.playing  # the speed's click never plays or pauses
            await pilot.click(view.transport, offset=(view.transport.text.index("▮▮"), 0))
            await wait_until(pilot, lambda: view.player.playing or view.player.at_end, "play")
            assert view.player.speed == 2.0
    asyncio.run(check())


def test_enter_on_an_ended_row_of_the_full_view_keeps_the_list_until_tsb_answers(serve, wait_until, monkeypatch):
    """§3.11: a 404 on `getRecording` keeps the list, with its sentence; a recording TSB has opens the replay (P29)."""
    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        sid = ended_session(server, url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await fixture_login(app, pilot)
            await wait_until(pilot, lambda: (screen._record_for(sid) or {}).get("state") == "killed", "the ended row")
            toasts = []
            monkeypatch.setattr(app, "toast", lambda text, **kwargs: toasts.append(text))
            served = app.client.recording

            def missing(recording_id):
                raise ApiError(404, "recording_not_found", "no such recording")

            monkeypatch.setattr(app.client, "recording", missing)
            screen.open_fleet_view()
            await pilot.pause()
            screen._fleet_view_command(CMD_PICK, sid)
            await wait_until(pilot, lambda: toasts, "the 404's sentence")
            assert "may not be finalized yet" in toasts[0]
            assert screen.view_open and not screen.replay_open  # the list stays
            monkeypatch.setattr(app.client, "recording", served)
            screen._fleet_view_command(CMD_PICK, sid)
            await wait_until(pilot, lambda: screen.replay_open, "the replay view")
            assert not screen.view_open  # the replay takes the full view's place (P2)
    asyncio.run(check())


def test_a_failed_more_page_offers_r_and_r_sends_that_page_again(serve, wait_until, screen_text, monkeypatch):
    """§1.6 and §3.11: a failed load says so with `r Retry`, which sends the same request again, the `▾ more` page too."""
    monkeypatch.setenv("TSB_TUI_REPLAY_LIST_LIMIT", "1")

    async def check():
        _, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await open_tab(app, pilot, wait_until)
            view = screen.fleet_view
            served, sent = app.client.list_recordings, []

            def unavailable(**kwargs):
                sent.append(kwargs)
                raise ApiError(503, "recordings_index_unavailable", "the index is unavailable")

            monkeypatch.setattr(app.client, "list_recordings", unavailable)
            view.selected = (GROUP_RECORDINGS, MORE_ROW)
            view._relayout()
            await pilot.press("enter")
            await wait_until(pilot, lambda: screen.recordings.note, "the failed page")
            await wait_until(pilot, lambda: "r retry" in screen_text(app), "the retry line under the rows")
            monkeypatch.setattr(app.client, "list_recordings", lambda **kwargs: (sent.append(kwargs), served(**kwargs))[1])
            await pilot.press("r")
            await wait_until(pilot, lambda: len(screen.recordings.records) == 2, "the page, sent again")
            assert sent[1]["cursor"] == sent[0]["cursor"] is not None
    asyncio.run(check())


def test_after_a_refusal_r_sends_nothing(serve, wait_until, screen_text, monkeypatch):
    """A 422 is a defect in this TUI, not a passing state: no `r Retry`, and `r` sends nothing (§3.11)."""
    async def check():
        _, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await fixture_login(app, pilot)
            sent = []

            def refused(**kwargs):
                sent.append(kwargs)
                raise ApiError(422, "invalid_request", "malformed")

            monkeypatch.setattr(app.client, "list_recordings", refused)
            await pilot.press(LEADER, "P")  # the tab's first load, and TSB refuses it
            await wait_until(pilot, lambda: screen.recordings.note, "the refusal")
            assert "malformed" in screen_text(app)
            assert not screen.recordings.retry
            await pilot.press("r")
            await pilot.pause()
            await pilot.pause()
            assert len(sent) == 1 and "r retry" not in screen_text(app)
    asyncio.run(check())


def test_target_names_loaded_before_the_full_view_opened_still_name_the_recordings(serve, wait_until, screen_text):
    """P21 and M2, as ruled 12-24: the full view empties the shared targets model when it opens; the Recordings tab,
    `target:` and the replay's title keep the names loaded before, and send nothing for them."""
    async def check():
        server, url = serve()
        server.targets["g-40"] = {**_serve.TARGETS["normal"], "id": "g-40", "name": "rtr-core-01"}
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await fixture_login(app, pilot)
            await wait_until(pilot, lambda: "g-40" in screen.targets.records, "the targets, loaded at login")
            await pilot.press(LEADER, "P")
            await wait_until(pilot, lambda: screen.view_open and screen.recordings.loaded, "the Recordings tab")
            assert not screen.targets.records  # the full view emptied the shared model, as it does
            targets_read = len([1 for method, path, _ in server.requests if path.startswith("/targets")])
            rows, record = screen._recording_model()["recordings"], screen.recordings.record("fixture-recording")
            assert {row.target for row in rows} == {"fixture target"} and "fixture target" in screen_text(app)
            screen._fetch_recordings("target:rtr-core-01")
            await wait_until(pilot, lambda: any("target=g-40" in path for path in recording_requests(server)),
                             "the name, sent as its id")
            screen.open_replay(record, origin="recordings")
            await wait_until(pilot, lambda: screen.replay_open, "the replay view")
            await pilot.pause()
            assert "fixture target" in str(screen.query_one("#canvases").border_title or "")
            assert len([1 for method, path, _ in server.requests if path.startswith("/targets")]) == targets_read
    asyncio.run(check())


def test_the_replay_rows_menu_hint_is_drawn_and_opens_the_menu(serve, wait_until, screen_text):
    """P4 (the designer's D1): at 160x45 and 80x24 the replay row ends with `F1 Menu`; F1 and a click on the hint
    each open the Menu over the replay."""
    from tsb_tui.app import MenuPalette

    async def check(size):
        _, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=size) as pilot:
            screen = await open_recording(app, pilot, wait_until, "fixture-recording")
            await wait_until(pilot, lambda: "■ end" in screen_text(app), "the end, drawn")
            row = screen.status
            assert row.text.rstrip().endswith("F1 Menu"), (size, row.text)
            await pilot.press("f1")
            await wait_until(pilot, lambda: isinstance(app.screen, MenuPalette), "the Menu, by F1")
            await pilot.press("escape")
            await wait_until(pilot, lambda: not isinstance(app.screen, MenuPalette) and screen.replay_open,
                             "back in the replay")
            await pilot.click(row, offset=(row.text.rindex("F1"), 0))
            await wait_until(pilot, lambda: isinstance(app.screen, MenuPalette), "the Menu, by a click")

    for size in ((160, 45), (80, 24)):
        asyncio.run(check(size))


def test_a_stop_at_80_columns_cuts_its_sentence_and_keeps_esc_back_on_the_status_row(serve, wait_until):
    """Rulings (a) and (c) of 12-24 15:45: a recording that went away mid-replay (404) at 80x24: the transport row cuts
    its sentence at a word with `…` and keeps `Esc Back`; the status row offers `Esc Back` though it is under 120
    columns; the sentence is drawn in `danger`."""
    async def check():
        server, url = serve()
        http = server._recording_http

        def gone(user, path, query):
            if path.strip("/").endswith("/frames"):
                return server._err(404, "recording_not_found", "recording not found")
            return http(user, path, query)
        server._recording_http = gone
        app = TsbTuiApp(url)
        async with app.run_test(size=(80, 24)) as pilot:
            screen = await open_recording(app, pilot, wait_until, "fixture-recording")
            view = screen.replay_view
            await wait_until(pilot, lambda: view.player.notice is not None and "Esc Back" in view.transport.text,
                             "the stop, drawn")
            row = view.transport.text
            assert "…" in row and row.rstrip().endswith("Esc Back") and len(row) <= view.transport.size.width, row
            assert "Esc Back" in screen.status.text, screen.status.text
            assert [p.role for p in view.transport._pieces if "longer" in p.text or "…" in p.text] == ["danger"]
    asyncio.run(check())


def test_a_paste_while_the_replay_is_open_reaches_no_session(serve, wait_until):
    """§7, the view never sends anything on a session: a paste while the replay is in front is dropped, though the
    session behind it is attached and this login may type; with the replay closed, the same paste is sent."""
    async def check():
        serve_app, url = serve(InputRecordingApp())
        session_id = make_session(url)
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            app.client.login(_serve.USER, _serve.PASSWORD)
            screen = await attached(pilot, app, session_id, wait_until)
            client_id = screen.pump.state.client_id
            screen.open_replay(app.client.recording("fixture-recording"), origin=None, play=False)
            await wait_until(pilot, lambda: screen.replay_open, "the replay view")
            screen.replay_view.post_message(events.Paste("leak"))
            await pilot.pause()
            await flushed(pilot, screen, serve_app, wait_until)
            assert b"leak" not in b"".join(serve_app.received(client_id))
            screen.close_replay()
            screen.post_message(events.Paste("sent"))
            await wait_until(pilot, lambda: b"sent" in b"".join(serve_app.received(client_id)), "the paste after it")
    asyncio.run(check())


def test_the_status_rows_enter_hint_follows_the_selected_row(serve, wait_until, monkeypatch):
    """§6.1: on the `▾ more` row, ⏎ loads the next page, and the status row's hint says More and sends that; on a
    recording, it says Replay."""
    from tsb_tui.screens.fleet_view import CMD_RECORDINGS_MORE, CMD_REPLAY
    monkeypatch.setenv("TSB_TUI_REPLAY_LIST_LIMIT", "1")

    async def check():
        _, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await open_tab(app, pilot, wait_until)
            view = screen.fleet_view
            # The tab's rows, and its `▾ more` row, come from the view's own model, which takes the loaded page a
            # moment after the Recordings model has it: wait for that state, the one the row and its hint are
            # laid out from, before selecting the row (tsb-tui #250).
            await wait_until(pilot, lambda: view.model.recordings_more and len(view.model.recordings) > 0,
                             "the page and its ▾ more row in the tab's model")
            view.selected = (GROUP_RECORDINGS, MORE_ROW)
            view._relayout()
            enter = screen._fleet_view_keys_target().hints[0]
            assert (enter.key, enter.label) == ("⏎", "More") and enter.action.endswith(CMD_RECORDINGS_MORE), enter
            view.selected = next(key for key in view.layout.rows if key[1] != MORE_ROW)
            view._relayout()
            enter = screen._fleet_view_keys_target().hints[0]
            assert (enter.key, enter.label) == ("⏎", "Replay") and enter.action.endswith(CMD_REPLAY), enter
    asyncio.run(check())


def test_a_recording_lookup_answered_after_the_user_moved_on_opens_nothing(serve, wait_until, monkeypatch):
    """P29: ⏎ on an ended row asks TSB for its record first. If the user closes the full view before TSB answers,
    the late answer opens no replay over what they went to; a lookup still awaited opens it."""
    import threading

    async def check():
        _, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await open_tab(app, pilot, wait_until)
            gate, fetch = threading.Event(), app.client.recording
            monkeypatch.setattr(app.client, "recording", lambda rid: (gate.wait(10), fetch(rid))[1])
            screen.replay_session("fixture-recording", origin="fleet")
            screen.close_fleet_view()
            gate.set()
            await pilot.pause(0.5)
            assert not screen.replay_open
            screen.replay_session("fixture-recording", origin=None)
            await wait_until(pilot, lambda: screen.replay_open, "the replay of a lookup still awaited")
    asyncio.run(check())


def test_only_the_newest_permission_refresh_of_a_login_is_applied(serve, wait_until, monkeypatch):
    """OQ-7 (a): opening the view re-reads `GET /auth/me`. Two opens send two reads; if the older answers last, it is
    dropped, as the Accounts screen's refreshes are, so a permission taken away does not come back."""
    import threading

    async def check():
        _, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await open_recording(app, pilot, wait_until, "fixture-recording")
            older_gate, answers = threading.Event(), iter([{"permissions": ["recording.input"]}, {"permissions": []}])

            def me():
                answer = next(answers)
                if answer["permissions"]:
                    older_gate.wait(10)  # the first read answers last
                return answer

            monkeypatch.setattr(app.client, "me", me)
            client, generation = app.client, app._login_gen
            older = asyncio.ensure_future(screen._refresh_replay_permissions(client, generation))
            await pilot.pause(0.1)
            await screen._refresh_replay_permissions(client, generation)
            assert app.permissions == frozenset()
            older_gate.set()
            await older
            assert app.permissions == frozenset() and screen.replay_view.permissions == frozenset()
    asyncio.run(check())


def test_recordings_opens_for_this_visit_when_the_saved_tabs_leave_it_out(serve, wait_until):
    """Ruled on the #223 review (option (a)): an explicit action is never a silent no-op. With a saved
    `fleet_view.tabs` that omits Recordings, `^\\ P` opens the tab anyway, for this visit only: the next opening of
    the full view shows the saved tabs, and the saved list is not rewritten."""
    from tsb_tui.config import load

    async def check():
        _, url = serve()
        cfg = load(overrides=["fleet_view.tabs=sessions,targets,alerts"])
        app = TsbTuiApp(url, cfg=cfg)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await open_tab(app, pilot, wait_until)
            assert TAB_RECORDINGS in screen.fleet_view.tabs
            screen.close_fleet_view()
            await pilot.pause()
            screen.open_fleet_view()
            await pilot.pause()
            assert TAB_RECORDINGS not in screen.fleet_view.tabs and screen.fleet_view.tab != TAB_RECORDINGS
            assert list(app.cfg["fleet_view.tabs"]) == ["sessions", "targets", "alerts"]
    asyncio.run(check())


def test_the_go_to_fields_show_before_they_have_focus(serve, wait_until):
    """Go to…'s fields are drawn on their own surface, apart from the panel's, so the frame field shows while the time
    field has the focus (the designer's review of the replay view)."""
    from textual.widgets import Input

    async def check():
        _, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await open_recording(app, pilot, wait_until, "fixture-recording")
            screen.replay_view.player.pause()
            await pilot.press("g")
            await wait_until(pilot, lambda: isinstance(app.screen, GoToDialog), "Go to…")
            dialog = app.screen
            panel = dialog.query_one(".panel").styles.background
            frame = dialog.query_one("#goto-frame", Input)
            assert not frame.has_focus
            assert frame.styles.background != panel, (frame.styles.background, panel)
    asyncio.run(check())


def test_the_replay_names_its_recording_as_the_recordings_tab_does(serve, wait_until, screen_text):
    """One recording id, one form: the replay's frame title, its status row and the input dialog show the id as the
    Recordings tab's row does (the shortest unique prefix among the recordings listed, D27)."""
    async def check():
        _, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await open_tab(app, pilot, wait_until)
            label = next(row.id_label for row in screen.fleet_view.model.recordings
                         if row.recording_id == "fixture-recording")
            view = screen.fleet_view
            view.selected = (GROUP_RECORDINGS, "fixture-recording")
            view._relayout()
            await pilot.press("enter")
            await wait_until(pilot, lambda: screen.replay_open, "the replay view")
            replay = screen.replay_view
            await wait_until(pilot, lambda: replay.player.at_end, "the end")
            assert replay.id_label == label
            text = screen_text(app)
            assert f"Replay · fixture target · {label} " in text, text
            assert f"keys → replay · fixture target · {label} · " in text, text
            await pilot.press("i")
            await wait_until(pilot, lambda: isinstance(app.screen, InputConsentDialog), "the input dialog")
            assert f"fixture target · {label}" in screen_text(app)
    asyncio.run(check())


def test_the_owner_column_takes_the_rows_spare_width(serve, wait_until, screen_text):
    """At 160 columns the row has width to spare, and OWNER takes what its longest owner needs of it rather than cut
    `fixture-user` to `fixture-u…` (the designer's review of the replay view)."""
    async def check():
        _, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            await open_tab(app, pilot, wait_until)
            rows = [line for line in screen_text(app).splitlines() if "s.fixture-r" in line and "shell" in line]
            assert rows and all("fixture-user " in row and "fixture-u…" not in row for row in rows), rows
    asyncio.run(check())


def test_the_input_tape_drops_its_oldest_entries_whole_never_part_of_a_time():
    """§3.10's tape at a narrow width (the designer's pick (a)): the oldest entries leave whole and `in …` says some
    did, so a time is never cut (`…4:02:31`). One entry too long alone keeps its time and cuts its text from the left."""
    from tsb_tui.screens.replay_view import tape_line

    entries = ["14:02:31 show interfaces status↵", "14:14:40 show clock↵"]
    assert tape_line(entries, 60) == "in 14:02:31 show interfaces status↵ · 14:14:40 show clock↵"
    assert tape_line(entries, 56) == "in … 14:14:40 show clock↵"
    assert tape_line([], 20) == "in"
    one = tape_line(["14:14:40 show running-config interface Gi1/0/12↵"], 30)
    assert len(one) == 30 and one.startswith("in … 14:14:40 …") and one.endswith("Gi1/0/12↵"), one


def test_the_view_offers_its_rows_range_when_rows_pan_with_the_columns(serve, wait_until, monkeypatch):
    """§3.6: an 80x24 recording in an 80x24 window pans columns and rows; the view gives the status row
    `rows a-b of N` to show after the cols range when there is room for it whole."""
    from test_replay_states_gallery import (
        PAST_THE_GAP,
        hold_at,
        open_states,
        serve_states,
    )

    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server)
        app = TsbTuiApp(url)
        async with app.run_test(size=(80, 24)) as pilot:
            _, view = await open_states(app, pilot, wait_until, play=True)
            await wait_until(pilot, lambda: view.player.position == PAST_THE_GAP, "held")
            span = view.canvas.view_range
            assert span.label and (span.row_first, span.row_last, span.rows) != (1, span.rows, span.rows), span
            target = view.keys_target()
            assert target.note_if_room == f"rows {span.row_first}-{span.row_last} of {span.rows}", target
    asyncio.run(check())


def test_a_list_answer_that_changes_the_set_relabels_the_open_replay(serve, wait_until, screen_text, monkeypatch):
    """The open replay names its recording as the Recordings tab's rows do, and follows them: a list answer that lands
    after the replay opened and changes the recordings listed changes the shortest unique prefix, and the frame title
    and the status row take the new form; an answer that leaves the set as it was leaves the label as it was."""
    from tsb_tui.model.fleet import display_id

    async def check():
        _, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await open_recording(app, pilot, wait_until, "fixture-recording")
            replay = screen.replay_view
            await wait_until(pilot, lambda: replay.player.at_end, "the end")
            min_hex = app.cfg["sessions.id_min_hex"]
            listed = [str(r.get("id")) for r in screen.recordings.records]
            assert "fixture-no-initial-size" in listed, listed  # shares the prefix `fixture-`
            assert replay.id_label == display_id("fixture-recording", listed, min_hex)
            alone = [r for r in screen.recordings.records if str(r.get("id")) == "fixture-recording"]
            answers: list[dict] = []
            monkeypatch.setattr(app.client, "list_recordings",
                                lambda **kwargs: (answers.append(kwargs), {"recordings": alone, "next_cursor": None})[1])
            screen._fetch_recordings("")  # a query answered after the replay opened, listing the recording alone
            await wait_until(pilot, lambda: len(answers) == 1 and len(screen.recordings.records) == 1, "the new list")
            after = display_id("fixture-recording", ["fixture-recording"], min_hex)
            assert after != display_id("fixture-recording", listed, min_hex)
            await wait_until(pilot, lambda: replay.id_label == after, "the label to follow the list")
            text = screen_text(app)
            assert f"Replay · fixture target · {after}" in text, text
            assert f"keys → replay · fixture target · {after} · " in text, text
            screen._fetch_recordings("")  # the same set again: the label stays
            await wait_until(pilot, lambda: len(answers) == 2 and not screen.recordings.loading, "the same list again")
            assert replay.id_label == after
    asyncio.run(check())
