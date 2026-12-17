"""Older output, loaded from the broker's pages on the user's key (scroll-control rules 5-9, 13-15). No Textual, no I/O.

What this client holds is the dump its attach rebuilt (the screen as of the prefix's `through_seq`) and the live frames
after it. Frames up to `through_seq` are what the broker's ring still holds, so the first page asks for `before_seq`
`through_seq + 1`; every later page asks for the first seq of the oldest page loaded, or for the seq a no-ground answer
named (rule 14). A page is whole frames, starts at a ground start, and never spans a gap, so a page that says
`TSB-Page-Gap` begins a new run of contiguous output and so does a page that does not touch the one above it.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field

# One load follows no-ground answers until a page with a body or the end; each answer names a lower seq (ruling 3), so
# the walk ends, and this bound stops a core that does not keep that promise.
MAX_NO_GROUND_STEPS = 10_000


def has_scrollback(prefix: Mapping | None) -> bool:
    """Rule 13: only a session whose `prefix` carried `scrollback` is ever paged."""
    return isinstance(prefix, Mapping) and isinstance(prefix.get("scrollback"), Mapping)


@dataclass(frozen=True)
class Page:
    first_seq: int
    last_seq: int
    data: bytes
    gap: bool  # output was lost right before this page's first byte


@dataclass(frozen=True)
class LoadResult:
    """What one load did. `page` is None at the end of history, or when the walk could not go on (`stalled`)."""

    page: Page | None
    more: bool
    skipped: int = 0  # no-ground answers followed
    stalled: str | None = None


@dataclass
class Run:
    """Pages that are one stretch of contiguous output, oldest first. `after_gap` says output was lost right before the run;
    `after_skip` says the broker could not serve the frames before it (no ground start within its cap)."""

    pages: list[Page] = field(default_factory=list)
    after_gap: bool = False
    after_skip: bool = False

    @property
    def data(self) -> bytes:
        return b"".join(page.data for page in self.pages)


Fetch = Callable[[int], Awaitable[tuple[bytes, Mapping[str, str]]]]


def _flag(headers: Mapping[str, str], name: str) -> bool:
    return headers.get(name, "").strip().lower() == "true"


class OlderPages:
    """The pages loaded for one attachment, newest first as they arrived."""

    def __init__(self, prefix: Mapping, *, before_seq: int) -> None:
        self.prefix = prefix  # the attachment these pages sit above: a new prefix is a new screen and starts afresh
        self.first_before = before_seq
        self.pages: list[Page] = []
        self.more: bool | None = None  # None until the first answer
        self.busy = False

    @property
    def loaded_bytes(self) -> int:
        return sum(len(page.data) for page in self.pages)

    @property
    def first_seq(self) -> int | None:
        return self.pages[-1].first_seq if self.pages else None

    @property
    def last_seq(self) -> int | None:
        return self.pages[0].last_seq if self.pages else None

    @property
    def before_seq(self) -> int:
        """The next page's `before_seq`: the oldest seq loaded, else the oldest this client holds."""
        return self.pages[-1].first_seq if self.pages else self.first_before

    def runs(self) -> list[Run]:
        """The loaded pages as runs of contiguous output, oldest first."""
        runs: list[Run] = []
        newer: Page | None = None
        for page in self.pages:  # newest first, so runs[0] is always the oldest run so far
            if newer is not None and not newer.gap and page.last_seq + 1 == newer.first_seq:
                runs[0].pages.insert(0, page)
            else:
                runs.insert(0, Run([page]))
            newer = page
        for index, run in enumerate(runs):
            run.after_gap = run.pages[0].gap
            # Another run below this one, and no declared gap between them: the broker skipped frames (no ground start
            # within its page cap), which the view says as plainly as a gap.
            run.after_skip = index > 0 and not run.after_gap
        return runs

    @property
    def empty_ring(self) -> bool:
        """The prefix said the ring holds nothing up to its `through_seq`: there is nothing to page (rule 13, ruling 9)."""
        return self.prefix["scrollback"].get("bytes") == 0

    @property
    def exhausted(self) -> bool:
        """Nothing is left to ask for: the ring was empty at the prefix, or the last page said `TSB-Page-More` false."""
        return self.more is False or (self.empty_ring and not self.pages)

    async def load(self, fetch: Fetch) -> LoadResult:
        """One load: ask for the page before the oldest held, following a no-ground answer's
        `TSB-Page-Next-Before-Seq` until a page with a body or the end (rule 14). Stops at `TSB-Page-More` false (O1 (d1))."""
        if self.exhausted:
            return LoadResult(None, False)
        before = self.before_seq
        skipped = 0
        while True:
            body, headers = await fetch(before)
            if _flag(headers, "tsb-page-no-ground"):
                try:
                    nxt = int(headers["tsb-page-next-before-seq"])
                except (KeyError, ValueError):
                    return LoadResult(None, bool(self.more), skipped, "the broker named no seq to continue from")
                if nxt >= before or skipped >= MAX_NO_GROUND_STEPS:
                    return LoadResult(None, True, skipped, "the broker did not move the cursor back")
                before, skipped = nxt, skipped + 1
                continue
            more = _flag(headers, "tsb-page-more")
            if not body:
                self.more = False  # an empty body that is not a no-ground answer is the end of history, never a loop
                return LoadResult(None, False, skipped)
            try:
                first, last = int(headers["tsb-page-first-seq"]), int(headers["tsb-page-last-seq"])
            except (KeyError, ValueError):
                return LoadResult(None, bool(self.more), skipped, "the page named no seqs")
            if last >= before or first > last:
                return LoadResult(None, bool(self.more), skipped, "the page is not below the seq asked for")
            page = Page(first, last, body, _flag(headers, "tsb-page-gap"))
            self.pages.append(page)
            self.more = more
            return LoadResult(page, more, skipped)
