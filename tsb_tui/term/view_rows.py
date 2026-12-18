"""The scroll view's loaded rows and held engine rows in one coordinate space."""

from textual.strip import Strip

from .backend import RowText, VTBackend


class OutputStrip(Strip):
    """An older output row with the engine's copy text; ordinary strips are view-authored seams."""

    def __init__(self, strip: Strip, row_text: RowText) -> None:
        super().__init__(list(strip), strip.cell_length)
        self.row_text = row_text


class ViewRows:
    """A row source for search and selection; None represents a seam, never a blank output row."""

    def __init__(self, backend: VTBackend) -> None:
        self.backend = backend
        self.older: list[RowText | None] = []
        self.revision = 0

    @property
    def generation(self) -> int:
        return (self.revision << 64) + self.backend.generation

    def changed_since(self, generation: int) -> bool:
        with self.lock():
            return self.generation != generation

    def lock(self):
        return self.backend.lock()

    def grid_lines(self) -> list[str]:
        return [row.text.rstrip() if row is not None else "" for row in self.older] + self.backend.grid_lines()

    def row_texts(self, first: int, last: int) -> list[RowText | None]:
        count = len(self.older)
        rows = self.older[first:min(last + 1, count)] if first < count else []
        if last >= count:
            rows += self.backend.row_texts(max(0, first - count), last - count)
        return rows

    @property
    def total(self) -> int:
        return len(self.older) + self.backend.scrollback_position().total

    def is_seam(self, row: int) -> bool:
        return 0 <= row < len(self.older) and self.older[row] is None
