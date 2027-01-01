"""The replay view (the replay design, revision 2, §1, §3, §6): one finalized recording, full view beside the rail.

It keeps the session view's shape: the recording on its own canvas (a muted libghostty-vt grid of its own, D3), TSB's
lines over the canvas top where the live view puts its stale banner (P7), the input tape while input is on, and the
transport row. It reaches TSB only through the recordings operations, mints no ticket, opens no WebSocket and sends
nothing on any session (§7). `ReplayPlayer` holds the play, pace and seek rules; this widget draws them and takes keys.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime
import math
import re
from collections.abc import Mapping, Sequence
from typing import Any, ClassVar

from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical
from textual.message import Message
from textual.timer import Timer
from textual.widget import Widget
from textual.widgets import Input, Static
from tsb_contract_client import ApiError

from .. import glyphs
from ..model import actions as A
from ..model import replay as R
from ..model.replay_player import SEEK_REFUSED, ReplayPlayer
from ..model.targets import as_text
from ..term import VTBackend
from ..term import ghostty as G
from ..theme import role_colours
from ..widgets.canvas import Canvas
from ..widgets.status_row import Hint, KeysTarget
from ..widgets.transport_row import (
    NARROW,
    TransportRow,
    TransportState,
    end_text,
    transport_pieces,
    withheld_moves,
    withheld_words,
)
from .chrome_dialogs import _Dialog
from .field_keys import STILL_BUSY, keys_handled
from .prompts import Choice
from .tab_keys import TAB_AT_ONCE

REPLAY_HINT = "replay:"
# P27: a TSB line at open for two accounting states; `unknown_suffix` worded as the 19:35 ruling says.
OPEN_LINES = {
    "unknown_suffix": "▲ Output after a point in this recording is unknown: TSB could not confirm it.",
    "unsettled": "▲ TSB quarantined part of this recording; what it could not confirm is not in the replay",
}
# `common.schema.json#/$defs/id`: path-safe on purpose, so a recording's id is its own path segment, as the client's
# percent-encoding would leave it.
PATH_SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
WHEEL_UP, WHEEL_DOWN = 4, 5  # the canvas's wheel buttons (widgets/canvas.py)
NOT_FINALIZED = ("TSB has no finalized recording of {id} that you may see. It may not be finalized yet, or it was "
                 "deleted.")


def local_start(record: Mapping[str, Any]) -> str:
    try:
        moment = R.parse_timestamp(str(record["start"])).astimezone()
    except (KeyError, ValueError):
        return "?"
    return moment.strftime("%d %b %H:%M").lstrip("0")


def ended_words(record: Mapping[str, Any]) -> str:
    return as_text(f"{record.get('end_state', '?')} ({str(record.get('end_reason', '?')).replace('_', ' ')})")


class TsbLine(Static):
    """TSB's own line over the canvas's top row: a gap, a broker choice, output incomplete (P7)."""

    DEFAULT_CSS = """
    TsbLine { layer: overlay; dock: top; width: 100%; height: auto; display: none; text-style: bold; }
    """


def tape_line(entries: Sequence[str], width: int) -> str:
    """The tape's text in `width` cells: `in`, then each entry (`HH:MM:SS text`), newest at the right. When they do not
    fit, the oldest leave whole and `in …` says some did, so a time is never cut. An entry too long alone keeps its time
    and cuts its text from the left."""
    text = "in " + " · ".join(entries) if entries else "in"
    if len(text) <= width:
        return text
    kept, lead = list(entries), "in … "
    while len(kept) > 1 and len(lead + " · ".join(kept)) > width:
        kept.pop(0)
    text = lead + " · ".join(kept)
    if len(text) <= width:
        return text
    stamp, _, rest = kept[0].partition(" ")
    room = width - len(lead) - len(stamp) - len(" …")
    return f"{lead}{stamp} …{rest[-room:]}" if room > 0 else (lead + stamp)[:width]


class InputTape(Static):
    """What was typed, newest at the right, one row above the transport row while input is on (§3.10)."""

    DEFAULT_CSS = """
    InputTape { height: 1; width: 100%; display: none; }
    """


class ReplayFrame(Container):
    DEFAULT_CSS = """
    ReplayFrame { height: 1fr; width: 100%; layers: base overlay; }
    """


class ReplayView(Widget):
    """The view. The screen opens it with a recording and closes it; it posts `Command`s for what is the screen's."""

    DEFAULT_CSS = """
    ReplayView { layer: overlay; width: 100%; height: 100%; display: none; layout: vertical; background: $surface; }
    """
    can_focus = True

    class Command(Message):
        def __init__(self, name: str, arg: Any = None) -> None:
            super().__init__()
            self.name = name
            self.arg = arg

    def __init__(self, config: Mapping[str, Any], *, leader: str) -> None:
        super().__init__()
        self._config = config
        self._leader = leader
        self.frame = ReplayFrame()
        self.tsb_line = TsbLine("", markup=False)
        self.input_tape = InputTape("", markup=False)
        self.transport = TransportRow(config)
        self.transport.redraw = self._draw_transport
        self.canvas: Canvas | None = None
        self.player: ReplayPlayer | None = None
        self.record: Mapping[str, Any] | None = None
        self.target_name: str = ""
        self.id_label: str = ""  # the recording's id as the Recordings tab shows it (D27): `s.7f3a2c`
        self.origin: str | None = None
        self.permissions: frozenset[str] = frozenset()
        self.pan_mode = False
        self._moved_last = ""  # the withheld-input words the status row carries (#228), "" while the transport row does
        self._tape: list[str] = []
        self._client: Any = None
        self._generation: int | None = None
        self._jump_target: int | None = None
        self._jump_timer: Timer | None = None
        self._open_line_timer: Timer | None = None
        self._toasted: Any = None
        self.input_consented: set[str] = set()  # recordings whose input was shown in this run (the dialog once each)
        self.apply_theme(config)

    def compose(self) -> ComposeResult:
        yield self.frame
        yield self.input_tape
        yield self.transport

    def on_mount(self) -> None:
        self.frame.mount(self.tsb_line)

    def apply_theme(self, config: Mapping[str, Any]) -> None:
        self._config = config
        roles = role_colours(config)
        self.input_tape.styles.color = roles["text_muted"]
        self.input_tape.styles.background = roles["surface"]
        self.transport.apply_theme(config)

    # -- opening and closing --

    @property
    def is_open(self) -> bool:
        return self.player is not None and bool(self.display)

    def open(self, record: Mapping[str, Any], *, client: Any, generation: int, permissions: frozenset[str],
             target_name: str, id_label: str, origin: str | None, play: bool) -> ReplayPlayer:
        """Show `record` from frame 0 (P5), replacing any recording shown (P2)."""
        recording_id = str(record["id"])
        if PATH_SAFE_ID.fullmatch(recording_id) is None:
            raise ValueError(f"TSB sent a recording id that is not path-safe ({recording_id!r}); it is not opened")
        self.close()
        cfg = self.app.cfg
        # TSB's strings reach the screen as text, never as a terminal's commands (as the Targets tab, `as_text`).
        self.target_name = as_text(target_name or record.get("target_id", ""))
        self.id_label = id_label
        self.record, self.origin, self.permissions = record, origin, permissions
        self._client, self._generation = client, generation
        cols, rows = self.assumed
        backend = VTBackend(self.app.engine, cols, rows, scrollback_bytes=cfg["term.scrollback_bytes"])
        self.canvas = Canvas(backend, self.app.palette, cfg)
        self.frame.mount(self.canvas, before=0)

        async def fetch_frames(a: int, b: int, include_input: bool) -> bytes:
            path = f"/recordings/{recording_id}/frames?from_index={a}&to_index={b}"
            if include_input:
                path += "&include_input=true"
            # The client's decoder cannot tell a frame code it does not know from a cut record (ruling R2, 22:39), so
            # the view reads the body and decodes `x-binary-layout` itself (`model/replay.decode_frames`).
            response = await asyncio.to_thread(client._recording_bytes, path)
            return response.body

        async def fetch_screen(index: int | None, time: str | None) -> tuple[bytes, int]:
            return await asyncio.to_thread(client.recording_screen, recording_id, index=index, time=time)

        max_cols, max_rows = _size(cfg["replay.max_size"])
        self.player = ReplayPlayer(record, fetch_frames=fetch_frames, fetch_screen=fetch_screen, sink=self,
                                   range_frames=cfg["replay.range_frames"], speed=float(cfg["replay.speed"]),
                                   idle_cap_s=float(cfg["replay.idle_cap_s"]),
                                   line_hold_s=float(cfg["replay.line_hold_s"]), assumed=self.assumed,
                                   max_size=(max_cols, max_rows))
        self.display = True
        self._tape = []
        self.input_tape.display = False
        self.player.open(play=play)
        line = OPEN_LINES.get(str(record.get("accounting_state")))
        if line is not None:
            self._open_line(line)
        self.focus()
        self.changed()
        return self.player

    @property
    def assumed(self) -> tuple[int, int]:
        return _size(self.app.cfg["replay.assumed_size"])

    def close(self) -> None:
        """Leaving the view (P2): playback stops, reads in flight are dropped, the grid is freed."""
        if self.player is not None:
            self.player.close()
        self.player = None
        if self._jump_timer is not None:
            self._jump_timer.stop()
        self._jump_timer, self._jump_target = None, None
        if self._open_line_timer is not None:
            self._open_line_timer.stop()
            self._open_line_timer = None
        if self.canvas is not None:
            canvas, self.canvas = self.canvas, None
            canvas.close()
            canvas.remove()
        self.tsb_line.display = False
        self.pan_mode = False
        self.display = False

    def _open_line(self, text: str) -> None:
        self.line(text, "warn")
        self._open_line_timer = self.set_timer(float(self.app.cfg["replay.line_hold_s"]), self._open_line_done)

    def _open_line_done(self) -> None:
        self._open_line_timer = None
        self.tsb_line.display = False

    # -- the sink: what the player draws --

    def reset(self, cols: int, rows: int) -> None:
        if self.canvas is not None:
            self.canvas.feed_dump(cols, rows, b"")

    def resize(self, cols: int, rows: int) -> None:
        if self.canvas is not None:
            self.canvas.resize_grid(cols, rows)

    def output(self, data: bytes) -> None:
        canvas = self.canvas
        if canvas is not None:
            with canvas.backend.muted():  # a terminal query inside a recording is never answered anywhere (§7)
                canvas.feed(data)

    def dump(self, cols: int, rows: int, data: bytes) -> None:
        if self.canvas is not None:
            self.canvas.feed_dump(cols, rows, data)

    def line(self, text: str | None, role: str) -> None:
        if self._open_line_timer is not None:  # a newer line, or the player clearing it, ends the line at open (P7)
            self._open_line_timer.stop()
            self._open_line_timer = None
        if text is None:
            self.tsb_line.display = False
            return
        cfg = self.app.cfg
        roles = role_colours(cfg)
        if role == "warn":
            self.tsb_line.styles.color = cfg["status.stale_banner_fg"]  # the gap line takes the stale banner's knobs
            self.tsb_line.styles.background = cfg["status.stale_banner_bg"]
        else:
            self.tsb_line.styles.color = roles["steel"]
            self.tsb_line.styles.background = roles["surface"]
        self.tsb_line.styles.padding = (0, cfg["status.stale_banner_pad"])
        self.tsb_line.update(glyphs.render_role(text, glyphs.check(cfg["glyphs.set"]), "replay"))
        self.tsb_line.display = True

    def tape(self, frame: R.Frame) -> None:
        """One input or login frame on the input tape: its local time and its text (§3.10)."""
        stamp = R.from_stamp_us(frame.stamp_us).astimezone().strftime("%H:%M:%S")
        self._tape.append(f"{stamp} {R.tape_text(frame)}")
        del self._tape[:-50]
        self._draw_tape()

    def changed(self) -> None:
        player = self.player
        notice = player.notice if player is not None else None
        if notice is not None and notice is not self._toasted:
            # A failure's sentence also raises a toast (P18; the 22:39 ruling G2: no event-log line).
            self._toasted = notice
            self.app.toast(notice.text, title="Replay", severity="error" if notice.stopped else "warning")
        self._draw_transport()
        screen = self.screen if self.is_mounted else None
        if screen is not None and hasattr(screen, "refresh_status"):
            screen.refresh_status()

    def unauthorized(self, exc: ApiError) -> None:
        self.app.notify_api_error(exc, client=self._client, generation=self._generation)

    # -- the transport row --

    def transport_state(self) -> TransportState | None:
        player, record = self.player, self.record
        if player is None or record is None:
            return None
        notice = player.notice
        return TransportState(
            playing=player.playing, at_end=player.at_end, speed=player.speed, clock_us=player.clock_us,
            start_us=player.start_us, end_us=player.end_us, position=player.position, size=player.size,
            size_known=player.size_known, input_word=player.input_word(), withheld_count=player.withheld_count,
            input_clickable="recording.input" in self.permissions,
            notice=None if notice is None else notice.text, notice_stopped=bool(notice and notice.stopped),
            notice_retry=bool(notice and notice.retry and player.failure is None),
            notice_back=bool(notice and notice.back), notice_fallback=bool(notice and notice.error == SEEK_REFUSED),
            loading=player.loading, going=player.going,
            scanning=player.scanning, idle=player.idle, idle_cap_s=player.idle_cap_s, end_text=end_text(record),
            gap_stamps=tuple(frame.stamp_us for frame in player.history.gaps.values()))

    def _transport_width(self) -> int:
        """The cells the transport row is drawn in: its own width inside the frame, never the canvas or the window."""
        return max(self.transport.size.width or self.size.width, 20)

    def moved_indicator(self, state: TransportState | None = None) -> str:
        """The withheld-input words the status row carries because the transport row cannot hold them whole (#228,
        option (c)), or "" when they stay in the transport row or there are none: one place at a time."""
        if not self.app.cfg["status.show"]:
            # No status row is composed: the words stay on the transport row, as before #228 (the 12-29 02:00 ruling on
            # #243, (a)); below about 47 columns that row crops them, the known limit of this opt-out.
            return ""
        state = self.transport_state() if state is None else state
        if state is None:
            return ""
        window = self.app.size.width
        if not withheld_moves(state, self._transport_width(), window_width=window):
            return ""
        return withheld_words(state, window <= NARROW) or ""

    def moved_words(self) -> tuple[str, str | None]:
        """The moved words and their click: input's toggle, only with `recording.input` (§6.3, H1). ("", None) while the
        transport row holds them."""
        indicator = self.moved_indicator()
        toggles = bool(indicator) and "recording.input" in self.permissions
        return indicator, (REPLAY_HINT + "replay_input" if toggles else None)

    def _draw_transport(self) -> None:
        state = self.transport_state()
        if state is None:
            return
        moved = self.moved_indicator(state)
        self.transport.show(transport_pieces(state, self._transport_width(), window_width=self.app.size.width,
                                             glyph_set=glyphs.check(self.app.cfg["glyphs.set"]),
                                             input_elsewhere=bool(moved)))
        if moved != self._moved_last:
            # The indicator changed rows: the status row redraws with it (on a resize the view's own refresh may not).
            self._moved_last = moved
            screen = self.screen if self.is_mounted else None
            if screen is not None and hasattr(screen, "refresh_status"):
                screen.refresh_status()

    def on_resize(self, event: events.Resize) -> None:
        if self.player is not None:
            self.changed()

    def on_transport_row_clicked(self, message: TransportRow.Clicked) -> None:
        message.stop()
        player = self.player
        if player is None:
            return
        if message.command == "timeline" and message.fraction is not None:
            self.seek_time(player.start_us + int((player.end_us - player.start_us) * message.fraction), coalesce=False)
        elif message.command == "toggle":
            self.run("replay_play")
        elif message.command == "speed":
            player.set_speed(R.next_speed(player.speed))
        elif message.command == "goto":
            self.run("replay_goto")
        elif message.command == "input":
            self.run("replay_input")
        elif message.command == "retry":
            self.run("replay_retry")
        elif message.command == "back":
            self.run("replay_close")

    # -- facts, hints and the status row --

    def facts(self) -> A.ReplayFacts | None:
        player = self.player
        if player is None:
            return None
        notice = player.notice
        canvas = self.canvas
        panned = canvas is not None and canvas.size.width > 0 and (
            canvas.view_range.label != "" or canvas.backend.rows > canvas.size.height)
        return A.ReplayFacts(playing=player.playing, at_end=player.at_end,
                             permanent=None if player.failure is None else "this recording has a "
                             + ("size marker" if player.failure.frame_code is None else "frame")
                             + " this TUI cannot read",
                             seek_refused=player.seek_refused is not None,
                             retry=bool(notice and notice.retry and player.failure is None), panned=panned,
                             input_on=player.input_on, at_start=player.position == 0)

    def rows_note(self) -> str:
        """The rows range the status row shows after the cols range when there is room for it (§3.6)."""
        canvas = self.canvas
        return canvas.view_range.rows_label if canvas is not None and canvas.size.width > 0 else ""

    def status_note(self) -> str:
        record = self.record or {}
        parts = [self.target_name, self.id_label, as_text(record.get("owner", "")), local_start(record),
                 ended_words(record)]
        note = " · ".join(part for part in parts if part)
        if self.canvas is not None and self.canvas.size.width > 0:
            view = self.canvas.view_range
            label = view.label
            if not label and (view.row_first != 1 or view.row_last != view.rows):
                # Only the rows pan: their range takes the cols range's place, by the same rule (§0 item 4, §3.6).
                label = f"rows {view.row_first}-{view.row_last} of {view.rows}"
            if label:
                note = f"{note} · {label}" if self.app.size.width > 80 else label
        return note

    def keys_target(self) -> KeysTarget:
        """The view's hints (§6.1), each a click, by the width they show from."""
        width = self.app.size.width
        player = self.player
        click = REPLAY_HINT
        # The withheld-input words, when the transport row cannot hold them, and their click. Pan is the view's own
        # mode, so they stay there too.
        indicator, indicator_action = self.moved_words()
        if self.pan_mode:
            return KeysTarget("pan", (Hint("←", "Left", click + "pan_left"), Hint("→", "Right", click + "pan_right"),
                                      Hint("↑", "Up", click + "pan_up"), Hint("↓", "Down", click + "pan_down"),
                                      Hint("Esc", "Done", click + "pan_done")), self.status_note(), self.rows_note(),
                              indicator, indicator_action, replay=True)
        hints: list[Hint] = []
        if player is not None and player.failure is None:
            hints.append(Hint("Space", "Pause" if player.playing else "Play", click + "replay_play"))
        facts = self.facts()
        if facts is not None and facts.retry:
            hints.append(Hint("r", "Retry", click + "replay_retry"))
        if width >= 120 and player is not None and player.failure is None:
            hints += [Hint("←→", "5 s", click + "replay_forward"), Hint("< >", "Speed", click + "replay_faster"),
                      Hint("g", "Go to…", click + "replay_goto")]
        if width >= 200 and player is not None and player.failure is None:
            hints += [Hint("Shift+←→", "a tenth", click + "replay_forward_tenth"),
                      Hint("PgUp PgDn", "a tenth", click + "replay_back_tenth")]
            if "recording.input" in self.permissions:
                hints.append(Hint("i", "Hide input" if player.input_on else "Input", click + "replay_input"))
        if facts is not None and facts.panned:
            hints.append(Hint("v", "Pan", click + "replay_pan"))
        # Esc Back shows from 120 columns and at every width where it is the way on from a stop, as before (§3.11; ruling
        # (a)); below 120 columns it now shows whenever it fits, the first hint to leave a narrow row (the 12-28 ruling
        # on #228, which moves §6.1's 120-column threshold).
        hints.append(Hint("Esc", "Back", click + "replay_close"))
        stop = player is not None and (player.failure is not None or (player.notice is not None and player.notice.back))
        return KeysTarget("replay", tuple(hints), self.status_note(), self.rows_note(), indicator, indicator_action,
                          "replay_close" if width < 120 and not stop else "", replay=True)

    # -- keys --

    def on_key(self, event: events.Key) -> None:
        """Every key is the view's while it has the keys (P30), except the leader and the key after it. Nothing reaches
        a session from here, so no key a session needs is taken from it (D17 does not bind)."""
        screen = self.screen
        if event.key in (self._leader, A.DETACH_KEY) or getattr(screen, "leader_pending", False):
            return
        event.stop()
        if event.key == "ctrl+q":
            self.app.run_worker(self.app.action_quit(), exclusive=False)
            return
        if self.pan_mode:
            self._pan_key(event.key)
            return
        if event.key in ("question_mark",) or event.character == "?":
            if hasattr(screen, "run_action_id"):
                self.app.run_worker(screen.run_action_id("keys"), exclusive=False)
            return
        action = A.REPLAY_KEYS.get(event.key) or A.REPLAY_KEYS.get(event.character or "")
        if action is not None:
            self.run(action, event.character)

    def _pan_key(self, key: str) -> None:
        moves = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}
        if key in moves:
            self.pan_by(*moves[key])
        elif key in ("escape", "enter"):
            self.pan_mode = False
            self.changed()

    def pan_by(self, dx: int, dy: int) -> None:
        canvas = self.canvas
        if canvas is not None:
            step = self.app.cfg["view.pan_step"]
            canvas.pan_to(canvas.view_x + dx * step, canvas.view_y + dy * step)
            self.changed()

    def run(self, action_id: str, character: str | None = None) -> None:
        """One of the table's replay actions (§6.1), from a key, a click or the Menu."""
        player = self.player
        if player is None:
            return
        facts = self.screen.facts() if hasattr(self.screen, "facts") else A.Facts(None, replay=self.facts())
        if action_id == "replay_close":
            self.post_message(self.Command("close"))
            return
        if action_id == "replay_percent" and character is not None and character.isdigit():
            if player.failure is None:
                self.seek_time(player.start_us + (player.end_us - player.start_us) * int(character) // 10, coalesce=True)
            return
        if action_id not in ("replay_percent",) and A.blocked(action_id, facts) is not None:
            if action_id == "replay_input" and not A.permitted(A.BY_ID[action_id], facts):
                return  # without `recording.input` the toggle is absent (H1)
            return
        jump_s = self.app.cfg["replay.jump_s"]
        length = player.end_us - player.start_us
        if action_id == "replay_play":
            player.toggle()
        elif action_id == "replay_slower":
            player.set_speed(R.slower(player.speed))
        elif action_id == "replay_faster":
            player.set_speed(R.faster(player.speed))
        elif action_id in ("replay_back", "replay_forward"):
            self.jump((-1 if action_id == "replay_back" else 1) * jump_s * 1_000_000)
        elif action_id in ("replay_back_tenth", "replay_forward_tenth"):
            self.jump((-1 if action_id == "replay_back_tenth" else 1) * (length // 10))
        elif action_id == "replay_step_back":
            target = player.step_back_target()
            if target is not None:
                player.request_seek("index", target)
        elif action_id == "replay_step_forward":
            self.app.run_worker(player.step_forward(), exclusive=False)
        elif action_id == "replay_goto":
            self.post_message(self.Command("goto"))
        elif action_id == "replay_input":
            self.toggle_input()
        elif action_id == "replay_pan":
            self.pan_mode = True
            self.changed()
        elif action_id == "replay_retry":
            self.app.run_worker(player.retry(), exclusive=False)

    # -- jumps (P12) --

    def jump(self, delta_us: int) -> None:
        """A relative jump: presses within `replay.coalesce_ms` add up into one seek."""
        player = self.player
        if player is None or player.failure is not None:
            return
        base = self._jump_target if self._jump_target is not None else (
            player.clock_us if player.clock_us is not None else player.start_us)
        self.seek_time(R.clamp(base + delta_us, player.start_us, player.end_us), coalesce=True)

    def seek_time(self, target_us: int, *, coalesce: bool) -> None:
        player = self.player
        if player is None or player.failure is not None:
            return
        wait_ms = self.app.cfg["replay.coalesce_ms"] if coalesce else 0
        self._jump_target = target_us
        if self._jump_timer is not None:
            self._jump_timer.stop()
            self._jump_timer = None
        if wait_ms <= 0:
            self._fire_jump()
        else:
            self._jump_timer = self.set_timer(wait_ms / 1000, self._fire_jump)

    def _fire_jump(self) -> None:
        target, self._jump_target, self._jump_timer = self._jump_target, None, None
        if target is not None and self.player is not None:
            self.player.request_seek("time", target)
            self.changed()

    # -- input (§3.10) --

    def toggle_input(self) -> None:
        player, record = self.player, self.record
        if player is None or record is None or "recording.input" not in self.permissions:
            return
        if player.input_on:
            player.set_input(False)
            self.input_tape.display = False
            self.changed()
            return
        if str(record["id"]) not in self.input_consented:
            self.post_message(self.Command("input_dialog"))
            return
        self.input_on()

    def input_on(self) -> None:
        player, record = self.player, self.record
        if player is None or record is None:
            return
        self.input_consented.add(str(record["id"]))
        player.set_input(True)
        self.input_tape.display = True
        self._draw_tape()
        self.changed()

    def _draw_tape(self) -> None:
        self.input_tape.update(" " + tape_line(self._tape, max(self.size.width - 2, 10)))

    # -- the mouse (§6.3) --

    def on_canvas_mouse_report(self, event: Canvas.MouseReport) -> None:
        """A click or tap on the canvas plays or pauses (P20); Shift passes the mouse through; the wheel pans rows."""
        event.stop()
        canvas = self.canvas
        if canvas is None or event.canvas is not canvas or event.shift:
            return
        if event.button in (WHEEL_UP, WHEEL_DOWN):
            if event.action == G.MOUSE_ACTION_PRESS:
                step = self.app.cfg["view.pan_step"]
                canvas.pan_to(canvas.view_x, canvas.view_y + (-step if event.button == WHEEL_UP else step))
            return
        if event.action == G.MOUSE_ACTION_PRESS and event.button == G.MOUSE_BUTTON_LEFT:
            self.run("replay_play")

    def on_canvas_view_changed(self, event: Canvas.ViewChanged) -> None:
        event.stop()
        self.changed()

    def on_canvas_resized(self, event: Canvas.Resized) -> None:
        """The canvas has its size: the status row's range (`cols 1-72 of 80 ▸`) and the Pan hint follow it, whether
        or not play has moved since."""
        event.stop()
        self.changed()


def _size(text: str) -> tuple[int, int]:
    cols, _, rows = str(text).partition("x")
    return int(cols), int(rows)


class GoToDialog(_Dialog):
    """Go to…: a time or a frame (§3.9). It returns `("time", us)` or `("index", n)`, or None."""

    DEFAULT_CSS = """
    GoToDialog .panel { max-width: 70; }
    # The fields are wells of the canvas's own dark, apart from the panel's surface, so a field shows before it has the
    # focus (the designer's pick: `$surface-2` was too faint a step to see).
    GoToDialog Input { height: 1; border: none; padding: 0; width: 1fr; background: $background; }
    GoToDialog .field { height: 1; }
    GoToDialog .label { width: 8; }
    GoToDialog .note { width: 40; margin-left: 1; }
    """
    _pending = False  # a Go pressed, its fields not yet read
    BINDINGS: ClassVar[list[Binding]] = [*TAB_AT_ONCE, Binding("escape", "close", "Close")]
    KEYS_NAME = "go to"

    def __init__(self, terminal: Any, record: Mapping[str, Any]) -> None:
        super().__init__(terminal)
        self._record = record
        self._error = ""

    def compose(self) -> ComposeResult:
        start = R.parse_timestamp(str(self._record["start"])).astimezone()
        end = R.parse_timestamp(str(self._record["end"])).astimezone()
        length = int((end - start).total_seconds())
        with Vertical(classes="panel"):
            yield Static("Go to", classes="panel-title", markup=False)
            with Horizontal(classes="field"):
                yield Static("time", classes="label", markup=False)
                yield Input(id="goto-time")
                yield Static("local time, or +12:31 from the start", classes="note", markup=False)
            with Horizontal(classes="field"):
                yield Static("frame", classes="label", markup=False)
                yield Input(id="goto-frame")
                yield Static("or a frame number", classes="note", markup=False)
            yield Static("", markup=False)
            yield Static(f"Recording {start.strftime('%H:%M:%S')} to {end.strftime('%H:%M:%S')} local · "
                         f"{length // 60} m {length % 60} s", markup=False)
            yield Static("TSB rebuilds the screen at that point, and play goes on.", markup=False)
            yield Static("", id="goto-error", markup=False)
            with Horizontal(classes="buttons"):
                yield Choice("[ Go ]  Enter", "go", id="goto-go")
                yield Choice("[ Cancel ]", "cancel", id="goto-cancel")

    def on_mount(self) -> None:
        self.query_one("#goto-time", Input).focus()

    def status_target(self) -> KeysTarget:
        return KeysTarget(self.KEYS_NAME, (Hint("Tab", "Next field"), Hint("⏎", "Go"), Hint("Esc", "Cancel")))

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        await self._go()

    async def on_choice_pressed(self, message: Choice.Pressed) -> None:
        message.stop()
        if message.choice.key == "go":
            await self._go()
        else:
            self.action_close()

    def action_close(self) -> None:
        if not self._pending:  # a Go pressed before it completes first
            self.dismiss(None)

    async def _go(self) -> None:
        if self._pending:
            return
        self._pending = True  # from the press: Esc and Cancel wait until it has read the fields
        try:
            await self._go_read()
        finally:
            self._pending = False

    async def _go_read(self) -> None:
        if not await keys_handled(self.query(Input)):
            self.query_one("#goto-error", Static).update(STILL_BUSY)  # nothing read, nothing sent
            return
        time_text = self.query_one("#goto-time", Input).value.strip()
        frame_text = self.query_one("#goto-frame", Input).value.strip()
        try:
            self.dismiss(parse_goto(time_text, frame_text, self._record))
        except ValueError as exc:
            self.query_one("#goto-error", Static).update(str(exc))


# A one-digit hour at the start of a clock, or after a date, as in `9:05` or `2026-12-10 9:05`: padded to two digits
# before it is read, so it reads wherever its `09` form does and means nothing else (the rule both surfaces follow).
ONE_DIGIT_HOUR = re.compile(r"^((?:[0-9]{4}-[0-9]{2}-[0-9]{2})?[Tt ]?)([0-9]):")


def parse_goto(time_text: str, frame_text: str, record: Mapping[str, Any]) -> tuple[str, int]:
    """Go to…'s fields (§3.9): a frame number, or a time as local `HH:MM:SS` or `H:MM:SS` (the first such time within
    the recording), `+M:SS` or `+H:MM:SS` from the start, or a full local date and time. A time outside the recording
    goes to its start or its end."""
    if frame_text:
        if not frame_text.isdecimal() or not frame_text.isascii() or not R.u64(int(frame_text)):
            raise ValueError("a frame is a whole number, 0 or more")
        return "index", int(frame_text)
    if not time_text:
        raise ValueError("write a time or a frame")
    start = R.parse_timestamp(str(record["start"]))
    end = R.parse_timestamp(str(record["end"]))
    if time_text.startswith("+"):
        parts = time_text[1:].split(":")
        if len(parts) not in (2, 3) or not all(p.isdecimal() for p in parts):
            raise ValueError("from the start: +M:SS or +H:MM:SS")
        numbers = [int(p) for p in parts]
        seconds = numbers[0] * 60 + numbers[1] if len(numbers) == 2 else numbers[0] * 3600 + numbers[1] * 60 + numbers[2]
        # Past the end goes to the end (below); bounded first, so a time too large for a date is not an error.
        seconds = min(seconds, math.ceil((end - start).total_seconds()) + 1)
        moment = start + datetime.timedelta(seconds=seconds)
    else:
        time_text = ONE_DIGIT_HOUR.sub(r"\g<1>0\g<2>:", time_text, count=1)
        moment = None
        local_start = start.astimezone()
        if ":" in time_text and "-" not in time_text:
            with contextlib.suppress(ValueError):
                clock = datetime.time.fromisoformat(time_text)
                day = local_start.replace(hour=clock.hour, minute=clock.minute, second=clock.second, microsecond=0)
                if day < local_start.replace(microsecond=0):
                    day += datetime.timedelta(days=1)  # the first such time within the recording
                moment = day
        if moment is None:
            try:
                moment = datetime.datetime.fromisoformat(time_text)
            except ValueError:
                raise ValueError("a time: 14:20:00, +12:31, or 2026-12-10 14:20:00") from None
            if moment.tzinfo is None:
                moment = moment.astimezone()
    moment = min(max(moment, start), end)
    return "time", R.to_stamp_us(moment)


class InputConsentDialog(_Dialog):
    """`i`, the first time per recording in a run: what showing typed input means (§3.10). True to show it."""

    DEFAULT_CSS = """
    InputConsentDialog .panel { max-width: 72; }
    """
    BINDINGS: ClassVar[list[Binding]] = [Binding("escape", "close", "Close"), Binding("enter", "show", "Show")]
    KEYS_NAME = "input"

    def __init__(self, terminal: Any, label: str) -> None:
        super().__init__(terminal)
        self._label = label

    def compose(self) -> ComposeResult:
        with Vertical(classes="panel"):
            yield Static("Show typed input?", classes="panel-title", markup=False)
            yield Static(self._label, markup=False)
            yield Static("", markup=False)
            yield Static("This shows what was typed in this session, and the login answers TSB recorded. A password "
                         "typed at a hidden prompt shows as typed.", id="input-text", markup=False)
            yield Static("", markup=False)
            yield Static("TSB records each read that serves typed input, with your login, as recording.replayed.",
                         markup=False)
            yield Static("", markup=False)
            with Horizontal(classes="buttons"):
                yield Choice("[ Show input ]  Enter", "show", id="input-show")
                yield Choice("[ Cancel ]", "cancel", id="input-cancel")

    def status_target(self) -> KeysTarget:
        return KeysTarget(self.KEYS_NAME, (Hint("⏎", "Show input"), Hint("Esc", "Cancel")))

    def on_choice_pressed(self, message: Choice.Pressed) -> None:
        message.stop()
        self.dismiss(message.choice.key == "show")

    def action_show(self) -> None:
        self.dismiss(True)


class NotShellNotice(_Dialog):
    """P22: a recording of another session type: its bytes may not be a terminal's. True to play it anyway."""

    DEFAULT_CSS = """
    NotShellNotice .panel { max-width: 72; }
    """
    BINDINGS: ClassVar[list[Binding]] = [Binding("escape", "close", "Close"), Binding("enter", "play", "Play")]
    KEYS_NAME = "notice"

    def __init__(self, terminal: Any, recording_id: str, session_type: str) -> None:
        super().__init__(terminal)
        self._id, self._type = recording_id, session_type

    def compose(self) -> ComposeResult:
        with Vertical(classes="panel"):
            article = "an" if self._type[:1].lower() in "aeiou" else "a"
            yield Static(f"{self._id} is {article} {self._type} session: its bytes may not be a terminal's.",
                         id="notice-text", markup=False)
            with Horizontal(classes="buttons"):
                yield Choice("[ Play it anyway ]", "play", id="notice-play")
                yield Choice("[ Back ]", "back", id="notice-back")

    def status_target(self) -> KeysTarget:
        return KeysTarget(self.KEYS_NAME, (Hint("⏎", "Play it anyway"), Hint("Esc", "Back")))

    def on_choice_pressed(self, message: Choice.Pressed) -> None:
        message.stop()
        self.dismiss(message.choice.key == "play")

    def action_play(self) -> None:
        self.dismiss(True)

