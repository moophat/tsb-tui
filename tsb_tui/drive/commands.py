"""drive's commands (design §2.9.4, D48): one JSON object in, one answer out.

Each command runs the same action a person's click or key would: `attach` is the sidebar row, the gate and its Attach
button; `type` and `keys` leave through `TerminalScreen.send_input`, the one way bytes leave the screen, so the guard
and DT4 apply to an agent exactly as they do to a hand; `hand`, `hand_back` and `size` ask the action table first
(`model/actions.py`), as the buttons of Who's here and Size do. Reads are made in this client's own grid, never the
window and never a core endpoint (honesty rule 2). drive acts for the agent on nothing by itself: it sends no size
request, answers no stale choice or quiet prompt and moves no keyboard unless a command says so (D53).

The codes and sentences of the answers are the guide's (`GUIDE.md` § Errors). Where the guide has none for a case, the
case is named in the build report and the code is the closest the guide has.
"""

from __future__ import annotations

import asyncio
import functools
import os
import select
import stat
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from tsb_contract_client import ApiError

from .._transport import HttpError
from ..model import actions as A
from ..model import recordings as REC
from ..model import replay as RP
from ..model.attachment import AttachmentState
from ..model.countdown import format_duration, parse_timestamp
from ..model.fleet import is_attachable
from ..model.older import OlderPages, has_scrollback
from ..model.targets import PAGE_LIMIT, QueryError, as_text, make_row, parse_query
from ..screens.new_session import TERM, create_size
from ..screens.terminal import (
    _DRIVE_GATE,
    MARK_INPUT,
    SOURCE_KEY,
    SessionSlot,
    TerminalScreen,
    end_refused_text,
)
from ..term import UnknownKey, VTBackend, encode_key
from ..term.ghostty import MODS_SHIFT
from ..term.keys import _parse
from . import waits
from .prompt_pattern import CompiledPattern, ParseError, compile_pattern

if TYPE_CHECKING:
    from .runner import Driver

# Every op, in the order the guide lists them.
OPS = ("login", "login_status", "sessions", "targets",
       "account_list", "account_new", "account_disable", "account_enable", "account_password", "password_change",
       "target_new", "target_edit", "target_delete", "target_import", "replay", "new", "attach", "switch", "read", "load_older", "type", "keys", "wait", "hand_back", "hand", "take", "ask_to_type",
       "answer", "size", "detach", "end", "logout", "snapshot", "click", "press", "resize",
       "login_hostkey", "login_answer", "login_cancel", "quit")
READS = ("screen", "reply", "history", "who")

ASK_TO_TYPE_WHY = ("TSB has no way to ask for the keyboard yet; ask the owner another way, then wait for "
                   "holder me")
FRONT_ANSWER = "the front answered while TSB did not (TSB may be restarting); "
FRONT_STATUSES = (502, 503, 504)

HOSTKEY_PENDING = ("the host key is seen for the first time: check it out of band, then tick it in the gate "
                   "(press space, then enter); the session is created")


class DriveError(Exception):
    """A command that did not do what it said: `code` is the answer's `error`, `why` its plain words, and `extra`
    the other fields the agent needs (`sent`, `options`, `tail` ...)."""

    def __init__(self, code: str, why: str, **extra: Any) -> None:
        super().__init__(f"{code}: {why}")
        self.code = code
        self.why = why
        self.extra = extra


PASSWORD_MAX = 1024  # bytes: the longest password a password_file may hold


def answer_line(line: str) -> str:
    return line[:-1].removesuffix("\r") if line.endswith("\n") else line


def read_answer_pipe(path: str, count: int, timeout: float = 30.0) -> list[str]:
    """Read bounded answer lines from a nonblocking pipe, each against a deadline."""
    if sys.platform == "win32":
        # select.select does not support pipe fds on Windows. Refuse any path that
        # is not a regular file before the open so no blocking call can occur.
        try:
            mode = os.stat(path).st_mode
        except OSError:
            mode = 0
        if not stat.S_ISREG(mode):
            raise DriveError(
                "bad_request",
                "on Windows the answers file must be a regular file, not a pipe or other special file",
            )
    fd = None
    try:
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path, flags)
        if not stat.S_ISFIFO(os.fstat(fd).st_mode):
            raise DriveError("bad_request", "answers_file must name a pipe")
        answers = []
        for _ in range(count):
            deadline = time.monotonic() + timeout
            line = bytearray()
            while len(line) < 1027:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([fd], [], [], max(0, remaining))[0]:
                    raise DriveError("bad_request", "the answers did not arrive before the pipe deadline")
                try:
                    chunk = os.read(fd, 1)
                except BlockingIOError:
                    continue
                if not chunk:
                    if not line:
                        raise DriveError("bad_request", "the pipe ended before every answer line")
                    break
                line.extend(chunk)
                if chunk == b"\n":
                    break
            value = answer_line(line.decode("utf-8"))
            if len(value.encode()) > 1024:
                raise DriveError("bad_request", "an answer exceeds 1024 bytes")
            answers.append(value)
        return answers
    except (OSError, UnicodeError):
        raise DriveError("bad_request", "the answer pipe could not be read as UTF-8") from None
    finally:
        if fd is not None:
            os.close(fd)


def read_password_file(path: str, *, regular_only: bool = False, field: str = "password_file") -> str:
    """The password in a file: its first line, without the line end, at most `PASSWORD_MAX` bytes. The path may name
    a regular file or a pipe (`/dev/fd/N`, what a process substitution is), so nothing need rest on disk; a device or
    anything else is refused before it is opened (`/dev/zero` has no first line to end). It reads up to the first line
    end, at most one byte more than the limit, so a pipe whose writer stays open is not waited on. A regular file that
    is group- or other-readable is warned about on stderr, as the smoke path does; an absent, empty or over-long file
    is an error whose words never carry what was read. Never argv, never the environment (honesty rule 5)."""
    file = Path(path)
    try:
        mode = file.stat().st_mode
    except OSError:
        mode = None
    if mode is None or stat.S_ISDIR(mode):
        raise DriveError("bad_request", f"{field} {path} does not name a file")
    if not (stat.S_ISREG(mode) or stat.S_ISFIFO(mode)):
        raise DriveError("bad_request", f"{field} {path} is not a regular file or a pipe")
    if stat.S_ISREG(mode):
        if sys.platform == "win32":
            print("NOTICE: password file mode check skipped on Windows; stdin is the safer door", file=sys.stderr)
        elif mode & (stat.S_IRWXG | stat.S_IRWXO):
            print(f"WARNING: {path} is group- or other-readable; it should be owner-only", file=sys.stderr)
    try:
        if regular_only:
            fd = os.open(file, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise DriveError("bad_request", f"{field} is no longer a regular file")
                data = stream.readline(PASSWORD_MAX + 1)
        else:
            with file.open("rb") as stream:
                data = stream.readline(PASSWORD_MAX + 1)
    except OSError as exc:
        raise DriveError("bad_request", f"{field} {path} could not be read: {exc.strerror}") from None
    line = data.split(b"\n", 1)[0].rstrip(b"\r")
    if len(line) > PASSWORD_MAX:
        raise DriveError("bad_request", f"{field} {path} holds a password longer than {PASSWORD_MAX} bytes")
    try:
        value = line.decode("utf-8")
    except UnicodeDecodeError:
        raise DriveError("bad_request", f"{field} {path} is not UTF-8 text") from None
    if not value:
        raise DriveError("bad_request", f"{field} {path} is empty")
    return value


def rereadable_password_path(path: str | None) -> str | None:
    """The path a login's password may be read again from for the screen lock's re-check, or None: only a regular file
    named as one. A descriptor (`-`, `/dev/stdin`, `/dev/fd/N`, `/proc/<pid>/fd/N`) cannot be read again, and neither
    can a path that is not a regular file when the login reads it. Drive's headless re-check and the attached TUI's
    outside signal both take the path from here, so they read "the file or descriptor its login came from" (Frontend
    §10.4; screen-lock.md) one way. Resuming from the file is the MAY of screen-lock step 2 ("MAY resume on a signal …
    it MUST then read …"): a client offers it only for a login it can read again, so a descriptor login resumes
    otherwise (drive: a new login; the attached TUI: the typed password). By the same MAY the file door is withdrawn
    for the rest of a login after a 403 or an unreadable file (the orchestrator's decisions, 2026-12-06)."""
    if path is None or path == "-":
        return None
    # The name is classified, normalized (`/dev/./fd/3` is `/dev/fd/3`; Linux reads a leading `//` as `/`), and its
    # link is never followed: `/dev/fd/N` names a descriptor even when the file behind it is regular.
    normalized = "/" + os.path.abspath(path).lstrip("/")
    parts = normalized.split("/")
    descriptor = (normalized in ("/dev/stdin", "/dev/stdout", "/dev/stderr")
                  or normalized.startswith("/dev/fd/")
                  or (len(parts) > 3 and parts[1] == "proc" and parts[3] == "fd"))
    if descriptor:
        return None
    try:
        if stat.S_ISREG(os.stat(path).st_mode):
            return path
    except OSError:
        pass
    return None


def _field(cmd: dict[str, Any], name: str, kind: type, *, required: bool = True) -> Any:
    value = cmd.get(name)
    if value is None:
        if required:
            raise DriveError("bad_request", f"{name}: required")
        return None
    if isinstance(value, bool) or not isinstance(value, kind):
        raise DriveError("bad_request", f"{name}: expected {kind.__name__}")
    return value


def parse_size(text: str) -> tuple[int, int]:
    """`120x40` as (120, 40); ValueError when it is not two positive whole numbers."""
    cols, sep, rows = text.lower().partition("x")
    if not sep or not cols.isdigit() or not rows.isdigit() or int(cols) < 1 or int(rows) < 1:
        raise ValueError(f"expected COLSxROWS such as 120x40, got {text!r}")
    return int(cols), int(rows)


# -- what a read sees of one session --


def alt_screen(backend: VTBackend) -> bool:
    return backend.modes().alternate_screen


def screen_lines(backend: VTBackend, *, join_wrapped: bool = False) -> list[str]:
    """What is on the screen now, from the grid at the session's full size."""
    return backend.visible_rows(join_wrapped=join_wrapped)


def trimmed(lines: list[str]) -> list[str]:
    """Without the blank rows at the bottom."""
    out = list(lines)
    while out and not out[-1].strip():
        out.pop()
    return out


def reply_lines(backend: VTBackend, cap: int, mark: str, *, join_wrapped: bool = False) -> tuple[list[str], bool]:
    """The text since this client's last input here, scrollback included, and whether `cap` cut it. With no input yet
    it is everything this client has received. On the alternate screen there is no scrollback: the screen."""
    if alt_screen(backend):
        lines = trimmed(screen_lines(backend, join_wrapped=join_wrapped))
        return lines[:cap], len(lines) > cap
    if backend.has_mark(mark):
        lines = backend.text_since(mark, cap=cap + 1, join_wrapped=join_wrapped)
    else:
        lines = backend.grid_lines(join_wrapped=join_wrapped)[:cap + 1]
    return lines[:cap], len(lines) > cap


class SlotProbe:
    """What a wait reads of one session open here: its state, its grid, its record. Nothing is asked of the core."""

    def __init__(self, screen: TerminalScreen, slot: SessionSlot, *, reply_cap: int) -> None:
        self._screen = screen
        self._slot = slot
        self._cap = reply_cap

    @property
    def state(self) -> AttachmentState:
        assert self._slot.pump is not None
        return self._slot.pump.state

    def holder(self) -> str:
        state = self.state
        if state.holds_keyboard:
            return "me"
        return "nobody" if state.holder is None else "other"

    def record_state(self) -> str | None:
        return self._screen.live_records().get(self._slot.session_id, {}).get("state")

    def closed_as(self) -> str | None:
        close = self.state.close
        if not self.state.closed or close is None:
            return None
        if close.show in ("ended_killed", "ended_terminated"):
            return "ended"
        return "removed" if close.show == "removed" else None

    def cursor_row(self) -> str:
        backend = self._slot.canvas.backend
        backend.sync_render_state()
        row = backend.live_cursor().y
        rows = screen_lines(backend)
        return rows[row] if 0 <= row < len(rows) else ""

    def screen_text(self) -> str:
        return "\n".join(screen_lines(self._slot.canvas.backend))

    def reply_text(self) -> str:
        lines, _cut = reply_lines(self._slot.canvas.backend, self._cap, MARK_INPUT)
        return "\n".join(lines)

    def last_output_at(self) -> float | None:
        return self.state.last_output_at

    def now(self) -> float:
        return self.state.now()

    def tail(self) -> list[str]:
        return trimmed(screen_lines(self._slot.canvas.backend))[-waits.TAIL_LINES:]


# -- the commands --


@dataclass
class Fronted:
    """Which session was in front before a command brought another one there."""

    switched_from: str | None = None


@dataclass
class SendHistory:
    count: int = 0
    last_send_at: float | None = None
    output_since_send: bool = False
    last_output_at: float | None = None


@dataclass(frozen=True)
class Look:
    session: str
    state: AttachmentState
    attachment: int
    applied: int
    output: int
    keyboard: int
    keyboard_items: int
    stale_items: int
    size_items: int
    size: int
    stale: int
    sends: int
    kind: str
    at: float
    alt: bool
    cursor_hidden: bool


@dataclass
class PromptCheck:
    state: AttachmentState
    generation: int
    source: str | None = None
    compiled: CompiledPattern | None = None
    why: str = ""
    retry: bool = False


class Commands:
    """The ops, as methods named `op_<name>`. Each takes the command object and returns the answer's fields, or raises
    `DriveError`."""

    def __init__(self, driver: Driver) -> None:
        self.d = driver
        # A session whose create answered with a first-use host key: its gate stays up, and a later `attach` opens
        # it with this fingerprint rather than a gate that would let Attach through unticked.
        self._pending_hostkeys: dict[str, dict[str, Any]] = {}
        self._device_logins: dict[str, Any] = {}
        self.send_history: dict[str, SendHistory] = {}
        self._looks: dict[str, Look] = {}
        self._last_look: dict[str, str] = {}
        self._look_serial = 0
        self._prompts: dict[str, PromptCheck] = {}
        # What `load_older` has loaded for each session, kept apart from the scroll view's: a repeated call walks on
        # from the oldest seq this client has loaded here.
        self._older: dict[str, OlderPages] = {}
        self._loaded_targets: dict[str, dict] = {}  # what `targets` loaded, for `replay` list.target names (M2)
        self._ended_login: Any | None = None
        self._ended_gen: int | None = None

    def note_login_ended(self, client: Any | None = None, *, generation: int | None = None) -> None:
        if self._ended_login is not None:
            return
        if generation is not None and generation != self.d.app._login_gen:
            return
        if client is None:
            if self.d.screen() is None:
                return
            client = self.d.app.client
            generation = self.d.app._login_gen
        self._ended_login = client
        self._ended_gen = self.d.app._login_gen if generation is None else generation

    def clear_ended_login(self) -> None:
        self._ended_login = None
        self._ended_gen = None

    async def run(self, cmd: dict[str, Any]) -> dict[str, Any]:
        op = cmd.get("op")
        if op not in OPS:
            raise DriveError("bad_request", f"op: expected one of {', '.join(OPS)}")
        content = op in ("read", "wait", "snapshot", "new", "attach", "switch")
        typed = op in ("type", "keys", "press", "click")
        lock = self.d.screen_lock
        was_locked = lock.check()
        locked_why = lock.lock_reason
        if was_locked and (content or typed):
            if not await lock.resume():
                raise DriveError("screen_locked", sent=False, **lock.fields())
            if typed:
                if op in ("press", "click"):
                    # press and click are UI-layer sends with no session attachment requirement:
                    # refuse screen_locked directly without a slot lookup (D65-R2 finding 2).
                    raise DriveError("screen_locked", locked_why + "; look again before sending",
                                     sent=False, locked=True)
                slot = self._slot(cmd)
                self._refuse(slot, "screen_locked", locked_why + "; look again before sending")
        if op in ("new", "attach") and self.d.screen() is not None:
            self._refresh_locks()
        result = await getattr(self, f"op_{op}")(cmd)
        if op == "replay" and "screen" in result and lock.check():
            # A replay step answers a recording's screen, and a seek's scan or a range read can outlast the lock moment:
            # met while it read, the screen is withheld until the re-check succeeds, as `read`'s is.
            if not await lock.resume():
                raise DriveError("screen_locked", sent=False, **lock.fields())
            return result
        if op in ("read", "snapshot", "new", "attach", "switch", "type", "keys") and lock.check():
            if op in ("new", "attach") and result.get("session"):
                for key in ("screen", "look", "look_kind", "no_look_yet"):
                    result.pop(key, None)
                return {**result, **lock.fields()}
            if not await lock.resume():
                raise DriveError("screen_locked", sent=bool(result.get("sent")), **lock.fields())
            result.pop("locked", None)
            result.pop("why", None)
            if op not in ("snapshot", "new", "attach"):
                slot = self._slot(cmd)
                with slot.canvas.backend.lock():
                    result.update(self.screen_answer(slot, nested=op != "read"))
        return result

    def _refresh_locks(self) -> None:
        app = self.d.app
        generation = app._login_gen
        client = app.client
        def failed(exc: Any) -> None:
            if generation == app._login_gen and client is app.client and isinstance(exc, ApiError) and exc.status == 401:
                app.notify_api_error(exc, client=client)
        def done(me: Any) -> None:
            if generation == app._login_gen and client is app.client:
                if me.get("locks") is None:
                    app.screen_lock.clear()
                else:
                    app.screen_lock.apply(me["locks"])
        app.call_api(client.me, on_done=done, on_error=failed)

    # -- helpers --

    def _screen(self) -> TerminalScreen:
        screen = self.d.screen()
        if screen is None:
            raise DriveError("not_logged_in", "log in first: the login command, or --user and --password-file")
        return screen

    def _slot(self, cmd: dict[str, Any], *, attached: bool = True) -> SessionSlot:
        """The session a command is addressed to: `session`, else the one in front."""
        screen = self._screen()
        sid = _field(cmd, "session", str, required=False)
        if sid is None:
            if screen.front is None:
                raise DriveError("not_attached", "no session is attached: attach first")
            slot = screen.front
        else:
            slot = screen.slot_for(sid)
            if slot is None:
                known = sid in screen.fleet.records if screen.fleet is not None else False
                raise DriveError("not_attached" if known else "no_such_session",
                                 "attach first" if known else "not a session you may see", session=sid)
        if attached and (slot.pump is None or slot.pump.state.client_id is None):
            raise DriveError("not_attached", "the session is still attaching", session=slot.session_id)
        return slot

    def _to_front(self, slot: SessionSlot) -> Fronted:
        """An action on another session brings it to the front first, as a click on its chip would (D49)."""
        screen = self._screen()
        before = screen.front
        if self.d.cfg["drive.switch_on_action"] and slot is not before:
            screen.show_front(slot)
            return Fronted(before.session_id if before is not None else None)
        return Fronted()

    # -- replay (the replay design, revision 2, §5): the replay view's own steps, run headless --

    async def op_replay(self, cmd: dict[str, Any]) -> dict[str, Any]:
        """`step`: `list` is the Recordings tab's load, `frames` plays one range to its end with no pacing, `seek` is Go
        to…. A first `frames` or `seek` on a recording opens the view on it. drive never paces. Nothing is sent on any
        session."""
        if self.d.app.screen_lock.locked or self.d.screen_lock.check():
            raise DriveError("not_available", "the screen is locked")
        screen = self._screen()
        step = _field(cmd, "step", str)
        if step not in ("list", "frames", "seek"):
            raise DriveError("bad_request", "step: expected list, frames or seek")
        if step == "list":
            return await self._replay_list(cmd, screen)
        recording_id = _field(cmd, "recording", str)
        # The step is checked before the recording it names opens: a refused step leaves the open one as it stood.
        args = self._replay_frames_args(cmd) if step == "frames" else self._replay_seek_args(cmd)
        view = screen.replay_view
        player = await self._replay_open(screen, recording_id)
        if step == "frames":
            return await self._replay_frames(view, player, *args)
        return await self._replay_seek(view, player, *args)

    async def _replay_list(self, cmd: dict[str, Any], screen: TerminalScreen) -> dict[str, Any]:
        limit = _field(cmd, "limit", int, required=False)
        limit = self.d.cfg["replay.list_limit"] if limit is None else limit
        if not 1 <= limit <= 500:
            raise DriveError("bad_request", "limit: expected 1 to 500")
        fields = {name: _field(cmd, name, str, required=False)
                  for name in ("target", "owner", "session_type", "from", "to", "cursor")}
        target = fields["target"]
        if target is not None:
            try:
                target = REC.resolve_target(target, {**screen.targets.records, **self._loaded_targets})
            except REC.AmbiguousTarget as exc:
                raise DriveError("ambiguous_target", f"several targets are named {exc.name}; send target with one of "
                                 "these ids; nothing was sent", ids=exc.ids, sent=False) from None
        call = functools.partial(self.d.app.client.list_recordings, target=target, owner=fields["owner"],
                                 session_type=fields["session_type"], start=fields["from"], end=fields["to"],
                                 limit=limit, cursor=fields["cursor"])
        try:
            page = await asyncio.to_thread(call)
        except ApiError as exc:
            raise self._replay_api_error(exc) from None
        except (HttpError, OSError) as exc:
            raise DriveError("request_failed", str(exc)) from None
        out: dict[str, Any] = {"recordings": [
            {"recording": r.get("id"), "target": r.get("target_id"), "owner": r.get("owner"),
             "type": r.get("session_type"), "start": r.get("start"), "end": r.get("end"),
             "end_state": r.get("end_state"), "end_reason": r.get("end_reason"),
             "accounting": r.get("accounting_state"), "seek": r.get("proven_initial_size")}
            for r in page.get("recordings") or ()]}
        if page.get("next_cursor"):
            out["next_cursor"] = page["next_cursor"]
        return out

    async def _replay_open(self, screen: TerminalScreen, recording_id: str) -> Any:
        view = screen.replay_view
        if view is not None and view.is_open and view.record is not None and str(view.record.get("id")) == recording_id:
            if view.player.playing:
                view.player.pause()  # drive never paces (§5): a recording the view was playing stops before drive steps it
            return view.player
        try:
            record = await asyncio.to_thread(self.d.app.client.recording, recording_id)
        except ApiError as exc:
            raise self._replay_api_error(exc) from None
        except (HttpError, OSError) as exc:
            raise DriveError("request_failed", str(exc)) from None
        # drive never paces, so the view opens paused; an agent's call is its choice to play another session type
        screen.open_replay(record, origin=None, play=False, confirmed=True)
        if view is None or view.player is None:
            raise DriveError("not_available", "the replay view could not open")
        return view.player

    def _replay_screen(self, view: Any) -> dict[str, Any]:
        """The replay grid at its full size, as `read screen` gives a session's (D50), capped at
        `drive.reply_max_lines`."""
        backend = view.canvas.backend
        cap = self.d.cfg["drive.reply_max_lines"]
        with backend.lock():
            backend.sync_render_state()
            lines = trimmed(screen_lines(backend))
            cursor = backend.live_cursor()
            block = {"lines": lines[:cap], "cursor": [cursor.y, cursor.x], "cols": backend.cols, "rows": backend.rows,
                     "alt": alt_screen(backend)}
        return {"screen": block, "truncated": len(lines) > cap}

    @staticmethod
    def _replay_size(player: Any) -> dict[str, Any]:
        return {"size": f"{player.size[0]}x{player.size[1]}", "size_known": player.size_known}

    def _replay_permanent(self, player: Any) -> DriveError:
        notice = player.failure
        why = (f"this recording has a frame this TUI cannot show at frame {notice.index} (code {notice.frame_code}); "
               if notice.frame_code is not None else
               f"this recording has a size marker this TUI cannot read at frame {notice.index}; ")
        error = DriveError("answer_failed", why + "nothing more is sent for this recording in this open", permanent=True,
                           index=notice.index, sent=False)
        if notice.frame_code is not None:
            error.extra["code"] = notice.frame_code  # the answer's field; `DriveError`'s own `code` is the error
        return error

    def _replay_failed(self, player: Any, notice: Any, sent_range: tuple[int, int] | None) -> DriveError:
        """A refusal as drive answers it (§5's errors): TSB's own code, `answer_failed` for an answer that was not
        whole, `permanent` for one that is so for good."""
        if notice.permanent:
            extra: dict[str, Any] = {"permanent": True, "index": notice.index}
            if sent_range is not None:
                extra.update(from_index=sent_range[0], to_index=sent_range[1])
            error = DriveError("answer_failed", notice.text + "; nothing more is sent for this recording in this open",
                               **extra)
            if notice.frame_code is not None:
                error.extra["code"] = notice.frame_code
            return error
        if notice.error == "answer_failed":
            extra = {} if sent_range is None else {"from_index": sent_range[0], "to_index": sent_range[1]}
            return DriveError("answer_failed", notice.text + "; the next frames asks for the same range", **extra)
        return self._replay_notice_error(notice)

    @staticmethod
    def _replay_notice_error(notice: Any) -> DriveError:
        code, why = notice.error, notice.text
        if code == "recording_not_found":
            return DriveError("recording_not_found", why)
        if code == "rate_limited":
            return DriveError("rate_limited", why)
        if code == "recordings_index_unavailable":
            return DriveError("recordings_index_unavailable", why)
        if code == "seek_worker_unavailable":
            return DriveError("seek_worker_unavailable", why)
        if code == "invalid_request":
            return DriveError("invalid_request", why)
        if code == "size_beyond":
            return DriveError("not_available", why)
        error = DriveError("request_failed", why)
        error.extra.update({key: value for key, value in (("status", notice.status), ("code", notice.code))
                            if value is not None})
        return error

    def _replay_api_error(self, exc: ApiError) -> DriveError:
        from ..model.replay_player import notice_for

        if exc.status == 401:
            self.d.app.notify_api_error(exc)
            error = DriveError("request_failed", str(exc), status=401)
            error.extra["code"] = exc.code
            return error
        notice = notice_for(exc, op="record")
        return self._replay_notice_error(notice)

    def _replay_frames_args(self, cmd: dict[str, Any]) -> tuple[int, bool]:
        count = _field(cmd, "count", int, required=False)
        count = self.d.cfg["replay.range_frames"] if count is None else count
        if not 1 <= count <= 1000:
            raise DriveError("bad_request", "count: expected 1 to 1000")
        include = cmd.get("include_input", False)
        if not isinstance(include, bool):
            raise DriveError("bad_request", "include_input: expected bool")
        if include and "recording.input" not in self.d.app.permissions:
            raise DriveError("not_permitted", "typed input needs recording.input, which this login does not hold; "
                             "nothing was sent", sent=False)
        return count, include

    async def _replay_frames(self, view: Any, player: Any, count: int, include: bool) -> dict[str, Any]:
        if player.failure is not None:
            raise self._replay_permanent(player)
        player.set_input(include)  # each call states it; with it, each read that serves input is audited by TSB
        base = {"recording": player.recording_id, **self._replay_size(player)}
        if player.at_end:
            # The 22:39 ruling G3: no read after the end marker; nothing is sent.
            return {**base, "from_index": player.read_from, "to_index": player.read_from, "served": 0, "end":
                    player.record.get("end_state"), "sent": False, **self._replay_screen(view)}
        start = player.next_from
        try:
            applied = await player.read_range(count)
        except (ApiError, HttpError, OSError, RP.RangeFailed):
            notice = player.notice
            if notice is None:
                raise DriveError("request_failed", "the read failed and the app's login path took it") from None
            raise self._replay_failed(player, notice, (start, start + count)) from None
        answer = applied.answer
        out: dict[str, Any] = {**base}
        out.update(from_index=answer.from_index if answer else start, to_index=answer.to_index if answer else start,
                   served=len(answer.frames) if answer else 0, withheld=bool(answer and answer.withheld),
                   withheld_frames=answer.withheld_frames if answer else 0, empty=bool(answer and answer.empty),
                   end=player.record.get("end_state") if player.at_end else None, **self._replay_size(player))
        out["gaps"] = [self._replay_gap(frame) for frame in applied.gaps]
        out["markers"] = [self._replay_marker(frame) for frame in applied.markers]
        if applied.inputs:
            out["input"] = [{"index": f.index, "code": f.code, "text": RP.tape_text(f)} for f in applied.inputs]
        if player.notice is not None and player.notice.error == "size_beyond":
            raise self._replay_notice_error(player.notice)
        out.update(self._replay_screen(view))
        return out

    @staticmethod
    def _replay_gap(frame: Any) -> dict[str, Any]:
        gap = RP.parse_gap(frame.data)
        if gap is None:
            return {"index": frame.index, "lost_bytes": None, "from": None, "to": None}
        return {"index": frame.index, "lost_bytes": gap.lost, "from": RP.to_wire(gap.start), "to": RP.to_wire(gap.end)}

    @staticmethod
    def _replay_marker(frame: Any) -> dict[str, Any]:
        if frame.code == RP.SIZE:
            size = RP.parse_size(frame.data)
            return {"index": frame.index, "code": frame.code, "what": "size",
                    "size": None if size is None else f"{size[0]}x{size[1]}"}
        if frame.code == RP.BROKER:
            return {"index": frame.index, "code": frame.code, "what": "broker",
                    "choice": RP.parse_broker_choice(frame.data)}
        return {"index": frame.index, "code": frame.code, "what": "incomplete",
                "reason": RP.parse_incomplete_reason(frame.data)}

    def _replay_seek_args(self, cmd: dict[str, Any]) -> tuple[str, int]:
        index = cmd.get("index")
        time_value = cmd.get("time")
        if (index is None) == (time_value is None):
            raise DriveError("bad_request", "seek takes exactly one of index or time")
        if index is not None:
            if isinstance(index, bool) or not isinstance(index, int) or not RP.u64(index):
                raise DriveError("bad_request", "index: expected a frame index, 0 or more")
            kind, value = "index", index
        else:
            if not isinstance(time_value, str):
                raise DriveError("bad_request", "time: expected an RFC 3339 timestamp")
            try:
                value = RP.to_stamp_us(RP.parse_timestamp(time_value))
            except ValueError:
                raise DriveError("bad_request", "time: expected an RFC 3339 timestamp") from None
            kind = "time"
        return kind, value

    async def _replay_seek(self, view: Any, player: Any, kind: str, value: int) -> dict[str, Any]:
        if player.failure is not None:
            raise self._replay_permanent(player)
        await player.wait_idle()
        outcome = await player.seek(kind, value)
        if not outcome.ok:
            notice = outcome.notice or player.notice
            if notice is None:
                raise DriveError("request_failed", "the seek failed and the app's login path took it")
            raise self._replay_failed(player, notice, None)
        out: dict[str, Any] = {"recording": player.recording_id, "by": outcome.by}
        if outcome.by == "frames":
            out.update(seek_refused=player.seek_refused, asked=outcome.asked)
        out.update(index=player.position, **self._replay_size(player))
        out.update(self._replay_screen(view))
        out.pop("truncated", None)
        return out

    async def op_load_older(self, cmd: dict[str, Any]) -> dict[str, Any]:
        """The page of output before the oldest this drive client holds for the session, from the broker's pages
        (scroll-control): beside the scroll view, never through it, and nothing is sent on the session. A no-ground answer
        is followed with `TSB-Page-Next-Before-Seq` inside this one command (rule 14), until a page with a body or the end."""
        slot = self._slot(cmd)
        prefix = slot.pump.state.prefix
        if not has_scrollback(prefix):
            raise DriveError("not_available", "this session keeps no scrollback at the broker, so there is nothing "
                             "older to load", session=slot.session_id)
        older = self._older.get(slot.session_id)
        if older is None or older.prefix is not prefix:
            older = self._older[slot.session_id] = OlderPages(prefix, before_seq=int(prefix.get("through_seq") or 0) + 1)
        client, session_id = self.d.app.client, slot.session_id

        async def fetch(before_seq: int):
            return await asyncio.to_thread(client.output_page, session_id, before_seq)

        try:
            result = await older.load(fetch)
        except (ApiError, HttpError, OSError) as exc:
            raise DriveError("request_failed", str(exc)) from None
        if result.stalled:
            raise DriveError("request_failed", result.stalled)
        page = result.page
        if page is None:
            return {"first_seq": None, "last_seq": None, "bytes": 0, "more": False, "gap": False, "lines": [],
                    "truncated": False}
        backend, cap = slot.canvas.backend, self.d.cfg["drive.reply_max_lines"]
        plain = VTBackend(backend.lib, backend.cols, backend.rows, scrollback_bytes=None)  # no byte limit
        try:
            with plain.muted():
                plain.feed(page.data)
            lines = trimmed(plain.grid_lines())
        finally:
            plain.close()
        return {"first_seq": page.first_seq, "last_seq": page.last_seq, "bytes": len(page.data), "more": result.more,
                "gap": page.gap, "lines": lines[:cap], "truncated": len(lines) > cap}

    @staticmethod
    def _holder_user(state: AttachmentState) -> str | None:
        return None if state.holder is None else state.holder.get("user")

    # -- login, sessions, attach, switch --

    async def op_login(self, cmd: dict[str, Any]) -> dict[str, Any]:
        if "password" in cmd:
            raise DriveError("bad_request", "a password is never given in a command: use password_file")
        user = _field(cmd, "user", str)
        path = _field(cmd, "password_file", str)
        if path == "-":
            raise DriveError("bad_request", "password_file: - is for the command line; stdin carries commands here")
        if self.d.screen() is not None and not self.d.screen_lock.check():
            raise DriveError("bad_request", f"already logged in as {self.d.app.username}; one driver is one login")
        password = await asyncio.to_thread(read_password_file, path)
        if self.d.screen() is not None and self.d.screen_lock.check():
            await self.d.app.sign_out()
            await self.d.wait_for_login_screen()
            self.d.screen_lock.reset()
        if self.d.screen() is not None:
            del password
            raise DriveError("bad_request", f"already logged in as {self.d.app.username}; one driver is one login")
        try:
            return {"principal": await self.d.log_in(user, password, password_path=path)}
        finally:
            del password

    async def op_login_status(self, cmd: dict[str, Any]) -> dict[str, Any]:
        app = self.d.app
        is_active = self.d.screen() is not None
        generation = app._login_gen
        client = app.client if is_active else self._ended_login
        if client is None:
            raise DriveError("not_logged_in", "log in first: the login command, or --user and --password-file")
        try:
            await asyncio.to_thread(client.me)
            if generation != app._login_gen:
                raise DriveError("not_logged_in", "log in first: the login command, or --user and --password-file")
            return {"status": 200}
        except ApiError as exc:
            if generation != app._login_gen:
                raise DriveError("not_logged_in", "log in first: the login command, or --user and --password-file")
            if (exc.status == 401
                    and is_active
                    and generation == app._login_gen):
                self.note_login_ended(client, generation=generation)
                app.notify_api_error(exc, client=client, generation=generation)
            return {"status": exc.status}
        except (HttpError, OSError) as exc:
            if generation != app._login_gen:
                raise DriveError("not_logged_in", "log in first: the login command, or --user and --password-file")
            raise DriveError("request_failed", str(exc)) from None

    async def op_sessions(self, cmd: dict[str, Any]) -> dict[str, Any]:
        screen = self._screen()
        live = cmd.get("live", False)
        own = cmd.get("own", False)
        if not isinstance(live, bool):
            raise DriveError("bad_request", "live: expected true or false")
        if not isinstance(own, bool):
            raise DriveError("bad_request", "own: expected true or false")
        await self.d.refresh_fleet()
        now = self.d.app.wall_clock()
        rows = []
        for record in screen.listed_sessions():
            state = record.get("state")
            if live and state in ("killed", "terminated"):
                continue
            if own and record.get("owner") != self.d.app.username:
                continue
            row: dict[str, Any] = {
                "session": record["id"], "target": record.get("target_id"), "state": state,
                "owner": record.get("owner"), "holder": (record.get("control_holder") or {}).get("user"),
                "rec": bool((record.get("recording") or {}).get("active"))}
            ends = parse_timestamp(record.get("ends_at"))
            if ends is not None and state not in ("killed", "terminated"):
                row["ends_in"] = format_duration(ends.timestamp() - now)
            rows.append(row)
        return {"sessions": rows}

    async def op_targets(self, cmd: dict[str, Any]) -> dict[str, Any]:
        """The rows the Targets tab shows for a query: one page of what `GET /targets` answers, every string through
        `as_text`. `more` is true when the broker has a next page this command does not fetch."""
        self._screen()
        text = _field(cmd, "query", str, required=False) or ""
        try:
            query = parse_query(text)
        except QueryError as exc:
            raise DriveError("bad_request", f"query: {exc}") from None
        call = functools.partial(self.d.app.client.list_targets, **query.filters(), limit=PAGE_LIMIT)
        try:
            page = await asyncio.to_thread(call)
        except (ApiError, HttpError, OSError) as exc:
            raise DriveError("request_failed", str(exc)) from None
        rows = [make_row(record) for record in page.get("targets") or ()]
        # The targets this client loaded: a `replay` `list.target` name resolves against them (the replay design, M2).
        self._loaded_targets.update({str(record.get("id")): record for record in page.get("targets") or ()
                                     if isinstance(record, dict)})
        answer: dict[str, Any] = {"targets": [
            {"id": row.label, "type": row.type, "name": row.name, "group": row.group, "tags": list(row.tags),
             "discovered_by": row.discovered_by} for row in rows]}
        if page.get("next_cursor"):
            answer["more"] = True
        return answer

    async def _target_form(self, definition: dict, *, editing: bool, stored: dict | None = None,
                           record: dict | None = None, confirm: bool = False) -> dict[str, Any]:
        """Fill the target form with `definition` and save it. An edit's form opens on the `stored` definition and the
        `record` read after it, as a person's editor does, so `vendor` and `prompt_pattern` are sent only when the
        command changed them. `confirm` is the person's Save anyway: a pattern the TUI cannot build is sent as given."""
        from ..screens.target_form import PatternWarning, TargetFormScreen

        screen = self._screen()
        client, generation = self.d.app.client, self.d.app._login_gen
        form = TargetFormScreen(stored if editing else None, record=record)
        # A refused drive write leaves its form visible, just like a person's Save. Replace that
        # form on the next explicit write rather than stacking another over it.
        if isinstance(self.d.app.screen, TargetFormScreen):
            self.d.app.pop_screen()
        await self.d.app.push_screen(form, screen.target_saved)
        # A create's kind is the command's, as the contract reads a create's body: `share` makes it own.
        form.set_own("share" in definition)
        await form.ready()  # the vendor choices are the core's catalogue, read before the vendor is set
        if client is not self.d.app.client or generation != self.d.app._login_gen:
            raise DriveError("not_logged_in", "the login changed")  # Login took the form away during the wait
        if form not in self.d.app.screen_stack:
            raise DriveError("not_available", "the target form was closed; nothing was sent")  # a person's Cancel
        try:
            form.fill(definition)
        except ValueError as exc:
            raise DriveError("bad_request", str(exc)) from None
        if confirm:
            form.confirm_pattern()
        if self.d.app.screen_lock.locked or self.d.screen_lock.check():
            raise DriveError("not_available", "the screen is locked")
        try:
            record = await form.save()
        except ApiError as exc:
            if exc.status == 401:  # the login ended, not the write: the form's save already went back to Login
                raise DriveError("not_logged_in", "log in first: the login command, or --user and --password-file") from None
            raise DriveError(exc.code, exc.message) from None
        except PatternWarning as exc:
            raise DriveError("bad_request", f"prompt_pattern: the TUI cannot build this pattern: {exc.error}; "
                                            "send confirm: true to save it as given") from None
        except ValueError as exc:
            raise DriveError("bad_request", str(exc)) from None
        except (HttpError, OSError) as exc:
            raise DriveError("request_failed", str(exc)) from None
        return {"target": record}

    @staticmethod
    def _target_fields(cmd: dict, *, editing: bool) -> dict:
        from ..screens.target_form import FIELDS, OPTIONAL_FIELDS

        fields = {}
        for key in FIELDS:
            if editing and key == "id":
                continue  # drive's correlation id is never an edit of the target id
            if key not in cmd:
                # A create's id is optional: without one the core generates it, as the form's blank Id does.
                if not editing and key in ("type", "host"):
                    raise DriveError("bad_request", f"{key}: required")
                continue
            value = cmd[key]
            if editing and value is None and key in OPTIONAL_FIELDS:
                fields[key] = None
                continue
            kind = list if key == "tags" else int if key == "port" else str
            if isinstance(value, bool) or not isinstance(value, kind):
                raise DriveError("bad_request", f"{key}: expected {kind.__name__}")
            if key == "tags" and any(not isinstance(tag, str) or not tag.strip() or "," in tag for tag in value):
                raise DriveError("bad_request", "tags: expected nonempty strings without commas")
            if key == "type" and value not in ("ssh", "telnet"):
                raise DriveError("bad_request", "type: expected ssh or telnet")
            fields[key] = value
        if "share" in cmd:
            # An own target's share list: the names beside the caller, who is always on it. It cannot be cleared.
            # On a create it makes the target own, whose id the core generates: an id beside it is refused.
            value = cmd["share"]
            if not isinstance(value, list) or any(
                    not isinstance(name, str) or not name.strip() or "," in name for name in value):
                raise DriveError("bad_request", "share: expected a list of usernames, each nonempty and without commas")
            if not editing and "id" in fields:
                raise DriveError("bad_request", "id: an own target's id is generated; send no id with share")
            fields["share"] = value
        if "vendor" in cmd:
            # A vendor ID from the core's catalogue; `null` clears it (on a create: no vendor).
            value = cmd["vendor"]
            if value is not None and (not isinstance(value, str) or not value):
                raise DriveError("bad_request", "vendor: expected a vendor ID, or null for no vendor")
            fields["vendor"] = value
        if "prompt_pattern" in cmd:
            # The own pattern: a string, `""` for no detection. Absent follows (a create) or keeps it (an edit); the
            # contract has no `null` pattern.
            value = cmd["prompt_pattern"]
            if not isinstance(value, str):
                raise DriveError("bad_request", 'prompt_pattern: expected a string ("" for no detection), never null')
            fields["prompt_pattern"] = value
        return fields

    async def _account(self, cmd: dict[str, Any], operation: str) -> dict[str, Any]:
        from ..screens.accounts import account_request

        if self.d.app.screen_lock.locked or self.d.screen_lock.check():
            raise DriveError("not_available", "the screen is locked")
        self._screen()
        if operation != "list" and cmd.get("confirm") is not True:
            raise DriveError("bad_request", "send confirm: true to confirm the account change")
        if any(key in cmd for key in ("password", "current_password", "new_password")):
            raise DriveError("bad_request", "a password is never given in a command: use password files")
        generation = self.d.app._login_gen
        client = self.d.app.client
        username = _field(cmd, "username", str) if operation not in ("list", "own") else ""
        password = current = ""
        try:
            if operation not in ("list", "disable"):
                field_name = "new_password_file" if operation == "own" else "password_file"
                path = _field(cmd, field_name, str)
                password = await asyncio.to_thread(read_password_file, path, field=field_name)
            if operation == "own":
                current = await asyncio.to_thread(read_password_file, _field(cmd, "current_password_file", str), field="current_password_file")
            if self.d.screen_lock.check():
                raise DriveError("not_available", "the screen is locked")
            if generation != self.d.app._login_gen or client is not self.d.app.client:
                raise DriveError("not_logged_in", "the login changed")
            self._screen()
            result = await account_request(self.d.app, operation, username, password, current)
        except ApiError as exc:
            raise DriveError(exc.code, exc.message) from None
        except ValueError as exc:
            if (operation in ("password", "own")
                    and (operation == "own" or username == self.d.app.username)
                    and str(exc) == "the login changed"):
                return {"account": {"username": self.d.app.username if operation == "own" else username}}
            raise DriveError("not_available", str(exc)) from None
        except (HttpError, OSError) as exc:
            raise DriveError("request_failed", str(exc)) from None
        finally:
            password = current = ""
        if operation == "list":
            return {"accounts": sorted(result, key=lambda a: a["username"])}
        if operation == "new":
            return result
        return {}

    async def op_account_list(self, cmd: dict[str, Any]) -> dict[str, Any]:
        return await self._account(cmd, "list")

    async def op_account_new(self, cmd: dict[str, Any]) -> dict[str, Any]:
        return await self._account(cmd, "new")

    async def op_account_disable(self, cmd: dict[str, Any]) -> dict[str, Any]:
        return await self._account(cmd, "disable")

    async def op_account_enable(self, cmd: dict[str, Any]) -> dict[str, Any]:
        return await self._account(cmd, "enable")

    async def op_account_password(self, cmd: dict[str, Any]) -> dict[str, Any]:
        return await self._account(cmd, "password")

    async def op_password_change(self, cmd: dict[str, Any]) -> dict[str, Any]:
        return await self._account(cmd, "own")

    async def op_target_new(self, cmd: dict[str, Any]) -> dict[str, Any]:
        if self.d.app.screen_lock.locked or self.d.screen_lock.check():
            raise DriveError("not_available", "the screen is locked")
        self._screen()
        return await self._target_form(self._target_fields(cmd, editing=False), editing=False,
                                       confirm=cmd.get("confirm") is True)

    async def op_target_edit(self, cmd: dict[str, Any]) -> dict[str, Any]:
        if self.d.app.screen_lock.locked or self.d.screen_lock.check():
            raise DriveError("not_available", "the screen is locked")
        self._screen()
        target = _field(cmd, "target", str)
        changes = self._target_fields(cmd, editing=True)
        # The reads belong to the login that sent the command: an answer that comes after it ended is dropped, so the
        # next login never sees, or writes, the previous login's target.
        app = self.d.app
        client, generation = app.client, app._login_gen

        def same_login() -> None:
            if client is not app.client or generation != app._login_gen:
                raise DriveError("not_logged_in", "the login changed")

        try:
            definition = await asyncio.to_thread(client.get_target_definition, target)
            # The record, for its effective pattern (shown, never sent).
            record = await asyncio.to_thread(client.get_target, target)
        except ApiError as exc:
            same_login()
            if exc.status == 401:
                app.notify_api_error(exc, client=client, generation=generation)  # the login ended: back to Login
                raise DriveError("not_logged_in", "log in first: the login command, or --user and --password-file") from None
            raise DriveError(exc.code, exc.message) from None
        except (HttpError, OSError) as exc:
            same_login()
            raise DriveError("request_failed", str(exc)) from None
        same_login()  # `_target_form` takes this same login: nothing below waits before it does
        if "share" in changes and "share" not in definition:
            # A shared target's editor never sends `share` (no move between shared and own).
            raise DriveError("bad_request", "share: this target is shared and has no share list")
        stored = dict(definition)
        for key, value in changes.items():
            if value is None:
                definition.pop(key, None)
            else:
                definition[key] = value
        if definition["type"] == "telnet":
            definition.pop("user", None)
        return await self._target_form(definition, editing=True, stored=stored,
                                       record=record,
                                       confirm=cmd.get("confirm") is True)

    async def op_target_delete(self, cmd: dict[str, Any]) -> dict[str, Any]:
        if self.d.app.screen_lock.locked or self.d.screen_lock.check():
            raise DriveError("not_available", "the screen is locked")
        screen = self._screen()
        if cmd.get("confirm") is not True:
            raise DriveError("bad_request", "deletion cannot be undone; send confirm: true; open sessions stay open")
        target = _field(cmd, "target", str)
        if self.d.app.screen_lock.locked or self.d.screen_lock.check():
            raise DriveError("not_available", "the screen is locked")
        try:
            await screen.delete_target(target)
        except ApiError as exc:
            raise DriveError(exc.code, exc.message) from None
        except (HttpError, OSError) as exc:
            raise DriveError("request_failed", str(exc)) from None
        return {"target": target}

    async def op_target_import(self, cmd: dict[str, Any]) -> dict[str, Any]:
        """Drive the import screen, one step at a time: `preview` opens it on a file and a declared format, `commit`
        and `abort` act on the preview it holds, `resume` continues an import by its ID. The preview token never
        leaves the TUI; a save on a locked vault answers the core's vault_locked and nothing more is sent."""
        from ..screens.target_import import (
            FORMAT_NAMES,
            UNLOCK_CLASSES,
            TargetImportScreen,
        )

        if self.d.app.screen_lock.locked or self.d.screen_lock.check():
            raise DriveError("not_available", "the screen is locked")
        self._screen()
        app = self.d.app
        step = _field(cmd, "step", str)
        if step not in ("preview", "commit", "abort", "resume"):
            raise DriveError("bad_request", "step: expected preview, commit, abort or resume")
        screen = app.screen if isinstance(app.screen, TargetImportScreen) else None
        if step in ("commit", "abort") and (screen is None or not screen.holds_preview):
            raise DriveError("bad_request", "no preview is open: send step preview first")
        if step in ("preview", "resume") and screen is not None and screen.holds_preview:
            raise DriveError("bad_request", "a preview is open: commit or abort it first")
        if step == "preview":
            path = _field(cmd, "path", str)
            fmt = _field(cmd, "format", str)
            if fmt not in FORMAT_NAMES:
                raise DriveError("bad_request", f"format: expected one of {', '.join(FORMAT_NAMES)}")
            share = cmd.get("share")
            if share is not None and (not isinstance(share, list) or any(
                    not isinstance(name, str) or not name.strip() or "," in name for name in share)):
                raise DriveError("bad_request", "share: expected a list of usernames, each nonempty and without commas")
            if screen is not None:
                await app.pop_screen()
            screen = TargetImportScreen()
            await app.push_screen(screen)
            try:
                screen.fill(path, fmt, share)
            except ValueError as exc:
                raise DriveError("bad_request", str(exc)) from None
            answer = await screen.preview()
            if answer.value is None:
                raise self._import_refused(answer)
            return {"preview": answer.value}
        if step == "abort":
            answer = await screen.abort()
        elif step == "resume":
            import_id = _field(cmd, "import_id", str)
            if screen is None:
                screen = TargetImportScreen()
                await app.push_screen(screen)
            answer = await screen.resume(import_id)
        else:
            choice = _field(cmd, "choice", str, required=False)
            destination = _field(cmd, "destination", str, required=False)
            unlock_class = _field(cmd, "class", str, required=False)
            if not screen.lists_credentials:
                if choice is not None or destination is not None or unlock_class is not None:
                    raise DriveError("bad_request", "this preview lists no credentials: send no choice")
            elif choice not in ("save", "discard"):
                raise DriveError("bad_request", "choice: this preview lists credentials: send save or discard")
            if destination not in (None, "personal", "org") or (destination is not None and choice != "save"):
                raise DriveError("bad_request", "destination: personal or org, with choice save")
            if destination == "org":
                if unlock_class not in UNLOCK_CLASSES:
                    raise DriveError("bad_request", f"class: expected one of {', '.join(UNLOCK_CLASSES)}")
                if not screen.offers_org:
                    raise DriveError("bad_request", "destination org needs vault.admin")
            elif unlock_class is not None:
                raise DriveError("bad_request", "class goes with destination org")
            answer = await screen.commit(choice, "org" if destination == "org" else None, unlock_class, unlock=False)
        if answer.value is None:
            raise self._import_refused(answer)
        return {"result": answer.value}

    @staticmethod
    def _import_refused(answer: Any) -> DriveError:
        """A refused import step: a local refusal is bad_request; the core's answer keeps its code and words, and its
        progress as `import_progress` when it carries one."""
        if answer.local:
            return DriveError("bad_request", answer.message)
        extra = {"import_progress": answer.progress} if answer.progress is not None else {}
        return DriveError(answer.code or "request_failed", answer.message, **extra)

    async def _supplied_login(self, cmd: dict[str, Any]) -> dict[str, Any] | None:
        """The `login` of a `new` that supplies one (login-at-connect, rulings A11 and 15:36 (6)), or None for a `new`
        that does not. The password has two doors, `password_from: "stdin"` (the next stdin line, raw) and
        `password_file` (a path, `/dev/fd/N` among them); `password` in the command is refused. Where the command asks
        for the next stdin line, that line is taken before anything else about the command is judged, so a refusal
        leaves the stream in step and the password is never read as a command (nor written to the transcript). It is
        never kept: the returned value is the call's argument and nothing here holds it."""
        source = cmd.get("password_from")
        from_stdin = None
        if source == "stdin" and not self.d.script:
            from_stdin = await self.d.take_stdin_line()
        if "password" in cmd:
            raise DriveError("bad_request",
                             "a password is never given in a command: use password_from or password_file")
        if source is not None and source != "stdin":
            raise DriveError("bad_request", 'password_from: expected "stdin"')
        if source == "stdin" and self.d.script:
            raise DriveError("bad_request", "password_from: stdin is refused in --script mode: the script would hold "
                                            "the password and stdin carries no commands to take it from")
        user = _field(cmd, "login_user", str, required=False)
        path = _field(cmd, "password_file", str, required=False)
        acknowledged = cmd.get("recording_acknowledged")
        if acknowledged is not None and not isinstance(acknowledged, bool):
            raise DriveError("bad_request", "recording_acknowledged: expected bool")
        if user is None and path is None and source is None:
            if acknowledged is not None:
                raise DriveError("bad_request", "recording_acknowledged: it goes with a login (login_user)")
            return None
        if source is not None and path is not None:
            raise DriveError("bad_request", "give one password source, password_from or password_file, not both")
        if not user:
            raise DriveError("bad_request", "login_user: required, and not empty, with a password source")
        if source is None and path is None:
            raise DriveError("bad_request", "login_user needs a password source: password_from or password_file")
        if source == "stdin":
            if from_stdin is None:
                raise DriveError("bad_request", "password_from: stdin ended before the password line")
            password = from_stdin.rstrip("\n").rstrip("\r")
            if not password:
                raise DriveError("bad_request", "password_from: the password line is empty")
        else:
            password = await asyncio.to_thread(read_password_file, path)  # type: ignore[arg-type]
        login: dict[str, Any] = {"user": user, "auth": {"kind": "password", "password": password}}
        if acknowledged:
            login["recording_acknowledged"] = True
        return login

    async def op_new(self, cmd: dict[str, Any]) -> dict[str, Any]:
        """New session on a target, as the dialog's Create does (`connection: new`, which is all a telnet target
        allows), then attached as `attach` does: the gate's text first, the gate passed, the answer `attach`'s. A
        refused create answers with the core's own code and message. With `login_user` and a password source the create
        carries that login for this one connection (`_supplied_login`); the core's refusal of it, the consent it asks
        for among them (`login_recording_not_acknowledged`), is passed on as it is, never answered for the agent."""
        from ..screens.attach_confirm import AttachConfirmScreen

        if cmd.get("login_mode") == "prompt":
            return await self._new_device_login(cmd)
        if "login_mode" in cmd:
            raise DriveError("bad_request", 'login_mode: expected "prompt"')
        login = await self._supplied_login(cmd)
        target = _field(cmd, "target", str)
        screen = self._screen()
        await self.d.workspace_ready(screen)
        size = create_size(self.d.app)
        call = functools.partial(self.d.app.client.create_session, target, "new", TERM, size[0], size[1],
                                 login=login)
        try:
            created = await asyncio.to_thread(call)
        except ApiError as exc:
            why = exc.message
            if exc.status in FRONT_STATUSES and exc.code is None:
                why = FRONT_ANSWER + ("whether a session was created is not known; send sessions to list "
                                      "your sessions before sending new again")
            raise DriveError(exc.code, why, target=target) from None
        except (HttpError, OSError) as exc:
            raise DriveError("request_failed", str(exc)) from None
        record = created["session"]
        sid = record["id"]
        recording = record.get("recording") or {}
        if recording.get("active"):
            self.d.emit_event({"ev": "gate", "session": sid, "recording": recording.get("warning_text")})
        hostkey = created.get("hostkey")
        screen.open_session(record, hostkey)
        if hostkey is not None:
            # A first-use host key is the operator's to check out of band (session-open step 22): the gate stays up
            # for a tick, and drive ticks nothing by itself.
            self._pending_hostkeys[sid] = hostkey
            raise DriveError("not_available", HOSTKEY_PENDING, session=sid,
                             fingerprint=as_text(hostkey.get("fingerprint")))
        try:
            await self.d.pass_gate(sid, AttachConfirmScreen)
            return await self._attached_answer(screen, sid)
        except DriveError as exc:
            # The screen preserves ticket ApiError / upgrade HandshakeError as text in slot.left.
            # Upgrade refusals precede TSB's attach protocol; TSB refuses with a WS close instead.
            if exc.code == "attach_failed" and any(
                exc.why.startswith(f"HTTP {status} :")
                or exc.why == f"could not attach: upgrade refused with HTTP {status}"
                for status in FRONT_STATUSES
            ):
                raise DriveError(
                    exc.code, FRONT_ANSWER + "the session was created and may be attached again or ended",
                    session=sid,
                ) from None
            raise

    async def _new_device_login(self, cmd: dict[str, Any]) -> dict[str, Any]:
        if any(k in cmd for k in ("password", "password_file", "password_from", "remember")):
            raise DriveError("bad_request", "prompt mode takes no password source or Remember")
        target = _field(cmd, "target", str)
        user = _field(cmd, "login_user", str)
        if not 1 <= len(user) <= 256:
            raise DriveError("bad_request", "login_user: expected 1 to 256 characters")
        acknowledged = cmd.get("recording_acknowledged", False)
        if not isinstance(acknowledged, bool):
            raise DriveError("bad_request", "recording_acknowledged: expected bool")
        screen = self._screen()
        await self.d.workspace_ready(screen)
        size = create_size(self.d.app)
        try:
            record = await asyncio.to_thread(self.d.app.client.get_target, target)
            if record.get("type") != "ssh":
                raise DriveError("bad_request", "device login requires an SSH target")
            call = functools.partial(self.d.app.client.create_device_login, target, user, TERM, *size,
                                     recording_acknowledged=acknowledged)
            pending = await asyncio.to_thread(call)
        except ApiError as exc:
            if exc.status in (422, 503):
                self.d.app.device_login_unavailable = self.d.app.client
            if exc.status == 401:
                self.d.app.notify_api_error(exc)
            raise DriveError(exc.code, exc.message, target=target) from None
        except (HttpError, OSError):
            raise DriveError("request_failed", "The device login could not be started.") from None
        # Mounting starts the socket on the next UI turn, after this command has answered with its id.
        pane = screen.open_device_login(target, TERM, size, user=user, pending=pending,
                                       emit=self.d.emit_event,
                                       connected_answer=functools.partial(self._attached_answer, screen))
        self._device_logins[pending["device_login_id"]] = pane
        return {"device_login": pending["device_login_id"]}

    def _device_login(self, cmd: dict[str, Any]) -> Any:
        self._screen()
        ident = _field(cmd, "device_login", str)
        pane = self._device_logins.get(ident)
        if pane is None or not pane._live():
            raise DriveError("bad_request", "no such device login in this TSB login")
        return pane

    async def op_login_hostkey(self, cmd: dict[str, Any]) -> dict[str, Any]:
        pane = self._device_login(cmd)
        accept = cmd.get("accept")
        if not isinstance(accept, bool):
            raise DriveError("bad_request", "accept: expected bool")
        if not pane.hostkey_pending:
            raise DriveError("not_available", "No host-key question is pending.")
        await pane.answer_hostkey(accept)
        return {}

    async def op_login_cancel(self, cmd: dict[str, Any]) -> dict[str, Any]:
        pane = self._device_login(cmd)
        if pane.connected:
            raise DriveError("not_available", "the login already connected; its session lives on")
        await pane.cancel()
        return {}

    async def op_login_answer(self, cmd: dict[str, Any]) -> dict[str, Any]:
        pane = self._device_login(cmd)
        prompt = pane.prompt
        if prompt is None or "prompt_id" not in prompt or pane.connected or pane.ended:
            raise DriveError("not_available", "No device question is pending.")
        count = 1 if prompt["method"] == "password" else len(prompt["prompts"])
        source = cmd.get("answers_from")
        answers = None
        if source == "stdin" and not self.d.script:
            answers = []
            for _ in range(count):
                line = await self.d.take_stdin_line()
                if line is None:
                    raise DriveError("bad_request", "stdin ended before every answer line")
                answers.append(answer_line(line))
        if "answers" in cmd:
            raise DriveError("bad_request", "answers never go in a command: use stdin or a pipe")
        if source is not None and source != "stdin":
            raise DriveError("bad_request", 'answers_from: expected "stdin"')
        if source == "stdin" and self.d.script:
            raise DriveError("bad_request", "answers_from: stdin is refused in --script mode")
        path = _field(cmd, "answers_file", str, required=False)
        if (source is None) == (path is None):
            raise DriveError("bad_request", "give one answer source: answers_from or answers_file")
        prompt_id = _field(cmd, "prompt_id", int)
        if answers is None:
            answers = await asyncio.to_thread(read_answer_pipe, path, count,
                                              self.d.app.cfg["drive.answer_timeout_ms"] / 1000)
        if any(len(s.encode("utf-8")) > 1024 for s in answers):
            raise DriveError("bad_request", "an answer exceeds 1024 bytes")
        try:
            await pane.send_answers(answers, prompt_id)
        finally:
            answers.clear()
        return {}

    async def op_attach(self, cmd: dict[str, Any]) -> dict[str, Any]:
        from ..screens.attach_confirm import AttachConfirmScreen

        sid = _field(cmd, "session", str)
        screen = self._screen()
        slot = screen.slot_for(sid)
        if slot is None:
            # The workspace must be mounted before its fleet is read: after a re-login the login's `switch_screen`
            # puts the TerminalScreen on the stack before its `on_mount` builds the fleet, so drive's next attach
            # can land here with `screen.fleet` None. The same readiness the login's own wait gives on a first
            # start applies after a re-login (drive/runner.py:workspace_ready).
            await self.d.workspace_ready(screen)
            record = screen.fleet.records.get(sid)
            if record is None:
                await self.d.refresh_fleet()
                record = screen.fleet.records.get(sid)
            if record is None:
                raise DriveError("no_such_session", "not a session you may see", session=sid)
            state = record.get("state")
            if state in ("killed", "terminated"):
                raise DriveError("ended", f"the session ended ({state})", session=sid)
            if not is_attachable(state):
                raise DriveError("not_available", f"the session is {state}: it cannot be attached", session=sid)
            recording = record.get("recording") or {}
            if recording.get("active"):
                # CR1: the recording text comes before the attach, whether or not the gate is shown this time.
                self.d.emit_event({"ev": "gate", "session": sid, "recording": recording.get("warning_text")})
            pending = self._pending_hostkeys.get(sid)
            if pending is not None and sid in self.d.app.gated_sessions:
                # The operator accepted this session's first-use gate, so it is not asked again (the ruling of
                # 2026-10-22): the fingerprint is dropped as soon as the gate is accepted and the session attached,
                # whichever path attached it, and a later detach and attach of the same session shows no gate.
                self._pending_hostkeys.pop(sid)
                pending = None
            if pending is not None:
                # The create saw this session's host key first: its gate is the one to use, and Attach stays greyed
                # until the operator ticks it — exactly as the TUI's own attach does.
                self._open_pending_hostkey(screen, record, pending)
                raise DriveError("not_available", HOSTKEY_PENDING, session=sid,
                                 fingerprint=as_text(pending.get("fingerprint")))
            screen.open_session(record)
            await self.d.pass_gate(sid, AttachConfirmScreen)
            slot = screen.slot_for(sid)
        else:
            self._pending_hostkeys.pop(sid, None)
            screen.show_front(slot)
        return await self._attached_answer(screen, sid)

    def _open_pending_hostkey(self, screen: TerminalScreen, record: dict, hostkey: dict) -> None:
        """Open the host-key gate for a session whose create saw the key first, unless it is already up."""
        from ..screens.attach_confirm import AttachConfirmScreen

        current = self.d.app.screen
        if isinstance(current, AttachConfirmScreen) and current.is_mounted and current.session_id == record["id"]:
            return
        screen.open_session(record, hostkey)

    async def _attached_answer(self, screen: TerminalScreen, sid: str) -> dict[str, Any]:
        """Wait for the session to be attached, bring it forward and say how it stands: `attach`'s answer."""
        slot = await self.d.attached(sid)
        if self.d.cfg["drive.send_gate"]:
            await self._read_prompt(slot)
        if slot.closed or slot.pump.state.closed or screen.slot_for(sid) is not slot:
            raise DriveError("attach_failed", slot.left or "the session could not be attached", session=sid)
        screen.show_front(slot)
        state = slot.pump.state
        you_may_type = state.may_control(state.client_id)
        return {"session": sid, "chip": screen.chip_number(sid), "front": screen.front is slot,
                "you": "type" if state.holds_keyboard else "view_only", "holder": self._holder_user(state),
                "you_may_type": you_may_type, "size": f"{state.size_cols}x{state.size_rows}"}

    async def op_switch(self, cmd: dict[str, Any]) -> dict[str, Any]:
        slot = self._slot(cmd, attached=False)
        self._screen().show_front(slot)
        return {"front": slot.session_id}

    # -- reads --

    async def op_read(self, cmd: dict[str, Any]) -> dict[str, Any]:
        what = cmd.get("what")
        if what not in READS:
            raise DriveError("bad_request", f"what: expected one of {', '.join(READS)}")
        join = cmd.get("join_wrapped", False)
        if not isinstance(join, bool):
            raise DriveError("bad_request", "join_wrapped: expected true or false")
        slot = self._slot(cmd)
        backend = slot.canvas.backend
        state = slot.pump.state
        cap = self.d.cfg["drive.reply_max_lines"]
        if what == "who":
            return self._who(state)
        if what == "reply":
            lines, cut = reply_lines(backend, cap, MARK_INPUT, join_wrapped=join)
            return {"lines": lines, "alt": alt_screen(backend), "truncated": cut}
        if what == "history":
            asked = cmd.get("lines")
            if asked is not None and (isinstance(asked, bool) or not isinstance(asked, int) or asked < 1):
                raise DriveError("bad_request", "lines: expected a positive number")
            lines = backend.grid_lines(join_wrapped=join)[-min(asked or cap, cap):]
            return {"lines": lines, "alt": alt_screen(backend)}
        with backend.lock():
            return self.screen_answer(slot, join_wrapped=join, nested=False)

    @staticmethod
    def _who(state: AttachmentState) -> dict[str, Any]:
        holder = state.holder
        return {"holder": None if holder is None else holder.get("user"),
                "holder_client": None if holder is None else holder.get("client_id"),
                "owner": state.owner, "you": state.client_id,
                "clients": [{"user": c.get("user"), "client_id": c.get("client_id"),
                             "may_control": bool(c.get("may_control"))} for c in state.clients],
                "you_may_type": state.may_control(state.client_id)}

    # -- input --

    def history(self, sid: str) -> SendHistory:
        return self.send_history.setdefault(sid, SendHistory())

    def note_closed(self, sid: str) -> None:
        self._prompts.pop(sid, None)

    def note_output(self, sid: str) -> None:
        # Called from the processor's output event, never from the socket reader or an attach dump.
        history = self.history(sid)
        history.last_output_at = self.d.app.idle_clock()
        if history.last_send_at is not None:
            history.output_since_send = True

    def _record_send(self, slot: SessionSlot) -> None:
        history = self.history(slot.session_id)
        history.count += 1
        history.last_send_at = self.d.app.idle_clock()
        history.output_since_send = False

    def look_kind(self, slot: SessionSlot) -> tuple[str | None, str | None]:
        history = self.history(slot.session_id)
        now = self.d.app.idle_clock()
        if slot.canvas.backend.modes().synchronized_output:
            return "unsettled", "output still arriving"
        if history.last_send_at is None:
            return "ordinary", None
        if not history.output_since_send:
            if (now - history.last_send_at) * 1000 >= self.d.cfg["drive.wait_timeout_ms"]:
                return "after_silence", None
            return None, "no output since your send"
        if history.last_output_at is None or (now - history.last_output_at) * 1000 < self.d.cfg["drive.settled_ms"]:
            return "unsettled", "output still arriving"
        return "ordinary", None

    def _prune_looks(self, now: float) -> None:
        screen = self._screen()
        for ident, seen in list(self._looks.items()):
            slot = screen.slot_for(seen.session)
            state = slot.pump.state if slot is not None and slot.pump is not None else None
            ended = (state is None or slot.closed or state.closed or seen.state is not state
                     or seen.attachment != state.attachment_generation)
            if ended:
                del self._looks[ident]
                continue
            spent = seen.sends != self.history(seen.session).count
            moved = (seen.keyboard != state.keyboard_moves
                     or seen.keyboard_items != state.received_keyboard_items
                     or seen.stale != state.stale_changes
                     or seen.stale_items != state.received_stale_items)
            behind = (seen.applied != state.received_output_bytes or seen.output != state.output_bytes_applied
                      or seen.size != state.size_changes or seen.size_items != state.received_size_items)
            young = (now - seen.at) * 1000 < self.d.cfg["drive.brake_look_max_ms"]
            if spent or moved or (behind and not young):
                del self._looks[ident]
        # Dict order is mint order; a session's oldest surviving looks leave first.
        counts: dict[str, int] = {}
        for ident, seen in reversed(list(self._looks.items())):
            counts[seen.session] = counts.get(seen.session, 0) + 1
            if counts[seen.session] > 64:
                del self._looks[ident]

    def screen_answer(self, slot: SessionSlot, *, refusal: bool = False, join_wrapped: bool = False,
                      nested: bool = True) -> dict[str, Any]:
        """Caller holds backend.lock: applied counts, then grid, cursor, modes and the look together."""
        if self.d.screen_lock.check():
            return self.d.screen_lock.fields()
        backend = slot.canvas.backend
        state = slot.pump.state
        applied = state.applied_output_bytes
        output = state.output_bytes_applied
        keyboard, size, stale = state.keyboard_moves, state.size_changes, state.stale_changes
        history = self.history(slot.session_id)
        backend.sync_render_state()
        lines = screen_lines(backend, join_wrapped=join_wrapped)
        cursor = backend.live_cursor()
        modes = backend.modes()
        now = self.d.app.idle_clock()
        last_output = history.last_output_at
        if last_output is None:
            last_output = state.last_output_at
        block = {"lines": lines, "cursor": [cursor.y, cursor.x], "cols": backend.cols, "rows": backend.rows,
                 "alt": modes.alternate_screen, "cursor_hidden": not cursor.visible,
                 "quiet_ms": max(0, int((now - last_output) * 1000)) if last_output is not None else 0,
                 "modes": {"cursor_keys_application": modes.cursor_keys_application,
                           "keypad_application": modes.keypad_application, "bracketed_paste": modes.bracketed_paste,
                           "mouse_tracking": modes.mouse_tracking, "focus_events": modes.focus_events,
                           "kitty_flags": modes.kitty_flags, "synchronized_output": modes.synchronized_output}}
        kind, why = self.look_kind(slot)
        out: dict[str, Any] = {"screen": block} if nested else block
        out["look"] = None
        if why is not None:
            out["no_look_yet"] = why
        if kind is not None:
            self._look_serial += 1
            ident = f"L{self._look_serial}"
            self._looks[ident] = Look(slot.session_id, state, state.attachment_generation, applied, output,
                                      keyboard, state.applied_keyboard_items, state.applied_stale_items,
                                      state.applied_size_items, size, stale, history.count, kind, now,
                                      modes.alternate_screen, not cursor.visible)
            self._prune_looks(now)
            if not refusal:
                self._last_look[slot.session_id] = ident
            out.update(look=ident, look_kind=kind)
        return out

    def _refuse(self, slot: SessionSlot, code: str, why: str, **extra: Any) -> None:
        if self.d.screen_lock.check():
            raise DriveError("screen_locked", self.d.screen_lock.why, sent=False, locked=True, **extra)
        screen = self.screen_answer(slot, refusal=True)
        if screen.get("locked"):
            raise DriveError("screen_locked", screen["why"], sent=False, locked=True, **extra)
        raise DriveError(code, why + "; nothing was sent", sent=False, **screen, **extra)

    async def _read_prompt(self, slot: SessionSlot) -> None:
        state = slot.pump.state
        check = PromptCheck(state, state.attachment_generation)
        self._prompts[slot.session_id] = check
        try:
            record = await asyncio.to_thread(self.d.app.client.get_target, slot.target)
        except (ApiError, HttpError, OSError, ValueError) as exc:
            if isinstance(exc, ApiError) and exc.status == 404:
                return
            check.why = f"target record could not be read: {exc}"
            check.retry = True
            return
        if not isinstance(record, dict):
            check.why = "target record could not be read: response is not an object"
            check.retry = True
            return
        if record.get("id") != slot.target:
            check.why = "target record could not be read: id is missing or does not match the slot target"
            check.retry = True
            return
        try:
            # The record's effective pattern, so a target that follows its vendor's template is checked
            # against it; one with neither an own pattern nor a template stays unchecked, as before, and so does an
            # empty one: no detection, even with a vendor (Storage §3.6).
            if record.get("effective_prompt_pattern", "") == "":
                return
            check.source = record["effective_prompt_pattern"]
            check.compiled = compile_pattern(check.source)
        except ParseError as exc:
            check.why = f"target prompt pattern cannot be parsed or built: {exc}"

    @staticmethod
    def _prompt_send(cmd: dict[str, Any], data: bytes, text: str | None, legacy: list[bytes]) -> bool:
        if data in (b"\x03", b"\x1e") or cmd.get("full_screen", False):
            return False
        return text.endswith("\r") if text is not None else bool(legacy and legacy[-1].endswith((b"\r", b"\n")))

    async def _prepare_prompt(self, slot: SessionSlot) -> None:
        check = self._prompts.get(slot.session_id)
        state = slot.pump.state
        if (check is None or check.state is not state or check.generation != state.attachment_generation
                or check.retry):
            await self._read_prompt(slot)

    def _void_look(self, ident: Any) -> bool:
        if not isinstance(ident, str) or not ident.startswith("L"):
            return False
        try:
            serial = int(ident[1:])
        except ValueError:
            return False
        return 0 < serial <= self.d.screen_lock.void_serial and ident == f"L{serial}"

    def _check_gate(self, slot: SessionSlot, cmd: dict[str, Any], data: bytes, *,
                    text: str | None, names: list[str] | None, legacy: list[bytes]) -> None:
        state = slot.pump.state
        backend = slot.canvas.backend
        brake = data in (b"\x03", b"\x1e")
        bare_enter = text == "\r" if text is not None else len(legacy) == 1 and legacy[0] == b"\r"
        ends_line = text.endswith("\r") if text is not None else False
        has_text = text is not None
        if text is not None:
            if "\n" in text or "\r" in text[:-1] or ("\t" in text and "\r" in text):
                self._refuse(slot, "multi_line", "one final CR only, with no tab in the same send")
            if not brake and any(ord(ch) < 32 and ch not in "\t\r" for ch in text):
                self._refuse(slot, "control_bytes", "control bytes must be sent as keys alone")
        else:
            ends, tabs, controls = [], [], []
            for name, payload in zip(names, legacy, strict=True):
                parsed = _parse(name)
                base = name.split("+")[-1]
                line_end = (base == "enter" or name.lower() in ("ctrl+m", "ctrl+j")
                            or payload.endswith((b"\r", b"\n")))
                tab = base == "tab" or payload == b"\t"
                is_text = parsed.utf8 is not None and not (parsed.mods & ~MODS_SHIFT)
                has_text |= is_text
                ends.append(line_end)
                tabs.append(tab)
                controls.append(not (line_end or tab or is_text))
            ends_line = bool(ends and ends[-1])
            if sum(ends) > 1 or any(ends[:-1]) or (any(tabs) and any(ends)):
                self._refuse(slot, "multi_line", "one final line-end key only, with no tab in the same send")
            if len(names) > 1 and any(controls):
                self._refuse(slot, "control_bytes", "a control key must go alone")
        if state.stale_state == "pending" or state.stale_prompt is not None:
            self._refuse(slot, "stale", "a stale choice is pending")
        ident = cmd.get("look")
        if ident == "last":
            ident = self._last_look.get(slot.session_id)
            if ident is None and self.d.screen_lock.locked:
                ident = self.d.screen_lock.void_last.get(slot.session_id)
        if self._void_look(ident):
            self._refuse(slot, "screen_locked", self.d.screen_lock.lock_reason or "the screen lock voided that look")
        seen = self._looks.get(ident)
        if seen is None:
            try:
                serial = int(ident[1:]) if isinstance(ident, str) and ident.startswith("L") else 0
            except ValueError:
                serial = 0
            if 0 < serial <= self._look_serial and ident == f"L{serial}":
                self._refuse(slot, "no_look", "that look is too old")
        if seen is None or seen.session != slot.session_id:
            self._refuse(slot, "no_look", "name a look that showed this session's screen")
        if seen.state is not state or seen.attachment != state.attachment_generation:
            self._refuse(slot, "no_look", "the session was reattached since that look")
        if seen.sends != self.history(slot.session_id).count:
            self._refuse(slot, "no_look", "that look was used up by a send")
        changed = []
        if state.received_output_bytes != seen.applied or state.output_bytes_applied != seen.output:
            changed.append("output")
        if (state.keyboard_moves != seen.keyboard
                or state.received_keyboard_items != seen.keyboard_items):
            changed.append("keyboard")
        if state.size_changes != seen.size or state.received_size_items != seen.size_items:
            changed.append("size")
        if state.stale_changes != seen.stale or state.received_stale_items != seen.stale_items:
            changed.append("stale")
        young_brake = brake and (self.d.app.idle_clock() - seen.at) * 1000 < self.d.cfg["drive.brake_look_max_ms"]
        if young_brake:
            changed = [cause for cause in changed if cause not in ("output", "size")]
            if (seen.alt, seen.cursor_hidden) != (backend.modes().alternate_screen, not backend.live_cursor().visible):
                changed.append("output")
        if changed:
            self._refuse(slot, "screen_changed", "the screen changed after your look", changed=changed)
        if seen.kind == "unsettled" and not brake:
            self._refuse(slot, "unsettled", "output still arriving: only a stop key may go")
        if seen.kind == "after_silence" and not (brake or bare_enter):
            self._refuse(slot, "silent", "nothing came back after your send: only a stop key or bare Enter may go")
        if has_text and not brake:
            taken = backend.modes().alternate_screen or not backend.live_cursor().visible
            if taken and not cmd.get("full_screen", False):
                self._refuse(slot, "full_screen", "a program has taken the screen; say full_screen: true")
            if not taken and cmd.get("full_screen", False):
                self._refuse(slot, "not_full_screen", "no program has taken the screen")
        if ends_line and not brake and not cmd.get("full_screen", False):
            check = self._prompts[slot.session_id]
            if check.why:
                self._refuse(slot, "prompt_unusable", check.why)
            if check.compiled is not None and not check.compiled.matches(self.d.probe(slot).cursor_row().rstrip(" ")):
                self._refuse(slot, "prompt_mismatch", f"cursor row does not match target prompt pattern {check.source!r}")
        if ends_line and not cmd.get("full_screen", False) and not state.shell_marks.at_prompt:
            self._refuse(slot, "not_at_prompt", "shell marks show the command has not returned to a prompt")

    async def _send(self, slot: SessionSlot, cmd: dict[str, Any], data: bytes, *, text: str | None = None,
                    names: list[str] | None = None, legacy: list[bytes] | None = None) -> dict[str, Any]:
        screen = self._screen()
        fronted = self._to_front(slot)
        if self.d.cfg["drive.send_gate"] and self._prompt_send(cmd, data, text, legacy or []):
            await self._prepare_prompt(slot)
        state = slot.pump.state
        if state.closed or slot.closed:
            raise DriveError("not_attached", "the session is closed; nothing was sent", sent=False)
        if screen.scroll_view_open and slot is screen.front:
            raise DriveError("not_available", "the scroll view is open in this TUI, and nothing reaches the session "
                             "while it is: press escape to close it; nothing was sent", sent=False)
        if not state.may_type and self.d.cfg["input.guard"]:
            raise DriveError("not_typist", "you do not hold the keyboard; nothing was sent",
                             holder=self._holder_user(state), sent=False)
        with slot.canvas.backend.lock():
            if self.d.cfg["drive.send_gate"]:
                self._check_gate(slot, cmd, data, text=text, names=names, legacy=legacy or [])
            history = self.history(slot.session_id)
            before = replace(history)
            shell_marks = state.shell_marks
            exit_serial = shell_marks.exit_serial
            if self.d.screen_lock.check():
                raise DriveError("screen_locked", self.d.screen_lock.why, sent=False, locked=True)
            self._record_send(slot)
        if not await screen.send_input(SOURCE_KEY, data, slot, drive_gate=_DRIVE_GATE):
            with slot.canvas.backend.lock():
                history.count = before.count
                history.last_send_at = before.last_send_at
                history.output_since_send = before.output_since_send
                history.last_output_at = before.last_output_at
            raise DriveError("not_attached", "the session is not ready for input; nothing was sent", sent=False)
        out = {"front": screen.front.session_id if screen.front else None, "queued": len(data), "sent": True}
        out.update(await self.d.wait_after_send(slot, self._send_timeout(cmd)))
        if (text is not None and out.get("settled") and state.shell_marks is shell_marks
                and shell_marks.exit_serial > exit_serial and shell_marks.exit_code is not None):
            out["exit_code"] = shell_marks.exit_code
        if fronted.switched_from is not None:
            out["switched_from"] = fronted.switched_from
        return out

    def _send_timeout(self, cmd: dict[str, Any]) -> int:
        if "look" in cmd and not isinstance(cmd["look"], str):
            raise DriveError("bad_request", "look: expected a look id or last")
        if "full_screen" in cmd and not isinstance(cmd["full_screen"], bool):
            raise DriveError("bad_request", "full_screen: expected true or false")
        try:
            return waits.timeout_for(cmd.get("timeout_ms"), default_ms=self.d.cfg["drive.wait_timeout_ms"],
                                     max_ms=self.d.cfg["drive.wait_timeout_max_ms"])
        except waits.BadWait as exc:
            raise DriveError("bad_request", str(exc)) from None

    async def op_type(self, cmd: dict[str, Any]) -> dict[str, Any]:
        text = _field(cmd, "text", str)
        if not text:
            raise DriveError("bad_request", "text: expected at least one character")
        self._send_timeout(cmd)
        return await self._send(self._slot(cmd), cmd, text.encode("utf-8"), text=text)

    async def op_keys(self, cmd: dict[str, Any]) -> dict[str, Any]:
        names = cmd.get("keys")
        if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
            raise DriveError("bad_request", "keys: expected a list of key names such as [\"ctrl+c\"]")
        self._send_timeout(cmd)
        slot = self._slot(cmd)
        backend = slot.canvas.backend
        plain = VTBackend(backend.lib, 1, 1, scrollback_bytes=0)
        try:
            with backend.lock():
                data, legacy = b"", []
                for name in names:
                    try:
                        data += encode_key(backend, name)
                        legacy.append(encode_key(plain, name))
                    except UnknownKey:
                        raise DriveError("unknown_key", f"{name!r} is not a key name drive knows; nothing was sent",
                                         key=name, sent=False) from None
        finally:
            plain.close()
        return await self._send(slot, cmd, data, names=names, legacy=legacy)

    # -- waits --

    async def op_wait(self, cmd: dict[str, Any]) -> dict[str, Any]:
        cfg = self.d.cfg
        try:
            until = waits.parse_until(cmd.get("until"), default_settled_ms=cfg["drive.settled_ms"])
            timeout_ms = waits.timeout_for(cmd.get("timeout_ms"), default_ms=cfg["drive.wait_timeout_ms"],
                                           max_ms=cfg["drive.wait_timeout_max_ms"])
        except waits.BadWait as exc:
            raise DriveError("bad_request", str(exc)) from None
        slot = self._slot(cmd)
        done, elapsed_ms = await self.d.run_wait(slot, until, timeout_ms)
        if done.ok:
            out: dict[str, Any] = {"elapsed_ms": elapsed_ms}
            if done.matched:
                out["matched"] = done.matched
            out.update(done.extra or {})
            return out
        raise DriveError(done.error or "timeout", done.why or "", elapsed_ms=elapsed_ms,
                         tail=self.d.probe(slot).tail(), **(done.extra or {}))

    # -- the keyboard --

    def _owner_clients(self, state: AttachmentState) -> list[dict[str, Any]]:
        return [c for c in state.clients if c.get("user") == state.owner and c.get("client_id") != state.client_id]

    async def _hand_to(self, slot: SessionSlot, client_id: str) -> dict[str, Any]:
        """`handoff` through the pump, after the action table has allowed it, and the answer once the core has said:
        the `token` frame that moved it, or `request_refused`."""
        screen = self._screen()
        state = slot.pump.state
        if not state.may_type:
            raise DriveError("not_typist", "only the keyboard holder or the owner can hand it over")
        why = A.blocked("hand", A.Facts(state, selected=client_id, open_sessions=len(screen.slots)))
        if why is not None:
            raise DriveError("not_available", why)
        return await self.d.hand_off(slot, client_id)

    async def op_take(self, cmd: dict[str, Any]) -> dict[str, Any]:
        slot = self._slot(cmd)
        self._to_front(slot)
        why = A.blocked("take_back", A.Facts(slot.pump.state, open_sessions=len(self._screen().slots)))
        if why is not None:
            raise DriveError("not_available", why)
        return await self.d.hand_off(slot, slot.pump.state.client_id)

    async def op_hand_back(self, cmd: dict[str, Any]) -> dict[str, Any]:
        slot = self._slot(cmd)
        state = slot.pump.state
        self._to_front(slot)
        if not state.may_type:
            raise DriveError("not_typist", "only the keyboard holder or the owner can hand it over")
        owners = self._owner_clients(state)
        to = _field(cmd, "to", str, required=False)
        if to is not None:
            owners = [c for c in owners if to in (c.get("client_id"), c.get("user"))]
        if not owners:
            who = state.owner
            if to is not None:
                raise DriveError("bad_request", f"to: {to!r} is none of {who}'s clients attached here")
            raise DriveError(
                "owner_not_attached", f"{who} has no client here, and only an owner may put the keyboard aside",
                options=["detach: the keyboard passes to another client that may type, or to escrow",
                         f"keep: stay the holder; {who} takes it back by typing"])
        if len(owners) > 1:
            raise DriveError("choose_client", f"{state.owner} has several clients here; name one in to",
                             clients=[c.get("client_id") for c in owners])
        return await self._hand_to(slot, owners[0]["client_id"])

    async def op_hand(self, cmd: dict[str, Any]) -> dict[str, Any]:
        slot = self._slot(cmd)
        state = slot.pump.state
        to = _field(cmd, "to", str)
        self._to_front(slot)
        matches = [c for c in state.clients if c.get("client_id") != state.client_id
                   and to in (c.get("client_id"), c.get("user"))]
        if not matches:
            raise DriveError("no_such_client", f"{to!r} is no other client attached here")
        if len(matches) > 1:
            raise DriveError("choose_client", f"{to} has several clients here; name one by client id",
                             clients=[c.get("client_id") for c in matches])
        return await self._hand_to(slot, matches[0]["client_id"])

    async def op_ask_to_type(self, cmd: dict[str, Any]) -> dict[str, Any]:
        raise DriveError("not_available", ASK_TO_TYPE_WHY)

    async def op_answer(self, cmd: dict[str, Any]) -> dict[str, Any]:
        choice = cmd.get("choice")
        if isinstance(choice, bool) or not isinstance(choice, int) or not 1 <= choice <= 4:
            raise DriveError("bad_request", "choice: expected a number from 1 to 4")
        slot = self._slot(cmd)
        state = slot.pump.state
        screen = self._screen()
        self._to_front(slot)
        if not state.holds_keyboard:
            raise DriveError("not_typist", "only the keyboard holder is asked, and only it can answer")
        offered = [c["choice"] for c in (state.stale_prompt or {}).get("choices", [])][:4]
        if not screen.stale_active() or choice > len(offered):
            raise DriveError("not_available", "no stale choice is waiting for this client"
                             if not screen.stale_active() else f"only {len(offered)} choices are offered")
        await screen.answer_stale(offered[choice - 1])
        return {"choice": offered[choice - 1]}

    async def op_size(self, cmd: dict[str, Any]) -> dict[str, Any]:
        slot = self._slot(cmd)
        screen = self._screen()
        state = slot.pump.state
        self._to_front(slot)
        if not state.holds_keyboard:
            who = self._holder_user(state)
            raise DriveError("not_typist", f"only the typist can ask; {who or 'nobody'} types now")
        before = state.last_size_answer
        asked = screen.fit_size()
        why = await screen.ask_size()
        if why is not None:
            raise DriveError("not_available", why)
        answer = await self.d.condition(lambda: state.last_size_answer is not before and state.last_size_answer,
                                        slot.session_id, "the size answer")
        return {"asked": f"{asked[0]}x{asked[1]}", "size": f"{answer['cols']}x{answer['rows']}",
                "reason": answer["reason"]}

    async def op_detach(self, cmd: dict[str, Any]) -> dict[str, Any]:
        slot = self._slot(cmd, attached=False)
        self._to_front(slot)
        self._screen().action_detach()
        return {}

    async def op_end(self, cmd: dict[str, Any]) -> dict[str, Any]:
        """End a session for everyone, through the send half of `^\\ x` (`TerminalScreen.send_end`): the same request,
        the same toast or refusal. `confirm: true` is the agent saying it knows (ending is for everyone and cannot be undone), so no
        dialog opens. It answers once the core has; the end frame is for `wait {"ended": true}`. Whether
        this login may end it is the core's to say: nothing is pre-checked but the record's own `ended`."""
        if cmd.get("confirm") is not True:
            raise DriveError("bad_request", "ending is for everyone and cannot be undone; send confirm: true")
        slot = self._slot(cmd)
        screen = self._screen()
        sid = slot.session_id
        label = screen._session_label(sid)
        if screen.has_ended(sid):
            raise DriveError("ended", f"{label} has already ended", session=sid)
        self._to_front(slot)
        answered: asyncio.Future[Exception | None] = asyncio.get_running_loop().create_future()

        def settle(failure: Exception | None) -> None:
            if not answered.done():  # `wait_for` cancels it on a timeout, and the core's answer can come after
                answered.set_result(failure)

        screen.send_end(sid, settle)
        timeout_ms = self.d.cfg["drive.wait_timeout_ms"]
        try:
            failure = await asyncio.wait_for(answered, timeout_ms / 1000.0)
        except TimeoutError:
            raise DriveError("timeout", f"no answer to ending {label} within {timeout_ms} ms", session=sid) from None
        if failure is None:
            return {"session": sid}
        if isinstance(failure, ApiError) and failure.status == 403:
            raise DriveError("refused", end_refused_text(label), session=sid)
        if isinstance(failure, ApiError) and failure.status == 404:
            raise DriveError("no_such_session", "not a session you may see", session=sid)
        raise DriveError("request_failed", str(failure), session=sid)

    async def op_logout(self, cmd: dict[str, Any]) -> dict[str, Any]:
        """The Menu's Sign out: every session open here is detached (each lives on), then the broker is told, and drive
        is back at Login, where a `login` is accepted again. `broker` is `unconfirmed` when the broker did not take
        the logout: this client holds no login either way."""
        self._ended_login = None
        self._ended_gen = None
        self._screen()
        try:
            result = await self.d.app.sign_out()
            await self.d.wait_for_login_screen()
            self.d.screen_lock.reset()
            return {"detached": result.detached, "broker": result.broker}
        finally:
            self._ended_login = None
            self._ended_gen = None

    # -- the UI itself --

    async def op_snapshot(self, cmd: dict[str, Any]) -> dict[str, Any]:
        kind = cmd.get("format", "text")
        if kind not in ("text", "svg"):
            raise DriveError("bad_request", "format: expected text or svg")
        if kind == "svg":
            return {"format": "svg", "svg": self.d.app.export_screenshot()}
        return {"format": "text", "text": self.d.screen_text()}

    async def op_click(self, cmd: dict[str, Any]) -> dict[str, Any]:
        label = _field(cmd, "label", str)
        if not label.strip():
            # An empty label would match the first control on screen and click it: a wrong action the agent cannot
            # see (it has no eyes). Refuse it as a usage error before any click.
            raise DriveError("bad_request", "label: expected a non-empty label")
        if not self.d.cfg["mouse.enabled"]:
            # The chrome ignores a click while `mouse.enabled` is off (D13): the drive profile turns it off, and a
            # click that did nothing and answered ok would be a lie.
            raise DriveError("not_available", "mouse.enabled is off in this profile, so clicks do nothing; "
                             "use press, or start with --set mouse.enabled=true")
        blocked = self.d.screen_lock.blocked_inputs
        result = await self.d.click_label(label)
        if self.d.screen_lock.blocked_inputs != blocked:
            raise DriveError("screen_locked", self.d.screen_lock.why, sent=False, locked=True)
        return result

    async def op_press(self, cmd: dict[str, Any]) -> dict[str, Any]:
        names = cmd.get("keys")
        if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
            raise DriveError("bad_request", "keys: expected a list of Textual key names such as [\"ctrl+backslash\"]")
        screen = self.d.screen()
        before = screen.dropped_inputs if screen is not None else 0
        blocked = self.d.screen_lock.blocked_inputs
        await self.d.pilot.press(*names)
        await self.d.pilot.pause()
        if self.d.screen_lock.blocked_inputs != blocked:
            raise DriveError("screen_locked", self.d.screen_lock.why, sent=False, locked=True)
        return {"dropped": (screen.dropped_inputs - before) if screen is not None else 0}

    async def op_resize(self, cmd: dict[str, Any]) -> dict[str, Any]:
        if "size" in cmd:
            try:
                cols, rows = parse_size(_field(cmd, "size", str))
            except ValueError as exc:
                raise DriveError("bad_request", f"size: {exc}") from None
        else:
            cols, rows = _field(cmd, "cols", int), _field(cmd, "rows", int)
            if cols < 1 or rows < 1:
                raise DriveError("bad_request", "cols and rows: expected positive numbers")
        await self.d.pilot.resize_terminal(cols, rows)
        await self.d.pilot.pause()
        return {"size": f"{cols}x{rows}"}

    async def op_quit(self, cmd: dict[str, Any]) -> dict[str, Any]:
        screen = self.d.screen()
        if screen is not None:
            await screen.run_action_id("quit")
        else:
            self.d.app.exit()
        self.d.quitting = True
        return {}

