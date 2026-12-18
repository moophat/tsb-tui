"""Regression checks for search and copy in the combined row space."""
import asyncio
from contextlib import contextmanager

import pytest
from page_stub import PagesApp, answer
from test_load_older import _frames, _scene
from test_scroll_search import _search

from tsb_tui.term.backend import RowText
from tsb_tui.term.selection import Selection
from tsb_tui.term.view_rows import ViewRows


class Backend:
    generation = 1

    def __init__(self):
        self.locked = False

    @contextmanager
    def lock(self):
        self.locked = True
        try:
            yield
        finally:
            self.locked = False

    def grid_lines(self):
        return ["held"]

    def changed_since(self, generation):
        assert self.locked, "generation comparison must hold the engine lock"
        return generation != self.generation

    def row_texts(self, first, last):
        return [RowText("held", False)]


def test_older_search_text_has_the_same_trailing_space_policy_as_held_rows():
    rows = ViewRows(Backend())
    rows.older = [RowText("older   ", False), None]
    assert rows.grid_lines() == ["older", "", "held"]


def test_view_generation_check_holds_the_backend_lock():
    backend = Backend()
    rows = ViewRows(backend)
    original = rows.generation
    # Read generation while checking lock ownership, independently of Python's GIL.
    class CheckedBackend(Backend):
        @property
        def generation(self):
            assert self.locked, "generation comparison must hold the engine lock"
            return 1
    rows.backend = CheckedBackend()
    assert not rows.changed_since(original)


def test_wrapped_row_ends_before_a_seam():
    rows = ViewRows(Backend())
    rows.older = [RowText("older   ", True), None]
    selected = Selection(0, 2)
    assert selected.fit(rows)
    assert selected.read_for_copy(rows, True, 100) == ("ok", "older\nheld")


@pytest.mark.parametrize("direction", ["n", "N"])
def test_prepend_keeps_search_on_the_same_duplicate_match(direction, serve, wait_until, screen_text):
    async def check():
        server = PagesApp(script=[answer(b"SAME needle\r\nSAME needle\r\n", first=4, last=5, more=True),
                                  answer(b"EARLY needle\r\n", first=1, last=3, more=False)])
        async with _scene(serve, wait_until, screen_text, server, _frames(9)) as scene:
            await scene.open_view()
            await scene.load(1)
            await _search(scene, "needle")
            if direction == "n":
                await scene.pilot.press("N")
            old = scene.screen._search_at
            old_count = scene.canvas.older_rows
            await scene.load(2)
            shift = scene.canvas.older_rows - old_count
            await scene.pilot.press(direction)
            assert scene.screen._search_at == (old[0] + shift + (-1 if direction == "n" else 1), old[1])
    asyncio.run(check())


def test_loading_prepend_preserves_selection_moved_note(serve, wait_until, screen_text):
    async def check():
        server = PagesApp(script=[answer(b"OLD\r\n", first=4, last=5, more=True),
                                  answer(b"EARLY\r\n", first=1, last=3, more=False)])
        async with _scene(serve, wait_until, screen_text, server, _frames(9)) as scene:
            await scene.open_view()
            await scene.load(1)
            await scene.pilot.press("v")
            slot = scene.screen.slot_for(scene.sid)
            await scene.screen._load_older(slot, slot.older)
            assert scene.screen._selection is None
            assert "the history moved under the selection; select again" in scene.screen.status.text
    asyncio.run(check())


def test_highlights_keep_the_search_snapshot_generation(serve, wait_until, screen_text):
    async def check():
        server = PagesApp(script=[answer(b"OLD needle\r\n", first=1, last=2, more=False)])
        async with _scene(serve, wait_until, screen_text, server, _frames(9)) as scene:
            await scene.open_view()
            await scene.load(1)
            await _search(scene, "needle")
            result = scene.screen._search
            scene.canvas.backend.feed(b"changed")
            scene.screen._mark_matches()
            assert scene.canvas._highlight_generation == result.generation
    asyncio.run(check())


def test_selection_reveals_held_row_in_a_panned_mixed_window(serve, wait_until, screen_text):
    async def check():
        server = PagesApp(script=[answer(b"OLD\r\n", first=1, last=2, more=False)])
        async with _scene(serve, wait_until, screen_text, server, _frames(9)) as scene:
            await scene.open_view()
            await scene.pilot.resize_terminal(120, 15)
            await scene.pilot.pause()
            scene.canvas.pan_to(0, 5)
            assert scene.canvas.view_y > 0
            await scene.load(1)
            row = scene.canvas.older_rows
            scene.screen._begin_selection(row, row)
            scene.screen._show_row(row)
            assert row in [scene.canvas.view_row(y) for y in range(scene.canvas.size.height)]
            scene.canvas.pan_to(0, 5)
            row = min(scene.canvas.view_rows.total - 1, row + scene.canvas.size.height + scene.canvas.view_y)
            scene.screen._move_selection(row - scene.screen._selection.cursor)
            assert row in [scene.canvas.view_row(y) for y in range(scene.canvas.size.height)]
    asyncio.run(check())
