"""A controllable recordings server for the answers the released `tsbc serve` does not give (the replay design, §8.2):
429, both 503s, an answer without its end record, a cut record, an unknown frame code, a malformed size marker, an
unknown error code, and a front's answer without TSB's JSON. Built as phase 15's page stub was (rulings-261217, ruling
2): the contract's fixture server, its recordings handler replaced.

What is read from the contract and never typed from memory: the screen answer's frame-index header and each
operation's listed error statuses (the OpenAPI description), and the frames body's layout (`recording-frames`
`x-binary-layout`, as `model/replay.decode_frames` reads it). A scripted error whose status the operation does not list
must be asked for as `unlisted=True`, so a test of "a code this TUI does not know" says so.
"""

from __future__ import annotations

import json
import struct
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from tsbc._serve import ServeApp

from tsb_tui.model import replay as R

OPENAPI = Path(__file__).resolve().parents[1] / "contract" / "openapi" / "tsb.openapi.json"
_SPEC = json.loads(OPENAPI.read_text(encoding="utf-8"))
_FRAME = struct.Struct(">BQIIBI")


def frame_index_header() -> str:
    """The header `getRecordingScreen` names the first frame not yet applied in."""
    (name,) = _SPEC["paths"]["/recordings/{id}/screen"]["get"]["responses"]["200"]["headers"]
    return name


def listed_statuses(op: str) -> set[int]:
    path = {"list": "/recordings", "record": "/recordings/{id}", "frames": "/recordings/{id}/frames",
            "screen": "/recordings/{id}/screen"}[op]
    return {int(code) for code in _SPEC["paths"][path]["get"]["responses"] if code.isdigit()}


FRAME_INDEX = frame_index_header()


def frames_body(frames: Sequence[R.Frame], *, withheld: bool = False, empty: bool = False, end: bool = True) -> bytes:
    body = b"".join(_FRAME.pack(0, f.index, f.sec, f.usec, f.code, len(f.data)) + f.data for f in frames)
    return body + (bytes((1, int(withheld) | (2 if empty else 0))) if end else b"")


class RecordingStubApp(ServeApp):
    """`stub-recording`, an 80x24 shell recording of four frames, plus the fixture server's own; `script(op, answer)`
    queues the next answer to `op` (`list`, `record`, `frames`, `screen`). An answer is `(status, body)`, `(status,
    headers, body)`, or a callable `(a, b, include_input) -> (status, body)` for frames."""

    RECORDING = "stub-recording"
    FRAMES = (R.Frame(0, 1_800_000_000, 0, R.SIZE, b"\r\n[TSB: size 80x24]\r\n"),
              R.Frame(1, 1_800_000_001, 0, R.OUT, b"one\r\n"), R.Frame(2, 1_800_000_002, 0, R.OUT, b"two\r\n"),
              R.Frame(3, 1_800_000_003, 0, R.END_KILLED, b""))

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._scripts: dict[str, list[Any]] = {}
        self.record = {"id": self.RECORDING, "owner": "fixture-user", "target_id": "fixture-target",
                       "session_type": "shell", "start": "2027-01-15T08:00:00Z", "end": "2027-01-15T08:00:04Z",
                       "end_state": "killed", "end_reason": "idle", "accounting_state": "complete",
                       "proven_initial_size": True}

    def script(self, op: str, answer: Any) -> None:
        self._scripts.setdefault(op, []).append(answer)

    @staticmethod
    def error(status: int, code: str | None, message: str, *, op: str | None = None, unlisted: bool = False):
        if op is not None and not unlisted:
            assert status in listed_statuses(op), f"{op} does not list {status}: say unlisted=True"
        if code is None:
            return status, [("Content-Type", "text/html")], b"<html>bad gateway</html>"
        return ServeApp._err(status, code, message)

    def _next(self, op: str) -> Any:
        queue = self._scripts.get(op)
        return queue.pop(0) if queue else None

    def _recording_http(self, user: str, path: str, query: dict):
        parts = path.strip("/").split("/")
        if len(parts) < 2 or parts[1] != self.RECORDING:
            if len(parts) == 1:
                scripted = self._next("list")
                if scripted is not None:
                    return self._shape(scripted)
                status, headers, result = super()._recording_http(user, path, query)
                if status == 200:
                    result = dict(result, recordings=[self.record, *result["recordings"]])
                return status, headers, result
            return super()._recording_http(user, path, query)
        op = "record" if len(parts) == 2 else parts[2]
        scripted = self._next(op)
        if scripted is not None:
            if callable(scripted):
                a = int(query.get("from_index", ["0"])[0])
                b = int(query.get("to_index", [str(len(self.FRAMES))])[0])
                return self._shape(scripted(a, b, query.get("include_input", ["false"])[0] == "true"))
            return self._shape(scripted)
        if op == "record":
            return 200, [], self.record
        octets = [("Content-Type", "application/octet-stream")]
        if op == "frames":
            a = int(query.get("from_index", ["0"])[0])
            b = int(query.get("to_index", [str(len(self.FRAMES))])[0])
            chosen = [f for f in self.FRAMES if a <= f.index < b]
            return 200, octets, frames_body(chosen, empty=a >= len(self.FRAMES))
        if op == "screen":
            index = min(int(query.get("index", ["0"])[0]), len(self.FRAMES))
            prefix = b"\x1b[H\x1b[2J" + b"".join(f.data for f in self.FRAMES[:index] if f.code == R.OUT)
            return 200, octets + [(FRAME_INDEX, str(index))], prefix
        return self._err(404, "recording_not_found", "no such recording")

    @staticmethod
    def _shape(answer: Any):
        if len(answer) == 3:
            return answer
        status, body = answer
        headers = [("Content-Type", "application/octet-stream")] if isinstance(body, bytes) else []
        return status, headers, body


ScriptedFrames = Callable[[int, int, bool], tuple[int, bytes]]
