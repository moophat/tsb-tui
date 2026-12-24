"""The replay view against the recording stub, for what `tsbc serve` does not answer (the replay design, revision 2,
§8.2: S1 to S10 through the view and the contract client; S6 as the 19:20 ruling corrects it; P28 with the 22:39 ruling
G1). The engine's own tests (`test_replay_player.py`) prove the same rules without HTTP."""

from __future__ import annotations

import asyncio

from recording_stub import RecordingStubApp, frames_body
from workspace_support import fixture_login

from tsb_tui.app import TsbTuiApp
from tsb_tui.model import replay as R

SIZE = R.Frame(0, 1_800_000_000, 0, R.SIZE, b"\r\n[TSB: size 80x24]\r\n")


def frames_paths(stub) -> list[str]:
    return [p for m, p, _ in stub.requests if p.startswith(f"/recordings/{stub.RECORDING}/frames")]


def recording_calls(stub) -> int:
    return len([p for m, p, _ in stub.requests if p.startswith(f"/recordings/{stub.RECORDING}")])


def row(view) -> str:
    """The transport row's own text: a toast may lie over the screen's bottom right."""
    return view.transport.text


def shows(view, sentence: str) -> bool:
    """The transport row shows `sentence` whole, or, where the row is too narrow, cut at a word and ended with `…`
    (the 12-24 15:45 ruling (a)); the whole sentence stays in the toast and the event log."""
    text = row(view)
    if sentence in text:
        return True
    cuts = [k for k in range(len(sentence) - 1, 0, -1) if sentence[k] == " "]
    return any(sentence[:k].rstrip(" ·;:,") + "…" in text for k in cuts)


async def opened(app, pilot, wait_until, stub, *, play: bool):
    screen = await fixture_login(app, pilot)
    screen.open_replay(stub.record, origin=None, play=play)
    await wait_until(pilot, lambda: screen.replay_open, "the replay view")
    return screen, screen.replay_view


def grid(view) -> str:
    return "\n".join(view.canvas.backend.visible_rows())


def test_s1_a_429_seek_keeps_the_screen_position_and_play_state(serve, wait_until, screen_text):
    async def check():
        stub = RecordingStubApp()
        _, url = serve(stub)
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            _, view = await opened(app, pilot, wait_until, stub, play=False)
            assert await view.player.step_forward()
            before, position = grid(view), view.player.position
            stub.script("screen", stub.error(429, "rate_limited", "too many recording operations", op="screen"))
            outcome = await view.player.seek("index", 3)
            assert not outcome.ok
            await wait_until(pilot, lambda: "TSB is running too many recording operations (rate limited); what is "
                             "shown stays" in row(view), "the sentence")
            assert grid(view) == before and view.player.position == position and not view.player.playing
    asyncio.run(check())


def test_s2_a_503_on_frames_and_on_the_list_says_so_and_r_sends_the_same_request(serve, wait_until, screen_text):
    async def check():
        stub = RecordingStubApp()
        _, url = serve(stub)
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen, view = await opened(app, pilot, wait_until, stub, play=False)
            stub.script("frames", stub.error(503, "recordings_index_unavailable", "index down", op="frames"))
            view.player.play()
            await wait_until(pilot, lambda: "TSB cannot read recordings now (its index is unavailable)"
                             in screen_text(app) and "r Retry" in row(view), "the sentence and r Retry")
            first = frames_paths(stub)[-1]
            await pilot.press("r")
            await wait_until(pilot, lambda: view.player.at_end, "the retried read, played")
            assert frames_paths(stub)[1] == first
            await pilot.press("escape")
            stub.script("list", stub.error(503, "recordings_index_unavailable", "index down", op="list"))
            screen.do_recordings()
            await wait_until(pilot, lambda: "TSB cannot list recordings now (its index is unavailable)"
                             in screen_text(app), "the tab's sentence")
            lists = [p for m, p, _ in stub.requests if p.startswith("/recordings?")]
            await pilot.press("r")
            await wait_until(pilot, lambda: screen.recordings.loaded, "the list, retried")
            assert [p for m, p, _ in stub.requests if p.startswith("/recordings?")][-1] == lists[-1]
    asyncio.run(check())


def test_s3_a_seek_worker_503_says_so_and_play_goes_on(serve, wait_until, screen_text):
    async def check():
        stub = RecordingStubApp()
        _, url = serve(stub)
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            _, view = await opened(app, pilot, wait_until, stub, play=False)
            stub.script("screen", stub.error(503, "seek_worker_unavailable", "no seek worker", op="screen"))
            view.player.playing = True  # as if playing: play goes on after the refusal
            await view.player.seek("index", 2)
            await wait_until(pilot, lambda: "TSB's seek worker is unavailable, so seek is off for now" in row(view), "the sentence")
            await wait_until(pilot, lambda: view.player.at_end, "play went on")
    asyncio.run(check())


def test_s4_s13_answers_that_are_not_whole_apply_nothing_and_offer_retry(serve, wait_until, screen_text):
    """S4: a body without its end record (it "broke off"), a cut record, data after the end, an unknown record kind,
    a bad flag; S13: an index outside the range. Nothing from the range applies, and `r Retry` is offered."""
    good = [SIZE, R.Frame(1, 1_800_000_001, 0, R.OUT, b"one\r\n")]
    broken = {
        "no end record": frames_body(good, end=False),
        "cut record": frames_body(good)[:-4],
        "data after the end": frames_body(good) + b"\x00",
        "unknown record kind": b"\x02" + frames_body(good),
        "bad flag": frames_body(good)[:-1] + b"\x04",
        "index outside": frames_body([R.Frame(200, 1, 0, R.OUT, b"far")]),
    }

    async def check():
        for name, body in broken.items():
            stub = RecordingStubApp()
            _, url = serve(stub)
            app = TsbTuiApp(url)
            async with app.run_test(size=(160, 45)) as pilot:
                _, view = await opened(app, pilot, wait_until, stub, play=False)
                stub.script("frames", (200, body))
                view.player.play()
                words = "broke off before its end record" if name == "no end record" else "was not whole"
                await wait_until(pilot, lambda w=words, v=view: w in row(v), f"{name}: the sentence")
                text = row(view)
                assert "■ stopped · TSB's answer for frames 0 to 128" in text and "r Retry" in text, name
                assert "one" not in grid(view), name
    asyncio.run(check())


def test_s5_a_404_mid_play_stops_with_the_last_screen(serve, wait_until, screen_text):
    async def check():
        stub = RecordingStubApp()
        _, url = serve(stub)
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            _, view = await opened(app, pilot, wait_until, stub, play=False)
            view.player.range_frames = 2
            assert await view.player.step_forward()
            stub.script("frames", stub.error(404, "recording_not_found", "no such recording", op="frames"))
            view.player.play()
            await wait_until(pilot, lambda: "■ stopped · this recording is no longer available to you" in row(view), "the sentence")
            assert "one" in grid(view) and "Esc Back" in row(view)
    asyncio.run(check())


def test_s6_an_unknown_frame_code_stops_for_good_and_its_bytes_never_reach_the_grid(serve, wait_until, screen_text):
    """The 19:20 ruling corrects S6: a code above 10 fails the whole range, as a malformed frame does (H3 (A))."""
    async def check():
        stub = RecordingStubApp()
        _, url = serve(stub)
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen, view = await opened(app, pilot, wait_until, stub, play=False)
            stub.script("frames", (200, frames_body([SIZE, R.Frame(1, 1, 0, R.OUT, b"before\r\n"),
                                                      R.Frame(2, 1, 0, 11, b"SECRET"), R.Frame(3, 1, 0, R.OUT, b"x")])))
            view.player.play()
            await wait_until(pilot, lambda: "This recording holds a frame this TUI cannot show. Update tsb-tui." in row(view), "the sentence")
            assert "SECRET" not in grid(view) and "before" not in grid(view)
            assert "Esc Back" in row(view) and "r Retry" not in row(view)
            sent = recording_calls(stub)
            for key in ("space", "right", "r", "comma", "7"):
                await pilot.press(key)
            await pilot.pause(0.5)
            assert recording_calls(stub) == sent  # no jump past it, nothing more sent in this open
            why = next(why for action, _, why in screen.menu_entries() if action.id == "replay_goto")
            assert why == "this recording has a frame this TUI cannot read"
    asyncio.run(check())


def test_s7_s8_an_unknown_error_code_and_a_fronts_answer(serve, wait_until, screen_text):
    async def check():
        cases = [(RecordingStubApp.error(409, "some_new_code", "its message", op="frames", unlisted=True),
                  "■ stopped · TSB refused: some_new_code (409) · its message", "Esc Back"),
                 (RecordingStubApp.error(500, "another_code", "broke", op="frames", unlisted=True),
                  "TSB failed: another_code (500) · broke", "r Retry"),
                 (RecordingStubApp.error(502, None, "", op="frames", unlisted=True),
                  "the front answered while TSB did not (TSB may be restarting); what is shown stays", "r Retry")]
        for answer, sentence, way in cases:
            stub = RecordingStubApp()
            _, url = serve(stub)
            app = TsbTuiApp(url)
            async with app.run_test(size=(160, 45)) as pilot:
                _, view = await opened(app, pilot, wait_until, stub, play=False)
                stub.script("frames", answer)
                view.player.play()
                await wait_until(pilot, lambda s=sentence, v=view: shows(v, s), sentence)
                assert way in row(view) and sentence.endswith(view.player.notice.text)  # the whole sentence is kept
    asyncio.run(check())


def test_s9_s10_a_malformed_marker_stops_for_good_and_a_marker_past_the_bound_stops_play(serve, wait_until,
                                                                                            screen_text):
    async def check():
        stub = RecordingStubApp()
        _, url = serve(stub)
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            _, view = await opened(app, pilot, wait_until, stub, play=False)
            stub.script("frames", (200, frames_body([SIZE, R.Frame(1, 1, 0, R.SIZE, b"\r\n[TSB: size 80x0]\r\n")])))
            view.player.play()
            permanent = "TSB sent a size marker this TUI cannot read at frame 1; nothing from frames 0 to 128 is shown"
            await wait_until(pilot, lambda: shows(view, permanent), "the permanent sentence")
            assert view.player.notice.text == permanent
            sent = recording_calls(stub)
            assert not view.player.request_seek("index", 3)
            assert recording_calls(stub) == sent
        stub = RecordingStubApp()
        _, url = serve(stub)
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            _, view = await opened(app, pilot, wait_until, stub, play=False)
            stub.script("frames", (200, frames_body([R.Frame(0, 1, 0, R.SIZE, b"\r\n[TSB: size 300x100]\r\n"),
                                                      R.Frame(1, 1, 0, R.OUT, b"wide\r\n"),
                                                      R.Frame(2, 1, 0, R.SIZE, b"\r\n[TSB: size 1001x40]\r\n")])))
            view.player.play()
            await wait_until(pilot, lambda: "this recording's size (1001×40) is beyond what this TUI draws" in row(view), "the bound's sentence")
            assert (view.canvas.backend.cols, view.canvas.backend.rows) == (300, 100)
            assert "cols 1-" in screen_text(app)  # larger than the canvas: it pans, and the status row names the range
    asyncio.run(check())


def test_an_unknown_suffix_says_output_incomplete_at_open(serve, wait_until):
    """P27 with the 19:35 ruling: a TSB line at open, in the web's words."""
    async def check():
        stub = RecordingStubApp()
        stub.record["accounting_state"] = "unknown_suffix"
        _, url = serve(stub)
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            _, view = await opened(app, pilot, wait_until, stub, play=False)
            await wait_until(pilot, lambda: view.tsb_line.display, "the line at open")
            assert "Output after a point in this recording is unknown: TSB could not confirm it." in str(
                view.tsb_line.render())
    asyncio.run(check())


def test_jump_presses_add_up_into_one_seek(serve, wait_until, monkeypatch):
    """P12: presses within `replay.coalesce_ms` add up into one seek, clamped to the recording's end. The window is
    widened here so a loaded machine's key presses cannot fall outside it."""
    monkeypatch.setenv("TSB_TUI_REPLAY_COALESCE_MS", "2000")

    async def check():
        stub = RecordingStubApp()
        _, url = serve(stub)
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            await opened(app, pilot, wait_until, stub, play=False)
            await pilot.press("right", "right", "right")
            await wait_until(pilot, lambda: any("/screen" in p for _, p, _ in stub.requests), "the seek")
            await pilot.pause(2.5)
            seeks = [p for _, p, _ in stub.requests if "/screen" in p]
            assert seeks == [f"/recordings/{stub.RECORDING}/screen?time=2027-01-15T08%3A00%3A04Z"]
    asyncio.run(check())


def test_the_menu_is_headed_by_this_recording_while_the_view_is_in_front(serve, wait_until):
    async def check():
        stub = RecordingStubApp()
        _, url = serve(stub)
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen, _ = await opened(app, pilot, wait_until, stub, play=False)
            entries = screen.menu_entries()
            assert entries[0][0].id == "replay_play" and entries[0][1] == "Space"
            assert screen.menu_group(entries[0][0]) == "This recording · fixture target · s.stub-r"  # its loaded name
            await pilot.press("escape")
            await wait_until(pilot, lambda: not screen.replay_open, "the view closed")
            assert not any(action.id.startswith("replay_") for action, _, _ in screen.menu_entries())
    asyncio.run(check())


def test_another_session_type_plays_only_past_its_notice(serve, wait_until):
    """P22: "s.… is an exec session: its bytes may not be a terminal's. [ Play it anyway ] [ Back ]"."""
    from tsb_tui.screens.replay_view import NotShellNotice

    async def check():
        stub = RecordingStubApp()
        stub.record["session_type"] = "exec"
        _, url = serve(stub)
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await fixture_login(app, pilot)
            screen.open_replay(stub.record, origin=None)
            await wait_until(pilot, lambda: isinstance(app.screen, NotShellNotice), "the notice")
            assert not screen.replay_open and not frames_paths(stub)
            await pilot.press("enter")
            await wait_until(pilot, lambda: screen.replay_open and screen.replay_view.player.at_end, "played anyway")
    asyncio.run(check())


def test_a_recording_id_that_is_not_path_safe_is_never_put_in_a_path(serve, wait_until):
    """`common#/$defs/id` is path-safe on purpose; an id that breaks it is refused before anything is sent."""
    async def check():
        stub = RecordingStubApp()
        _, url = serve(stub)
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await fixture_login(app, pilot)
            screen.open_replay({**stub.record, "id": "../sessions"}, origin=None)
            await pilot.pause(0.3)
            assert not screen.replay_open
            assert not [p for _, p, _ in stub.requests if "/frames" in p or "/screen" in p]
    asyncio.run(check())


def test_the_line_at_open_never_wipes_a_later_tsb_line(serve, wait_until, monkeypatch):
    """P7: a newer TSB line replaces the one at open, and the open line's own hold then leaves it alone."""
    monkeypatch.setenv("TSB_TUI_REPLAY_LINE_HOLD_S", "0.5")

    async def check():
        stub = RecordingStubApp()
        stub.record["accounting_state"] = "unknown_suffix"
        _, url = serve(stub)
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            _, view = await opened(app, pilot, wait_until, stub, play=False)
            await wait_until(pilot, lambda: view.tsb_line.display, "the line at open")
            view.line("▲ output lost here (a gap TSB declared)", "warn")  # the player's next line, as the sink gets it
            await asyncio.sleep(1.0)  # past the open line's hold
            await pilot.pause()
            assert view.tsb_line.display and "output lost here" in str(view.tsb_line.render())
    asyncio.run(check())


def test_the_replays_status_note_and_title_show_broker_strings_as_text(serve, wait_until):
    """As the Targets tab does (`as_text`): the owner, target and end words carry no control byte to the screen."""
    async def check():
        stub = RecordingStubApp()
        evil = "\x1b]0;owned\x07"
        stub.record.update(owner="fixture-user" + evil, target_id="g-40" + evil, end_state="killed" + evil)
        _, url = serve(stub)
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen, view = await opened(app, pilot, wait_until, stub, play=False)
            note = view.status_note()
            assert note.isprintable() and note.count("␛") == 3, note
            await pilot.pause()
            title = str(screen.query_one("#canvases").border_title or "")
            assert "\x1b" not in title and "␛" in title, title
    asyncio.run(check())


def test_jump_presses_add_up_before_the_end_clamps_them(serve, wait_until, monkeypatch):
    """P12: three presses of a one-second jump add up to one seek three seconds in; a jump that recomputed each press
    from where the view stands would send one second, or three seeks."""
    monkeypatch.setenv("TSB_TUI_REPLAY_COALESCE_MS", "2000")
    monkeypatch.setenv("TSB_TUI_REPLAY_JUMP_S", "1")

    async def check():
        stub = RecordingStubApp()
        _, url = serve(stub)
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            await opened(app, pilot, wait_until, stub, play=False)
            await pilot.press("right", "right", "right")
            await wait_until(pilot, lambda: any("/screen" in p for _, p, _ in stub.requests), "the seek")
            await pilot.pause(2.5)
            seeks = [p for _, p, _ in stub.requests if "/screen" in p]
            assert seeks == [f"/recordings/{stub.RECORDING}/screen?time=2027-01-15T08%3A00%3A03Z"]
    asyncio.run(check())
