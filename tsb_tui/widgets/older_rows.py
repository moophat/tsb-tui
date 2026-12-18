"""Older output as the rows the scroll view draws above what the engine holds.

The engine takes bytes and cannot take rows above its oldest, so each contiguous run of loaded pages is fed, oldest byte
first, into a fresh `VTBackend` at the session's width and read back as finished strips (scroll-control rule 15: the
client renders a page through its own terminal). A line that wrapped across the seam to the held rows is shown broken
there, under the header that names the seam: a view that says what its seams are never hides one.
"""

from __future__ import annotations

from textual.strip import Strip

from ..model.older import OlderPages
from ..term import VTBackend
from ..term import ghostty as G
from ..term.view_rows import OutputStrip
from .canvas import Canvas

GAP_LINE = "output lost here (a gap TSB declared)"
SKIP_LINE = "output not loaded here (no clean start within the broker's page cap)"


def render_run(canvas: Canvas, data: bytes, *, cols: int, rows: int) -> list[Strip]:
    """The rows `data` leaves in a fresh terminal `cols` wide, scrollback and screen, without the blank rows at the end.
    The engine has no byte limit, so no row is dropped: memory is bounded by the pages the user chose to load, each capped
    by the broker's page cap."""
    backend = VTBackend(canvas.backend.lib, cols, rows, scrollback_bytes=None)
    try:
        with backend.muted():  # a query recorded in old output is never answered to the session
            backend.feed(data)
        total = backend.scrollback_position().total
        strips: dict[int, Strip] = {}
        offset = 0
        while offset < total:
            backend.scroll_viewport(G.SCROLL_VIEWPORT_ROW, offset)
            position = backend.scrollback_position()
            backend.mark_all_dirty()
            for row in backend.dirty_rows():
                strips[position.offset + row.y] = canvas.plain_strip(row, cols)
            if position.length <= 0:
                break
            offset = position.offset + position.length
        texts = backend.row_texts(0, total - 1)
    finally:
        backend.close()
    last = max((i for i, text in enumerate(texts) if text is not None and text.text.strip()), default=-1)
    return [OutputStrip(strips[i], texts[i]) for i in range(last + 1) if i in strips]


def size_text(count: int) -> str:
    return f"{count:,} bytes".replace(",", " ")


def seam_text(older: OlderPages) -> str:
    return f"older output, loaded on request · seq {older.first_seq} to {older.last_seq} · {size_text(older.loaded_bytes)}"


def render_older(canvas: Canvas, older: OlderPages, *, cols: int, rows: int) -> list[Strip]:
    """Every loaded run, oldest first, each after the line that says why the output before it is not here, then the header
    line of the seam with the rows the engine holds."""
    strips: list[Strip] = []
    for run in older.runs():
        if run.after_gap:
            strips.append(canvas.note_strip(GAP_LINE, cols))
        elif run.after_skip:
            strips.append(canvas.note_strip(SKIP_LINE, cols))
        strips += render_run(canvas, run.data, cols=cols, rows=rows)
    strips.append(canvas.note_strip(seam_text(older), cols))
    return strips
