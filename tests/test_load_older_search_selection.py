"""Loaded output participates in search and copy; view-authored seams never do."""

import asyncio

import pytest
from page_stub import PagesApp, answer
from test_load_older import _frames, _scene
from test_scroll_copy import _drag
from test_scroll_search import _current, _search


@pytest.mark.parametrize("case", ["older-search", "steps", "seam-search", "inside", "across", "seam-start", "seam-end", "seam-only", "drag-seam-start", "drag-seam-end", "visible-bottom"])
def test_loaded_rows_search_and_selection(case, serve, wait_until, screen_text, monkeypatch):
    async def check():
        server = PagesApp(script=[answer(b"OLD needle\r\nSECOND needle\r\n", first=1, last=2, more=False)])
        async with _scene(serve, wait_until, screen_text, server, [b"HELD needle\r\n"] + _frames(9)) as scene:
            copied = []
            monkeypatch.setattr(scene.app, "copy_out", copied.append)
            if case == "visible-bottom":
                await scene.pilot.resize_terminal(120, 40)
                await scene.pilot.pause()
            await scene.open_view()
            await scene.load(1)
            if case == "older-search":
                await _search(scene, "OLD")
                await scene.pilot.pause()
                assert _current(scene) == [("OLD needle", "OLD", 0)]
            elif case == "steps":
                await _search(scene, "needle")
                await scene.pilot.press("N", "N")
                await scene.pilot.pause()
                assert _current(scene) == [("HELD needle", "needle", 5)]
                await scene.pilot.press("n")
                await scene.pilot.pause()
                assert _current(scene) == [("SECOND needle", "needle", 7)]
            elif case == "seam-search":
                await _search(scene, "needle")
                await scene.pilot.pause()
                assert _current(scene) == [("OLD needle", "needle", 4)]
                await _search(scene, "loaded on request")
                assert "not found" in scene.screen.status.text
                assert _current(scene) == []
            elif case == "visible-bottom":
                assert scene.canvas.size.height > scene.canvas.backend.rows
                visible = min(scene.canvas.size.height, scene.canvas.older_rows + scene.canvas.backend.rows)
                await scene.pilot.press("v", *(["down"] * (visible - 1)))
                assert scene.screen._selection.cursor == visible - 1
                assert scene.canvas.older_shown == scene.canvas.older_rows, "the endpoint is already visible"
            elif case.startswith("drag"):
                await _drag(scene, 2 if case == "drag-seam-start" else 1,
                            3 if case == "drag-seam-start" else 2)
                assert copied == (["HELD needle"] if case == "drag-seam-start" else ["SECOND needle"])
                assert scene.screen._selection.anchor == (2 if case == "drag-seam-start" else 1)
                assert scene.screen._selection.cursor == (3 if case == "drag-seam-start" else 2)
            else:
                # Ordinary scrolling puts the seam at the first row, without relying on selection internals.
                await scene.pilot.press(*(["down"] * (2 if case.startswith("seam") else 0)))
                await scene.pilot.press("v")
                assert scene.screen._selection.anchor == (2 if case.startswith("seam") else 0)
                if case == "inside":
                    await scene.pilot.press("down")
                    expected = "OLD needle\nSECOND needle"
                elif case == "across":
                    await scene.pilot.press("down", "down")
                    assert scene.screen._selection.cursor == 2, "the seam consumes an ordinary movement step"
                    await scene.pilot.press("down")
                    expected = "OLD needle\nSECOND needle\n" + scene.canvas.backend.grid_lines()[0].rstrip()
                elif case == "seam-start":
                    await scene.pilot.press("down")
                    expected = scene.canvas.backend.grid_lines()[0].rstrip()
                elif case == "seam-end":
                    await scene.pilot.press("up")
                    expected = "SECOND needle"
                else:
                    expected = None
                await scene.pilot.press("y")
                await scene.pilot.pause()
                assert copied == ([] if expected is None else [expected])
                assert scene.screen._selection is not None
                if case == "seam-only":
                    assert "nothing to copy: the selection is blank" in scene.screen.status.text
    asyncio.run(check())
