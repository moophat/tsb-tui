"""Load older: the scroll view asks the broker for pages of output before what this client holds, on its user's key only.

Why it matters (Rule 9): a page is output the operator has not seen, drawn above the screen they are on. It must come
only when they ask (Enter), start where the last one stopped (the seq the broker last named, never a guess), cross a gap
without pretending it is not there, stop when the broker says nothing is older, never read an empty no-ground answer as
the end of history (scroll-control rule 14), and leave the session alone: nothing sent on it, and Esc back to the live
view exactly as it was. Servers: the contract's in-process fixture server (`tsbc serve`) for the walk to the end and the
session with no scrollback; a page handler of this repo's (`page_stub.py`) for the no-ground answer and the gap, which the
released `tsbc serve` cannot give.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
from dataclasses import dataclass
from typing import Any

from input_server import flushed
from page_stub import NoScrollbackApp, PagesApp, answer, no_ground_answer
from stub_server import record_output
from workspace_support import fixture_login, named_sessions, open_here

from tsb_tui.app import TsbTuiApp
from tsb_tui.screens.terminal import TerminalScreen

LEADER = "ctrl+backslash"
LINE = b"L%03d " + b"x" * 58 + b"\r\n"
GAP_LINE = "output lost here (a gap TSB declared)"
NO_OLDER_NOTE = "nothing older: the broker serves no output before this"
NO_SCROLLBACK_NOTE = "this session keeps no scrollback at the broker, so there is nothing older to load"
FRAMES = 150
PAGE_CAP = 4096  # what `tsbc serve` serves a page asked for without `max_bytes`


def _frames(count: int) -> list[bytes]:
    return [LINE % i for i in range(count)]


def _served_firsts(chunks: list[bytes]) -> list[int]:
    """The first seq of each page `tsbc serve` serves walking back from the newest: whole frames, newest first, up to
    4096 bytes, a frame that does not fit left for the next page."""
    firsts, top = [], len(chunks)
    while top > 0:
        size, first = 0, top + 1
        for seq in range(top, 0, -1):
            if first <= top and size + len(chunks[seq - 1]) > PAGE_CAP:
                break
            size += len(chunks[seq - 1])
            first = seq
        firsts.append(first)
        top = first - 1
    return firsts


@dataclass
class Scene:
    app: TsbTuiApp
    pilot: Any
    screen: TerminalScreen
    serve_app: PagesApp
    sid: str
    wait_until: Any
    screen_text: Any

    @property
    def canvas(self):
        return self.screen.canvas

    @property
    def client_id(self) -> str:
        return self.screen.pump.state.client_id

    async def open_view(self) -> None:
        await self.pilot.press(LEADER, "[")
        await self.wait_until(self.pilot, lambda: "keys → scroll" in self.screen.status.text, "the scroll view")

    async def load(self, loaded: int) -> None:
        """Enter, then wait until `loaded` pages are drawn."""
        await self.pilot.press("enter")
        await self.wait_until(self.pilot, lambda: self.screen.slot_for(self.sid).older is not None
                              and len(self.screen.slot_for(self.sid).older.pages) == loaded
                              and self.canvas.older_rows > 0 and self.canvas.painted, f"{loaded} page(s) loaded")
        await self.pilot.pause()

    async def says(self, text: str) -> None:
        await self.wait_until(self.pilot, lambda: text in self.screen_text(self.app), f"{text!r} on screen")

    def seen(self) -> str:
        return self.screen_text(self.app)

    async def settled(self) -> None:
        await flushed(self.pilot, self.screen, self.serve_app, self.wait_until)


@contextlib.asynccontextmanager
async def _scene(serve, wait_until, screen_text, server: PagesApp, chunks: list[bytes]):
    serve_app, url = serve(server)
    (sid,) = named_sessions(url, serve_app, "rtr-core-01")
    record_output(serve_app, sid, *chunks)
    app = TsbTuiApp(url)
    async with app.run_test(size=(120, 30)) as pilot:
        screen = await fixture_login(app, pilot)
        await open_here(app, pilot, wait_until, sid)
        screen.close_sidebar()
        await wait_until(pilot, lambda: screen.front.session_id == sid, "the session in front")
        yield Scene(app, pilot, screen, serve_app, sid, wait_until, screen_text)


def test_enter_walks_back_page_by_page_to_more_false_and_then_asks_no_more(serve, wait_until, screen_text) -> None:
    """Each Enter asks for the page before the oldest seq loaded (the first one before the seq the screen was rebuilt
    at), the header names the seqs loaded and their bytes, and once the broker says `More` false the key asks nothing
    and says so: the walk ends where the broker's history does."""

    async def _check() -> None:
        chunks = _frames(FRAMES)
        firsts = _served_firsts(chunks)
        assert len(firsts) == 3
        async with _scene(serve, wait_until, screen_text, PagesApp(), chunks) as scene:
            await scene.open_view()
            assert scene.serve_app.page_queries == [], "opening the view asks for nothing"
            await scene.load(1)
            assert scene.serve_app.page_queries == [FRAMES + 1]
            await scene.says(f"seq {firsts[0]} to {FRAMES}")
            await scene.load(2)
            await scene.load(3)
            assert scene.serve_app.page_queries == [FRAMES + 1, firsts[0], firsts[1]]
            loaded = sum(len(c) for c in chunks)
            await scene.says(f"seq 1 to {FRAMES} · {loaded:,} bytes".replace(",", " "))
            await scene.pilot.press("enter")
            await scene.says(NO_OLDER_NOTE)
            assert scene.serve_app.page_queries == [FRAMES + 1, firsts[0], firsts[1]], "More false: nothing more is asked"
            await scene.settled()
            assert scene.serve_app.received(scene.client_id) == [], "nothing was sent on the session"

    asyncio.run(_check())


def test_a_session_whose_prefix_carried_no_scrollback_is_never_paged(serve, wait_until, screen_text) -> None:
    """Rule 13: no `scrollback` in the prefix means no ring at the broker; Enter says so and asks for nothing, and the
    view offers no Load older."""

    async def _check() -> None:
        async with _scene(serve, wait_until, screen_text, NoScrollbackApp(), _frames(40)) as scene:
            await scene.open_view()
            assert "Load older" not in scene.screen.status.text
            await scene.pilot.press("enter")
            await scene.says(NO_SCROLLBACK_NOTE)
            await scene.settled()
            assert scene.serve_app.page_queries == []

    asyncio.run(_check())


def test_a_no_ground_answer_is_followed_by_its_next_before_seq_and_never_read_as_the_end(
        serve, wait_until, screen_text) -> None:
    """Rule 14: an empty body with `TSB-Page-No-Ground` continues at `TSB-Page-Next-Before-Seq`, inside the one key
    press, and the page it finds is drawn."""

    async def _check() -> None:
        script = [no_ground_answer(7), answer(b"OLDER-A\r\n", first=3, last=6, more=True)]
        async with _scene(serve, wait_until, screen_text, PagesApp(script=script), _frames(10)) as scene:
            await scene.open_view()
            await scene.load(1)
            assert scene.serve_app.page_queries == [11, 7], "the second request is the first answer's cursor"
            await scene.says("OLDER-A")
            assert scene.screen.slot_for(scene.sid).older.more is True

    asyncio.run(_check())


def test_a_page_above_a_gap_is_drawn_under_a_gap_line_and_the_seam_header_names_what_was_loaded(
        serve, wait_until, screen_text) -> None:
    """Ruling 14 and 17: a run ends at a gap. The page that says `TSB-Page-Gap` true is drawn after a gap line that
    says output was lost, older runs above it, and the loaded range and its bytes sit in a header line at the seam with
    the rows the engine holds, in that order."""

    async def _check() -> None:
        newer = b"OLDER-A\r\n"
        older = b"OLDER-B\r\n"
        script = [answer(newer, first=4, last=6, more=True, gap=True), answer(older, first=1, last=2, more=False)]
        async with _scene(serve, wait_until, screen_text, PagesApp(script=script), _frames(10)) as scene:
            await scene.open_view()
            await scene.load(1)
            await scene.load(2)
            assert scene.serve_app.page_queries == [11, 4]
            text = scene.seen()
            header = f"seq 1 to 6 · {len(newer) + len(older)} bytes"
            positions = [text.index(part) for part in ("OLDER-B", GAP_LINE, "OLDER-A", header)]
            assert positions == sorted(positions), text
            assert text.index(header) < text.index("L000"), "the header is above the rows the engine holds"

    asyncio.run(_check())


def test_esc_returns_to_the_live_view_unchanged_and_nothing_was_sent(serve, wait_until, screen_text) -> None:
    """Loading older changes only the view: Esc closes it, the viewport is back on the live screen with the rows it had,
    and the session was sent nothing."""

    async def _check() -> None:
        async with _scene(serve, wait_until, screen_text, PagesApp(), _frames(80)) as scene:
            live = list(scene.canvas.backend.visible_rows())
            await scene.open_view()
            await scene.load(1)
            assert scene.canvas.older_shown > 0
            await scene.pilot.press("escape")
            await wait_until(scene.pilot, lambda: not scene.screen.scroll_view_open, "Esc to close")
            await wait_until(scene.pilot, lambda: scene.canvas.older_shown == 0 and scene.canvas.painted, "live again")
            assert list(scene.canvas.backend.visible_rows()) == live
            assert "keys → scroll" not in scene.screen.status.text
            assert "Load older" not in scene.screen.status.text and "seq " not in scene.seen()
            await scene.settled()
            assert scene.serve_app.received(scene.client_id) == []

    asyncio.run(_check())


def _osc52(text: str) -> str:
    return f"\x1b]52;c;{base64.b64encode(text.encode('utf-8')).decode('ascii')}\a"


def test_enter_loads_older_with_nothing_selected_and_copies_with_a_selection_and_y_always_copies(
        serve, wait_until, screen_text, monkeypatch) -> None:
    """Ruling 17: Enter is Load older while no selection is active and Copy while one is; `y` is Copy and never loads.
    The footer offers `⏎ Load older` only while nothing is selected."""

    async def _check() -> None:
        async with _scene(serve, wait_until, screen_text, PagesApp(), _frames(120)) as scene:
            sent: list[str] = []
            driver = scene.app._driver
            real = driver.write
            monkeypatch.setattr(driver, "write", lambda data: (sent.append(data) if data.startswith("\x1b]52;") else None,
                                                               real(data))[1])
            await scene.open_view()
            assert "⏎ Load older" in scene.screen.status.text

            await scene.pilot.press("y")  # nothing selected: not a load
            await scene.pilot.pause(0.2)  # (not `settled`: its marker is a resize, which closes the view)
            assert scene.serve_app.page_queries == [] and sent == []

            await scene.pilot.press("v")
            await wait_until(scene.pilot, lambda: "y Copy" in scene.screen.status.text, "the copy hint")
            assert "Load older" not in scene.screen.status.text
            await scene.pilot.press("enter")
            await wait_until(scene.pilot, lambda: len(sent) == 1, "Enter to copy")
            assert scene.serve_app.page_queries == [], "with a selection Enter copies and loads nothing"
            await scene.pilot.press("y")
            await wait_until(scene.pilot, lambda: len(sent) == 2, "y to copy")
            assert scene.serve_app.page_queries == []

            await scene.pilot.press("v")  # takes the selection off
            await wait_until(scene.pilot, lambda: "⏎ Load older" in scene.screen.status.text, "the load hint again")
            await scene.load(1)
            assert scene.serve_app.page_queries == [121]
            assert len(sent) == 2

    asyncio.run(_check())
