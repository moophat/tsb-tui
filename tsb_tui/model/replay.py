"""A finalized recording, replayed from bounded frame ranges (recording-playback; the replay view's design, revision 2,
§3, §5). No Textual, no I/O.

What TSB serves is a half-open range of frames `[from_index, to_index)` in file order, each frame with its sidecar code,
then one end record (`recording-frames.schema.json`, `x-binary-layout`). Withheld input and login frames leave their
indices unused, so a reader always asks for the next range at the last `to_index`. A range applies only once its end
record has been read, and nothing from a failed answer applies (OQ-9 (a)).

A frame code this TUI does not know (above 10 at v0.37.0) fails the whole range, as a malformed size marker does, and
for good: the sidecar registry refuses an unknown code (`ttyrec.schema.json` `x-sidecar`; the orchestrator's ruling of
2026-12-23 19:20). Its bytes never reach the grid.
"""

from __future__ import annotations

import datetime
import re
import struct
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

# The sidecar codes (`ttyrec.schema.json` `x-sidecar` at v0.37.0).
OUT, IN, GAP, END_KILLED, END_TERMINATED, BROKER, LOGIN_PROMPT, LOGIN_ANSWER, OWN_PROMPT, INCOMPLETE, SIZE = range(11)
KNOWN_CODES = frozenset(range(11))
INPUT_CODES = frozenset((IN, LOGIN_PROMPT, LOGIN_ANSWER, OWN_PROMPT))  # withheld unless asked for and permitted
END_CODES = {END_KILLED: "killed", END_TERMINATED: "terminated"}

SPEEDS = (0.25, 0.5, 1.0, 2.0, 4.0, 8.0, 16.0)
SPEED_LABELS = {0.25: "×¼", 0.5: "×½", 1.0: "×1", 2.0: "×2", 4.0: "×4", 8.0: "×8", 16.0: "×16"}

_FRAME = struct.Struct(">BQIIBI")  # kind=0, index, sec, usec, code, length
_U64_MAX = 2**64 - 1

# The line grammars, applied whole (`re.fullmatch`: the contract's `$` is the end of the string, never before a final
# newline). Each reads the fields of a frame TSB knows by its code, never by its text.
_SIZE_LINE = re.compile(rb"\r\n\[TSB: size ([1-9][0-9]{0,4})x([1-9][0-9]{0,4})\]\r\n")
_STAMP = rb"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z)"
_GAP_LINE = re.compile(rb"\r\n\[TSB gap: ([1-9][0-9]{0,19}) bytes lost from " + _STAMP + rb" to " + _STAMP + rb"\]\r\n")
_BROKER_LINE = re.compile(rb"\r\n\[TSB: stale screen after lost output - (wiggle|ctrl_l|continue|fresh_session) chosen\]\r\n")
_INCOMPLETE_LINE = re.compile(
    rb"\r\n\[TSB: output incomplete after seq (0|[1-9][0-9]{0,19}) bytes (0|[1-9][0-9]{0,19}); reason "
    rb"(core_wait_timeout|core_stop|worker_drain_timeout|worker_read_error); observed_ns ([1-9][0-9]{0,18}); "
    rb"remaining unknown\]\r\n")
_LOGIN_LINE = re.compile(r"\r\n\[TSB: login (prompt|answer)\] ((?:[^\x00-\x1f\x7f-\x9f\\]|\\x(?:[01][0-9a-f]|7f|[89][0-9a-f])|\\\\)*)\r\n")
_OWN_PROMPT_LINE = re.compile(rb"\r\n\[TSB: own prompt\] (login as:|Password:)\r\n")
_ESCAPE = re.compile(r"\\x([0-9a-f]{2})|\\\\")


@dataclass(frozen=True)
class Frame:
    index: int
    sec: int
    usec: int
    code: int
    data: bytes

    @property
    def stamp_us(self) -> int:
        """The frame's stamp in microseconds since the epoch, as the recording holds it."""
        return self.sec * 1_000_000 + self.usec


@dataclass(frozen=True)
class Answer:
    """One whole frames answer: every frame TSB served in `[from_index, to_index)`, then its end record's flags."""

    from_index: int
    to_index: int
    frames: tuple[Frame, ...]
    withheld: bool
    empty: bool

    @property
    def next_index(self) -> int:
        """Where the next range starts: the range's own end, never the last served index plus one, so a withheld frame at
        a boundary is never asked for twice and never jumped over."""
        return self.to_index

    @property
    def withheld_frames(self) -> int:
        """The design's M3 count: holes before the last served index, or the whole range when nothing was served and the
        answer is not empty; 0 whenever the end record's `withheld` is false. The flag stays the authority."""
        if not self.withheld:
            return 0
        if not self.frames:
            return 0 if self.empty else self.to_index - self.from_index
        return self.frames[-1].index - self.from_index + 1 - len(self.frames)


class RangeFailed(Exception):
    """A frames answer this view may not apply. `kind` is one of:

    - `unterminated`: the body ended at a record boundary without the end record;
    - `not_whole`: a cut record, an unknown record kind, a bad flag, data after the end record, an index outside the
      range, or one out of order;
    - `size_marker`: a code-10 frame whose line breaks `x-size-line` (permanent: a stored marker does not change);
    - `unknown_code`: a frame code above 10 (permanent, the orchestrator's 19:20 ruling).
    """

    PERMANENT = frozenset(("size_marker", "unknown_code"))

    def __init__(self, kind: str, from_index: int, to_index: int, *, index: int | None = None, code: int | None = None) -> None:
        self.kind, self.from_index, self.to_index, self.index, self.code = kind, from_index, to_index, index, code
        super().__init__(self.sentence())

    @property
    def permanent(self) -> bool:
        return self.kind in self.PERMANENT

    def sentence(self) -> str:
        span = f"frames {group(self.from_index)} to {group(self.to_index)}"
        if self.kind == "unterminated":
            return f"TSB's answer for {span} broke off before its end record; nothing from it is shown"
        if self.kind == "size_marker":
            return (f"TSB sent a size marker this TUI cannot read at frame {group(self.index or 0)}; "
                    f"nothing from {span} is shown")
        if self.kind == "unknown_code":
            return ("This recording holds a frame this TUI cannot show. Update tsb-tui. "
                    f"(frame {group(self.index or 0)}, code {self.code}; nothing from {span} is shown)")
        return f"TSB's answer for {span} was not whole; nothing from it is shown"


def group(number: int) -> str:
    """A count as the design writes it, thousands set off by a space: 4 812."""
    return f"{number:,}".replace(",", " ")


def parse_size(data: bytes) -> tuple[int, int] | None:
    """A code-10 marker's columns and rows, or None when the line breaks `x-size-line` (grammar or 1..65535)."""
    match = _SIZE_LINE.fullmatch(data)
    if match is None:
        return None
    cols, rows = int(match[1]), int(match[2])
    return (cols, rows) if 1 <= cols <= 65535 and 1 <= rows <= 65535 else None


def decode_frames(data: bytes, from_index: int, to_index: int) -> Answer:
    """Decode a frames body by `x-binary-layout` and check it against the range asked for. One pass in body order: the
    first problem met fails the whole range (RangeFailed), so nothing from a failed answer applies."""
    frames: list[Frame] = []
    offset, last = 0, None

    def failed(kind: str, **extra: int) -> RangeFailed:
        return RangeFailed(kind, from_index, to_index, **extra)

    while offset < len(data):
        kind = data[offset]
        if kind == 1:
            if offset + 2 > len(data):
                raise failed("not_whole")  # the end record itself is cut
            flags = data[offset + 1]
            if flags & ~3 or offset + 2 != len(data):
                raise failed("not_whole")  # a bad flag bit, or data after the end record
            return Answer(from_index, to_index, tuple(frames), bool(flags & 1), bool(flags & 2))
        if kind != 0 or len(data) - offset < _FRAME.size:
            raise failed("not_whole")  # an unknown record kind, or a cut header
        _, index, sec, usec, code, length = _FRAME.unpack_from(data, offset)
        offset += _FRAME.size
        if usec > 999_999 or length > len(data) - offset:
            raise failed("not_whole")  # a bad stamp, or cut data
        if not from_index <= index < to_index or (last is not None and index <= last):
            raise failed("not_whole")  # outside the range asked for, or out of order
        if code not in KNOWN_CODES:
            raise failed("unknown_code", index=index, code=code)
        body = bytes(data[offset:offset + length])
        if code == SIZE and parse_size(body) is None:
            raise failed("size_marker", index=index)
        frames.append(Frame(index, sec, usec, code, body))
        offset += length
        last = index
    raise failed("unterminated")


# -- TSB's own lines --


def _utc(text: bytes) -> datetime.datetime:
    return datetime.datetime.strptime(text.decode(), "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=datetime.timezone.utc)


@dataclass(frozen=True)
class GapLine:
    lost: int
    start: datetime.datetime
    end: datetime.datetime


def parse_gap(data: bytes) -> GapLine | None:
    """A gap marker's fields (`x-gap-line`), or None when its line breaks the grammar: the gap still shows."""
    match = _GAP_LINE.fullmatch(data)
    if match is None:
        return None
    try:
        return GapLine(int(match[1]), _utc(match[2]), _utc(match[3]))
    except ValueError:
        return None


def parse_broker_choice(data: bytes) -> str | None:
    match = _BROKER_LINE.fullmatch(data)
    return None if match is None else match[1].decode()


def parse_incomplete_reason(data: bytes) -> str | None:
    match = _INCOMPLETE_LINE.fullmatch(data)
    return None if match is None else match[3].decode()


def _unescape(text: str) -> str:
    return _ESCAPE.sub(lambda m: "\\" if m[1] is None else chr(int(m[1], 16)), text)


def parse_login(data: bytes) -> tuple[str, str] | None:
    """A code-6 or code-7 frame's tag and its text, the escape undone (`x-login-line`), or None when it breaks the line."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    match = _LOGIN_LINE.fullmatch(text)
    if match is None or re.search(r"\\x(?:[2-6][0-9a-f]|7[0-9a-e]|[a-f][0-9a-f])", match[2]):
        return None  # an escape of a character that needs none is refused (`x-login-line` escape)
    return match[1], _unescape(match[2])


def parse_own_prompt(data: bytes) -> str | None:
    match = _OWN_PROMPT_LINE.fullmatch(data)
    return None if match is None else match[1].decode()


def input_text(data: bytes) -> str:
    """Typed input as the tape shows it (§3.10): CR as `↵`, other control bytes in caret notation (`^C`, `^[`), DEL as
    `^?`, and bytes that are not UTF-8 as `\\xNN`."""
    out: list[str] = []
    text = data.decode("utf-8", errors="surrogateescape")
    for char in text:
        point = ord(char)
        if 0xDC80 <= point <= 0xDCFF:
            out.append(f"\\x{point - 0xDC00:02x}")
        elif char == "\r":
            out.append("↵")
        elif point < 0x20:
            out.append("^" + chr(point + 0x40))
        elif point == 0x7F:
            out.append("^?")
        else:
            out.append(char)
    return "".join(out)


def tape_text(frame: Frame) -> str:
    """What one input or login frame shows on the input tape: typed bytes as `input_text`, a login frame's recorded text
    after its tag (`login as:`, then the answer)."""
    if frame.code == IN:
        return input_text(frame.data)
    if frame.code == OWN_PROMPT:
        own = parse_own_prompt(frame.data)
        return own if own is not None else input_text(frame.data)
    login = parse_login(frame.data)
    return login[1] if login is not None else input_text(frame.data)


# -- the size history and the covered prefix (the interim size scan, M1) --


@dataclass
class SizeHistory:
    """Every code-10 marker this view has read, as `(index, cols, rows)`, and how far from frame 0 it has read without a
    hole. Only that prefix's markers settle a size, so a seek scans from the prefix's end up to its point and no further
    (OQ-1 (b) as M1 specifies)."""

    markers: dict[int, tuple[int, int]] = field(default_factory=dict)
    covered_to: int = 0  # every frame in [0, covered_to) has been read
    gaps: dict[int, Frame] = field(default_factory=dict)  # the gaps read, for the timeline's marks

    def note(self, answer: Answer) -> None:
        """Record what a whole answer held, and move the covered prefix when the answer extends it."""
        for frame in answer.frames:
            if frame.code == SIZE:
                size = parse_size(frame.data)
                if size is not None:
                    self.markers[frame.index] = size
            elif frame.code == GAP:
                self.gaps[frame.index] = frame
        if answer.from_index <= self.covered_to:
            end = answer.to_index if not answer.empty else answer.from_index
            self.covered_to = max(self.covered_to, end)

    def size_below(self, index: int) -> tuple[int, int] | None:
        """The last marker before `index`, or None when none is known below it."""
        below = [i for i in self.markers if i < index]
        return self.markers[max(below)] if below else None

    def scan_from(self, index: int) -> int | None:
        """The first frame a seek to `index` must still read to learn its size, or None when the prefix covers it."""
        return None if self.covered_to >= index else self.covered_to


# -- pacing (P8, P9) --


def pace(stamp_us: int, last_output_us: int | None, speed: float, idle_cap_s: float) -> tuple[float, float | None]:
    """The wait before an output frame: its stamp minus the last output frame's, over the speed. A zero or negative
    difference waits nothing. A wait longer than the idle cap (after the speed; 0 turns it off) is shortened to the cap,
    and the second value is then the recorded silence in seconds, for the transport row's sentence."""
    if last_output_us is None:
        return 0.0, None
    silence = (stamp_us - last_output_us) / 1_000_000
    if silence <= 0:
        return 0.0, None
    wait = silence / speed
    if idle_cap_s > 0 and wait > idle_cap_s:
        return float(idle_cap_s), silence
    return wait, None


def faster(speed: float) -> float:
    index = SPEEDS.index(speed)
    return SPEEDS[min(index + 1, len(SPEEDS) - 1)]


def slower(speed: float) -> float:
    index = SPEEDS.index(speed)
    return SPEEDS[max(index - 1, 0)]


def next_speed(speed: float) -> float:
    """A click on the speed steps up and wraps round (P10)."""
    return SPEEDS[(SPEEDS.index(speed) + 1) % len(SPEEDS)]


def nearest_speed(value: float) -> float:
    return min(SPEEDS, key=lambda s: abs(s - value))


# -- times --


def parse_timestamp(value: str) -> datetime.datetime:
    """An RFC 3339 UTC timestamp as TSB writes them (`common#/$defs/timestamp`)."""
    return datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))


def to_wire(moment: datetime.datetime) -> str:
    """A moment as TSB takes a timestamp: RFC 3339 UTC with `Z`, microseconds only when it has them."""
    utc = moment.astimezone(datetime.timezone.utc)
    text = utc.strftime("%Y-%m-%dT%H:%M:%S")
    if utc.microsecond:
        text += f".{utc.microsecond:06d}"
    return text + "Z"


def from_stamp_us(stamp_us: int) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(stamp_us / 1_000_000, tz=datetime.timezone.utc)


def to_stamp_us(moment: datetime.datetime) -> int:
    utc = moment.astimezone(datetime.timezone.utc)
    epoch = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)
    delta = utc - epoch
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


def index_for_time(frames: Iterable[Frame], target_us: int) -> int | None:
    """recording-playback's time-to-index rule over frames read in file order: the first output frame whose stamp is at
    or after the time; index 0 when that is the first output frame. None when no frame read so far qualifies."""
    first = True
    for frame in frames:
        if frame.code != OUT:
            continue
        if frame.stamp_us >= target_us:
            return 0 if first else frame.index
        first = False
    return None


def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def last_output_before(outputs: Sequence[tuple[int, int]], index: int) -> int | None:
    """The stamp of the last output frame applied before `index`, from `(index, stamp_us)` pairs in order (M4)."""
    stamp = None
    for at, value in outputs:
        if at >= index:
            break
        stamp = value
    return stamp


def u64(value: int) -> bool:
    return 0 <= value <= _U64_MAX
