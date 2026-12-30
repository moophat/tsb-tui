"""The replay view's transport row (the replay design, revision 2, §1.4, §3.5, §3.11): the play state and speed, the time,
a timeline you can click, the frame, the size and the input word, compacted in the design's order as the width shrinks.

`transport_pieces` is the row as text pieces with a role and a click command each, no Textual in it; `TransportRow`
draws them and turns a click into a `Clicked` message for the view.
"""

from __future__ import annotations

import datetime
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from rich.style import Style
from rich.text import Text
from textual import events
from textual.message import Message
from textual.widget import Widget

from .. import glyphs
from ..model import replay as R
from ..theme import role_colours

GAP = "   "
TIMELINE_FLOOR = 10  # the timeline's 10-cell floor (M5, N2)
NARROW = 80  # at 80 columns or less the row takes its compact forms (§1.4, N2, N3)
FRAME_FROM = 120  # `at frame N` shows from 120 columns (P23)
ASSUMED_LONG = "size not recorded before the first output: shown at {size}"
ASSUMED_SHORT = "{size} assumed"


@dataclass(frozen=True)
class Piece:
    text: str
    role: str = "text"
    command: str | None = None


@dataclass(frozen=True)
class TransportState:
    """What the row shows, read from the view's player at the moment of drawing."""

    playing: bool
    at_end: bool
    speed: float
    clock_us: int | None
    start_us: int
    end_us: int
    position: int
    size: tuple[int, int]
    size_known: bool
    input_word: str | None = None  # None, "withheld", "on", "withheld_by_tsb" (P17)
    withheld_count: int = 0
    input_clickable: bool = False
    notice: str | None = None
    notice_stopped: bool = False
    notice_retry: bool = False
    notice_back: bool = False
    loading: tuple[int, int] | None = None
    going: str | None = None
    scanning: tuple[int, int] | None = None
    idle: float | None = None
    idle_cap_s: float = 5.0
    end_text: str = ""
    gap_stamps: tuple[int, ...] = ()
    notice_fallback: bool = False  # the notice says what play does next (the 409), not that something failed


def clock_text(stamp_us: int | None) -> str:
    """The time, local, as the sidebar shows times; `--:--:--` when no output frame gives one (M4)."""
    if stamp_us is None:
        return "--:--:--"
    return R.from_stamp_us(stamp_us).astimezone().strftime("%H:%M:%S")


def span_text(seconds: float) -> str:
    """`12:33`, or `2:11:05` past an hour."""
    total = max(0, int(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def silence_text(seconds: float) -> str:
    """A long silence as the design says it: `41 m 12 s`."""
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours} h {minutes} m"
    return f"{minutes} m {secs} s" if minutes else f"{secs} s"


def size_text(size: tuple[int, int]) -> str:
    return f"{size[0]}×{size[1]}"


def _fraction(stamp_us: int, start_us: int, end_us: int) -> float:
    """Where a stamp falls on the timeline; a stamp outside the record's span sits at the nearer end (§3.5). A record
    whose end is not after its start (0 s long) maps every stamp to its end: the head and every mark sit at the right,
    as the ruled end state puts the head at the record's end."""
    if end_us <= start_us:
        return 1.0
    return min(1.0, max(0.0, (stamp_us - start_us) / (end_us - start_us)))


def timeline_pieces(state: TransportState, cells: int) -> list[Piece]:
    """`▕███╳░░░▏`: the part played, then the part not yet played, a `╳` for each gap read; `┄` cells when the head is
    not known (N1). Each cell takes a click: a seek by time to that point."""
    marks = {min(cells - 1, int(_fraction(stamp, state.start_us, state.end_us) * cells)) for stamp in state.gap_stamps}
    head = None if state.clock_us is None else round(_fraction(state.clock_us, state.start_us, state.end_us) * cells)
    out = [Piece("▕", "text", "timeline")]
    for cell in range(cells):
        if cell in marks:
            out.append(Piece("╳", "warn", "timeline"))
        elif head is None:
            out.append(Piece("┄", "border", "timeline"))
        elif cell < head:
            out.append(Piece("█", "steel", "timeline"))
        else:
            out.append(Piece("░", "border", "timeline"))
    out.append(Piece("▏", "text", "timeline"))
    return _merge(out)


def _merge(pieces: Sequence[Piece]) -> list[Piece]:
    merged: list[Piece] = []
    for piece in pieces:
        if merged and merged[-1].role == piece.role and merged[-1].command == piece.command:
            merged[-1] = Piece(merged[-1].text + piece.text, piece.role, piece.command)
        else:
            merged.append(piece)
    return merged


def _state_pieces(state: TransportState, narrow: bool) -> list[Piece]:
    """The play state, which plays or pauses on a click, and the speed, which steps on a click (§6.3, P10)."""
    speed = R.SPEED_LABELS.get(state.speed, f"×{state.speed:g}")
    if state.at_end and state.notice is None:
        return [Piece("■ end", "text", "toggle")]
    glyph, word = ("▶", "playing") if state.playing else ("▮▮", "paused")
    if state.notice is not None and state.notice_stopped:
        return [Piece("■ stopped", "danger", None)]
    return [Piece(f"{glyph} " if narrow else f"{glyph} {word} ", "text", "toggle"), Piece(speed, "text", "speed")]


def _elapsed(state: TransportState, narrow: bool) -> str:
    length = span_text((state.end_us - state.start_us) / 1_000_000)
    if state.clock_us is None:
        now = "--:--"
    else:
        now = span_text((min(max(state.clock_us, state.start_us), state.end_us) - state.start_us) / 1_000_000)
    return f"+{now}/{length}" if narrow else f"+{now} of {length}"


def _width(pieces: Sequence[Piece]) -> int:
    return sum(len(piece.text) for piece in pieces)


def withheld_words(state: TransportState, narrow: bool) -> str | None:
    """The words the row draws for withheld input (P17), in the form the window takes, or None when it draws none:
    `input withheld · N frames`, `input withheld` at 80 columns or less (N3); `input withheld by TSB for this
    recording`, `input withheld by TSB` at 80 columns or less (the 12-28 ruling on #228)."""
    word = state.input_word
    if word == "withheld_by_tsb":
        return "input withheld by TSB" if narrow else "input withheld by TSB for this recording"
    if word == "withheld":
        if narrow:
            return "input withheld"
        noun = "frame" if state.withheld_count == 1 else "frames"
        return f"input withheld · {R.group(state.withheld_count)} {noun}"
    return None


def withheld_moves(state: TransportState, width: int, *, window_width: int | None = None) -> bool:
    """Whether the row's withheld-input words leave it for the status row (#228, option (c)): the row draws them, and
    they do not fit whole in its tightest form, measured with the paused head in both play states so a press of Space
    never moves them: one-space gaps, the speed gone, the timeline at its 10-cell floor. The head is the window's own
    form, as the row draws it: `▮▮` at 80 columns or less, `▮▮ paused` above (as wide as `▶ playing`; the 12-28 23:50
    ruling, A). `width` is the cells the row is drawn in. In the states that draw no input word (the end, loading, a
    seek, a failure's sentence) nothing moves."""
    window = width if window_width is None else window_width
    narrow = window <= NARROW
    words = withheld_words(state, narrow)
    if words is None or state.notice is not None or state.going is not None or state.at_end or state.loading:
        return False
    paused = replace(state, playing=False)
    head = _without_speed([_state_pieces(paused, narrow), [Piece(clock_text(paused.clock_us), "text", "goto")]])
    row = [Piece(" "), *_fit(paused, width, head, [(9, Piece(words, "text_muted"))], True)]  # the timeline at its floor
    return _width(row) > width


def transport_pieces(state: TransportState, width: int, *, window_width: int | None = None,
                     glyph_set: str = glyphs.UNICODE, input_elsewhere: bool = False) -> list[Piece]:
    """The row for a canvas `width` cells wide; `window_width` (the operator's window) decides the compact forms.
    `glyph_set` is the one the row is drawn in: a glyph that draws wider in it is laid out as drawn, so the row's fit and
    its clicks count the cells shown. `input_elsewhere` lays the row out without the withheld-input words, which the
    status row then carries (`withheld_moves`)."""
    window = width if window_width is None else window_width
    narrow = window <= NARROW
    lead = [Piece(" ")]
    if state.notice is not None:
        return _with_notice(state, width, narrow)
    if state.going is not None:
        heads = [[[_spin(text)]] for text in seek_forms(state.going, state.scanning)]
        if state.scanning is not None:
            tail = [(4, Piece(_elapsed(state, narrow)))]
        else:
            tail = [(4, Piece("asking TSB for the screen at that time", "text_muted"))]
        return lead + _fit(state, width, heads[0], tail, narrow, shorter=heads[1:])
    if state.at_end:
        # The end state draws the head at the record's end: the timeline fills, and the elapsed time, which follows the
        # head (§3.5), reads the length (the end row of §3.11's mockup; the designer's D4, ruled).
        state = replace(state, clock_us=state.end_us)
        heads = [[[Piece(text, "text", "toggle")]] for text in end_forms(state.end_text)]
        tail = [(4, Piece(_elapsed(state, narrow))), (1, Piece("Space plays it again", "text_muted", "toggle"))]
        return lead + _fit(state, width, heads[0], tail, narrow, shorter=heads[1:])
    # The idle note (P9) has a short form at 80 columns or less and drops when even that does not fit: the timeline
    # never leaves the row for it, it only shrinks (ruling (b) of 12-24 15:45).
    notes = [""]
    if state.idle is not None and state.playing:
        silence = silence_text(state.idle)
        arrow = "->" if glyph_set == glyphs.ASCII else "→"  # the ASCII set's `->` is two cells
        notes = ([] if narrow else [f" · idle {silence} shortened to {state.idle_cap_s:g} s"]) + [
            f" · idle {silence} {arrow} {state.idle_cap_s:g} s", ""]
    for note in notes:
        row = lead + _timed(state, width, window, narrow, clock_text(state.clock_us) + note, input_elsewhere)
        if _width(row) <= width or not note:
            return row
    return row


def _timed(state: TransportState, width: int, window: int, narrow: bool, time: str,
           input_elsewhere: bool = False) -> list[Piece]:
    """The row's parts after the lead, while it plays, pauses or loads, with `time` as the time piece."""
    if state.loading is not None:
        a, b = state.loading
        clock = [Piece(time, "text", "goto")]
        heads = [[[_spin(f"loading frames {R.group(a)} to {R.group(b)}")], clock], [[_spin("loading")], clock],
                 [[Piece("◐", "text")], clock]]
        tail = [(4, Piece(_elapsed(state, narrow))), (1, Piece("play waits for them", "text_muted"))]
        return _fit(state, width, heads[0], tail, narrow, shorter=heads[1:])
    head = [_state_pieces(state, narrow), [Piece(time, "text", "goto")]]
    # The parts after the timeline in their drawn order (§1.5's mockups), each with its drop rank (§1.4).
    tail: list[tuple[int, Piece]] = [(4, Piece(_elapsed(state, narrow)))]
    if window >= FRAME_FROM:
        tail.append((2, Piece(f"at frame {R.group(state.position)}")))
    if state.size_known:
        tail.append((3, Piece(size_text(state.size))))
    else:
        assumed = size_text(state.size)
        tail.append((3, Piece((ASSUMED_SHORT if narrow else ASSUMED_LONG).format(size=assumed), "text_muted")))
    word = state.input_word
    command = "input" if state.input_clickable else None
    if word == "on":
        tail.append((1, Piece("input on · audited", "steel", command)))
    elif word in ("withheld", "withheld_by_tsb") and not input_elsewhere:
        tail.append((9, Piece(withheld_words(state, narrow) or "", "text_muted", command)))
    return _fit(state, width, head, tail, narrow, shorter=[_without_speed(head)])


def seek_forms(going: str, scanning: tuple[int, int] | None) -> list[str]:
    """A seek's words, fullest first (tsb-tui #246): the scan's purpose, its frame numbers and the scan clause leave,
    then `going`, then `to`. The target (`14:20:00`, `frame 4 812`) is never cut or shortened."""
    forms = []
    if scanning is not None:
        a, b = R.group(scanning[0]), R.group(scanning[1])
        forms = [f"going to {going} · reading frames {a} to {b} to learn the screen's size",
                 f"going to {going} · reading frames {a} to {b}", f"going to {going} · reading frames"]
    return [*forms, f"going to {going}", f"to {going}", going]


# `killed (idle) at 14:31:40`, as `end_text` writes it, and nothing else: a state that starts with a non-space and holds
# no parenthesis, a reason that holds none (the end reasons are enum words), and the time as `HH:MM:SS` when the end
# parses. Any other text keeps its single form.
_END_TEXT = re.compile(r"(?P<state>[^\s()][^()]*?) \((?P<reason>[^()]*)\)(?: at (?P<time>\d{2}:\d{2}:\d{2}))?")


def end_forms(text: str) -> list[str]:
    """The end head's words, fullest first (tsb-tui #246): `at`, the reason, the state word, then `end ·` leave. The
    end time is never cut or shortened, and `end ·` leaves only when a time stays after it. The parts are read from
    `end_text`'s own form."""
    match = _END_TEXT.fullmatch(text) if text else None
    if match is None:
        return [f"■ end · {text}" if text else "■ end"]
    state, reason, time = match["state"], match["reason"], match["time"]
    if time:
        return [f"■ end · {state} ({reason}) at {time}", f"■ end · {state} ({reason}) {time}",
                f"■ end · {state} {time}", f"■ end · {time}", f"■ {time}"]
    return [f"■ end · {state} ({reason})", f"■ end · {state}", "■ end"]


def _spin(text: str) -> Piece:
    return Piece(f"◐ {text}", "text")


def _join(groups: Sequence[Sequence[Piece]], gap: str = GAP) -> list[Piece]:
    out: list[Piece] = []
    for group in groups:
        if not group:
            continue
        if out:
            out.append(Piece(gap))
        out.extend(group)
    return out


def _without_speed(head: list[list[Piece]]) -> list[list[Piece]]:
    """The head with its play state's glyph alone (`▶`, `▮▮`): the speed and the space before it leave."""
    out = []
    for part in head:
        if any(piece.command == "speed" for piece in part):
            part = [replace(piece, text=piece.text.rstrip()) for piece in part if piece.command != "speed"]
        out.append(part)
    return out


def _fit(state: TransportState, width: int, head: list[list[Piece]], tail: list[tuple[int, Piece]], narrow: bool,
         *, keep: int = 9, shorter: Sequence[list[list[Piece]]] = ()) -> list[Piece]:
    """Lay out `head` (its parts, each a list of pieces), the timeline, then `tail` (each part a `(rank, piece)` in its
    drawn order), three spaces apart.
    The timeline shrinks to its 10-cell floor first (and holds the floor at 80 columns or less, N2); then parts drop by
    rank, lowest first: input on, the frame, the size, the elapsed time. A part of rank `keep` never drops: `input
    withheld` (phase 23 requirement 4). When the row still does not fit, its gaps narrow to one space, and then the head
    takes its `shorter` forms in turn, fullest first, until one fits or none is left: the playing head's is the glyph
    without its speed (the designer's pick), so `input withheld` stays whole down to a 39-cell row; a seek's, the end's
    and loading's step their words down and never cut a time (tsb-tui #246)."""
    room = width - 1

    def base_of(head: list[list[Piece]], parts: list[tuple[int, Piece]], gap: str) -> int:
        groups = len(head) + 1 + len(parts)
        text = sum(len(piece.text) for part in head for piece in part) + sum(len(piece.text) for _, piece in parts)
        return text + len(gap) * (groups - 1) + 2

    parts = list(tail)
    while True:
        base = base_of(head, parts, GAP)
        fits = base + TIMELINE_FLOOR <= room
        droppable = [item for item in parts if item[0] != keep]
        if fits or not droppable:
            break
        parts.remove(min(droppable, key=lambda item: item[0]))
    gap = GAP
    if not fits:
        gap = " "
        for form in shorter:
            if base_of(head, parts, gap) + TIMELINE_FLOOR <= room:
                break
            head = form
        base = base_of(head, parts, gap)
    cells = TIMELINE_FLOOR if narrow else max(TIMELINE_FLOOR, room - base)
    return _join([*head, timeline_pieces(state, cells), *[[piece] for _, piece in parts]], gap)


def cut_words(text: str, room: int) -> str:
    """`text` whole when it fits `room` cells; else the words that fit with `…` after them, never part of a word, and no
    separator left before the `…` (ruling (a) of 12-24 15:45). The whole sentence is in the toast and the log (P18)."""
    if len(text) <= room:
        return text
    words = text.split(" ")
    out = ""
    for word in words:
        longer = f"{out} {word}" if out else word
        if len(longer.rstrip(" ·;:,")) + 1 > room:
            break
        out = longer
    out = out.rstrip(" ·;:,")
    return f"{out}…" if out and room >= 1 else ("…" if room >= 1 else "")


def _with_notice(state: TransportState, width: int, narrow: bool) -> list[Piece]:
    """A failure's sentence takes the place of the timeline and what follows it (P18). It is drawn in `danger`, a
    refusal or a failure alike, except the 409's, which says what play does next (P31; ruling (c) of 12-24 15:45).
    A sentence too long for the row is cut at a word, and its way on (`r Retry`, `Esc Back`) stays after it."""
    head = [Piece(" "), *_state_pieces(state, narrow), Piece(" · ")]
    tail: list[Piece] = []
    if state.notice_retry:
        tail = [Piece(GAP), Piece("r", "text", "retry"), Piece(" Retry", "text_muted", "retry")]
    elif state.notice_back:
        tail = [Piece(GAP), Piece("Esc", "text", "back"), Piece(" Back", "text_muted", "back")]
    sentence = cut_words(state.notice or "", width - _width(head) - _width(tail))
    return [*head, Piece(sentence, "text" if state.notice_fallback else "danger"), *tail]


def plain(pieces: Sequence[Piece]) -> str:
    return "".join(piece.text for piece in pieces)


class TransportRow(Widget):
    """The row itself: one line, its pieces in the theme's roles (P31), a click on a piece posted to the view."""

    DEFAULT_CSS = """
    TransportRow { height: 1; width: 100%; }
    """

    class Clicked(Message):
        def __init__(self, command: str, fraction: float | None = None) -> None:
            super().__init__()
            self.command = command
            self.fraction = fraction

    def __init__(self, config: Mapping[str, Any]) -> None:
        super().__init__()
        self._config = config
        self._pieces: list[Piece] = []
        self._styles: dict[str, Style] = {}
        self.apply_theme(config)

    def apply_theme(self, config: Mapping[str, Any]) -> None:
        self._config = config
        roles = role_colours(config)
        base = Style(color=roles["text"], bgcolor=roles["surface"])
        self._styles = {name: base + Style(color=roles[name]) for name in
                        ("text", "steel", "border", "warn", "danger", "text_muted")}
        self.refresh()

    redraw: Any = None  # the view's own drawing, called again when the row's width changes

    def on_resize(self, event: events.Resize) -> None:
        if callable(self.redraw):
            self.redraw()

    def show(self, pieces: list[Piece]) -> None:
        self._pieces = pieces
        self.refresh()

    @property
    def text(self) -> str:
        return plain(self._pieces)

    def render(self) -> Text:
        glyph_set = glyphs.check(self._config["glyphs.set"])
        text = Text(no_wrap=True, overflow="crop")
        for piece in self._pieces:
            text.append(glyphs.render_role(piece.text, glyph_set, "replay"), self._styles.get(piece.role))
        # Under the pieces, never over them: a style added after them would paint every role in `text` (P31).
        text.stylize_before(self._styles["text"], 0, max(len(text), self.size.width))
        return text

    def on_click(self, event: events.Click) -> None:
        x, offset = event.x, 0
        timeline = [(i, p) for i, p in enumerate(self._pieces) if p.command == "timeline"]
        for piece in self._pieces:
            if offset <= x < offset + len(piece.text):
                if piece.command == "timeline" and timeline:
                    start = sum(len(p.text) for p in self._pieces[:timeline[0][0]]) + 1
                    cells = sum(len(p.text) for _, p in timeline) - 2
                    fraction = min(1.0, max(0.0, (x - start + 0.5) / max(cells, 1)))
                    self.post_message(self.Clicked("timeline", fraction))
                elif piece.command is not None:
                    self.post_message(self.Clicked(piece.command))
                event.stop()
                return
            offset += len(piece.text)


def end_text(record: Mapping[str, Any]) -> str:
    """`killed (idle) at 14:31:40`: the record's end state and reason, at its end, local (§3.8)."""
    try:
        end = datetime.datetime.fromisoformat(str(record["end"])).astimezone()
        at = f" at {end.strftime('%H:%M:%S')}"
    except (KeyError, ValueError):
        at = ""
    return f"{record.get('end_state', '?')} ({str(record.get('end_reason', '?')).replace('_', ' ')}){at}"
