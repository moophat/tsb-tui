"""One recording's replay: it reads bounded ranges, applies them to a grid, paces them and seeks (the replay view's
design, revision 2, §3; phase 23 requirements 2 and 3). No Textual: the frames and screen fetches, the sleep and the grid
(the sink) are given to it, so the view, drive and the tests run the same steps.

The discipline (OQ-3, ruled): ranges of `range_frames` frames, one range read ahead while playing, at most one frames
request and one seek in flight, no read after the end. A range applies only once its end record has been read; a failed
answer applies nothing (OQ-9). A seek asks TSB for the screen, learns its size from the frames below the point it names
(the interim scan, M1, until the size headers are released), and reads on from that point. A recording TSB cannot seek
(409) is rebuilt from frame 0 without pacing up to the point asked for (OQ-6 (b)), and is never asked again in this open
(OQ-5 (a)).
"""

from __future__ import annotations

import asyncio
import contextlib
from collections import deque
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from tsb_contract_client import ApiError

from .._transport import HttpError
from . import replay as R

FetchFrames = Callable[[int, int, bool], Awaitable[bytes]]
FetchScreen = Callable[[int | None, str | None], Awaitable[tuple[bytes, int]]]
Sleep = Callable[[float], Awaitable[None]]

FRONT_STATUSES = (502, 503, 504)
SEEK_REFUSED = "recording_initial_size_unknown"
NO_SEEK = "seek is not available for this recording (it has no proven initial size): playing from the start"


class Sink(Protocol):
    """The replay's grid and chrome, as the view draws them."""

    def reset(self, cols: int, rows: int) -> None: ...  # a fresh, empty grid
    def resize(self, cols: int, rows: int) -> None: ...  # a size marker, at its place
    def output(self, data: bytes) -> None: ...  # code 0, the only bytes the grid gets (P6)
    def dump(self, cols: int, rows: int, data: bytes) -> None: ...  # a seek's screen, on a fresh grid, muted
    def line(self, text: str | None, role: str) -> None: ...  # TSB's line over the canvas top; None clears it
    def tape(self, frame: R.Frame) -> None: ...  # an input or login frame, while input is on
    def changed(self) -> None: ...  # the transport row's state moved
    def unauthorized(self, exc: ApiError) -> None: ...  # the app's one login-error path


@dataclass(frozen=True)
class Notice:
    """What the transport row says in place of the timeline (P18, §3.11). `retry` names what `r` sends again; `back`
    says Esc Back is the way on; `permanent` says nothing more is sent for this recording in this open (H3)."""

    text: str
    error: str
    stopped: bool = False
    retry: str | None = None
    back: bool = False
    permanent: bool = False
    status: int | None = None
    code: str | None = None
    index: int | None = None
    frame_code: int | None = None


def notice_for(exc: BaseException, *, op: str, position: int = 0) -> Notice | None:
    """The sentence for a failed request (§3.11), by TSB's code at its status, and an unknown code by its status (V4).
    None for a 401, which is the app's login path."""
    if isinstance(exc, R.RangeFailed):
        if exc.permanent:
            return Notice(exc.sentence(), "answer_failed", stopped=True, back=True, permanent=True,
                          index=exc.index, frame_code=exc.code)
        return Notice(exc.sentence(), "answer_failed", stopped=True, retry=op)
    if not isinstance(exc, ApiError):
        detail = str(exc) or type(exc).__name__
        return Notice(f"TSB could not be reached ({detail}); what is shown stays", "request_failed", retry=op)
    status, code = exc.status, exc.code
    if status == 401:
        return None
    if code == "recording_not_found":
        return Notice("this recording is no longer available to you (deleted, or no longer visible)", code,
                      stopped=True, back=True, status=status, code=code)
    if code == "invalid_request":
        return Notice("TSB refused the request as malformed (422): a defect in this TUI; please report it", code,
                      stopped=True, back=True, status=status, code=code)
    if code == "rate_limited":
        return Notice("TSB is running too many recording operations (rate limited); what is shown stays · try again "
                      "shortly", code, status=status, code=code)
    if code == "recordings_index_unavailable":
        return Notice("TSB cannot read recordings now (its index is unavailable); what is shown stays", code,
                      retry=op, status=status, code=code)
    if code == "seek_worker_unavailable":
        return Notice(f"TSB's seek worker is unavailable, so seek is off for now; play goes on from frame "
                      f"{R.group(position)}", code, retry="seek", status=status, code=code)
    if code is None and status in FRONT_STATUSES:
        return Notice("the front answered while TSB did not (TSB may be restarting); what is shown stays",
                      "request_failed", retry=op, status=status)
    shown = f"{code} ({status})" if code else f"({status})"
    if 400 <= status < 500:
        return Notice(f"TSB refused: {shown} · {exc.message}", code or "request_failed", stopped=True, back=True,
                      status=status, code=code)
    return Notice(f"TSB failed: {shown} · {exc.message}", code or "request_failed", retry=op, status=status, code=code)


@dataclass
class Applied:
    """What one drive `frames` step applied, for its answer (§5)."""

    answer: R.Answer | None = None
    gaps: list[R.Frame] = field(default_factory=list)
    markers: list[R.Frame] = field(default_factory=list)
    inputs: list[R.Frame] = field(default_factory=list)


@dataclass
class SeekOutcome:
    ok: bool
    by: str = "tsb"  # "frames" when the view built the screen from frames, because TSB cannot seek this recording
    asked: bool = False  # this call sent the seek (true only on the call that met the 409)
    sent: bool = True
    notice: Notice | None = None


class ReplayPlayer:
    def __init__(self, record: Mapping[str, Any], *, fetch_frames: FetchFrames, fetch_screen: FetchScreen, sink: Sink,
                 sleep: Sleep = asyncio.sleep, range_frames: int = 128, speed: float = 1.0, idle_cap_s: float = 5.0,
                 line_hold_s: float = 5.0, assumed: tuple[int, int] = (80, 24),
                 max_size: tuple[int, int] = (1000, 1000)) -> None:
        self.record = record
        self.recording_id = str(record["id"])
        self.start_us = R.to_stamp_us(R.parse_timestamp(record["start"]))
        self.end_us = max(self.start_us, R.to_stamp_us(R.parse_timestamp(record["end"])))
        self._fetch_frames, self._fetch_screen, self.sink, self._sleep = fetch_frames, fetch_screen, sink, sleep
        self.range_frames, self.speed, self.idle_cap_s, self.line_hold_s = range_frames, speed, idle_cap_s, line_hold_s
        self.assumed, self.max_size = assumed, max_size
        self.history = R.SizeHistory()
        self.playing = False
        self.position = 0  # the next frame not yet applied: what an index means to a seek
        self.read_from = 0  # where the next range starts: the last range's `to_index`
        self._buffer: deque[R.Frame] = deque()
        self._ahead: asyncio.Task[R.Answer] | None = None
        self._ahead_range: tuple[int, int] | None = None
        self._loop: asyncio.Task[None] | None = None
        self._seek_task: asyncio.Task[SeekOutcome] | None = None
        self._pending_seek: tuple[str, int] | None = None
        self._last_seek: tuple[str, int] | None = None
        # One reader at a time: play, `.`, a retry and the 409 rebuild share the buffer, so a range is read and applied
        # once. A seek, a restart or input turned on moves the epoch: a read begun before it applies nothing.
        self._read_lock = asyncio.Lock()
        self._step_lock = asyncio.Lock()
        self._epoch = 0
        self.at_end = False
        self.end_marker: str | None = None
        self.size = assumed
        self.size_known = False
        self.last_output_us: int | None = None
        self.clock_us: int | None = None  # the time shown; None is `--:--:--` (M4)
        self.applied_outputs: list[tuple[int, int]] = []  # (index, stamp) of output applied since the last seek
        self.withheld_holes: set[int] = set()
        self.withheld_seen = False
        self.input_on = False
        self.input_served = False
        self.input_still_withheld = False
        self.seek_refused: str | None = None
        self.notice: Notice | None = None
        self.failure: Notice | None = None  # permanent: nothing more is sent for this recording in this open (H3)
        self.loading: tuple[int, int] | None = None
        self.going: str | None = None
        self.scanning: tuple[int, int] | None = None
        self.idle: float | None = None
        self._line_until: int | None = None
        self._resume = False
        self._unauthorized = 0
        self._collect: Applied | None = None
        self.requests: list[tuple[str, int | None, int | None, bool]] = []  # what was sent, for drive and tests

    # -- the state the view reads --

    @property
    def withheld_count(self) -> int:
        return len(self.withheld_holes)

    @property
    def busy(self) -> bool:
        return self._seek_task is not None and not self._seek_task.done()

    def input_word(self) -> str | None:
        """The input word's state (P17): exactly what TSB's answers said."""
        if self.input_on and self.input_still_withheld:
            return "withheld_by_tsb"
        if self.input_on and self.input_served:
            return "on"
        if self.withheld_seen:
            return "withheld"
        if self.input_on:
            return "on"
        return None

    # -- opening and play --

    def open(self, *, play: bool) -> None:
        """A recording opens at frame 0 (P5), playing or, for drive, paused (drive never paces)."""
        self.sink.reset(*self.assumed)
        self.clock_us = self.start_us  # frame 0: the screen before anything, at the recording's start
        if play:
            self.play()

    @property
    def size_stopped(self) -> bool:
        """Stopped at a size marker beyond what the TUI draws (P28): nothing plays or steps past it until a seek lands
        (ruled on the #223 review, option (a)); a seek that lands clears the stop."""
        return self.notice is not None and self.notice.error == "size_beyond"

    def play(self) -> None:
        if self.failure is not None or self.busy or self.size_stopped:
            return
        if self.at_end:
            self._restart()  # at the end, Space plays it again from frame 0 (P19)
        self.notice = None  # the user plays again: a stopped state's sentence goes, and any other notice with it
        self.playing = True
        self._start_loop()
        self.sink.changed()

    def _acted(self) -> None:
        """The user's next transport action ends a notice that did not stop play (P18, ruled 12-24); an action that
        fails puts up its own."""
        if self.notice is not None and not self.notice.stopped:
            self.notice = None

    def pause(self) -> None:
        self._acted()
        self.playing = False
        self._stop_loop()
        self.idle = None
        self.sink.changed()

    def toggle(self) -> None:
        if self.playing:
            self.pause()
        else:
            self.play()

    def set_speed(self, speed: float) -> None:
        self._acted()
        self.speed = speed
        self.sink.changed()

    def close(self) -> None:
        """Leaving the view: playback stops and reads in flight are dropped."""
        self._epoch += 1
        self.playing = False
        self._stop_loop()
        self._drop_ahead()
        if self._seek_task is not None:
            self._seek_task.cancel()
        self._pending_seek = None

    def _start_loop(self) -> None:
        if self._loop is None or self._loop.done():
            self._loop = asyncio.get_running_loop().create_task(self._run())

    def _stop_loop(self) -> None:
        if self._loop is not None and not self._loop.done() and self._loop is not asyncio.current_task():
            self._loop.cancel()
        self._loop = None

    def _restart(self) -> None:
        """Back to frame 0 on a fresh grid. What the view learned of the recording (its markers, its gaps, the covered
        prefix) stays true and is kept."""
        self._epoch += 1
        self._stop_loop()
        self._drop_ahead()
        self._buffer.clear()
        self.sink.reset(*self.assumed)
        self.sink.line(None, "")
        self.position = self.read_from = 0
        self.at_end, self.end_marker = False, None
        self.size, self.size_known = self.assumed, False
        self.last_output_us = None
        self.clock_us = self.start_us
        self.applied_outputs = []
        self._line_until = None

    async def _run(self) -> None:
        while self.playing:
            frame = await self._next_frame()
            if frame is None:
                self.playing = False
                self.sink.changed()
                return
            if frame.code == R.OUT:
                wait, silence = R.pace(frame.stamp_us, self.last_output_us, self.speed, self.idle_cap_s)
                if wait > 0:
                    self.idle = silence
                    if silence is not None:
                        self.sink.changed()
                    await self._sleep(wait)
                    self.idle = None
            if self._buffer and self._buffer[0] is frame:
                self._buffer.popleft()
                self._apply(frame)
                self.sink.changed()

    async def _next_frame(self) -> R.Frame | None:
        """The next frame to apply, reading the next range when the buffer is empty; None at the end, when a read
        failed (its notice is set), or when a seek or a restart took the view elsewhere while it read. A caller that
        finds another reading waits for that read instead of sending its own."""
        epoch = self._epoch
        while not self._buffer:
            if self.at_end or self.failure is not None or epoch != self._epoch:
                return None
            async with self._read_lock:
                if self._buffer or self.at_end or self.failure is not None or epoch != self._epoch:
                    continue
                answer = await self._take_range(epoch)
                if answer is None or epoch != self._epoch:
                    return None
                self._accept(answer)
                if self._buffer and not self.at_end and self.playing and not self._has_end(answer):
                    self._read_ahead()
        return self._buffer[0]

    @staticmethod
    def _has_end(answer: R.Answer) -> bool:
        return answer.empty or any(frame.code in R.END_CODES for frame in answer.frames)

    # -- reading ranges --

    def _include_input(self) -> bool:
        return self.input_on

    async def _fetch(self, a: int, b: int, include_input: bool) -> R.Answer:
        self.requests.append(("frames", a, b, include_input))
        data = await self._fetch_frames(a, b, include_input)
        return R.decode_frames(data, a, b)

    def _read_ahead(self) -> None:
        a = self.read_from
        b = a + self.range_frames
        if self._ahead_range == (a, b):
            return
        self._drop_ahead()
        self._ahead_range = (a, b)
        self._ahead = asyncio.get_running_loop().create_task(self._fetch(a, b, self._include_input()))

    def _drop_ahead(self) -> None:
        if self._ahead is not None and not self._ahead.done():
            self._ahead.cancel()
        elif self._ahead is not None and self._ahead.done() and not self._ahead.cancelled():
            self._ahead.exception()  # a dropped read's failure is never shown and never logged as unretrieved
        self._ahead, self._ahead_range = None, None

    async def _take_range(self, epoch: int) -> R.Answer | None:
        a = self.read_from
        b = a + self.range_frames
        ahead, ahead_range = self._ahead, self._ahead_range
        self._ahead, self._ahead_range = None, None
        self.loading = (a, b)
        self.sink.changed()
        try:
            if ahead is not None and ahead_range == (a, b):
                return await ahead
            if ahead is not None:
                ahead.cancel()
            return await self._fetch(a, b, self._include_input())
        except asyncio.CancelledError:
            raise
        except (ApiError, HttpError, OSError, R.RangeFailed) as exc:
            if epoch == self._epoch:  # a read the view has moved on from shows no failure
                self._fail(exc, op="frames")
            return None
        finally:
            self.loading = None

    def _fail(self, exc: BaseException, *, op: str) -> Notice | None:
        if isinstance(exc, ApiError) and exc.status == 401:
            self.playing = False
            self._unauthorized += 1  # a seek that met it reports failure and resumes nothing
            self.sink.unauthorized(exc)
            return None
        notice = notice_for(exc, op=op, position=self.position)
        if notice is None:
            return None
        if op == "frames":
            self._resume = self.playing  # `r` reads the range again in the play state it stopped
        self.notice = notice
        if notice.permanent:
            self.failure = notice
        if notice.stopped or op == "frames":
            # A failed range stops play (§3.11): what is shown stays, as of the frame before it. A 503 on a frames read
            # pauses play once it runs out of frames, which is now.
            self.playing = False
        self.sink.changed()
        return notice

    def _accept(self, answer: R.Answer) -> None:
        """A whole answer, taken for play: its markers and gaps are learned, its withheld holes counted (M3), and its
        frames wait in the buffer to apply in index order."""
        self.history.note(answer)
        if answer.withheld:
            if self.input_on:
                self.input_still_withheld = True
            else:
                self.withheld_seen = True
                if answer.frames:
                    served = {frame.index for frame in answer.frames}
                    self.withheld_holes |= set(range(answer.from_index, answer.frames[-1].index + 1)) - served
                elif not answer.empty:
                    self.withheld_holes |= set(range(answer.from_index, answer.to_index))
        if self.input_on and any(frame.code in R.INPUT_CODES for frame in answer.frames):
            self.input_served = True
        self._buffer.extend(answer.frames)
        self.read_from = answer.to_index
        if answer.empty and not answer.frames:
            self._reach_end()

    def _reach_end(self) -> None:
        self.at_end = True
        self.playing = False
        self._acted()  # at the end, P19's end line takes the row
        if not self.applied_outputs and self.clock_us is None:
            self.clock_us = self.end_us  # a seek past the end shows the record's end (M4)

    # -- applying frames --

    def _apply(self, frame: R.Frame) -> None:
        code = frame.code
        collect = self._collect
        if code == R.OUT:
            self.sink.output(frame.data)
            self.last_output_us = self.clock_us = frame.stamp_us
            self.applied_outputs.append((frame.index, frame.stamp_us))
            if self._line_until is not None and frame.stamp_us >= self._line_until:
                self._line_until = None
                self.sink.line(None, "")
        elif code == R.SIZE:
            size = R.parse_size(frame.data)
            if size is not None and self._within(size):
                self.size, self.size_known = size, True
                self.sink.resize(*size)
            if collect is not None:
                collect.markers.append(frame)
        elif code == R.GAP:
            self._show_line(gap_sentence(frame.data), "warn", frame)
            if collect is not None:
                collect.gaps.append(frame)
        elif code == R.BROKER:
            self._show_line(broker_sentence(frame.data), "steel", frame)
            if collect is not None:
                collect.markers.append(frame)
        elif code == R.INCOMPLETE:
            self._show_line(incomplete_sentence(frame.data), "warn", frame)
            if collect is not None:
                collect.markers.append(frame)
        elif code in R.END_CODES:
            self.end_marker = R.END_CODES[code]
            self._buffer.clear()
            self._reach_end()
        elif code in R.INPUT_CODES:
            if self.input_on:
                self.sink.tape(frame)
            if collect is not None and self.input_on:
                collect.inputs.append(frame)
        self.position = frame.index + 1

    def _show_line(self, text: str, role: str, frame: R.Frame) -> None:
        """A TSB line holds from its frame until `line_hold_s` of the recording's time later; a newer one replaces it (P7)."""
        self._line_until = frame.stamp_us + int(self.line_hold_s * 1_000_000)
        self.sink.line(text, role)

    def _within(self, size: tuple[int, int]) -> bool:
        """P28 with the 22:39 ruling (G1): a size beyond `replay.max_size` stops play."""
        cols, rows = size
        max_cols, max_rows = self.max_size
        if cols <= max_cols and rows <= max_rows:
            return True
        self.playing = False
        self._stop_loop()
        self._buffer.clear()
        self.notice = Notice(f"this recording's size ({cols}×{rows}) is beyond what this TUI draws · Seek or Go to… to "
                             "continue", "size_beyond", stopped=True, back=True)
        self.sink.changed()
        return False

    # -- stepping (P12, §3.4) --

    async def step_forward(self) -> bool:
        """`.` while paused: apply the next output frame and every frame before it, reading only what play would read.
        Quick presses step one after another; play pressed, or a seek sent, while a step reads takes over from it."""
        if self.playing or self.failure is not None or self.busy or self.size_stopped:
            return False
        self._acted()
        epoch = self._epoch  # the press's own: a seek or a close while it waits behind another step drops it too
        async with self._step_lock:
            while True:
                if self.playing or self.failure is not None or epoch != self._epoch:
                    self.sink.changed()
                    return False
                frame = await self._next_frame()
                if frame is None or self.playing or epoch != self._epoch:
                    self.sink.changed()
                    return False
                self._buffer.popleft()
                self._apply(frame)
                if self.notice is not None and self.notice.error == "size_beyond":
                    return False  # P28: the marker stopped where it stands; the step reads nothing past it
                if frame.code == R.OUT or self.at_end:
                    self.sink.changed()
                    return True

    def step_back_target(self) -> int | None:
        """`,`: the index of the last output frame applied since the last seek, which gives the screen before it; with
        none, one less than where the view stands. None at frame 0: nothing is sent (L2)."""
        if self.position == 0:
            return None
        if self.applied_outputs:
            return self.applied_outputs[-1][0]
        return self.position - 1

    # -- input (§3.10) --

    def set_input(self, on: bool) -> None:
        """Turning input on re-reads from the next frame not yet applied (OQ-4 (a)); turning it off sends nothing."""
        if on == self.input_on:
            return
        self.input_on = on
        if on:
            self.input_still_withheld = False
            was_playing = self.playing
            self._epoch += 1  # a range read without input applies nothing now
            self._stop_loop()
            self._drop_ahead()
            self._buffer.clear()
            self.read_from = self.position
            if was_playing:
                self._start_loop()
        self.sink.changed()

    # -- seeking (§3.9) --

    def request_seek(self, kind: str, value: int) -> bool:
        """A jump: one seek in flight, and a newer jump waits, replacing any jump already waiting (P12). False when
        nothing may be sent (H3's permanent stop)."""
        if self.failure is not None:
            return False
        if self.busy:
            self._pending_seek = (kind, value)
            return True
        self._seek_task = asyncio.get_running_loop().create_task(self.seek(kind, value))
        self._seek_task.add_done_callback(self._seek_done)
        return True

    def _seek_done(self, task: asyncio.Task[SeekOutcome]) -> None:
        if not task.cancelled():
            task.exception()
        pending, self._pending_seek = self._pending_seek, None
        if pending is not None and self.failure is None:
            self.request_seek(*pending)

    async def seek(self, kind: str, value: int) -> SeekOutcome:
        """Go to a frame index or a time (`value` in microseconds since the epoch). Play goes on in the state it was
        in (§3.9 step 5)."""
        if self.failure is not None:
            return SeekOutcome(False, sent=False, notice=self.failure)
        self._acted()
        self._last_seek = (kind, value)
        was_playing = self.playing
        self.playing = False
        self._epoch += 1  # a step's or play's read begun before the seek applies nothing after it
        self._stop_loop()
        unauthorized = self._unauthorized
        if self.seek_refused is not None:
            outcome = await self._by_frames(kind, value, asked=False)
        else:
            outcome = await self._seek_tsb(kind, value)
        if self._unauthorized != unauthorized:
            outcome = SeekOutcome(False, by=outcome.by, asked=outcome.asked)  # the app's login path has it
        elif outcome.ok and was_playing and not self.at_end and self.failure is None:
            self.playing = True
            self._start_loop()
        elif (not outcome.ok and was_playing and outcome.by != "frames"
              and (outcome.notice is None or not outcome.notice.stopped)):
            # A 429 or a 503 on TSB's seek keeps the play state (§3.11); a failed range of a rebuild stops play.
            self.playing = True
            self._start_loop()
        self.sink.changed()
        return outcome

    def _label(self, kind: str, value: int) -> str:
        return f"frame {R.group(value)}" if kind == "index" else R.from_stamp_us(value).astimezone().strftime("%H:%M:%S")

    async def _seek_tsb(self, kind: str, value: int) -> SeekOutcome:
        self.going = self._label(kind, value)
        self.sink.changed()
        target_us = R.clamp(value, self.start_us, self.end_us) if kind == "time" else None
        try:
            index, wire = (value, None) if kind == "index" else (None, R.to_wire(R.from_stamp_us(value)))
            self.requests.append(("screen", index, None, False))
            body, point = await self._fetch_screen(index, wire)
        except asyncio.CancelledError:
            self.going = None
            raise
        except ApiError as exc:
            self.going = None
            if exc.status == 409 and exc.code == SEEK_REFUSED:
                self.seek_refused = exc.code
                return await self._by_frames(kind, value, asked=True)
            return SeekOutcome(False, notice=self._fail(exc, op="seek"))
        except (HttpError, OSError) as exc:
            self.going = None
            return SeekOutcome(False, notice=self._fail(exc, op="seek"))
        except ValueError:
            # The client refuses a screen answer without a decimal `TSB-Frame-Index`: there is no point to read on from.
            self.going = None
            self.notice = Notice("TSB's seek answer named no frame to read on from; what is shown stays",
                                 "answer_failed", retry="seek")
            self.sink.changed()
            return SeekOutcome(False, notice=self.notice)
        # The size at the point (OQ-1 (b) as M1 specifies): scan only the frames below it not yet read from frame 0.
        start = self.history.scan_from(point)
        if start is not None:
            try:
                a = start
                while a < point:
                    b = min(a + self.range_frames, point)
                    self.scanning = (start, point)
                    self.sink.changed()
                    answer = await self._fetch(a, b, False)  # the scan never asks for input
                    self.history.note(answer)
                    if answer.empty:
                        break
                    a = b
            except asyncio.CancelledError:
                self.going = self.scanning = None
                raise
            except (ApiError, HttpError, OSError, R.RangeFailed) as exc:
                self.going = self.scanning = None
                return SeekOutcome(False, notice=self._fail(exc, op="seek"))
        self.going = self.scanning = None
        size = self.history.size_below(point)
        known = size is not None
        size = size or self.assumed
        if known and not self._within(size):
            return SeekOutcome(False, notice=self.notice)
        clock = target_us if kind == "time" else R.last_output_before(self.applied_outputs, point)
        self._drop_ahead()
        self._buffer.clear()
        self.sink.line(None, "")
        self._line_until = None
        self.sink.dump(size[0], size[1], body)
        self.size, self.size_known = size, known
        self.position = self.read_from = point
        self.at_end, self.end_marker = False, None
        self.applied_outputs = []
        self.last_output_us = None
        self.clock_us = clock
        self.notice = None
        return SeekOutcome(True)

    async def _by_frames(self, kind: str, value: int, *, asked: bool) -> SeekOutcome:
        """TSB cannot seek this recording: rebuild from frame 0 without pacing up to the point asked for (OQ-6 (b)); a
        forward jump plays ahead from where the view stands, without pacing (P13)."""
        self.notice = Notice(NO_SEEK, SEEK_REFUSED) if asked else None
        if kind == "index":
            forward = value >= self.position
        else:
            # The time-to-index rule: the point is the first output frame at or after the time, in file order. It lies
            # ahead only when no output frame applied since frame 0 is stamped at or after it.
            forward = self.clock_us is not None and not any(stamp >= value for _, stamp in self.applied_outputs)
        if not forward or self.at_end:
            self._restart()
        seen_output = bool(self.applied_outputs) or self.last_output_us is not None
        while True:
            frame = await self._next_frame()
            if frame is None:
                break
            if kind == "index" and frame.index >= value:
                break
            if kind == "time" and frame.code == R.OUT and frame.stamp_us >= value:
                if not seen_output:
                    self._restart()  # the first output frame: the point is index 0 (the time-to-index rule)
                break
            if frame.code == R.OUT:
                seen_output = True
            self._buffer.popleft()
            self._apply(frame)
        if kind == "index" and self._buffer:
            self.position = value  # the frames between were withheld: the next frame not yet applied is the point
        if self.failure is not None or (self.notice is not None and self.notice.error != SEEK_REFUSED):
            return SeekOutcome(False, by="frames", asked=asked, notice=self.notice)
        if kind == "time":
            self.clock_us = R.clamp(value, self.start_us, self.end_us)
        self.sink.changed()
        return SeekOutcome(True, by="frames", asked=asked)

    async def retry(self) -> bool:
        """`r`: send again what failed (§3.11): the range play stopped on, or the seek."""
        notice = self.notice
        if notice is None or notice.retry is None or self.failure is not None:
            return False
        if notice.retry == "seek" and self._last_seek is not None:
            self.notice = None
            return self.request_seek(*self._last_seek)
        self.notice = None
        resume, self._resume = self._resume, False
        if resume:
            self.play()
        else:
            await self._next_frame()  # read the range again; play stays paused
        self.sink.changed()
        return True

    # -- drive's steps (§5) --

    @property
    def next_from(self) -> int:
        """Where drive's next `frames` starts: the next frame not yet applied when frames read past it wait unapplied (a
        step's range, a rebuilt seek's), else where the last range ended."""
        return self.position if self._buffer else self.read_from

    async def read_range(self, count: int) -> Applied:
        """drive's `frames`: exactly `count` frames from where the view stands, applied to their end with no pacing.
        Frames already read past that point are read again with the range, so the answer describes what was applied."""
        applied = Applied()
        self._collect = applied
        try:
            if self.at_end or self.failure is not None:
                return applied
            a = self.next_from
            self._buffer.clear()
            self.read_from = a
            b = a + count
            self._drop_ahead()
            try:
                answer = await self._fetch(a, b, self._include_input())
            except (ApiError, HttpError, OSError, R.RangeFailed) as exc:
                self._fail(exc, op="frames")
                raise
            self.notice = None
            self._accept(answer)
            applied.answer = answer
            while self._buffer:
                frame = self._buffer.popleft()
                self._apply(frame)
        finally:
            self._collect = None
            self.sink.changed()
        return applied

    async def wait_idle(self) -> None:
        """Until no seek is in flight or waiting (drive and the tests)."""
        while self._seek_task is not None and not self._seek_task.done():
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.shield(self._seek_task)


# -- TSB's lines as the view words them (§3.7) --


def _local(moment) -> str:
    local = moment.astimezone()
    return local.strftime("%H:%M:%S.") + f"{local.microsecond // 1000:03d}"


def gap_sentence(data: bytes) -> str:
    gap = R.parse_gap(data)
    if gap is None:
        return "▲ output lost here (a gap TSB declared; its line could not be read)"
    noun = "byte" if gap.lost == 1 else "bytes"
    return (f"▲ output lost here (a gap TSB declared) · {R.group(gap.lost)} {noun} from {_local(gap.start)} to "
            f"{_local(gap.end)} · the screen may be wrong until the target redraws it")


def broker_sentence(data: bytes) -> str:
    choice = R.parse_broker_choice(data)
    if choice is None:
        return "TSB: stale screen after lost output (its line could not be read)"
    return f"TSB: stale screen after lost output - {choice} chosen"


def incomplete_sentence(data: bytes) -> str:
    reason = R.parse_incomplete_reason(data)
    if reason is None:
        return "▲ output incomplete after this point (its line could not be read); what followed is unknown"
    return f"▲ output incomplete after this point (reason {reason}); what followed is unknown"
