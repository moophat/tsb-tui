"""Test doubles for the replay engine: a recording that answers ranges as TSB does (recording-playback), a grid sink that
records what it was given, and a sleep that records its waits instead of waiting."""

from __future__ import annotations

import asyncio
import struct
from dataclasses import dataclass, field

from tsb_contract_client import ApiError

from tsb_tui.model import replay as R
from tsb_tui.model.replay_player import ReplayPlayer

HEADER = struct.Struct(">BQIIBI")
BASE = 1_800_000_000  # 2027-01-15T08:00:00Z


def size_line(cols: int, rows: int) -> bytes:
    return f"\r\n[TSB: size {cols}x{rows}]\r\n".encode()


GAP_LINE = b"\r\n[TSB gap: 1204 bytes lost from 2027-01-15T08:00:03.000000Z to 2027-01-15T08:00:04.000000Z]\r\n"


def encode(frames, *, withheld: bool = False, empty: bool = False, end: bool = True) -> bytes:
    body = b"".join(HEADER.pack(0, f.index, f.sec, f.usec, f.code, len(f.data)) + f.data for f in frames)
    return body + (bytes((1, int(withheld) | (2 if empty else 0))) if end else b"")


def recording(*codes_and_data, start_sec: int = BASE, step_s: int = 1) -> list[R.Frame]:
    """Frames in index order, one second apart: each argument is (code, data)."""
    return [R.Frame(i, start_sec + i * step_s, 0, code, data) for i, (code, data) in enumerate(codes_and_data)]


def record(rid: str = "rec-1", *, start: str = "2027-01-15T08:00:00Z", end: str = "2027-01-15T08:10:00Z",
           proven: bool = True) -> dict:
    return {"id": rid, "owner": "fixture-user", "target_id": "fixture-target", "session_type": "shell",
            "start": start, "end": end, "end_state": "killed", "end_reason": "idle",
            "accounting_state": "complete", "proven_initial_size": proven}


@dataclass
class FakeTSB:
    """A recording as TSB serves it: half-open ranges clipped to the walk, input withheld unless asked for and
    permitted, a 409 seek for a recording without a proven initial size. `script` answers the next calls instead."""

    frames: list[R.Frame]
    can_input: bool = False
    proven: bool = True
    script: list = field(default_factory=list)  # (op, answer): bytes, an exception, or a callable(a, b) -> bytes
    calls: list = field(default_factory=list)

    def _scripted(self, op: str):
        if self.script and self.script[0][0] == op:
            return self.script.pop(0)[1]
        return None

    async def fetch_frames(self, a: int, b: int, include_input: bool) -> bytes:
        self.calls.append(("frames", a, b, include_input))
        await asyncio.sleep(0)
        scripted = self._scripted("frames")
        if isinstance(scripted, BaseException):
            raise scripted
        if isinstance(scripted, bytes):
            return scripted
        if callable(scripted):
            return scripted(a, b)
        end = len(self.frames)
        a2, b2 = min(a, end), min(b, end)
        chosen = self.frames[a2:b2]
        reveal = include_input and self.can_input
        served = [f for f in chosen if reveal or f.code not in R.INPUT_CODES]
        withheld = len(served) != len(chosen)
        return encode(served, withheld=withheld, empty=a2 == b2)

    async def fetch_screen(self, index: int | None, time: str | None) -> tuple[bytes, int]:
        self.calls.append(("screen", index, time))
        await asyncio.sleep(0)
        scripted = self._scripted("screen")
        if isinstance(scripted, BaseException):
            raise scripted
        if not self.proven:
            raise ApiError(409, "recording_initial_size_unknown", "initial size is unknown")
        if index is None:
            stamp = R.to_stamp_us(R.parse_timestamp(time))
            point = R.index_for_time(self.frames, stamp)
            index = len(self.frames) if point is None else point
        index = min(index, len(self.frames))
        body = b"\x1b[H\x1b[2J" + b"".join(f.data for f in self.frames[:index] if f.code == R.OUT)
        return body, index

    def frame_calls(self) -> list[tuple]:
        return [c for c in self.calls if c[0] == "frames"]


@dataclass
class FakeSink:
    """The grid as a byte log: what it was fed since its last reset or dump, at what size."""

    grid: bytearray = field(default_factory=bytearray)
    size: tuple[int, int] = (0, 0)
    lines: list = field(default_factory=list)
    taped: list = field(default_factory=list)
    resets: int = 0
    dumps: list = field(default_factory=list)
    unauthorized_errors: list = field(default_factory=list)
    changes: int = 0

    def reset(self, cols, rows):
        self.grid, self.size = bytearray(), (cols, rows)
        self.resets += 1

    def resize(self, cols, rows):
        self.size = (cols, rows)

    def output(self, data):
        self.grid += data

    def dump(self, cols, rows, data):
        self.grid, self.size = bytearray(data), (cols, rows)
        self.dumps.append((cols, rows, data))

    def line(self, text, role):
        self.lines.append((text, role))

    def tape(self, frame):
        self.taped.append(frame)

    def changed(self):
        self.changes += 1

    def unauthorized(self, exc):
        self.unauthorized_errors.append(exc)

    @property
    def shown_line(self):
        return self.lines[-1][0] if self.lines else None


class Waits:
    """An injected sleep: records each wait and returns at once (S12: no real sleeps)."""

    def __init__(self) -> None:
        self.waits: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)
        await asyncio.sleep(0)


def player(tsb: FakeTSB, rec: dict | None = None, **kwargs) -> tuple[ReplayPlayer, FakeSink, Waits]:
    sink, waits = FakeSink(), Waits()
    kwargs.setdefault("range_frames", 128)
    p = ReplayPlayer(rec or record(proven=tsb.proven), fetch_frames=tsb.fetch_frames, fetch_screen=tsb.fetch_screen,
                     sink=sink, sleep=waits, **kwargs)
    return p, sink, waits


async def settle(p: ReplayPlayer, rounds: int = 200) -> None:
    """Let the play loop and any seek run until they rest."""
    for _ in range(rounds):
        await asyncio.sleep(0)
        loop_busy = p._loop is not None and not p._loop.done()
        if not loop_busy and not p.busy:
            break
    await p.wait_idle()
    for _ in range(5):
        await asyncio.sleep(0)
