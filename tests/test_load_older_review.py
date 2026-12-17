"""Load older, review fixes: a page is drawn whole whatever the scrollback knob says, an error lands only in the view that
asked, a second Enter during a render starts no load, and a resize keeps the pages it drew rows from.

Why it matters (Rule 9): the operator reads these rows as the broker's history. Rows dropped without a word, an error
written into another session's status row, pages that regress to an older set, or rows that never come back after a
resize all show history that is not what the broker holds.
"""

from __future__ import annotations

import asyncio
import threading

from drive_support import Rig
from input_server import make_session
from page_stub import PagesApp, answer, no_ground_answer
from stub_server import record_output
from test_load_older import FRAMES, Scene, _frames, _scene
from tsb_contract_client.client import ApiError
from tsbc import _serve
from workspace_support import named_sessions, open_here

from tsb_tui.widgets import older_rows

LONG_PAGE = b"".join(b"PAGE%03d\r\n" % i for i in range(62))


def _no_history_budget(scene: Scene, monkeypatch) -> None:
    monkeypatch.setitem(scene.app.cfg._values, "term.scrollback_bytes", 0)


def test_a_page_taller_than_the_screen_is_drawn_whole_with_no_scrollback_budget(
        serve, wait_until, screen_text, monkeypatch) -> None:
    """The engine that renders a page holds every row of it, whatever `term.scrollback_bytes` says."""

    async def _check() -> None:
        script = [answer(LONG_PAGE, first=1, last=10, more=False)]
        async with _scene(serve, wait_until, screen_text, PagesApp(script=script), _frames(10)) as scene:
            _no_history_budget(scene, monkeypatch)
            await scene.open_view()
            await scene.load(1)
            assert scene.canvas.older_rows == 62 + 1, "62 rows of the page and the seam header"

    asyncio.run(_check())


def test_drive_load_older_returns_every_line_of_a_tall_page_with_no_scrollback_budget(serve, tmp_path) -> None:
    async def check() -> None:
        server, url = serve(PagesApp(script=[answer(LONG_PAGE, first=1, last=10, more=False)]))
        sid = make_session(url, _serve.USER)
        record_output(server, sid, *_frames(10))
        async with Rig(url, tmp_path=tmp_path, overrides=("term.scrollback_bytes=0",)) as rig:
            await rig.login()
            await rig.attach(sid)
            got = await rig.cmd("load_older", session=sid)
            assert got["ok"] and len(got["lines"]) == 62, got

    asyncio.run(check())


async def _open_two(serve, wait_until):
    from workspace_support import fixture_login

    from tsb_tui.app import TsbTuiApp

    serve_app, url = serve(PagesApp())
    a, b = named_sessions(url, serve_app, "rtr-core-01", "rtr-core-02")
    for sid in (a, b):
        record_output(serve_app, sid, *_frames(10))
    app = TsbTuiApp(url)
    return app, serve_app, a, b, fixture_login


def _failing(app, sid: str, text: str) -> None:
    real = app.client.output_page

    def output_page(session_id, before_seq):
        if session_id == sid:
            raise OSError(text)
        return real(session_id, before_seq)

    app.client.output_page = output_page


def test_an_error_for_a_session_left_behind_is_not_written_into_the_view_now_open(serve, wait_until) -> None:
    """A's page request fails after the user is in B's scroll view: B's status row says nothing of it."""

    async def _check() -> None:
        app, _, a, b, login = await _open_two(serve, wait_until)
        async with app.run_test(size=(120, 30)) as pilot:
            screen = await login(app, pilot)
            await open_here(app, pilot, wait_until, a, b)
            screen.close_sidebar()
            await wait_until(pilot, lambda: screen.front.session_id == b, "B in front")
            _failing(app, a, "boom-for-a")
            slot_a = screen.slot_for(a)
            await pilot.press("ctrl+backslash", "[")
            await wait_until(pilot, lambda: "keys → scroll" in screen.status.text, "B's scroll view")
            older_a = screen.older_for(slot_a)
            screen.run_worker(screen._load_older(slot_a, older_a), exclusive=False)
            await pilot.pause(0.5)  # the failed request has come back by now
            assert not older_a.busy
            assert "boom-for-a" not in screen.status.text, screen.status.text

    asyncio.run(_check())


def test_an_error_for_the_view_now_open_is_still_said(serve, wait_until) -> None:
    async def _check() -> None:
        app, _, a, b, login = await _open_two(serve, wait_until)
        async with app.run_test(size=(120, 30)) as pilot:
            screen = await login(app, pilot)
            await open_here(app, pilot, wait_until, a, b)
            screen.close_sidebar()
            await wait_until(pilot, lambda: screen.front.session_id == b, "B in front")
            _failing(app, b, "boom-for-b")
            await pilot.press("ctrl+backslash", "[")
            await wait_until(pilot, lambda: "keys → scroll" in screen.status.text, "B's scroll view")
            await pilot.press("enter")
            await wait_until(pilot, lambda: "boom-for-b" in screen.status.text, "B's own error")

    asyncio.run(_check())


def test_a_second_enter_during_an_unfinished_render_starts_no_load(
        serve, wait_until, screen_text, monkeypatch) -> None:
    """The pager stays busy until the rows are published, so a second Enter cannot start a load whose page set a slower,
    earlier render would then replace."""

    async def _check() -> None:
        started, release = threading.Event(), threading.Event()
        from tsb_tui.screens import terminal

        real = terminal.render_older

        def slow(canvas, older, **kwargs):
            started.set()
            release.wait(10)
            return real(canvas, older, **kwargs)

        monkeypatch.setattr(terminal, "render_older", slow)
        async with _scene(serve, wait_until, screen_text, PagesApp(), _frames(FRAMES)) as scene:
            await scene.open_view()
            await scene.pilot.press("enter")
            await asyncio.to_thread(started.wait, 10)
            await scene.pilot.press("enter")
            await scene.pilot.pause(0.3)
            assert scene.serve_app.page_queries == [FRAMES + 1], "no second load while the first is still drawing"
            release.set()
            await wait_until(scene.pilot, lambda: scene.canvas.older_rows > 0, "the first page drawn")
            assert len(scene.screen.slot_for(scene.sid).older.pages) == 1

    asyncio.run(_check())


def test_a_resize_keeps_the_pages_and_reopening_the_view_draws_them_again_with_no_request(
        serve, wait_until, screen_text) -> None:
    """The rows drawn for the old geometry are gone after a resize; the pages are kept, the walk stays exhausted, and the
    rows come back from them with nothing asked of the broker."""

    async def _check() -> None:
        script = [answer(b"OLDER-A\r\nOLDER-B\r\n", first=1, last=2, more=False)]
        async with _scene(serve, wait_until, screen_text, PagesApp(script=script), _frames(10)) as scene:
            await scene.open_view()
            await scene.load(1)
            drawn = scene.canvas.older_rows
            assert drawn > 0 and scene.screen.slot_for(scene.sid).older.exhausted
            await scene.pilot.press("escape")
            scene.canvas.resize_grid(70, 24)  # the session's size changed
            await wait_until(scene.pilot, lambda: scene.canvas.older_rows == 0, "the old rows gone")
            await scene.open_view()
            await wait_until(scene.pilot, lambda: scene.canvas.older_rows == drawn, "the rows drawn again")
            assert scene.serve_app.page_queries == [11], "no new request"
            assert scene.screen.slot_for(scene.sid).older.exhausted

    asyncio.run(_check())


def test_a_run_far_above_a_storage_page_comes_back_with_every_line(serve, wait_until, screen_text) -> None:
    """20,000 lines of 79 characters at 80 columns (about 1.6 MB, above the broker's page cap) render through `render_run`
    with every line in order: the budget covers the rows the run makes, not only its raw bytes."""

    async def _check() -> None:
        lines = 20_000
        data = b"".join(b"%05d" % i + b"x" * 74 + b"\r\n" for i in range(lines))
        async with _scene(serve, wait_until, screen_text, PagesApp(), _frames(10)) as scene:
            strips = await asyncio.to_thread(older_rows.render_run, scene.canvas, data, cols=80, rows=24)
            texts = [strip.text.rstrip() for strip in strips]
            assert len(texts) == lines, len(texts)
            assert texts[0].startswith("00000") and texts[-1].startswith(f"{lines - 1:05d}")

    asyncio.run(_check())


def test_a_live_engine_keeps_its_configured_budget_and_only_the_older_render_has_none(
        serve, wait_until, screen_text) -> None:
    """The session's own engine is held to `term.scrollback_bytes`; None (no limit) is for rendering an older run only."""

    async def _check() -> None:
        from tsb_tui.term import VTBackend

        async with _scene(serve, wait_until, screen_text, PagesApp(), _frames(10)) as scene:
            live = scene.canvas.backend
            assert live.scrollback_bytes == scene.app.cfg["term.scrollback_bytes"]
            data = b"".join(b"%05d\r\n" % i for i in range(3000))
            limited = VTBackend(live.lib, 80, 24, scrollback_bytes=0)
            free = VTBackend(live.lib, 80, 24, scrollback_bytes=None)
            try:
                limited.feed(data)
                free.feed(data)
                assert limited.scrollback_position().total < 3000 <= free.scrollback_position().total
            finally:
                limited.close()
                free.close()

    asyncio.run(_check())


def test_a_reattach_does_not_draw_the_previous_attachments_pages_when_the_view_reopens(
        serve, wait_until, screen_text) -> None:
    """A new prefix is a new screen: pages loaded above the old one are not drawn above the new dump."""

    async def _check() -> None:
        script = [answer(b"OLDER-A\r\nOLDER-B\r\n", first=1, last=2, more=False)]
        async with _scene(serve, wait_until, screen_text, PagesApp(script=script), _frames(10)) as scene:
            slot = scene.screen.slot_for(scene.sid)
            await scene.open_view()
            await scene.load(1)
            await scene.pilot.press("escape")
            slot.pump.state.prefix = dict(slot.pump.state.prefix)  # the reattach's prefix: a new screen
            scene.canvas._reset_rows()  # and its dump completing clears the drawn rows
            await scene.open_view()
            await scene.pilot.pause(0.5)
            assert scene.canvas.older_rows == 0, "the old attachment's pages are not drawn"
            assert scene.serve_app.page_queries == [11]

    asyncio.run(_check())


def test_a_render_started_before_a_resize_is_not_published_at_the_old_width(
        serve, wait_until, screen_text, monkeypatch) -> None:
    """The rows published are the rendering at the grid's width when they are published, not the one a render began at."""

    async def _check() -> None:
        started, release = threading.Event(), threading.Event()
        from tsb_tui.screens import terminal

        real = terminal.render_older

        def slow(canvas, older, **kwargs):
            rendered = real(canvas, older, **kwargs)  # at the width the grid has now
            started.set()
            release.wait(10)
            return rendered

        monkeypatch.setattr(terminal, "render_older", slow)
        script = [answer(b"OLDER-A\r\nOLDER-B\r\n", first=1, last=2, more=False)]
        async with _scene(serve, wait_until, screen_text, PagesApp(script=script), _frames(10)) as scene:
            await scene.open_view()
            await scene.pilot.press("enter")
            await asyncio.to_thread(started.wait, 10)
            scene.canvas.resize_grid(70, 24)
            release.set()
            await wait_until(scene.pilot, lambda: scene.canvas.older_rows > 0, "the rows published")
            assert {strip.cell_length for strip in scene.canvas._older} == {70}

    asyncio.run(_check())


def test_esc_during_a_second_render_leaves_the_view_to_draw_that_page_when_it_reopens(
        serve, wait_until, screen_text, monkeypatch) -> None:
    """Page 1 is drawn, page 2 is retained but its render is dropped by Esc: reopening draws both pages, from what is
    kept, with nothing asked of the broker."""

    async def _check() -> None:
        started, release = threading.Event(), threading.Event()
        from tsb_tui.screens import terminal

        real, calls = terminal.render_older, []

        def slow(canvas, older, **kwargs):
            calls.append(len(older.pages))
            rendered = real(canvas, older, **kwargs)
            if len(calls) == 2:
                started.set()
                release.wait(10)
            return rendered

        monkeypatch.setattr(terminal, "render_older", slow)
        script = [answer(b"PAGE-ONE\r\n", first=3, last=4, more=True), answer(b"PAGE-TWO\r\n", first=1, last=2, more=False)]
        async with _scene(serve, wait_until, screen_text, PagesApp(script=script), _frames(10)) as scene:
            await scene.open_view()
            await scene.load(1)
            await scene.pilot.press("enter")
            await asyncio.to_thread(started.wait, 10)
            await scene.pilot.press("escape")
            release.set()
            older = scene.screen.slot_for(scene.sid).older
            await wait_until(scene.pilot, lambda: not older.busy and len(older.pages) == 2, "the second load to end")
            await scene.open_view()

            def both() -> bool:
                text = " ".join(strip.text for strip in scene.canvas._older)
                return "PAGE-ONE" in text and "PAGE-TWO" in text

            await wait_until(scene.pilot, both, "both pages drawn")
            assert scene.serve_app.page_queries == [11, 3]

    asyncio.run(_check())


def test_two_enters_in_one_burst_start_one_load_and_the_page_is_held_once(serve, wait_until, screen_text) -> None:
    """The pager is reserved when the load is scheduled, so a second Enter before the worker's first step starts nothing."""

    async def _check() -> None:
        async with _scene(serve, wait_until, screen_text, PagesApp(), _frames(FRAMES)) as scene:
            await scene.open_view()
            scene.screen.do_load_older()
            scene.screen.do_load_older()  # the same burst: no await between the two keys
            older = scene.screen.slot_for(scene.sid).older
            await wait_until(scene.pilot, lambda: older.pages and not older.busy, "the load to end")
            await scene.pilot.pause(0.3)
            assert scene.serve_app.page_queries == [FRAMES + 1]
            assert len(older.pages) == 1

    asyncio.run(_check())


def test_a_load_cancelled_before_it_starts_releases_the_pager(serve, wait_until, screen_text) -> None:
    """A task cancelled before its body runs never reaches a `finally` of its own: the pager is still released, and a
    later Enter loads."""

    async def _check() -> None:
        async with _scene(serve, wait_until, screen_text, PagesApp(), _frames(FRAMES)) as scene:
            await scene.open_view()
            scene.screen.do_load_older()
            for task in list(scene.screen._older_tasks):
                task.cancel()
            older = scene.screen.slot_for(scene.sid).older
            await wait_until(scene.pilot, lambda: not older.busy, "the pager released")
            assert scene.serve_app.page_queries == []
            await scene.load(1)
            assert scene.serve_app.page_queries == [FRAMES + 1]

    asyncio.run(_check())


def test_a_screen_unmounted_mid_load_makes_no_further_request_and_releases_the_pager(
        serve, wait_until, screen_text) -> None:
    """The older tasks are cancelled with the screen: a load that would follow a no-ground answer stops after the
    request in flight."""

    async def _check() -> None:
        started, release = threading.Event(), threading.Event()
        script = [no_ground_answer(7), answer(b"OLDER-A\r\n", first=3, last=6, more=True)]
        async with _scene(serve, wait_until, screen_text, PagesApp(script=script), _frames(10)) as scene:
            client, real, calls = scene.app.client, scene.app.client.output_page, []

            def output_page(session_id, before_seq):
                calls.append(before_seq)
                started.set()
                release.wait(10)
                return real(session_id, before_seq)

            client.output_page = output_page
            await scene.open_view()
            await scene.pilot.press("enter")
            await asyncio.to_thread(started.wait, 10)
            older = scene.screen.slot_for(scene.sid).older
            scene.screen.on_unmount()
            release.set()
            await wait_until(scene.pilot, lambda: not older.busy, "the pager released")
            await scene.pilot.pause(0.3)
            assert calls == [11], calls

    asyncio.run(_check())


def _recording_notify(app):
    seen = []
    app.notify_api_error = lambda exc, **kwargs: seen.append((exc.status, kwargs))
    return seen


def test_a_401_from_a_load_ends_the_login_with_the_client_and_generation_it_started_under(
        serve, wait_until) -> None:
    """The login ended whatever view is in front when the answer comes: it goes through `notify_api_error`."""

    async def _check() -> None:
        app, _, a, b, login = await _open_two(serve, wait_until)
        async with app.run_test(size=(120, 30)) as pilot:
            screen = await login(app, pilot)
            await open_here(app, pilot, wait_until, a, b)
            screen.close_sidebar()
            await wait_until(pilot, lambda: screen.front.session_id == b, "B in front")
            client, generation = app.client, app._login_gen
            seen = _recording_notify(app)

            def refused(session_id, before_seq):
                raise ApiError(401, "unauthenticated", "the login ended")

            app.client.output_page = refused
            await pilot.press("ctrl+backslash", "[")
            await wait_until(pilot, lambda: "keys → scroll" in screen.status.text, "B's scroll view")
            slot_a = screen.slot_for(a)
            screen._start_older_task(screen.older_for(slot_a), screen._load_older(slot_a, screen.older_for(slot_a)))
            await wait_until(pilot, lambda: seen, "notify_api_error")
            assert seen == [(401, {"client": client, "generation": generation})]

    asyncio.run(_check())


def test_a_500_from_a_load_only_updates_the_notice_of_its_own_view(serve, wait_until) -> None:
    async def _check() -> None:
        app, _, a, b, login = await _open_two(serve, wait_until)
        async with app.run_test(size=(120, 30)) as pilot:
            screen = await login(app, pilot)
            await open_here(app, pilot, wait_until, a, b)
            screen.close_sidebar()
            await wait_until(pilot, lambda: screen.front.session_id == b, "B in front")
            seen = _recording_notify(app)

            def broken(session_id, before_seq):
                raise ApiError(500, "internal", "boom-500")

            app.client.output_page = broken
            await pilot.press("ctrl+backslash", "[")
            await wait_until(pilot, lambda: "keys → scroll" in screen.status.text, "B's scroll view")
            await pilot.press("enter")
            await wait_until(pilot, lambda: "boom-500" in screen.status.text, "B's own notice")
            assert seen == []

    asyncio.run(_check())
