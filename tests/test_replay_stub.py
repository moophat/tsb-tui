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
                await wait_until(pilot, lambda s=sentence, v=view: s in row(v), sentence)
                assert way in row(view)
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
            await wait_until(pilot, lambda: "TSB sent a size marker this TUI cannot read at frame 1; nothing from "
                             "frames 0 to 128 is shown" in row(view), "the permanent sentence")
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
