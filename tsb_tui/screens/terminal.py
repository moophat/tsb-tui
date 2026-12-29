"""Terminal — the workspace: the rail, the fleet sidebar, the canvas of the session in front and the status row,
over any number of attachments, each through its own `AttachmentPump` (the asyncio transport, run on Textual's
own loop: never the blocking `attach`).

Contract §11 makes the client the sole renderer, and the design makes the *session* the owner of the grid's
size (D3): this screen sizes each engine from `attached`, `prefix` and `size` frames, never from the window.
The window decides only how much of the grid the canvas shows (it pans), and, when the operator typed last and
`size.auto_request` is on, one debounced request to the session in front for a size that fits the window (D18,
terminal-size §4). The sidebar opening or closing, and a session coming to the front, take width from the
canvas and ask for nothing (D44). The pump is the only reader of each socket (DT17): every answer to a request
arrives through it like any other frame.

Several sessions (design §2.3, D33): one pump, engine and canvas per session open here. Only the one in front
is painted; the others are parsed and mark unseen output on their rail chip. Each attachment keeps its own
DT4 (b) state, so a background session never answers a query on behalf of a keyboard it does not hold.

The chrome (design §2.4, D43): the rail at the left, one status row below says who types and what can be done
now, each hint a click; Ctrl-\\ is the leader — `^\\` then a letter runs an action, `^\\ 1`-`^\\ 9` switch
session, `^\\` alone opens the Menu, `^\\ ^\\` sends the key itself. Every action is in the one table
(`model/actions.py`) and reaches here as `run_action_id`; dialogs read the models, never the socket.

Input (DT4): everything that leaves for a session leaves through `send_input(source, data)`. *Typed* input
(keys, paste) is the person's: it goes out when this client holds the keyboard or is one of the owner's clients
(the owner's typing takes the keyboard, 5.53) and, while `input.guard` is on, is otherwise suppressed here,
counted and logged (Frontend §9; typing-ownership CR3). *Derived* input (an answer to a query the session
asked, a focus report, a canvas mouse report) is nobody's typing, so it never takes the keyboard and is never
under the guard: it goes out only while this client holds the keyboard with no hand-off of its own in flight,
no stale choice pending and no dump being applied, and is otherwise dropped, never queued for later. Every key
reaches the session (D17), re-encoded for the session's modes by libghostty's own encoder (D34).
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
import time
import traceback
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from rich.style import Style
from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.containers import Container, Horizontal
from textual.css.query import NoMatches
from textual.geometry import Size
from textual.screen import Screen
from textual.strip import Strip
from textual.timer import Timer
from textual.widgets import Static
from tsb_contract_client import ApiError, AttachRefused

from .. import glyphs
from .._transport import ConnectionClosed, HandshakeError, HttpError, ProtocolError
from ..drive.prompt_pattern import ParseError, compile_pattern
from ..model import actions as A
from ..model import recordings as REC
from ..model.attachment import AttachmentPump, AttachmentState, PumpHooks, close_outcome
from ..model.countdown import format_duration, parse_timestamp
from ..model.events import TAP_RECORD, TAP_SLOT_CLOSED, EventLog
from ..model.fleet import (
    ENDED_STATES,
    MAX_CHIPS,
    Fleet,
    FleetPoller,
    FleetScan,
    display_id,
    is_attachable,
    live_record,
    others_by_target,
    session_rank,
    who_types,
)
from ..model.older import OlderPages, has_scrollback
from ..model.targets import (
    PAGE_LIMIT,
    Query,
    TargetRow,
    TargetsModel,
    as_text,
)
from ..term import (
    UnknownKey,
    VTBackend,
    encode_focus,
    encode_key,
    encode_mouse,
    encode_paste,
)
from ..term import ghostty as G
from ..term.search import SearchResult, reanchor, search
from ..term.selection import Selection
from ..theme import TermPalette, role_colours
from ..widgets.canvas import Canvas, Highlight
from ..widgets.older_rows import render_older
from ..widgets.rail import (
    ACT_ALERTS,
    ACT_BACK,
    ACT_CHIP,
    ACT_FLEET,
    ACT_MENU,
    ACT_MORE,
    ACT_NEEDS,
    ACT_NEW,
    ACT_VAULT,
    Rail,
    RailModel,
)
from ..widgets.sidebar import (
    CMD_ALERTS,
    CMD_BACK,
    CMD_CLOSE,
    CMD_DETAILS,
    CMD_END,
    CMD_FILTER,
    CMD_FOLD,
    CMD_FULL_VIEW,
    CMD_KEYS,
    CMD_MODE,
    CMD_NEW,
    CMD_PICK,
    CMD_RETRY,
    CMD_TAKE_BACK,
    CMD_WHOS_HERE,
    PANE_SESSIONS,
    PANE_TARGETS,
    RowTime,
    Sidebar,
    SidebarEntry,
    SidebarModel,
)
from ..widgets.stale_banner import StaleBanner
from ..widgets.status_row import (
    REFUSAL_TEXT,
    EndedStatus,
    Hint,
    KeysTarget,
    ReattachStatus,
    StatusInputs,
    StatusRow,
    frame_title,
    is_compact,
)
from . import prompts
from .chrome_dialogs import (
    ConfirmEndScreen,
    EventLogScreen,
    SearchPrompt,
    TextScreen,
    about_lines,
    event_log_lines,
    keys_lines,
    settings_lines,
)
from .fleet_view import (
    CMD_ENDED,
    CMD_MAP,
    CMD_MARK,
    CMD_MORE_TARGETS,
    CMD_OPEN_TARGET,
    CMD_RECORDINGS_MODE,
    CMD_RECORDINGS_MORE,
    CMD_RECORDINGS_QUERY,
    CMD_REPLAY,
    CMD_SAVE_LOGIN,
    CMD_TAB,
    CMD_TAB_CHANGED,
    CMD_TARGET_DELETE,
    CMD_TARGET_EDIT,
    CMD_TARGET_IMPORT,
    CMD_TARGET_NEW,
    GROUP_NEEDS,
    GROUP_RECORDINGS,
    GROUP_TARGETS,
    MORE_ROW,
    TAB_ALERTS,
    TAB_RECORDINGS,
    TAB_SESSIONS,
    TAB_TARGETS,
    FleetRow,
    FleetView,
    FleetViewModel,
    RowSource,
    TargetEntry,
)
from .prompts import (
    AlertStack,
    AnswerScreen,
    ConfirmKillScreen,
    EndedScreen,
    QuietBox,
    StaleLayer,
    StalePanel,
    alert_label,
    alert_raised,
    alert_text,
    ended_view,
)
from .replay_view import (
    NOT_FINALIZED,
    REPLAY_HINT,
    GoToDialog,
    InputConsentDialog,
    NotShellNotice,
    ReplayView,
)
from .size_dialog import SizeDialog
from .whos_here import WhosHereScreen

LOG = logging.getLogger("tsb_tui.terminal")

# The status row is one row (design §2.6). The auto size request subtracts it, and the rail's width,
# from the window; both come from knobs/constants rather than from whatever is mounted, so the request
# is the same before the rail exists and after.
STATUS_ROWS = 1

# What a 401 on the reattach path is told as (`_on_login_needed`, which has no exception of its own to show):
# the same words `notify_api_error` uses for a 401 anywhere.
REATTACH_LOGIN_GONE = "the login this client held no longer works"

# The Menu is Textual's command palette (D10); while it is open the keys are its own (D14).
MENU_KEYS = KeysTarget("menu", (Hint("↑↓", "choose"), Hint("⏎", "run"), Hint("type", "to find"),
                                Hint("Esc", "close")))

# The sidebar's, the full view's and Pan's own keys as status-row hints are `sidebar:<command>`,
# `fleet_view:<command>` and `pan:<move>`: each a click (D11), none an action of the table.
SIDEBAR_HINT = "sidebar:"
RAIL_HINT = "rail:"
FLEET_VIEW_HINT = "fleet_view:"
TARGETS_UNAVAILABLE = "the inventory is unavailable"
# Either right writes targets: `target.edit` a shared one, `target.private` the caller's own (target-write).
TARGET_WRITE_RIGHTS = frozenset({"target.edit", "target.private"})
PAN_HINT = "pan:"
# the scroll view's own keys as status-row hints: `scroll:up`, `scroll:down`, `scroll:search`, `scroll:select`,
# `scroll:copy`, `scroll:done`
SCROLL_HINT = "scroll:"
# What the scroll view says when it drops a key it does not use: nothing reaches the session while it is open.
SCROLL_DROPPED_NOTE = "Esc to return to live, then type"
NO_SCROLLBACK_NOTE = "this session keeps no scrollback at the broker, so there is nothing older to load"
NO_OLDER_NOTE = "nothing older: the broker serves no output before this"
RECONNECT_DROPPED_NOTE = "Not sent: reconnecting to TSB. Type it again once the session is back."
SEARCH_NONE_YET = "no search yet: / to search"
SEARCH_NOT_OLDER = "no older match"
SEARCH_NOT_NEWER = "no newer match"
SEARCH_HISTORY_MOVED = "the history moved; searching from the view"
SELECT_NOTHING = "nothing selected: v to select"
SELECT_MOVED = "the history moved under the selection; select again"
COPY_BLANK = "nothing to copy: the selection is blank"
COPY_OFF = "copying is off (copy.osc52); use your terminal's own selection with the mouse off or Shift held"
SCROLL_DROPPED = "scroll_view"  # the reason the event log gives for input dropped while the view is open
# The wheel's two buttons in xterm's numbering, which the canvas reports as it has them.
WHEEL_UP, WHEEL_DOWN = 4, 5

# Where a byte string came from (DT4). The first two are typed by the person; the rest are derived.
SOURCE_KEY = "key"
SOURCE_PASTE = "paste"
SOURCE_REPLY = "reply"  # the engine's answer to a query the session asked (WRITE_PTY, DEVICE_ATTRIBUTES)
SOURCE_FOCUS = "focus"
SOURCE_MOUSE = "mouse"
_TYPED = frozenset({SOURCE_KEY, SOURCE_PASTE})
_DRIVE_GATE = object()
# The grid's tracked mark for the text since this client's last typed input (`SessionSlot.mark_input`).
MARK_INPUT = "input"

# Event-log kinds for input this screen did not send (the operator reads how a state arrived, D22).
KIND_INPUT_SUPPRESSED = "input_suppressed"  # typed input held back by the guard (DT4 a)
KIND_INPUT_DROPPED = "input_dropped"  # derived input, or a key the encoder has no name for (DT4 b)

# Why a reattach is under way, by the close that started it (F12, G7).
_REATTACH_WHY = {
    "detached": "the broker closed this view; the session lives on",
    "transport_lost": "the connection to the broker was lost; the session lives on",
}

# What each stale choice is called in a toast about who chose it (the choice's own contract text is
# long; the operator already read it in the dialog).
_STALE_CHOSEN = {"wiggle": "redraw the screen", "ctrl_l": "send Ctrl-L",
                 "continue": "keep going without a redraw", "fresh_session": "start a fresh session"}

# How the keyboard reached the client that holds it, as the sidebar's details say it (the `token` frame's reason).
_HOW_HELD = {"handoff": "handed over", "takeover": "taken by its owner", "attach": "attached",
             "detach": "its holder left", "owner": "the owner gave it", "release": "released to it"}
_ENDS_BY_WORD = {"idle": "idle", "unattended": "unattended", "link_timeout": "link"}
# What a session that needs you says in the full view's Needs you block (mockup F1's own wording where it draws one).
_NEEDS_NOTES = {
    "link_timeout": "not answering · ends in {clock}",
    "idle": "ends in {clock} (idle) · any byte keeps it",
    "unattended": "ends in {clock} (unattended) · any input from a client keeps it",
    "unreachable": "unreachable · input refused · not ended",
    "asks": "asks you a question",
    "stale": "the screen may be stale · a choice is waiting",
}
_STATE_CELLS = {"live": ("● live", "ok"), "detached": ("○ detached", "muted"),
                "unreachable": ("◌ unreachable", "warn"), "killed": ("✕ killed", "danger"),
                "terminated": ("✕ terminated", "danger")}


def age_text(seconds: float) -> str:
    """How long ago, in the sidebar's one or two characters of unit: `41s`, `3m`, `2h`, `4d`."""
    total = max(int(seconds), 0)
    for limit, unit, size in ((60, "s", 1), (3600, "m", 60), (86400, "h", 3600)):
        if total < limit:
            return f"{total // size}{unit}"
    return f"{total // 86400}d"


def end_refused_text(label: str) -> str:
    """What the core's 403 on ending a session means to the person, and to drive's `refused`."""
    return f"Only the owner of {label}, or an admin, can end it."


@dataclass(eq=False)
class SessionSlot:
    """One session open here: its engine and canvas, its pump once it has attached, and what this screen tracks
    for it. Slots are in the order they were opened, which is their number on the rail."""

    session_id: str
    canvas: Canvas
    record: dict[str, Any] | None = None  # the record it was opened from, until the first `attached`
    recording_bar: bool = False  # a later attach (D24): the recording text shows in the status row
    pump: AttachmentPump | None = None
    worker: Any = None
    attach_started: bool = False
    leaving: bool = False
    closed: bool = False
    # True between a `prefix` frame and its dump: the grid is about to be rebuilt at the prefix's geometry, so a
    # size seen in that window waits for the dump (session-attach R13).
    awaiting_dump: bool = False
    ended: prompts.EndedView | None = None  # the end state once the pump has stopped for good (F10)
    ended_dialog_shown: bool = False
    bar_until: float = 0.0
    refusals_seen: int = 0
    was_ending: bool = False
    keys_not_sent: bool = False  # typed keys the guard held back since the keyboard last moved
    input_notice: str = ""  # typed input dropped while this attachment was unavailable; cleared on attach
    unseen: bool = False  # output arrived while it was not in front (the chip's `•`)
    after_attach: list[Callable[[SessionSlot], Any]] = field(default_factory=list)
    # `tsb-tui drive`'s `read reply` is the text since this client's last input here: while set, each typed input marks
    # the grid's cursor just before it is written. A person's TUI leaves it off, so typing pays nothing for it.
    mark_input: bool = False
    # The pages the scroll view loaded above this session's screen (`Load older`), for the attachment they sit above.
    older: OlderPages | None = None
    # Why this session was left, when it was (an attach that failed, a detach): the sentence the operator was told.
    left: str | None = None
    device_login: Any = None
    device_gate: bool = False
    device_size_pending: bool = False
    # The socket the device login handed over, and the pump's coroutine before its worker ever ran: once the slot
    # closes without a pump, the close owns both (the worker's cancel never reaches a task that never stepped).
    device_attachment: Any = None
    attach_coro: Any = None
    login_status: str = ""
    login_status_until: float = 0.0
    # The one line the session frame shows when the keyboard moved to this client, and when it stops showing.
    keyboard_notice: str = ""
    keyboard_notice_until: float = 0.0

    @property
    def target(self) -> str:
        state = self.pump.state if self.pump is not None else None
        return ((state.session.get("target_id") if state is not None else None)
                or (self.record or {}).get("target_id") or self.session_id)


# The session frame takes two columns of border and two of padding, and two rows of border.
FRAME_COLUMNS = 4
FRAME_ROWS = 2


class SessionFrame(Container):
    """The session's frame. It refreshes the title after its final layout width, and a click on its top border (the
    title) opens Who's here, as the pill on the status row did."""

    def on_resize(self, event: events.Resize) -> None:
        self.call_after_refresh(self.screen.refresh_status)

    def on_click(self, event: events.Click) -> None:
        # Only a click on the frame's own top border opens Who's here. A click bubbles up from a child (the canvas)
        # with coordinates relative to that child, so `event.y == 0` alone is the canvas's first row, not the border;
        # the event's widget is the frame itself only when the pointer is on the frame (its border), not on a child.
        if event.widget is self and event.y == 0 and self.screen.front is not None:
            event.stop()
            self.screen.run_worker(self.screen.run_action_id("who"), exclusive=False)


class TerminalScreen(Screen):
    DEFAULT_CSS = """
    /* The screen's list is the one Textual uses (the outermost declaration wins): alerts, last, draws on top. */
    TerminalScreen { layers: base overlay alerts; }
    #body { layer: base; height: 1fr; width: 1fr; }
    #canvases { width: 1fr; height: 1fr; layers: base overlay alerts; padding: 0 1; }
    Canvas { layer: base; }
    StatusRow { layer: base; }
    """
    AUTO_FOCUS = ""

    def __init__(self, session_id: str | None = None, *, recording_bar: bool = False) -> None:
        super().__init__()
        # A session to open as the screen mounts, as the gate's Attach does (design G2).
        self._first_session = session_id
        self._first_recording_bar = recording_bar
        self.slots: list[SessionSlot] = []
        self._front: SessionSlot | None = None
        self._stale_layer: StaleLayer | None = None
        self._stale_banner: StaleBanner | None = None
        self._stale_panel: StalePanel | None = None
        self._quiet_box: QuietBox | None = None
        self._alert_stack: AlertStack | None = None
        self._stop_alert_watch: Any = None
        self._last_stale: tuple[str | None, str | None] = (None, None)
        self._leaving = False
        self._unmounted = False
        # Sign-out marks logout as begun on its first step (`detach_all`); a poll reply that lands after that is
        # dropped, so a late reply never advances a workspace being signed out of.
        self._logout_began = False
        self._freeing: set[asyncio.Task[None]] = set()
        self._auto_timer: Timer | None = None
        # The session that was in front when the window last changed: the pending debounced request
        # belongs to it, and is dropped if another session comes to the front before it fires (D44).
        self._auto_slot: SessionSlot | None = None
        self._window: Size | None = None  # the outer window as of its last change (the app's first size is the baseline)
        # Input this screen held back, for the status row to say so (phase 5): typed keys and paste
        # the guard suppressed, and derived input DT4 (b) dropped.
        self.suppressed_inputs = 0
        self.dropped_inputs = 0
        # Writes started from a callback that cannot await (a reply, a focus report), kept so they
        # are neither collected mid-flight nor left running after the screen goes.
        self._writes: set[asyncio.Task[None]] = set()
        # Socket closes survive unmount and belong to sign-out's detach barrier.
        self._attachment_closes: set[asyncio.Task[None]] = set()
        self.status: StatusRow | None = None
        self.rail: Rail | None = None
        self.sidebar: Sidebar | None = None
        self.fleet_view: FleetView | None = None
        # The replay view (E5 phase 23): one recording at a time, a full view beside the rail; and the Recordings tab's
        # pages, kept while a replay opened from them is in front, so Esc comes back to the same list.
        self.replay_view: ReplayView | None = None
        self.recordings = REC.RecordingsList()
        self._recordings_mine = False
        self._recordings_keep = False
        self._replay_origin: str | None = None
        self._replay_lookup: object | None = None  # the ended row's record lookup still awaited, if any
        # What the sidebar was doing when the full view opened, so `Esc` returns to it: (it was open, it had the keys).
        self._sidebar_before_view: tuple[bool, bool] = (False, False)
        self._pan_mode = False  # `^\ v`: the arrow keys move the window over the grid
        # `^\ [`: PageUp, PageDown and the wheel move the front session's viewport through its scrollback. Only the
        # session in front is ever scrolled; every way off it puts the viewport back at the bottom.
        self._scroll_mode = False
        self._older_tasks: set[asyncio.Task[None]] = set()  # each holds its pager's `busy` until it ends
        # What the status row says in place of the position, since the view last moved: why a key did nothing.
        self._scroll_notice: str | None = None
        # The last query's result while the view is open, and the key (row, start) of the match the view stands on.
        self._search: SearchResult | None = None
        self._search_at: tuple[int, int] | None = None
        self._search_text = ""  # the text of that match's row, to find the row again once the engine drops rows
        # The lines selected in the view, and the row a pressed button went down on while a drag may begin from it.
        self._selection: Selection | None = None
        self._drag_from: int | None = None
        self._dragged = False
        # The dialogs open over this screen, innermost last; each has `sync()` and `status_target()`.
        self.dialogs: list[Any] = []
        # A dialog opened for the session in front is recorded here against that session's id, so a session's
        # end pops only its own dialogs and leaves the operator's unrelated ones open. Keyed by the pushed
        # screen; pruned when a screen leaves the stack.
        self._dialog_session: dict[Any, str] = {}
        # The ended front slot whose ended screen is deferred behind an unrelated dialog that was open: it comes
        # up when that dialog closes, and only if this session is still the front one then.
        self._deferred_end_slot: SessionSlot | None = None
        self._menu_open = False
        self._leader_pending = False
        self.fleet: Fleet | None = None
        self.poller: FleetPoller | None = None
        # The rail and the sidebar are rebuilt once per refresh of the screen: a trigger marks the model dirty and
        # schedules the rebuild with the app's own after-refresh hook, so poll, alerts, focus and attach that land
        # in one refresh run it once. `_sync_fleet_widgets` is the rebuild itself.
        self._fleet_dirty = False
        self._fleet_flush = False  # `call_after_refresh` answers True/False, not a Timer
        # The Targets tab's inventory, its query's refusal, whether a next page is on its way, and the timer that
        # reads it again while the tab is shown.
        self.targets = TargetsModel()
        # The targets loaded before the full view last emptied the model: the Recordings tab, `target:` and the
        # replay's title name targets from them, overlaid by what has loaded since (P21, M2; ruled 12-24).
        self._known_targets: dict[str, Mapping[str, Any]] = {}
        self._targets_query_error = ""
        self._target_select: str | None = None
        # The page request in flight: its generation and cursor. Only its own reply may clear it or append.
        self._targets_page: tuple[int, str] | None = None
        # A foreground first page is in flight from its send to its reply (rule 1, 2026-11-23): a tick starts
        # nothing while it is, so no staging pass overlaps the first load and an older reply cannot replace a newer.
        self._targets_foreground = False
        # A background refresh stages its pages here, apart from the published `self.targets`, until its last page
        # lands (rule 2, 2026-11-22). A tick that finds it set starts nothing; a foreground read drops it.
        self._targets_staging: TargetsModel | None = None
        self._targets_timer: Timer | None = None

    # -- the session in front, and what the rest of the screen asks of it --

    @property
    def front(self) -> SessionSlot | None:
        return self._front

    @property
    def scroll_view_open(self) -> bool:
        return self._scroll_mode

    @property
    def pump(self) -> AttachmentPump | None:
        return self._front.pump if self._front is not None else None

    @property
    def canvas(self) -> Canvas | None:
        return self._front.canvas if self._front is not None else None

    @property
    def backend(self) -> VTBackend:
        assert self.canvas is not None, "no session is in front"
        return self.canvas.backend

    @property
    def session_id(self) -> str:
        return self._front.session_id if self._front is not None else (self._first_session or "")

    @property
    def ended(self) -> prompts.EndedView | None:
        return self._front.ended if self._front is not None else None

    @property
    def keys_not_sent(self) -> bool:
        return self._front is not None and self._front.keys_not_sent

    @keys_not_sent.setter
    def keys_not_sent(self, value: bool) -> None:
        if self._front is not None:
            self._front.keys_not_sent = value

    @property
    def leader_pending(self) -> bool:
        """The next key is the leader's (a letter, or the second character of `:q`), not the focused widget's."""
        return self._leader_pending

    def slot_for(self, session_id: str) -> SessionSlot | None:
        return next((slot for slot in self.slots if slot.session_id == session_id), None)

    def slot_of(self, canvas: Canvas) -> SessionSlot | None:
        return next((slot for slot in self.slots if slot.canvas is canvas), None)

    def apply_look(self, palette: TermPalette) -> None:
        """A run-time look switch (B4): give every canvas the new palette, then rebuild the rail, sidebar,
        fleet view and status row's style tables from the config now in force. The status row is absent when
        `status.show` is false. New canvases already take `app.palette`, so they need no restyle."""
        cfg = self.app.cfg
        for slot in self.slots:
            slot.canvas.set_palette(palette)
        if self.rail is not None:
            self.rail.apply_theme(cfg)
        if self.sidebar is not None:
            self.sidebar.apply_theme(cfg)
        if self.fleet_view is not None:
            self.fleet_view.apply_theme(cfg)
        if self.replay_view is not None:
            self.replay_view.apply_theme(cfg)
        if self.status is not None:
            self.status.apply_theme(cfg)

    # -- layout --

    def compose(self) -> ComposeResult:
        cfg = self.app.cfg
        self.rail = Rail(cfg)
        self.sidebar = Sidebar(cfg, leader=cfg["keys.leader"])
        self.fleet_view = FleetView(cfg, leader=cfg["keys.leader"])
        self.fleet_view.target_records = lambda: self.targets.records
        self.replay_view = ReplayView(cfg, leader=cfg["keys.leader"])
        self._stale_panel = StalePanel(self)
        self._stale_layer = StaleLayer(self._stale_panel)
        self._stale_banner = StaleBanner(cfg)
        self._quiet_box = QuietBox(self)
        self._quiet_box.display = False
        self._alert_stack = AlertStack(self)
        self._alert_stack.display = False
        # The overlays live in the canvas area, so a dialog over the session leaves the rail on screen (mockup A1).
        self._no_session_card = Static("No live sessions · n new session · F1 menu", id="no-session-card",
                                       markup=False)
        self._no_session_card.display = False
        self._no_session_card.styles.content_align = ("center", "middle")
        canvases = SessionFrame(self.fleet_view, self.replay_view, self._stale_layer, self._stale_banner, self._quiet_box,
                                self._alert_stack, self._no_session_card, id="canvases")
        canvases.styles.border = ("solid", role_colours(cfg)["border_on_surface"])
        with Horizontal(id="body"):
            if cfg["rail.side"] == "left":
                yield self.rail
                yield self.sidebar
                yield canvases
            else:
                yield canvases
                yield self.sidebar
                yield self.rail
        if cfg["status.show"]:
            self.status = StatusRow(cfg, keys_only=True)
            self.status.styles.dock = cfg["status.position"]
            yield self.status

    def on_mount(self) -> None:
        # Only the outer terminal's own focus change is a focus report (DT4 b): `app_focus` flips on
        # the terminal's FocusIn/FocusOut and on nothing else, where a widget's or a dialog's focus
        # never touches it.
        self.watch(self.app, "app_focus", self._on_outer_focus, init=False)
        self.app.screen_change_signal.subscribe(self, lambda _: self.call_later(self._complete_deferred_end),
                                              immediate=True)
        self._stop_alert_watch = self.app.watch_alerts(self._alerts_changed)
        self.set_interval(1.0, self._tick)
        cfg = self.app.cfg
        # `watch.held`: "manual" is the one value built (D47), so this screen attaches by itself to none of the
        # sessions another login holds: an attach costs a client, and one redraw wiggle on that session's screen.
        self.watch_held = cfg["watch.held"]
        self.fleet = Fleet.from_config(cfg, own_user=self._me())
        self.poller = FleetPoller.from_config(self.app.client, cfg, on_reply=self._poll_reply,
                                              on_error=self._poll_failed)
        self._chrome_width = self.app.size.width
        self._layout_chrome()
        self._sync_alerts()
        if self._first_session is not None:
            self._add_slot({"id": self._first_session}, recording_bar=self._first_recording_bar)
        elif cfg["sidebar.open_when_no_session"]:
            # The poller's own first poll, just below, is the read. After login the keys land in the Targets filter.
            self.open_sidebar(refresh=False, pane=PANE_TARGETS, editing=True)
        self.poller.start()
        self._fetch_targets(quiet=True)  # the first load after login is a foreground read: page-by-page publishing,
        # and its failure raises no toast unless it is a 401 — the next tick reads again (rule 2, 2026-11-23)
        self.refresh_status()

    def on_unmount(self) -> None:
        # Anything still in flight must not touch a closed engine: flag first, then cancel, then free.
        self._unmounted = True
        self._targets_staging = None  # a staging pass outstanding at unmount applies nothing (rule 2, 2026-11-23)
        if self._auto_timer is not None:
            self._auto_timer.stop()
        self._stop_targets_timer()
        if self.replay_view is not None:
            self.replay_view.close()
        self._cancel_leader()
        if self._stop_alert_watch is not None:
            self._stop_alert_watch()
        if self.poller is not None:
            self.poller.stop()
        for write in self._writes:
            write.cancel()
        for task in list(self._older_tasks):
            task.cancel()  # a load in the middle of its walk makes no further request; its done callback frees the pager
        for slot in self.slots:
            self._release_slot(slot)
        self.slots.clear()

    def on_descendant_focus(self, event: events.DescendantFocus) -> None:
        """The sidebar took the keys (or the session got them back): the status row says where they go (D14)."""
        if self._scroll_mode and (self._sidebar_has_keys() or self._view_has_keys() or self._rail_has_keys()):
            self.close_scroll_view()  # the view's keys are not what they go to now
        self.refresh_status()

    def on_descendant_blur(self, event: events.DescendantBlur) -> None:
        self.refresh_status()

    def _me(self) -> str | None:
        """The login this client acts as: the app's (set at login), else the user an attachment learned."""
        if self.app.username:
            return self.app.username
        return next((slot.pump.state.user for slot in self.slots
                     if slot.pump is not None and slot.pump.state.user), None)

    def _window_width(self) -> int:
        return getattr(self, "_chrome_width", self.app.size.width)

    @property
    def compact(self) -> bool:
        """The chrome is compact (the phone's): by `view.chrome` and the window's width (design §2.6)."""
        return is_compact(self.app.cfg["view.chrome"], self._window_width())

    def _sidebar_width(self) -> int:
        """D42: 32 columns, 30 on a phone, 42 from `sidebar.wide_from` columns."""
        cfg = self.app.cfg
        if self._window_width() == 80:
            return 28
        if self.compact:
            return int(cfg["sidebar.width_phone"])
        if self._window_width() >= cfg["sidebar.wide_from"]:
            return int(cfg["sidebar.width_wide"])
        return int(cfg["sidebar.width"])

    def _rail_edge(self) -> bool:
        """The one rule for the rail's width (design §2.6): a compact window with `rail.phone = edge` shows the
        rail as one cell. `_layout_chrome` sets the widget's width from it, `_sync_fleet_widgets` gives the model
        its `edge`."""
        return self.compact and self.app.cfg["rail.phone"] == "edge"

    def _layout_chrome(self) -> None:
        """The rail and the sidebar take the width the window gives them. Nothing here asks for a size (D44)."""
        if self.sidebar is None or self.rail is None:
            return
        self.rail.set_window_width(self._window_width())
        if self.app.cfg["rail.width"] != 4:
            # The knob overrides the responsive width: rebuild the rows for it, not only set the widget's width
            # after the rows were built for the responsive width.
            self.rail.set_width(int(self.app.cfg["rail.width"]))
        self.sidebar.set_window_width(self._window_width())
        self.sidebar.set_width(self._sidebar_width())
        # The rail takes its width here, not when its model lands: a deferred rebuild must not leave the first
        # layout with an unbounded rail, which squeezes the canvas to one column and puts that size in the
        # `attach` frame (DT16). The same rule `_sync_fleet_widgets` gives the model.
        self.rail.styles.width = 1 if self._rail_edge() else self.rail.rail_width
        if self.fleet_view is not None:
            self.fleet_view.set_window_width(self._window_width())
        self._mark_fleet_dirty()

    # -- the sidebar --

    @property
    def sidebar_open(self) -> bool:
        return self.sidebar is not None and bool(self.sidebar.display)

    def open_sidebar(self, group: str | None = None, *, focus: bool = True, refresh: bool = True,
                     pane: str | None = None, editing: bool = False) -> None:
        """The rail widens in place into the sidebar. It takes width from the canvas, which pans: no request goes
        to any session (D44). Opening it reads the fleet again (a read, session-list step 3), unless the poller has
        only just started."""
        if self.sidebar is None or self.rail is None:
            return
        if self.view_open:
            self.close_fleet_view(restore_sidebar=False)  # the sidebar is the other way to the same list
        self.rail.display = True
        self.sidebar.display = True
        if not self.targets.fetched and not self.view_open:
            self._fetch_targets(background=True)  # the full view empties the shared model; the panel reads it again
        self._layout_chrome()
        if refresh:
            self._refresh_fleet()
        if group is not None:
            if self._fleet_dirty:
                # The rows the sidebar has are from before the last poll; selecting from them picks a row that is
                # gone. Run the pending rebuild first, so the group's first row is the current one.
                self._sync_fleet_widgets()
            self.sidebar.select_group(group)
        if focus:
            if pane is None:
                self.sidebar.focus()
            else:
                self.sidebar.focus_pane(pane, editing=editing)
        self.refresh_status()

    def close_sidebar(self) -> None:
        if self.sidebar is None or self.rail is None:
            return
        self.sidebar.display = False
        self.rail.display = True
        if not self._rail_has_keys():  # the rail keeps the keys it had: Enter on a row there opens the panel again
            self.set_focus(None)
        self.refresh_status()

    def toggle_sidebar(self) -> None:
        if self.sidebar_open:
            self.close_sidebar()
        else:
            self.open_sidebar()

    def open_needs_you(self) -> None:
        """The rail's Sessions row: the sessions that need you are the full view's (the panel lists only the sessions
        open here), so the view opens on the first of them."""
        view = self.fleet_view
        if view is None:
            return
        self.open_fleet_view(TAB_SESSIONS)
        if self._fleet_dirty:
            self._sync_fleet_widgets()
        first = next((row for row in view.layout.rows if row[0] == GROUP_NEEDS), None)
        if first is not None:
            view.selected = first
            view._relayout()

    def _sidebar_has_keys(self) -> bool:
        return self.sidebar_open and self.sidebar is not None and self.sidebar.has_focus

    def _rail_has_keys(self) -> bool:
        return self.rail is not None and self.rail.has_focus

    # -- the focus chain: Rail, Targets list, Sessions list; the canvas is outside it --

    @property
    def focus_owner(self) -> str:
        """Where the keys are: `rail`, `targets` or `sessions` (the side panel's two lists), `full view`, or
        `canvas`, the session in front (also what is left when nothing in the chrome has them)."""
        if self.rail is not None and self.rail.has_focus:
            return "rail"
        if self._sidebar_has_keys():
            return self.sidebar.pane
        if self._view_has_keys():
            return "full view"
        if self._replay_has_keys():
            return "replay"
        return "canvas"

    def _chain_stops(self) -> list[str]:
        """The stops Tab walks: the rail, then the two lists of the side panel while it is open."""
        return ["rail", PANE_TARGETS, PANE_SESSIONS] if self.sidebar_open else ["rail"]

    def focus_stop(self, stop: str) -> None:
        """Give the keys to one stop of the chain: the rail, or one list of the side panel (a folded list opens)."""
        if stop == "rail":
            if self.rail is not None:
                self.rail.focus()
        elif self.sidebar is not None:
            self.sidebar.focus_pane(stop)
        self.refresh_status()

    def chain_step(self, widget: Any, step: int) -> None:
        """Tab (`step` 1) and Shift+Tab (-1) from a stop of the chain. The rail is one stop however many rows it has;
        the canvas is no stop (Tab and Esc there are the session's)."""
        stops = self._chain_stops()
        here = "rail" if widget is self.rail else getattr(widget, "pane", PANE_SESSIONS)
        if here not in stops:
            return
        self.focus_stop(stops[(stops.index(here) + step) % len(stops)])

    def return_to_canvas(self) -> None:
        """Esc in a list or on the rail: the keys go back to the session open here; with none open nothing happens."""
        if self._front is not None:
            self.set_focus(None)
            self.refresh_status()

    # -- the full Fleet view (D7, D8): the sidebar's long form, with the rail still beside it --

    @property
    def view_open(self) -> bool:
        return self.fleet_view is not None and bool(self.fleet_view.display)

    def _view_has_keys(self) -> bool:
        return self.view_open and self.fleet_view is not None and self.fleet_view.has_focus

    def open_fleet_view(self, tab: str | None = None, *, for_visit: bool = False) -> None:
        """Show the full view over the canvas, the rail beside it (mockup F1). Opening it asks no session for
        anything (D44); the sidebar, if it was open, steps back to the rail and returns when the view closes."""
        view = self.fleet_view
        if view is None or self.rail is None:
            return
        if self.replay_open:
            self.close_replay(back=False)  # another full view closes the replay (P2)
        if self.view_open:
            if tab is not None:
                view.open_for_visit(tab) if for_visit else view.set_tab(tab)
            view.focus()
            self.refresh_status()
            return
        self._sidebar_before_view = (self.sidebar_open, self._sidebar_has_keys())
        if self.sidebar_open:
            self.close_sidebar()
        if self.targets.fetched:
            self._known_targets = dict(self.targets.records)  # what the model held, before it is emptied
        self.targets.reset()
        self._targets_query_error = ""
        self._targets_page = None
        self._targets_staging = None  # opened afresh: a foreground read drops any staging pass in flight
        view.set_window_width(self._window_width())
        view.display = True
        view.reset()  # afresh at the current size: the rows rule 6 selects from are the ones laid out here
        self._sync_fleet_widgets()  # the model must be set before `set_tab` below: the tabs come from it
        self._refresh_fleet()
        if tab is not None:
            view.open_for_visit(tab) if for_visit else view.set_tab(tab)
        view.focus()
        self.refresh_status()

    def close_fleet_view(self, *, restore_sidebar: bool = True) -> None:
        """`Esc`: back to the session it came from, and to the sidebar if that is where it was opened."""
        self._replay_lookup = None
        view = self.fleet_view
        if view is None or not view.display:
            return
        view.display = False
        self._stop_targets_timer()
        self.set_focus(None)
        was_open, had_keys = self._sidebar_before_view
        self._sidebar_before_view = (False, False)
        if restore_sidebar and was_open:
            self.open_sidebar(focus=had_keys, refresh=False)
        self.refresh_status()

    # -- the replay view and the Recordings tab (E5 phase 23; the replay design, revision 2) --

    @property
    def replay_open(self) -> bool:
        return self.replay_view is not None and self.replay_view.is_open

    def _replay_has_keys(self) -> bool:
        return self.replay_open and self.replay_view is not None and self.replay_view.has_focus

    def do_recordings(self) -> None:
        """`^\\ P`: the Recordings tab of the full view (P1; `P`, not `p`, which the Targets tab's Map… holds), even when
        the saved `fleet_view.tabs` leaves it out: then it is shown for this visit."""
        self.open_fleet_view(tab=TAB_RECORDINGS, for_visit=True)

    def _loaded_targets(self) -> dict[str, Mapping[str, Any]]:
        """The targets the TUI has loaded: those held before the full view emptied the model, overlaid by what the model
        holds now. No request is sent for them (P21, M2)."""
        return {**self._known_targets, **self.targets.records}

    def _target_names(self) -> dict[str, str]:
        """The target names the TUI already knows; no request is sent for them (P21)."""
        return {tid: str(record.get("name") or tid) for tid, record in self._loaded_targets().items()}

    def _recording_label(self, recording_id: str) -> str:
        """A recording's id as the Recordings tab's row shows it: its shortest unique prefix among the recordings
        listed (D27). The replay's title, status row and dialogs name it so, so one recording has one form."""
        listed = [str(record.get("id", "")) for record in self.recordings.records]
        return display_id(recording_id, [recording_id, *listed], self.app.cfg["sessions.id_min_hex"])

    def _relabel_open_replay(self) -> None:
        """The open replay names its recording as the Recordings tab's rows do. An accepted list response that changed
        the recordings listed can change that shortest unique prefix, so the label follows it before the title and
        status refresh; an unchanged set gives the same label."""
        view = self.replay_view
        if self.replay_open and view is not None and view.record is not None:
            view.id_label = self._recording_label(str(view.record.get("id", "")))

    def replay_session(self, session_id: str, *, origin: str | None) -> None:
        """`⏎ Replay` on an ended row (P29): a session's id is its recording's id, so ask TSB for that record first."""
        client, generation = self.app.client, self.app._login_gen
        lookup = self._replay_lookup = object()

        def done(record: dict) -> None:
            # Opened only while still awaited: a session brought forward or the full view closed meanwhile drops it.
            if lookup is self._replay_lookup and generation == self.app._login_gen and not self._unmounted:
                self._replay_lookup = None
                self.open_replay(record, origin=origin)

        def failed(exc: BaseException) -> None:
            if isinstance(exc, ApiError) and exc.code == "recording_not_found":
                self.app.toast(NOT_FINALIZED.format(id=display_id(session_id, [session_id])), title="Replay",
                               severity="warning")
            elif isinstance(exc, ApiError) and exc.status == 401:
                self.app.notify_api_error(exc, client=client, generation=generation)
            else:
                sentence, _ = REC.list_failure(exc)
                self.app.toast(sentence, title="Replay", severity="error")

        self.app.call_api(client.recording, session_id, on_done=done, on_error=failed)

    def open_replay(self, record: Mapping[str, Any], *, origin: str | None, play: bool = True,
                    confirmed: bool = False) -> None:
        """Open `record` in the replay view. A recording of another session type is played only past a notice (P22)."""
        if self.replay_view is None:
            return
        session_type = str(record.get("session_type") or "")
        if session_type != "shell" and not confirmed:
            def answered(go: bool | None) -> None:
                if go:
                    self.open_replay(record, origin=origin, play=play, confirmed=True)
            label = self._recording_label(str(record.get("id")))
            self.app.push_screen(NotShellNotice(self, label, session_type), answered)
            return
        if self.view_open:
            self._recordings_keep = origin == "recordings"
            self.close_fleet_view(restore_sidebar=False)
        self._replay_origin = origin
        client, generation = self.app.client, self.app._login_gen
        view = self.replay_view
        try:
            view.open(record, client=client, generation=generation, permissions=self.app.permissions,
                      target_name=self._target_names().get(str(record.get("target_id")), ""),
                      id_label=self._recording_label(str(record["id"])), origin=origin, play=play)
        except ValueError as exc:
            self.app.toast(str(exc), title="Replay", severity="error")
            return
        self.run_worker(self._refresh_replay_permissions(client, generation), exclusive=False)
        self.refresh_status()

    async def _refresh_replay_permissions(self, client: Any, generation: int) -> None:
        """OQ-7 (a): opening the view re-reads `GET /auth/me`; the input toggle follows that answer. Only the newest
        read of a login is applied, as the Accounts screen's are (`app._perm_seq`)."""
        seq = self.app._perm_seq.get(generation, 0) + 1
        self.app._perm_seq[generation] = seq
        try:
            me = await asyncio.to_thread(client.me)
        except ApiError as exc:
            if exc.status == 401 and self.app._perm_seq.get(generation) == seq:
                self.app.notify_api_error(exc, client=client, generation=generation)
            return
        except (HttpError, OSError):
            return
        if generation != self.app._login_gen or client is not self.app.client:
            return
        if self.app._perm_seq.get(generation) != seq:
            return  # a newer read for this login was sent: its answer has the say
        self.app.permissions = frozenset(me.get("permissions") or ())
        if self.replay_view is not None and self.replay_view.is_open:
            self.replay_view.permissions = self.app.permissions
            self.replay_view.changed()

    def close_replay(self, *, back: bool = True) -> None:
        """Leave the replay (P2). With `back`, go back where it was opened: the Recordings tab, the full view, or the
        session in front."""
        view = self.replay_view
        if view is None or not view.is_open:
            return
        opened = str((view.record or {}).get("id") or "")
        view.close()
        self.set_focus(None)
        origin, self._replay_origin = self._replay_origin, None
        if back and origin == "recordings":
            self._recordings_keep = True
            self.open_fleet_view(tab=TAB_RECORDINGS, for_visit=True)  # back where it was opened (P2), shown or not
            if self.fleet_view is not None:
                self.fleet_view.recording_query = self.recordings.query_text
                self.fleet_view.selected = (GROUP_RECORDINGS, opened)
                self._mark_fleet_dirty()
        elif back and origin == "fleet":
            self.open_fleet_view()
        self.refresh_status()

    def on_replay_view_command(self, message: ReplayView.Command) -> None:
        message.stop()
        view = self.replay_view
        if view is None or view.record is None:
            return
        if message.name == "close":
            self.close_replay()
        elif message.name == "goto":
            def chosen(point: tuple[str, int] | None) -> None:
                if point is not None and view.player is not None:
                    view.player.request_seek(*point)
                    view.changed()
            self.app.push_screen(GoToDialog(self, view.record), chosen)
        elif message.name == "input_dialog":
            label = f"{view.target_name or view.record.get('target_id')} · {view.id_label}"

            def answered(show: bool | None) -> None:
                if show:
                    view.input_on()
            self.app.push_screen(InputConsentDialog(self, label), answered)

    def _recording_model(self) -> dict[str, Any]:
        """The Recordings tab's part of the full view's model."""
        names = self._target_names()
        rows = REC.entries(self.recordings.records, names, min_hex=self.app.cfg["sessions.id_min_hex"])
        labels = {entry.recording_id: entry.id_label for entry in rows}

        def details(recording_id: str) -> str:
            record = self.recordings.record(recording_id)
            if record is None:
                return ""
            return REC.details_line(record, names.get(str(record.get("target_id")), ""), labels.get(recording_id, ""))
        return {"recordings": tuple(rows), "recordings_count": self.recordings.count_label,
                "recordings_more": self.recordings.next_cursor is not None, "recordings_note": self.recordings.note,
                "recordings_retry": self.recordings.retry,
                "recordings_mine": self._recordings_mine, "recording_details_for": details}

    def _recordings_tab_changed(self) -> None:
        """The Recordings tab opened: TSB is asked for the list (it does not poll: a finalized recording does not
        change), unless the view came back to it from a replay opened there."""
        view = self.fleet_view
        if view is None or not view.display or view.tab != TAB_RECORDINGS:
            self._recordings_keep = False
            return
        if self._recordings_keep and self.recordings.loaded:
            self._recordings_keep = False
            self._mark_fleet_dirty()
            return
        self._recordings_keep = False
        self._fetch_recordings(view.recording_query)

    def _fetch_recordings(self, text: str | None = None, *, more: bool = False, retry: bool = False) -> None:
        listing = self.recordings
        if retry and listing.last_request is not None:
            query, cursor = listing.last_request
        elif more:
            if listing.next_cursor is None or listing.loading:
                return
            query, cursor = listing.query, listing.next_cursor
        else:
            text = listing.query_text if text is None else text
            try:
                query = REC.parse_query(text, self._loaded_targets(), me=self.app.username, mine=self._recordings_mine)
            except REC.QueryError as exc:
                listing.query_error = str(exc)  # refused before anything is sent (P21, M2)
                self._mark_fleet_dirty()
                self.refresh_status()
                return
            listing.query_text, listing.query_error, cursor = text, "", None
        generation = listing.begin(query, cursor)
        client = self.app.client
        call = functools.partial(client.list_recordings, **query.filters(), limit=self.app.cfg["replay.list_limit"],
                                 cursor=cursor)

        def done(page: dict) -> None:
            if listing.apply(generation, query, cursor, page):
                self._relabel_open_replay()
                self._mark_fleet_dirty()
                self.refresh_status()

        def failed(exc: BaseException) -> None:
            if isinstance(exc, ApiError) and exc.status == 401:
                self.app.notify_api_error(exc, client=client)
                return
            sentence, can_retry = REC.list_failure(exc)
            if listing.failed(generation, sentence, retry=can_retry):
                self.app.toast(sentence, title="Recordings", severity="warning")
                self._mark_fleet_dirty()
                self.refresh_status()

        self.app.call_api(call, on_done=done, on_error=failed)
        self._mark_fleet_dirty()

    def _after_pick(self) -> None:
        """A pick gives the session the keys while preserving the sidebar."""
        self.set_focus(None)
        self.refresh_status()

    # -- the fleet: polling, and the models the rail and the sidebar show --

    def _refresh_fleet(self) -> None:
        if self.poller is not None:
            self.poller.refresh_async()

    def _poll_reply(self, generation: int, records: list[dict]) -> None:
        """Runs on the poller's thread: hand the reply to the UI thread, unless the workspace is gone or logout has
        begun (a reply that lands after sign-out started is dropped)."""
        if self._unmounted or self._logout_began or self.app.signing_out:
            return
        try:
            self.app.call_from_thread(self._apply_poll, generation, records)
        except RuntimeError:
            pass  # the app is going away

    def _poll_failed(self, exc: Exception) -> None:
        """A poll that failed is tried again at the next interval; only a lapsed login is the operator's to hear."""
        if isinstance(exc, ApiError) and exc.status == 401:
            try:
                self.app.call_from_thread(self.app.notify_api_error, exc)
            except RuntimeError:
                pass

    def _apply_poll(self, generation: int, records: list[dict]) -> None:
        if self._unmounted or self._logout_began or self.app.signing_out:
            return  # sign-out has begun: apply nothing, dirty nothing (the guard at the hand-off too)
        if self.fleet is None or not self.fleet.apply(generation, records):
            return
        changed = False
        for slot in self.slots:
            record = self.fleet.records.get(slot.session_id)
            if record is not None and slot.pump is not None and slot.pump.state.note_record(record):
                changed = True
                self.app.tapped(slot.session_id, TAP_RECORD, record)
        self._mark_fleet_dirty()
        if changed:
            self.refresh_status()

    def _live(self) -> dict[str, dict]:
        """A record per session open here: the last poll's with this client's own frames read over it."""
        assert self.fleet is not None
        live: dict[str, dict] = {}
        for slot in self.slots:
            polled = self.fleet.records.get(slot.session_id)
            opened_from = {"id": slot.session_id, "target_id": slot.session_id, "owner": None,
                           "control_holder": None, "state": "live", **(slot.record or {})}
            if slot.pump is None:
                live[slot.session_id] = {**opened_from, **(polled or {})}
            else:
                live[slot.session_id] = live_record(slot.pump.state, polled, opened_from)
        return live

    def _attention(self) -> tuple[set[str], set[str]]:
        """The open sessions with a stale screen this client types in, and with a question waiting for it."""
        stale, asks = set(), set()
        for slot in self.slots:
            state = slot.pump.state if slot.pump is not None else None
            if state is None or state.closed:
                continue
            if state.stale_state == "pending" and state.holds_keyboard:
                stale.add(slot.session_id)
            if state.quiet_prompt is not None:
                asks.add(slot.session_id)
        return stale, asks

    def _mark_fleet_dirty(self) -> None:
        """A trigger asks for the rail and the sidebar to be rebuilt: mark the model dirty and schedule one rebuild
        with the app's own after-refresh hook, so triggers that land in one refresh of the screen run it once. A
        caller that needs the models now (a test, a layout change) calls `_sync_fleet_widgets` directly."""
        if self._unmounted:
            return
        self._fleet_dirty = True
        if self._fleet_flush:
            return
        self._fleet_flush = self.call_after_refresh(self._flush_fleet_widgets)

    def _flush_fleet_widgets(self) -> None:
        self._fleet_flush = False
        if self._fleet_dirty:
            self._sync_fleet_widgets()

    def _notify_new_session_rows(self) -> None:
        """Tell an open New session screen that the target rows changed, so it repaints its painted window and selects
        a saved target from its add-target watch once it lands. The workspace's own row-change notification, no timer."""
        from .new_session import NewSessionScreen

        # Only the active one repaints now; one another screen covers is marked and repaints when it is active again.
        for screen in self.app.screen_stack:
            if isinstance(screen, NewSessionScreen):
                if screen is self.app.screen:
                    screen.notify_target_rows_changed()
                else:
                    screen.mark_rows_changed()

    def _sync_fleet_widgets(self) -> None:
        """Rebuild the rail and the sidebar from the models: the rebuild itself, run once per refresh by
        `_flush_fleet_widgets`, and directly by a caller that needs the models now. It consumes the dirty mark,
        so the next tick with unchanged records only moves the clocks."""
        self._fleet_dirty = False
        if self._unmounted or self.fleet is None or self.rail is None or self.sidebar is None:
            return
        fleet = self.fleet
        fleet.set_own_user(self._me())
        live = self._live()
        open_ids = [slot.session_id for slot in self.slots]
        stale, asks = self._attention()
        front_id = self._front.session_id if self._front is not None else None
        unseen = {slot.session_id for slot in self.slots if slot.unseen}
        scan = fleet.scan(open_here=open_ids, stale_with_me=stale, question_for_me=asks, live=live)
        needing = scan.needs_you
        alerts = self.app.alerts
        # The rail's rows are the sessions open in this window; a session of mine that another login holds is the
        # side panel's and the full view's. They are filtered first, then capped and numbered (D41): no open
        # session is pushed out by one that is not open here, and `more` counts open sessions only.
        open_set = set(open_ids)
        rail_ids = [sid for sid in scan.chip_ids if sid in open_set]
        rail_chips = fleet.chips(scan=replace(scan, chip_ids=rail_ids), front=front_id, unseen=unseen,
                                 question_for_me=asks, stale_with_me=stale, live=live)
        self.rail.set_model(RailModel(
            chips=tuple(rail_chips), more=len(rail_ids) > MAX_CHIPS,
            need_you=len(needing), alerts=alerts.count if alerts.allowed else None,
            edge=self._rail_edge(),
            names=tuple((chip.session_id, live[chip.session_id].get("target_id", chip.session_id))
                        for chip in rail_chips if chip.session_id in live)))
        if self.sidebar_open:
            self.sidebar.set_model(self._sidebar_model(scan, live, rail_chips, stale, asks),
                                   front_id=front_id)
        if self.view_open and self.fleet_view is not None:
            self.fleet_view.set_model(self._fleet_view_model(live, scan, stale, asks))

    def _sidebar_model(self, scan: FleetScan, live: dict[str, dict], rail_chips: list, stale: set[str],
                       asks: set[str]) -> SidebarModel:
        """The sidebar's model: the filtered records as references, with what `fleet.scan` gave in its one pass —
        the groups, the target counts and each record's two column fields. Nothing in it formats a record:
        `record_entry` is what the view calls for a row it paints, so a rebuild of a long list builds about 28
        entries, not one per record."""
        fleet = self.fleet
        assert fleet is not None
        me = self._me()
        groups = scan.groups
        # The same one number the rail shows: open in this window, in the rail's order. A row for a session not
        # open here prints a blank number column.
        numbers = {chip.session_id: chip.number for chip in rail_chips}
        needing_ids = {record["id"] for record in scan.needs_you}
        labels = fleet.display_ids(live)
        by_target = scan.by_target
        columns = scan.columns

        def fields_of(record: dict) -> tuple[str, str]:
            return columns[record["id"]]

        def search_of(record: dict) -> str:
            target, login = fields_of(record)
            return f"{target} {labels[record['id']]} {login} {record.get('owner') or ''}"

        def entry_for(record: dict, group: str) -> SidebarEntry:
            # The clock is read when the row is painted: a relayout after a tick that moved the painted clocks
            # builds this row at the current clock, never at the clock the model was built at.
            return self._entry(record, group, me, numbers, needing_ids, stale, asks, labels, by_target,
                                self.app.wall_clock())

        alerts = self.app.alerts
        leader = A.leader_label(self.app.cfg["keys.leader"])
        letter = A.leader_keys(self.app.cfg.leader_overrides())["fleet"]
        open_ids = [slot.session_id for slot in self.slots]
        ended = tuple(record for record in fleet.visible(open_here=open_ids, live=live)
                      if record.get("state") in ENDED_STATES)
        # The Sessions list shows what is open here; the login's own live and detached sessions elsewhere are
        # counted, and the full view lists them. Other logins' sessions are not counted.
        open_set = set(open_ids)
        mine_elsewhere = 0 if me is None else sum(
            1 for record in scan.merged.values()
            if record.get("owner") == me and record.get("state") in ("live", "detached")
            and record["id"] not in open_set)
        return SidebarModel(
            groups=tuple((name, tuple(records)) for name, records in groups.items()),
            # The panel's `! N alerts` opens the Alerts tab: like the rail's entry, it is not offered when
            # fleet_view.tabs omits that tab.
            mode=fleet.filter_mode,
            alerts=alerts.count if alerts.allowed and "alerts" in self.app.cfg["fleet_view.tabs"] else None,
            leader_hint=f"{leader} {letter}", detail_for=self._details_for, buttons_for=self._buttons_for,
            total=sum(len(records) for records in groups.values()),
            record_fields=fields_of, record_search=search_of, record_entry=entry_for,
            targets=self.targets.rows, targets_loading=(not self.targets.fetched or bool(self.targets.next_cursor))
            and not self.targets.more_failed,
            target_has_next=bool(self.targets.next_cursor) and not self.targets.more_failed,
            others=others_by_target(scan.merged, me), target_edit=self._may_write_targets(),
            targets_unavailable=self.targets.unavailable, targets_more_failed=self.targets.more_failed,
            sessions_loading=self.fleet.updated_at is None,
            sessions_error=self.poller.last_error is not None and self.fleet.updated_at is None,
            ended=ended, mine_elsewhere=mine_elsewhere)

    def _time_state(self, record: dict, sid: str, stale: set[str], asks: set[str], now: float) -> RowTime:
        """A row's time-bearing fields read from its record at `now`: why it needs you, the warning window's clock,
        the time to the end, and the last output this TUI saw. The tick reads exactly this for the painted rows."""
        reason = countdown = None
        ends = parse_timestamp(record.get("ends_at"))
        left = None if ends is None else format_duration(ends.timestamp() - now)
        if record.get("state") == "unreachable":
            reason = "unreachable"
        elif sid in asks:
            reason = "asks"
        elif sid in stale:
            reason = "stale"
        elif record.get("ending") and left is not None:
            reason, countdown = record.get("ends_by") or "ending", left
        out_age = None
        slot = self.slot_for(sid)
        if slot is not None and slot is not self._front and slot.pump is not None:
            at = slot.pump.state.last_output_at
            if at is not None:
                out_age = age_text(slot.pump.state.now() - at)
        ended = record.get("state") in ("killed", "terminated")
        return RowTime(reason=reason, countdown=countdown, remaining=None if ended else left,
                       out_age=out_age, rec=bool((record.get("recording") or {}).get("active")))

    def _entry(self, record: dict, group: str, me: str | None, numbers: dict[str, int], needing: set[str],
               stale: set[str], asks: set[str], labels: Mapping[str, str], by_target: dict[str, int],
               now: float) -> SidebarEntry:
        sid = record["id"]
        holder = record.get("control_holder")
        login = "·" if holder is None else ("you" if holder.get("user") == me else str(holder.get("user")))
        who = who_types(record, me, needs_you=sid in needing, asks_you=sid in asks)
        time_state = self._time_state(record, sid, stale, asks, now)
        target = record.get("target_id", "")
        id_label = labels[sid] if by_target.get(target, 0) > 1 else None
        short = labels[sid]
        state = as_text(record.get("state")) or ""
        owner = "yours" if record.get("owner") == me else as_text(record.get("owner"))
        typer = "" if state in ("killed", "terminated") else (
            "you type" if login == "you" else ("nobody types" if login in ("", "·") else f"{login} types"))
        tip = " · ".join(part for part in (f"{target} · {short}", state, owner, typer) if part)
        created = as_text(record.get("created_at")) or ""
        return SidebarEntry(
            session_id=sid, group=group, number=numbers.get(sid), who=who, target=target, id_label=id_label,
            login=login, rec=time_state.rec, front=self._front is not None and self._front.session_id == sid,
            reason=time_state.reason, countdown=time_state.countdown, remaining=time_state.remaining,
            out_age=time_state.out_age, search=f"{target} {short} {login} {record.get('owner') or ''}", tip=tip,
            state=state, owner=owner, created_at=created)

    def _ordered_visible(self, visible: list[dict], open_ids: list[str]) -> list[dict]:
        """The one order the surfaces show: the sessions open here first, in rail order, then the rest stable-sorted
        by `session_rank` (the ruled order, 2026-11-20), which keeps the core's order within a rank."""
        numbers = {sid: index for index, sid in enumerate(open_ids)}
        first = sorted((record for record in visible if record["id"] in numbers), key=lambda r: numbers[r["id"]])
        rest = sorted((record for record in visible if record["id"] not in numbers),
                      key=lambda record: session_rank(record, set(), self._me()))
        return [*first, *rest]

    def listed_sessions(self) -> list[dict]:
        """The records the fleet lists under the current filter, in the order the full view shows them: the sessions
        open here first, in rail order, then the rest in the ruled rank. What `tsb-tui drive`'s `sessions` reads."""
        assert self.fleet is not None
        open_ids = [slot.session_id for slot in self.slots]
        return self._ordered_visible(self.fleet.visible(open_here=open_ids, live=self._live()), open_ids)

    def live_records(self) -> dict[str, dict]:
        """A record per session open here: the last poll's with this client's own frames read over it."""
        return self._live()

    def chip_number(self, session_id: str) -> int | None:
        """The session's number on the rail, or None when it has no chip. A session has a number only while it
        is open in this window (D41), so this reads the same list the rail shows."""
        assert self.fleet is not None
        stale, asks = self._attention()
        open_ids = [s.session_id for s in self.slots]
        scan = self.fleet.scan(open_here=open_ids, stale_with_me=stale, question_for_me=asks, live=self._live())
        open_set = set(open_ids)
        rail_ids = [sid for sid in scan.chip_ids if sid in open_set]
        chips = self.fleet.chips(scan=replace(scan, chip_ids=rail_ids), front=None, question_for_me=asks,
                                 stale_with_me=stale, live=self._live())
        return next((chip.number for chip in chips if chip.session_id == session_id), None)

    def _record_for(self, session_id: str) -> dict | None:
        assert self.fleet is not None
        return self._live().get(session_id) or self.fleet.records.get(session_id)

    def _details_for(self, session_id: str) -> tuple[str, ...]:
        """The selected session's details, under the groups from `sidebar.details_from` columns (mockup S3): who
        types and since when, the last output, the countdown, who is attached. What only an attachment knows (since
        when, the last output) shows only while this TUI is attached (D47)."""
        record = self._record_for(session_id)
        if record is None:
            return ()
        assert self.fleet is not None
        me = self._me()
        slot = self.slot_for(session_id)
        numbers = {s.session_id: i for i, s in enumerate(self.slots, start=1)}
        owner = record.get("owner")
        number = f"{numbers[session_id]} " if session_id in numbers else ""
        short = self.fleet.display_ids(self._live())[session_id]
        lines = [f"{number}{record.get('target_id', '')} · {short} · {'yours' if owner == me else owner}"]
        holder = record.get("control_holder")
        types = "nobody types" if holder is None else (
            "you type" if holder.get("user") == me else f"{holder.get('user')} types")
        state = slot.pump.state if slot is not None and slot.pump is not None else None
        sentence = types
        if state is not None and state.token_history and state.holder is not None:
            move = state.token_history[-1]
            when = datetime.fromtimestamp(self.app.wall_clock() - (state.now() - move["at"]), tz=UTC).astimezone()
            how = _HOW_HELD.get(move["reason"])
            if move["reason"] == "handoff" and move["previous"] is not None and (
                    move["previous"].get("user") == me):
                how = "you handed it over"
            sentence += f" since {when:%H:%M}" + (f" ({how})" if how else "")
        if state is not None and state.last_output_at is not None and slot is not self._front:
            sentence += f" · output {age_text(state.now() - state.last_output_at)} ago"
        unreachable = record.get("state") == "unreachable"
        # A session the core cannot reach is not idling toward its end: input is refused and nothing ends it (mockup
        # F1), so its details say that, never a countdown that reads as if it were healthy.
        lines.append(_NEEDS_NOTES["unreachable"] if unreachable else sentence)
        ends = parse_timestamp(record.get("ends_at"))
        if ends is not None and not unreachable and record.get("state") not in ("killed", "terminated"):
            left = format_duration(ends.timestamp() - self.app.wall_clock())
            by = _ENDS_BY_WORD.get(record.get("ends_by") or "")
            lines.append(f"ends in {left} if nothing happens" + (f" ({by})" if by else ""))
        clients = record.get("clients") or []
        if clients:
            held = holder.get("client_id") if holder else None
            names = []
            for client in clients:
                mine = state is not None and client.get("client_id") == state.client_id
                name = "you" if mine else str(client.get("user"))
                if mine and client.get("client_id") != held:
                    name += " (watching)"
                names.append(name)
            lines.append("attached: " + ", ".join(names))
        return tuple(lines)

    def _buttons_for(self, session_id: str) -> tuple[str, ...]:
        record = self._record_for(session_id)
        if record is None:
            return ()
        buttons = []
        if self._take_back_reason(record) is None:
            buttons.append("t Take back")
        if self.slot_for(session_id) is not None:
            buttons.append("w Who's here")
        buttons.append("⏎ Open")
        if record.get("state") not in ("killed", "terminated"):
            buttons.append("x End…")
        return tuple(buttons)

    # -- the full view's model --

    def _fleet_view_model(self, live: dict[str, dict], scan: FleetScan, stale: set[str],
                          asks: set[str]) -> FleetViewModel:
        """The full view's model from the same records the sidebar reads: the sessions open here first, in the
        order they were opened (their rail numbers), then the rest in the order the core listed them. The table
        holds the records and the ways to read them; a row is built only for a line the view paints, so a rebuild
        of a long list builds about one screen of rows, not one per record."""
        fleet = self.fleet
        assert fleet is not None
        me = self._me()
        open_ids = [slot.session_id for slot in self.slots]
        labels = fleet.display_ids(live)
        by_target = scan.by_target
        columns = scan.columns
        numbers = {sid: index for index, sid in enumerate(open_ids, start=1)}
        needing = scan.needs_you
        needing_ids = {record["id"] for record in needing}
        now = self.app.wall_clock()  # one clock for the model: while the view is open the tick builds it again

        def row(record: dict) -> FleetRow:
            entry = self._entry(record, "view", me, numbers, needing_ids, stale, asks, labels, by_target, now)
            return self._fleet_row(record, entry, me, numbers, labels, now)

        def head(record: dict) -> tuple[str, str, bool]:
            return record["id"], columns[record["id"]][0], record.get("state") in ("killed", "terminated")

        def search(record: dict) -> str:
            target, login = columns[record["id"]]
            return f"{target} {labels[record['id']]} {login} {record.get('owner') or ''}"

        def cells(record: dict) -> tuple[str, ...]:
            return self._fleet_cells(record, columns[record["id"]][1], me, numbers, labels, now)

        ordered = self._ordered_visible(fleet.visible(open_here=open_ids, live=live), open_ids)
        alerts = self.app.alerts
        alert_rows = None if not alerts.allowed else tuple(
            f"▲ {alert_label(a)} · {alert_text(a)} {alert_raised(a)}" for a in reversed(list(alerts.active.values())))
        front = self._front
        back = f"{numbers[front.session_id]} {front.target}" if front is not None else ""
        view = self.fleet_view
        on_targets = view is not None and view.tab == TAB_TARGETS
        return FleetViewModel(
            needs=tuple(row(record) for record in needing),
            rows=(), lazy_rows=RowSource(ordered, head, search, cells, row), mode=fleet.filter_mode,
            alert_lines=alert_rows, back_label=back,
            tabs=tuple(self.app.cfg["fleet_view.tabs"]), detail_for=self._details_for,
            buttons_for=self._buttons_for,
            targets=self._target_entries(scan.merged) if on_targets else (),
            target_edit=self._may_write_targets(),
            targets_count=self.targets.count_label(),
            targets_note=TARGETS_UNAVAILABLE if self.targets.unavailable else "",
            query_error=self._targets_query_error, target_details_for=self._target_details,
            **self._recording_model())

    # -- the Targets tab (F14): the inventory the core lists, queried through the broker --

    def _target_entries(self, records: Mapping[str, dict]) -> tuple[TargetEntry, ...]:
        """A line per target on show. The sessions this login sees there are counted from the fleet's records by
        `target_id`; `attach` is offered wherever one of them has not ended (live, detached or unreachable: a create's answer is not known before it, but a reattach is)."""
        here = self._sessions_by_target(records)
        entries = []
        for row in self.targets.rows:
            sessions = here.get(row.id, [])
            live = sum(1 for record in sessions if record.get("state") == "live")
            other = len(sessions) - live
            cell = " ".join(part for part in (f"{live} ● live" if live else "", f"{other} ○" if other else "")
                            if part)
            entries.append(TargetEntry(
                target_id=row.id, name=row.name, type=row.type, group=row.group, tags=" ".join(row.tags),
                source=row.discovered_by, sessions=cell or "·", can="attach" if sessions else "",
                own="owner" in (self.targets.record(row.id) or {})))
        return tuple(entries)

    @staticmethod
    def _sessions_by_target(records: Mapping[str, dict]) -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {}
        for record in records.values():
            if record.get("state") not in ("killed", "terminated"):
                out.setdefault(record.get("target_id", ""), []).append(record)
        return out

    def _target_details(self, target_id: str) -> tuple[str, ...]:
        """F14's two lines under the table: the target's facts, then the sessions this login sees on it."""
        row = self.targets.row(target_id)
        if row is None or self.fleet is None:
            return ()
        facts = [row.label]
        if row.host:
            facts.append(f"host {row.host}")
        if row.port:
            facts.append(f"port {row.port}")
        if row.discovered_by:
            facts.append(f"discovered by {row.discovered_by}")
        seen = parse_timestamp(row.last_seen)
        if seen is not None:
            facts.append(f"last seen {age_text(self.app.wall_clock() - seen.timestamp())} ago")
        live = self._live()
        records = {**self.fleet.records, **live}
        mine = self._sessions_by_target(records).get(target_id, [])
        labels = self.fleet.display_ids(live)
        me = self._me()
        words = []
        for record in mine[:4]:
            holder = record.get("control_holder")
            typing = " (you type)" if holder is not None and holder.get("user") == me else ""
            words.append(f"{labels.get(record['id'], record['id'])} {as_text(record.get('state'))}{typing}")
        if len(mine) > 4:
            words.append(f"+{len(mine) - 4} more")
        return (" · ".join(facts), "sessions here: " + (" · ".join(words) if words else "none"))

    def _fetch_targets(self, *, query: Query | None = None, more: bool = False, background: bool = False,
                       quiet: bool = False) -> None:
        """`GET /targets` off the UI thread: the query now wanted (or `query`) from its first page, or with `more`
        the next page of the query on show. A page request carries its generation and cursor, and a reply older
        than the newest request is discarded (`TargetsModel`). A refresh waits while a page is in flight: its own
        reply must be the one that extends the list, not one that folds it back. A `quiet` read publishes as any
        foreground read does; its failure raises no toast unless it is a 401."""
        model = self.targets
        if background:
            # A background refresh never touches the published list until it is complete (rule 2, 2026-11-22): it
            # reads into a staging model, chained from its own replies. A tick that finds a pass in flight starts
            # nothing; `more` chains the next page of the pass already in flight.
            if more:
                staging = self._targets_staging
                if staging is None or staging.next_cursor is None:
                    return  # no pass in flight, or it has no next page
                if self._targets_page is not None or self._targets_foreground:
                    return  # item 12 (2026-11-23): no overlapping passes — a staging pass never chains a page
                    # while a foreground page is in flight, so the two reads never run at once
                cursor, limit = staging.next_cursor, PAGE_LIMIT
                query = staging.query
                generation = staging.begin()
            else:
                if self._targets_staging is not None or self._targets_page is not None \
                        or self._targets_foreground:
                    return  # item 12: no overlapping passes — a pass in flight starts nothing, and a poll never
                    # runs while a foreground page is in flight (rule 1, 2026-11-21; rule 1, 2026-11-23)
                staging = TargetsModel()
                self._targets_staging = staging
                query = Query()
                generation = staging.begin(query)
                cursor, limit = None, PAGE_LIMIT
        elif more:
            self._targets_staging = None  # a foreground read drops any staging pass in flight; its replies never apply
            if model.next_cursor is None or self._targets_page is not None:
                return  # no next page, or one is in flight
            model.more_failed = False  # `r` retries the kept cursor: the failed-more line goes while it is in flight (rule 9, 2026-11-22)
            cursor, limit = model.next_cursor, PAGE_LIMIT
            query = model.query
            generation = model.begin()
            self._targets_page = (generation, cursor)
        else:
            self._targets_staging = None  # a foreground read drops any staging pass in flight; its replies never apply
            # A refresh supersedes any page still in flight: the generation moves past every request sent, so
            # a stale reply can never fold the list back (rule 2, 2026-11-21). The refresh reads afresh: rows 0
            # to its own reply, pages chained from it. The page in flight is dropped, not carried over.
            self._targets_page = None
            self._targets_foreground = True  # the first page is in flight until its reply or error (rule 1, 2026-11-23)
            model.reset()
            query = Query()
            cursor, limit = None, PAGE_LIMIT
            generation = model.begin(query)
        call = functools.partial(self.app.client.list_targets, **query.filters(), limit=limit, cursor=cursor)
        pass_model = staging if background else None  # the pass this callback belongs to, captured at submission
        self.app.call_api(
            call, on_done=lambda page: self._targets_reply(generation, query, page, more, cursor, background, quiet,
                                                           pass_model),
            on_error=lambda exc: self._targets_failed(generation, exc, more, background, cursor, quiet, pass_model))

    def _targets_reply(self, generation: int, query: Query, page: dict, more: bool, cursor: str | None,
                       background: bool = False, quiet: bool = False, pass_model: TargetsModel | None = None) -> None:
        if background:
            # A staging pass's reply applies to the staging model it was sent for, chained from its own cursor
            # (rule 2, 2026-11-22). A reply whose pass is not the one now in flight (a dropped pass, an unmount)
            # applies nothing, chains nothing and clears nothing (rule 1, 2026-11-23). The published list is
            # untouched until the last page lands.
            if self._unmounted:
                return
            staging = self._targets_staging
            if staging is None or staging is not pass_model:
                return
            if staging.apply(generation, query, page, append=more):
                if staging.next_cursor:
                    self._fetch_targets(more=True, background=True)  # chain the next staging page
                else:
                    self.targets.publish(staging)  # the last page landed: take the staged rows in one step
                    self._targets_staging = None
                    self._mark_fleet_dirty()  # the view relayouts once; rule 6 keeps the selection by id
                    self._notify_new_session_rows()  # an open New session repaints its rows, selects a saved target
            return
        if not more:
            self._targets_foreground = False  # the foreground first page's reply arrived (rule 1, 2026-11-23)
        if more:
            if self._targets_page != (generation, cursor):
                return  # not this page's reply: it may neither append nor clear the one in flight
            self._targets_page = None
        if self._unmounted:
            return
        current = self.targets.is_current(generation)
        if self.targets.apply(generation, query, page, append=more):
            self._mark_fleet_dirty()
            self._notify_new_session_rows()  # an open New session repaints its rows, selects a saved target
            if self._target_select is not None and self.fleet_view is not None:
                # Publish the new rows before selecting the saved target. A relayout
                # between this callback and the deferred flush must see that row.
                self._refresh_view_clocks()
                if self.targets.row(self._target_select) is not None:
                    self.fleet_view.selected = (GROUP_TARGETS, self._target_select)
                    self._target_select = None
            if self.targets.next_cursor and current:
                # Every page is fetched in the background (rule 2, 2026-11-21): the chain continues only from
                # the newest answer. A reply that applied below it (a refresh's first page, under a page already
                # applied) extends nothing: its own request chains from its own reply.
                self._fetch_targets(more=True, quiet=quiet)

    def _targets_failed(self, generation: int, exc: Exception, more: bool, background: bool,
                        cursor: str | None, quiet: bool = False, pass_model: TargetsModel | None = None) -> None:
        """503 `inventory_unavailable` is a state the tab shows; a refused query keeps the rows and says why in the
        query line; a 401 goes the way every 401 goes; anything else is a toast, unless it was only the timer's read
        or the first load after login (the next tick tries again). Only the newest request may change the tab."""
        if background:
            # A staging pass that fails at any page is dropped and the published list stays as it was (rule 2,
            # 2026-11-22). A failure whose pass is not the one now in flight (a dropped pass, an unmount) clears
            # nothing (rule 1, 2026-11-23). A 503 marks the published model unavailable as today; a 401 goes the
            # way every 401 goes; anything else raises no toast (the next tick starts a new pass).
            if self._unmounted:
                return
            if self._targets_staging is not pass_model:
                return
            self._targets_staging = None
            if isinstance(exc, ApiError) and exc.code == "inventory_unavailable":
                self.targets.unavailable = True
                self._mark_fleet_dirty()
            elif isinstance(exc, ApiError) and exc.status == 401:
                self.app.notify_api_error(exc)
            return
        if not more:
            self._targets_foreground = False  # the foreground first page's error arrived (rule 1, 2026-11-23)
        if more:
            if self._targets_page != (generation, cursor):
                return  # an old page's refusal is not this page's, and it does not clear it
            self._targets_page = None
            # A later page that fails (not a 503, not a refused query, not a 401) leaves the loaded rows and records
            # the failure: the title drops `loading` and the count's ellipsis, the last line reads `r retry`, and `r`
            # retries from the kept cursor. No toast — the line says it (rule 9, 2026-11-22).
            if self.targets.is_current(generation) and not (
                    isinstance(exc, ApiError) and exc.code in ("inventory_unavailable", "invalid_request")
                    or isinstance(exc, ApiError) and exc.status == 401):
                self.targets.more_failed = True
                self._mark_fleet_dirty()
                return  # the line says it; no toast (rule 9, 2026-11-22)
        if self._unmounted:
            return
        if isinstance(exc, ApiError) and exc.code == "inventory_unavailable":
            if self.targets.mark_unavailable(generation):
                self._mark_fleet_dirty()
        elif isinstance(exc, ApiError) and exc.code == "invalid_request":
            if self.targets.is_current(generation):
                # The refusal is the broker's answer to this query only: the rows stay, the message goes in the
                # query line, and the wanted query returns to the one the rows show, so paging and polls ask for
                # that and not for the refused one.
                self.targets.revert_to_shown()
                self._targets_query_error = as_text(exc.message)
                self._mark_fleet_dirty()
        elif (not background and not quiet) or (isinstance(exc, ApiError) and exc.status == 401):
            self.app.notify_api_error(exc)

    def _targets_tab_changed(self) -> None:
        """The Targets tab was opened (read it now, then on `fleet_view.refresh_s`) or left (stop reading it)."""
        view = self.fleet_view
        self._stop_targets_timer()
        self._mark_fleet_dirty()
        if view is None or not view.display or view.tab != TAB_TARGETS:
            return
        self._fetch_targets()
        interval = self.app.cfg["fleet_view.refresh_s"]
        if interval > 0:
            self._targets_timer = self.set_interval(interval, self._targets_tick)

    def _targets_tick(self) -> None:
        view = self.fleet_view
        if self._unmounted or view is None or not view.display or view.tab != TAB_TARGETS:
            self._stop_targets_timer()
            return
        self._fetch_targets(background=True)

    def _stop_targets_timer(self) -> None:
        if self._targets_timer is not None:
            self._targets_timer.stop()
            self._targets_timer = None

    def _open_target(self, target_id: str | None) -> None:
        """`⏎` on a target: New session there, with its type known so the dialog can apply the telnet rule."""
        row: TargetRow | None = self.targets.row(target_id)
        if row is not None:
            self._new_session_dialog(row.id, row.type)

    @staticmethod
    def _fleet_cells(record: dict, login: str, me: str | None, numbers: dict[str, int], labels: Mapping[str, str],
                     now: float) -> tuple[str, ...]:
        """The ten cells a table row shows, in the order of the columns, from the record alone: what the columns
        are sized by (every listed row) and what a built row holds. `login` is who types, as the sidebar reads it."""
        sid = record["id"]
        state = record.get("state")
        ended = state in ("killed", "terminated")
        ends = ""
        stamp = parse_timestamp(record.get("ends_at"))
        if stamp is not None and not ended:
            left = format_duration(stamp.timestamp() - now)
            by = _ENDS_BY_WORD.get(record.get("ends_by") or "")
            ends = ("▲ " if record.get("ending") else "") + left + (f" · {by}" if by else "")
        owner = record.get("owner")
        return (record.get("target_id", ""), labels[sid], str(record.get("session_type") or ""),
                _STATE_CELLS.get(state, (str(state or "?"), "muted"))[0],
                "· nobody" if record.get("control_holder") is None else login,
                str(numbers[sid]) if sid in numbers else "",
                str(len(record["clients"])) if "clients" in record else "·",
                "you" if owner == me else str(owner or ""), ends,
                "●" if (record.get("recording") or {}).get("active") else "")

    def _fleet_row(self, record: dict, entry: SidebarEntry, me: str | None, numbers: dict[str, int],
                   labels: Mapping[str, str], now: float) -> FleetRow:
        sid = record["id"]
        state_role = _STATE_CELLS.get(record.get("state"), ("", "muted"))[1]
        _target, id_label, type_, state_text, keys, open_, clients, owner, ends, _rec = self._fleet_cells(
            record, entry.login, me, numbers, labels, now)
        types = ("yours · nobody" if record.get("owner") == me else "nobody types") if (
            record.get("control_holder") is None) else ("you type" if entry.login == "you" else f"{entry.login} types")
        note = ""
        if entry.reason is not None:
            note = _NEEDS_NOTES.get(entry.reason, "ends in {clock}").format(clock=entry.countdown or "")
        return FleetRow(
            session_id=sid, who=entry.who, target=entry.target, id_label=id_label, type=type_,
            state=state_text, state_role=state_role, keys=keys, open=open_, clients=clients, owner=owner,
            ends=ends, rec=entry.rec, front=entry.front, note=note, types=types, search=entry.search,
            ended=record.get("state") in ("killed", "terminated"))

    def on_fleet_view_command(self, message: FleetView.Command) -> None:
        message.stop()
        self._fleet_view_command(message.name, message.arg)

    def _fleet_view_command(self, name: str, arg: str | None = None) -> None:
        view = self.fleet_view
        assert view is not None and self.fleet is not None
        sid = arg or view.selected_session
        if name == CMD_CLOSE:
            self.close_fleet_view()
        elif name == CMD_PICK and sid is not None:
            record = self._record_for(sid)
            replays = self.slot_for(sid) is None and record is not None and record.get("state") in ENDED_STATES
            self.bring_forward(sid, origin="fleet")
            if not replays:
                self.close_fleet_view()  # an ended row asks TSB first: the replay takes the view's place, a 404 keeps it
        elif name == CMD_REPLAY and sid is not None and sid != MORE_ROW:
            record = self.recordings.record(sid)
            if record is not None:
                self.open_replay(record, origin="recordings")
        elif name == CMD_RECORDINGS_QUERY:
            self._fetch_recordings(arg or "")
        elif name == CMD_RECORDINGS_MORE:
            self._fetch_recordings(more=True)
        elif name == CMD_RECORDINGS_MODE:
            self._recordings_mine = (arg == "mine") if arg in ("mine", "all") else not self._recordings_mine
            self._fetch_recordings(view.recording_query)
        elif name == CMD_TAKE_BACK and sid is not None:
            self.close_fleet_view()
            self.take_back_session(sid)
        elif name == CMD_WHOS_HERE and sid is not None:
            if self.slot_for(sid) is None:
                self.app.notify("Who's here: open the session first (Enter).", title="not available",
                                severity="warning", markup=False)
                return
            self.bring_forward(sid)
            self.close_fleet_view()
            self.run_worker(self.run_action_id("who"), exclusive=False)
        elif name == CMD_END and sid is not None:
            self.end_session(sid)
        elif name == CMD_NEW:
            self.run_worker(self.run_action_id("new_session"), exclusive=False)
        elif name == CMD_OPEN_TARGET:
            self._open_target(sid)
        elif name in (CMD_TARGET_NEW, CMD_TARGET_EDIT, CMD_TARGET_DELETE):
            self._target_write_command(name, sid)
        elif name == CMD_TARGET_IMPORT:
            self.run_worker(self.run_action_id("target_import"), exclusive=False)
        elif name == CMD_SAVE_LOGIN:
            self._targets_to_vault(view, save=True)
        elif name == CMD_MAP:
            self._targets_to_vault(view, save=False)
        elif name == CMD_KEYS:
            self.do_keys()
        elif name == CMD_DETAILS:
            self._open_target_details(arg)
        elif name == CMD_MORE_TARGETS:
            self._fetch_targets(more=True)
        elif name == CMD_TAB_CHANGED:
            self._targets_tab_changed()
            self._recordings_tab_changed()
        elif name == CMD_MODE:
            self.fleet.filter_mode = arg if arg in ("mine", "all") else (
                "all" if self.fleet.filter_mode == "mine" else "mine")
            self._mark_fleet_dirty()
        elif name == CMD_RETRY:
            # `r` on the full view's Targets tab runs a foreground read, which clears `unavailable` when it
            # succeeds (rule 2, 2026-11-23).
            if arg == "targets":
                self._fetch_targets()
            elif arg == "targets-more":
                self._fetch_targets(more=True)
            elif arg == "recordings":
                self._fetch_recordings(retry=True)

    def target_saved(self, record: dict | None) -> None:
        if record is not None:
            self._target_select = record["id"]
            self._targets_query_error = ""
            # A saved target must be selectable even when its edited fields no longer match
            # the query that opened the form. The broker still does all filtering.
            if self.fleet_view is not None:
                self.fleet_view.query_text = ""
            self._fetch_targets(query=Query())

    def refresh_targets(self) -> None:
        """Read the Targets list again: targets were written elsewhere (an import)."""
        self._fetch_targets()

    def _may_write_targets(self) -> bool:
        """Add is offered to a login holding either target-write right."""
        return bool(TARGET_WRITE_RIGHTS & self.app.permissions)

    def _target_writable(self, row: TargetRow) -> tuple[bool, str]:
        """Whether Edit and Delete are offered on a row, and why not when the row says so ("" for no reason).
        An own target (one whose record names an `owner`) is written by its owner, holding `target.private`, alone;
        a shared one, sourced `tsb`, by a holder of `target.edit`. The owner is compared exactly, as the core
        compares usernames."""
        record = self.targets.record(row.id) or {}
        owner = record.get("owner")
        if owner is not None:
            if owner != self.app.username:
                return False, f"This target is {as_text(owner)}'s own; only its owner edits or deletes it."
            return "target.private" in self.app.permissions, ""
        if row.discovered_by != "tsb":
            return False, f"This target comes from {row.discovered_by} and is not edited through TSB."
        return "target.edit" in self.app.permissions, ""

    def _target_write_command(self, command: str, target_id: str | None) -> None:
        from .target_form import ConfirmTargetDeleteScreen, TargetFormScreen

        if not self._may_write_targets():
            return
        if command == CMD_TARGET_NEW:
            self.app.push_screen(TargetFormScreen(), self.target_saved)
            return
        row = self.targets.row(target_id)
        if row is None:
            return
        writable, reason = self._target_writable(row)
        if not writable:
            if reason:
                self._targets_query_error = reason
                self._mark_fleet_dirty()
            return
        if command == CMD_TARGET_EDIT:
            client, generation = self.app.client, self.app._login_gen

            def read(target_id: str) -> tuple[dict, dict]:
                # The editable definition, and the record for its effective pattern (shown, never sent).
                return client.get_target_definition(target_id), client.get_target(target_id)

            def edit(read_back: tuple[dict, dict]) -> None:
                if client is not self.app.client or generation != self.app._login_gen:
                    return  # the login that asked has ended: its target is never shown to the next one
                definition, record = read_back
                self.app.push_screen(TargetFormScreen(definition, record=record), self.target_saved)

            self.app.call_api(read, row.id, on_done=edit, on_error=self._target_write_failed)
        else:
            def confirmed(yes: bool) -> None:
                if yes:
                    self.run_worker(self._delete_target(row.id), exclusive=False)
            self.app.push_screen(ConfirmTargetDeleteScreen(row.id), confirmed)

    async def delete_target(self, target_id: str) -> None:
        """The send half of confirmed deletion, shared with drive's explicit confirm."""
        await asyncio.to_thread(self.app.client.delete_target, target_id)
        self._targets_query_error = ""
        self._fetch_targets()

    async def _delete_target(self, target_id: str) -> None:
        try:
            await self.delete_target(target_id)
        except (ApiError, HttpError, OSError) as exc:
            self._target_write_failed(exc)

    def _target_write_failed(self, exc: Exception) -> None:
        self._targets_query_error = as_text(exc.message if isinstance(exc, ApiError) else str(exc))
        self._mark_fleet_dirty()

    def _targets_to_vault(self, view: FleetView, *, save: bool) -> None:
        """`l` and `p` on the Targets tab: Save a login for, or Map one of my credentials to, the targets marked with `space`
        (else the selected one). The marks go once the screen reports it did something."""
        from .credentials import MapScreen, SaveLoginScreen

        picked = view.picked_targets()
        if not picked:
            self.app.notify("Select a target first.", title="not available", severity="warning", markup=False)
            return

        def done(finished: bool | None) -> None:
            if finished:
                view.clear_marks()

        self.app.push_screen(SaveLoginScreen(picked) if save else MapScreen(targets=picked), done)

    # -- End session… (session-end-by-tsb step 1) --

    def _session_label(self, session_id: str) -> str:
        record = self._record_for(session_id) or {}
        assert self.fleet is not None
        ids = [*self.fleet.records, session_id]
        return f"{record.get('target_id', session_id)} · {display_id(session_id, ids, self.fleet.id_min_hex)}"

    def end_session(self, session_id: str) -> None:
        """Ask once, naming the session, then `DELETE /sessions/{id}`. Whether this login may end it is the core's
        to answer (the owner or an admin): a refusal is shown, never guessed at beforehand."""
        if self.has_ended(session_id):
            self.app.notify(f"{self._session_label(session_id)} has already ended.", title="not available",
                            severity="warning", markup=False)
            return
        label = self._session_label(session_id)

        def decided(confirmed: bool | None) -> None:
            if confirmed:
                self.send_end(session_id)

        self._push_session_dialog(ConfirmEndScreen(self, label), session_id, decided)

    def has_ended(self, session_id: str) -> bool:
        """Whether the record this screen holds for the session says it is over."""
        record = self._record_for(session_id)
        return record is not None and record.get("state") in ("killed", "terminated")

    def send_end(self, session_id: str, on_result: Callable[[ApiError | HttpError | OSError | None], None] | None = None
                 ) -> None:
        """The send half of End session…: `DELETE /sessions/{id}`, then what a person sees (the toast, or the
        refusal). `on_result` gets None once the core answered 204, else the failure, after those have run. The dialog
        calls this when End it is pressed; drive's `end` calls it with the agent's `confirm`."""
        label = self._session_label(session_id)

        def done(_: None) -> None:
            self._ended_by_me(label)
            if on_result is not None:
                on_result(None)

        def failed(exc: ApiError | HttpError | OSError) -> None:
            self._end_refused(label, exc)
            if on_result is not None:
                on_result(exc)

        def stale(exc: ApiError | HttpError | OSError) -> None:
            # A 401 answered on a client sign-out has since replaced: no toast, no trip to Login, but a drive `end`
            # future still settles so nothing waits on it forever.
            if on_result is not None:
                on_result(exc)

        self.app.call_api(self.app.client.close, session_id, on_done=done, on_error=failed,
                          on_stale_error=stale)

    def _ended_by_me(self, label: str) -> None:
        self.app.toast(f"You ended {label}.", title="session")
        self._refresh_fleet()

    def _end_refused(self, label: str, exc: ApiError | HttpError | OSError) -> None:
        if isinstance(exc, ApiError) and exc.status == 403:
            self.app.notify(end_refused_text(label), title="refused",
                            severity="warning", markup=False)
            return
        self.app.notify_api_error(exc)

    def _alerts_changed(self) -> None:
        self._sync_alerts()
        self._mark_fleet_dirty()

    # -- several sessions: open, bring to the front, switch --

    def open_session(self, session: dict, hostkey: dict | None = None, *,
                     then: Callable[[SessionSlot], Any] | None = None, front: bool = True) -> None:
        """Attach to `session` and bring it to the front, or just bring it forward when it is open here. The
        gate comes first for the first attach to a session in this run, a first-use host key, or every attach when
        `gates.recording` says so (design G2, D24); nothing is attached until it is passed."""
        from .attach_confirm import AttachConfirmScreen

        if self._refuse_while_signing_out():
            return
        sid = session["id"]
        slot = self.slot_for(sid)
        if slot is not None:
            if front:
                self.show_front(slot)
            if then is not None:
                self._run_then(slot, then)
            return
        every = self.app.cfg["gates.recording"] == "every-attach"
        if hostkey is not None or every or sid not in self.app.gated_sessions:
            def attach(confirmed: bool | None) -> None:
                if confirmed and not self._refuse_while_signing_out():
                    self._add_slot(session, then=then, front=front)

            self.app.push_screen(AttachConfirmScreen(session, hostkey), attach)
            return
        self._add_slot(session, recording_bar=bool((session.get("recording") or {}).get("active")),
                       then=then, front=front)

    def _refuse_while_signing_out(self) -> bool:
        """Sign-out detaches every session and then tells the broker: a session opened or attached in between would
        outlive it. True, with a one-line reason, while sign-out runs; the same gate as Login's."""
        if not self.app.signing_out:
            return False
        self.app.notify("Signing out… the session was not opened.", title="signing out", severity="warning",
                        markup=False)
        return True

    def _add_slot(self, session: dict, *, recording_bar: bool = False,
                  then: Callable[[SessionSlot], Any] | None = None, front: bool = True,
                  defer_attach: bool = False) -> SessionSlot:
        cfg = self.app.cfg
        # The grid starts at a placeholder size; `attached` gives it the session's.
        backend = VTBackend(self.app.engine, 80, 24, scrollback_bytes=cfg["term.scrollback_bytes"])
        canvas = Canvas(backend, self.app.palette, cfg)
        canvas.in_front = False
        slot = SessionSlot(session["id"], canvas, record=dict(session), recording_bar=recording_bar)
        slot.attach_started = defer_attach
        # The engine's answers to the session's queries leave through the one input path (DT3, DT4 b), for
        # this session's attachment and no other.
        backend.set_reply_callback(functools.partial(self._on_reply, slot))
        if then is not None:
            slot.after_attach.append(then)
        self.slots.append(slot)
        self.query_one("#canvases").mount(canvas)
        if front or self._front is None:
            canvas.in_front = True
            self.show_front(slot)
            # The canvas's first Resized starts the attach, but a layout pass that already holds the
            # canvas in its composition (any widget's region query rebuilt it after the mount) never
            # posts that Resize, and the attach would never start. Read the size after each refresh:
            # the canvas's own size once it reports one; at most three refreshes, then the window, as
            # the hidden path does. `_start_attach` keeps the first starter, so the canvas's own event
            # still wins when it arrives.
            self.call_after_refresh(self._fallback_attach, slot, canvas, 1)
        else:
            canvas.display = False
            # Never laid out, so no first resize starts the attach: it starts from the window now.
            self._start_attach(slot, *self.fit_size())
        self._mark_fleet_dirty()
        return slot

    def open_device_login(self, target: str, term: str, size: tuple[int, int], **kwargs: Any) -> Any:
        from uuid import uuid4

        from .device_login import DeviceLoginPane

        if self._refuse_while_signing_out():
            return None
        slot = self._add_slot({"id": f"pending-{uuid4().hex}", "target_id": target,
                               "state": "live", "owner": self.app.username}, defer_attach=True)
        pane = DeviceLoginPane(self, slot, target, term, size, **kwargs)
        slot.device_login = pane
        slot.device_gate = True
        self.query_one("#canvases").mount(pane)
        return pane

    def adopt_device_attachment(self, slot: SessionSlot, attachment: Any) -> None:
        if slot.closed:
            self._close_attachment(attachment)
            return
        slot.session_id = attachment.session["id"]
        slot.record = dict(attachment.session)
        slot.device_attachment = attachment
        slot.attach_coro = self._attach_and_pump(slot, *self.fit_size(), attachment=attachment)
        slot.worker = self.run_worker(slot.attach_coro, exclusive=False)
        self._mark_fleet_dirty()

    def request_device_size(self, slot: SessionSlot) -> None:
        slot.device_size_pending = True
        if slot.pump is not None and slot.pump.state.dump_seen:
            slot.device_size_pending = False
            state = slot.pump.state
            size = self.fit_size()
            if state.holds_keyboard and size != state.size_in_effect:
                self._spawn(slot.pump.resize(*size))

    def _run_then(self, slot: SessionSlot, then: Callable[[SessionSlot], Any]) -> None:
        """Run `then` once this session has attached: now, or when its `attached` frame has been applied."""
        if slot.pump is not None and slot.pump.state.client_id is not None:
            outcome = then(slot)
            if asyncio.iscoroutine(outcome):
                self.run_worker(outcome, exclusive=False)
        else:
            slot.after_attach.append(then)

    def show_front(self, slot: SessionSlot) -> None:
        """Bring `slot` to the front: paint it from its own grid at once, say whose keys these are. Nothing is
        sent to any session (D44; terminal-size §4: nothing the TUI opens or closes asks)."""
        self._replay_lookup = None
        previous = self._front
        if slot is not previous:
            self.close_scroll_view()  # the viewport goes back to the bottom while the session is still the one in front
        if self.view_open:
            self.close_fleet_view()  # a session came to the front: the operator wants to see it
        if self.replay_open:
            self.close_replay(back=False)  # a rail chip closes the replay (P2)
        if slot is previous:
            self._mark_fleet_dirty()
            return
        if previous is not None:
            previous.canvas.send_to_back()
            previous.canvas.display = False
            if previous.device_login is not None:
                previous.device_login.display = False
                focused = self.focused
                if focused is not None and previous.device_login in focused.ancestors_with_self:
                    self.set_focus(None)  # a hidden pane gives up the keys held in its widgets
        self._front = slot
        slot.unseen = False
        slot.canvas.display = True
        slot.canvas.bring_to_front()
        if self._sidebar_has_keys():
            self.set_focus(None)  # a session came to the front: the keys go to it, and the sidebar stays as it is
        if slot.device_login is not None and slot.device_gate:
            slot.device_login.display = True  # the overlay shows over the canvas; a pane has no bring_to_front
            slot.device_login.take_front_focus()  # a login in front takes the keys its answers need
        self._sync_prompts()
        self._sync_dialogs()
        self._sync_alerts()
        self.refresh_status()
        self._mark_fleet_dirty()
        if previous is not None and previous.ended is not None:
            self._close_slot(previous)  # an ended session's chip stays until you move on (D36)
        if slot.ended is not None and not slot.ended_dialog_shown:
            self._show_end_dialog(slot)

    def switch_to_number(self, number: int) -> None:
        """`^\\ 1`-`^\\ 9`: the session on that rail chip. A session has a number only while it is open in this
        window (D41), so N resolves against the same numbered list the rail shows; a session not open here has
        no digit and is reached from the side panel or the full view."""
        assert self.fleet is not None
        live = self._live()
        stale, asks = self._attention()
        open_ids = [s.session_id for s in self.slots]
        scan = self.fleet.scan(open_here=open_ids, stale_with_me=stale, question_for_me=asks, live=live)
        open_set = set(open_ids)
        rail_ids = [sid for sid in scan.chip_ids if sid in open_set]
        chips = self.fleet.chips(scan=replace(scan, chip_ids=rail_ids), front=None, question_for_me=asks,
                                 stale_with_me=stale, live=live)
        chip = next((c for c in chips if c.number == number), None)
        if chip is None:
            self.app.notify(f"No session is numbered {number}.", title="not available", severity="warning",
                            markup=False)
            return
        self.bring_forward(chip.session_id)

    def bring_forward(self, session_id: str, *, origin: str | None = None) -> None:
        """A chip or a sidebar row: the session comes to the front, attaching first when it is not open here. An ended
        session's row replays its recording (P29)."""
        slot = self.slot_for(session_id)
        if slot is not None:
            self.show_front(slot)
            return
        record = self._record_for(session_id)
        if record is not None and record.get("state") in ENDED_STATES:
            self.replay_session(session_id, origin=origin)
            return
        if record is None:
            self.app.notify(f"session {session_id} is not in the fleet any more", severity="warning",
                            markup=False)
            return
        if not is_attachable(record.get("state")):
            self.app.notify(f"session {session_id} is {record.get('state')} — cannot attach",
                            severity="warning", markup=False)
            return
        self.open_session(record)

    def _step(self, step: int) -> None:
        if len(self.slots) < 2 or self._front is None:
            return
        index = self.slots.index(self._front)
        self.show_front(self.slots[(index + step) % len(self.slots)])

    # -- Take back (D45) --

    def _take_back_reason(self, record: dict) -> str | None:
        """Why Take back does not apply to this session, or None: a session you own that another login types in."""
        me = self._me()
        if record.get("owner") != me:
            return "only the owner's clients can take the keyboard"
        holder = record.get("control_holder")
        if holder is None:
            return "nobody holds the keyboard"
        if holder.get("user") == me:
            return "you already hold the keyboard"
        return None

    def take_back_session(self, session_id: str) -> None:
        """`t` on a sidebar row: the session comes to the front (attaching first when it is not open here, the gate
        first), then `handoff` to this client's own (typing-ownership step 9)."""
        record = self._record_for(session_id)
        if record is None:
            return
        why = self._take_back_reason(record)
        if why is not None:
            self.app.notify(f"Take back: {why}.", title="not available", severity="warning", markup=False)
            return
        front = bool(self.app.cfg["watch.take_back_brings_to_front"])
        slot = self.slot_for(session_id)
        if slot is not None:
            if front:
                self.show_front(slot)
            self._run_then(slot, self._take_back)
            return
        if not is_attachable(record.get("state")):
            self.app.notify(f"session {session_id} is {record.get('state')} — cannot attach",
                            severity="warning", markup=False)
            return
        self.open_session(record, then=self._take_back, front=front)

    async def _take_back(self, slot: SessionSlot) -> None:
        pump = slot.pump
        if pump is None:
            return
        why = A.blocked("take_back", A.Facts(pump.state, open_sessions=len(self.slots)))
        if why is not None:
            self.app.notify(f"Take back: {why}.", title="not available", severity="warning", markup=False)
            return
        try:
            await pump.handoff(pump.state.client_id)
        except ConnectionClosed:
            pass  # the pump's read loop sees the close and handles it

    # -- the rail and the sidebar: clicks and keys --

    def on_rail_activated(self, message: Rail.Activated) -> None:
        message.stop()
        action = message.action
        if action == ACT_BACK:
            self.return_to_canvas()
        elif action == ACT_MENU:
            self.run_worker(self.run_action_id("menu"), exclusive=False)
        elif action in (ACT_FLEET, ACT_MORE):
            if message.by_key and action == ACT_FLEET:
                # Enter reads the fleet like a click does.
                self.open_sidebar(pane=PANE_TARGETS)
            else:
                self.open_sidebar()
        elif action == ACT_NEEDS:
            if message.by_key:
                # Enter on Sessions opens the panel on its Sessions list, with the same fleet read a click
                # and `^\ f` do.
                self.open_sidebar(pane=PANE_SESSIONS)
            else:
                self.open_needs_you()
        elif action == ACT_ALERTS:
            self.open_fleet_view(TAB_ALERTS)
        elif action == ACT_VAULT:
            self.run_worker(self.run_action_id("credentials"), exclusive=False)
        elif action == ACT_CHIP and message.arg is not None:
            self.bring_forward(message.arg)
            if message.by_key:
                self.set_focus(None)
                self.refresh_status()
        elif action == ACT_NEW:
            self.run_worker(self.run_action_id("new_session"), exclusive=False)

    def on_sidebar_command(self, message: Sidebar.Command) -> None:
        message.stop()
        self._sidebar_command(message.name, message.arg)

    def _sidebar_command(self, name: str, arg: str | None = None) -> None:
        sidebar = self.sidebar
        assert sidebar is not None and self.fleet is not None
        sid = arg or sidebar.selected_session
        if name == CMD_CLOSE:
            self.close_sidebar()
        elif name == CMD_BACK:
            self.return_to_canvas()
        elif name == CMD_FOLD:
            sidebar.toggle_fold()
        elif name == CMD_OPEN_TARGET:
            self._open_target(arg)
        elif name == CMD_PICK and sid is not None:
            self.bring_forward(sid)
            self._after_pick()
        elif name == CMD_TAKE_BACK and sid is not None:
            self.take_back_session(sid)
            self._after_pick()
        elif name == CMD_WHOS_HERE and sid is not None:
            if self.slot_for(sid) is None:
                self.app.notify("Who's here: open the session first (Enter).", title="not available",
                                severity="warning", markup=False)
                return
            self.bring_forward(sid)
            self._after_pick()
            self.run_worker(self.run_action_id("who"), exclusive=False)
        elif name == CMD_MODE:
            self.fleet.filter_mode = arg if arg in ("mine", "all") else (
                "all" if self.fleet.filter_mode == "mine" else "mine")
            self._mark_fleet_dirty()
        elif name == CMD_FULL_VIEW:
            self.open_fleet_view()
        elif name == CMD_END and sid is not None:
            self.end_session(sid)
        elif name == CMD_NEW:
            self.run_worker(self.run_action_id("new_session"), exclusive=False)
        elif name == CMD_ALERTS:
            self.open_fleet_view(TAB_ALERTS)
        elif name == CMD_FILTER:
            # Ruling 18 (2026-11-22): `/` enters the filter of the list that holds the keys. The widget posts the
            # command; the screen acts, as every other list command goes.
            sidebar.start_filter()
            sidebar.focus()
        elif name == CMD_KEYS:
            self.do_keys()
        elif name == CMD_DETAILS:
            self._open_target_details(arg)
        elif name == CMD_TARGET_NEW:
            self._target_write_command(CMD_TARGET_NEW, None)
        elif name == CMD_RETRY:
            if arg == "targets":
                self._fetch_targets()
            elif arg == "targets-more":
                # `r` on the failed-more line retries from the kept cursor (rule 9, 2026-11-22).
                self._fetch_targets(more=True)
            else:
                if self.poller is not None:
                    self.poller.last_error = None
                    self.poller.refresh_async()
                self._mark_fleet_dirty()

    # -- attach --

    def on_canvas_view_changed(self, event: Canvas.ViewChanged) -> None:
        event.stop()
        if self._front is not None and event.canvas is self._front.canvas:
            self.refresh_status()

    def on_canvas_resized(self, event: Canvas.Resized) -> None:
        event.stop()
        slot = self.slot_of(event.canvas)
        if slot is None:
            return
        if slot is self._front:
            self.refresh_status()
        if slot.attach_started or event.size.width <= 0:
            return
        # The canvas's size goes out in the `attach` frame as information only (DT16): no `resize`
        # follows it, so attaching never changes anyone's grid (session-attach R5, CR4).
        self._start_attach(slot, max(event.size.width, 1), max(event.size.height, 1))

    def _fallback_attach(self, slot: SessionSlot, canvas: Canvas, tries: int) -> None:
        """The re-attach fallback, read after a refresh: the canvas's own size once it reports one. While it
        still reports `Size(0, 0)`, check again after the next refresh, at most three in all; after the third,
        start from `fit_size()`. The canvas's own first `Resized` wins whenever it arrives."""
        if slot.attach_started or slot.closed:
            return
        if canvas.size.width > 0 and canvas.size.height > 0:
            self._start_attach(slot, canvas.size.width, canvas.size.height)
        elif tries >= 3:
            self._start_attach(slot, *self.fit_size())
        else:
            self.call_after_refresh(functools.partial(self._fallback_attach, slot, canvas, tries + 1))

    def _start_attach(self, slot: SessionSlot, cols: int, rows: int) -> None:
        if slot.attach_started or slot.closed:
            return
        slot.attach_started = True
        slot.worker = self.run_worker(self._attach_and_pump(slot, cols, rows), exclusive=False)

    async def _attach_and_pump(self, slot: SessionSlot, cols: int, rows: int, *, attachment: Any = None) -> None:
        cfg = self.app.cfg
        pump = AttachmentPump(
            self.app.client, slot.session_id, sink=functools.partial(self._sink, slot),
            state=AttachmentState(
                session_id=slot.session_id, user=self.app.username,
                event_log=EventLog.from_config(cfg, functools.partial(self.app.log_added, slot.session_id))),
            hooks=PumpHooks(on_event=functools.partial(self._on_event, slot),
                            on_reattach=functools.partial(self._on_reattach, slot),
                            on_backoff=functools.partial(self._on_backoff, slot),
                            on_attached=functools.partial(self._on_attached, slot),
                            on_run_done=functools.partial(self._on_run_done, slot),
                            on_login_needed=functools.partial(self._on_login_needed, slot)),
            backoff_ms=tuple(int(step) for step in cfg["reattach.backoff_ms"]),
            cols=cols, rows=rows, auto=cfg["reattach.auto"])
        slot.pump = pump
        try:
            try:
                await pump.start(attachment)
            except AttachRefused as exc:
                if close_outcome(exc.code).go_login:
                    # The account-ended outcome (4017) was already applied by `start()` and routed to
                    # Login through `on_login_needed`, which marked every slot of this login leaving.
                    # Return at once: no size/typist sync, no `_after_attached`, no end view, no dialog
                    # parked on the workspace `_to_login` is tearing down.
                    return
                self._leave(slot, f"attach refused: {exc.reason or 'close ' + str(exc.code)}", cancel=False)
                return
            except ApiError as exc:
                # Every ApiError here — the ticket mint's own call, since async_attach runs it off
                # the loop — gets the same toast every other screen's API errors get, including the
                # 401-routes-to-Login rule (`notify_api_error`): a 401 anywhere sends the operator
                # back to Login, not just the ones that happen to originate from a screen's own
                # `call_api`.
                if slot.leaving:
                    return
                slot.leaving = True
                slot.left = str(exc)
                self.app.notify_api_error(exc)
                if exc.status != 401:
                    self._close_slot(slot, cancel=False)
                return
            except (HttpError, OSError, HandshakeError, ProtocolError) as exc:
                self._leave(slot, f"could not attach: {exc}", cancel=False)
                return
            self._sync_size(slot)
            self._sync_typist(slot)
            if slot.recording_bar and (pump.state.recording or {}).get("active"):
                slot.bar_until = self.app.wall_clock() + cfg["gates.recording_bar_s"]
            self._after_attached(slot)
            # The pump reads, applies frames and reattaches with backoff (DT13, D26); it returns
            # only when the session is over for this client.
            await pump.wait_closed()
            if not slot.leaving and pump.state.close is not None:
                self._show_end(slot, pump.state)
        finally:
            # The pump's own task is the one reader of the socket; an explicit detach cancels this
            # worker and lands here, so the socket closes without a second reader racing it.
            await pump.stop()

    def _after_attached(self, slot: SessionSlot) -> None:
        if slot is self._front:
            self._sync_prompts()
            self.refresh_status()
        self._mark_fleet_dirty()
        # Ruled O4: the target's prompt pattern is read on the attach and given to this canvas; an invalid one is
        # ignored and named once in this session's status line. Attachment-local. The pattern is the record's
        # effective one, so a target that follows its vendor's template is marked by it.
        self.run_worker(self._load_prompt_pattern(slot), exclusive=False)
        waiting, slot.after_attach = slot.after_attach, []
        for then in waiting:
            self._run_then(slot, then)

    async def _load_prompt_pattern(self, slot: SessionSlot) -> None:
        target = slot.target
        if self.app.under_drive:
            return  # Option D: the attach-time pattern read is the interactive pane's alone. Under drive (headless),
            # decoration is invisible on screen text, so nothing is read; drive's send-gate lifecycle is untouched.
        if slot.closed:
            return
        try:
            record = await asyncio.to_thread(self.app.client.get_target, target)
        except (ApiError, HttpError, OSError, ValueError):
            return  # the inventory unreadable is not a prompt mark, and not this session's to name
        if slot.closed:
            return
        if not isinstance(record, dict) or record.get("id") != target:
            return  # a stale target response marks nothing
        source = record.get("effective_prompt_pattern")
        if source is None or source == "":
            # No pattern shows no prompt marks (the corpus supplies no generic one), and an empty one is no detection,
            # even with a vendor (Storage §3.6): nothing is marked and nothing is named.
            return
        try:
            compiled = compile_pattern(source)
        except ParseError as exc:
            self.set_login_status(slot, f"prompt pattern ignored: {exc}")
            return
        slot.canvas.set_prompt_pattern(compiled)

    # -- the pump's callbacks, each for the session it belongs to --

    def _sink(self, slot: SessionSlot, kind: str, data: bytes) -> list[bytes] | None:
        """Session bytes into the grid, on the attachment's feed thread (DT20). A `dump` resets the
        grid at the `prefix` geometry; output follows the size in effect. This half must not touch
        Textual or the state: it returns the engine's replies for the processor to deliver on the
        loop (`_on_run_done`). The dump geometry is read here from the state the loop set when it
        applied `prefix`, which cannot change while the processor is blocked on this run."""
        if self._unmounted or slot.closed or slot.pump is None:
            return None
        state = slot.pump.state
        canvas = slot.canvas
        if kind == "dump":
            cols = state.dump_cols or state.size_cols or canvas.backend.cols
            rows = state.dump_rows or state.size_rows or canvas.backend.rows
            return canvas.feed_run("dump", data, cols=cols, rows=rows)
        return canvas.feed_run("output", data)

    async def _on_run_done(self, slot: SessionSlot, state: AttachmentState, role: str,
                           data: bytes, replies: list[bytes]) -> None:
        """The loop-side half of a run (DT20), before the next frame is applied. A dump rebuilt the
        grid at the prefix geometry, so the canvas's row caches reset and the grid takes the latest
        size in effect (session-attach R13); output marks a background chip unseen. The engine's
        replies are delivered now, under this attachment's own DT4 (b) state, so a reply produced by
        byte *k* is judged against the state as of byte *k* (DT4 b)."""
        if self._unmounted or slot.closed:
            return
        canvas = slot.canvas
        if role == "dump":
            canvas.after_run("dump")
            slot.awaiting_dump = False
            self._sync_size(slot)
            if slot.device_size_pending and not slot.device_gate:
                self.request_device_size(slot)
            if self._scroll_mode and slot is self._front:
                self._check_selection()
        else:
            canvas.after_run("output")
            self._sync_size(slot)
            if self._scroll_mode and slot is self._front:
                if canvas.backend.active_screen() == G.SCREEN_ALTERNATE:
                    self.close_scroll_view()  # a full-screen program has no scrollback, and wants its keys
                else:
                    self._check_selection()
                    self.refresh_status()  # the rows held, and so how far back the view is, changed
            if slot is not self._front and not slot.unseen:
                slot.unseen = True
                self._mark_fleet_dirty()
        for reply in replies:
            # Await the write, so the reply leaves before the next frame is applied and DT4 (b) judges
            # it against the state as of the bytes that produced it (DT20).
            await self.send_input(SOURCE_REPLY, reply, slot)

    def _on_event(self, slot: SessionSlot, state: AttachmentState, message: object) -> None:
        if self._unmounted or slot.closed:
            return
        kind = message.get("t") if isinstance(message, dict) else None
        if kind == "prefix":
            slot.awaiting_dump = True
        if kind in ("token", "attached"):
            slot.keys_not_sent = False
        front = slot is self._front
        if kind == "token" and front:
            self._tell_keyboard_moved(slot, state)
        self._sync_size(slot)
        self._sync_typist(slot)
        if kind is None:
            return  # output bytes change nothing a dialog or the rail shows
        if front:
            self._toast_for(slot, kind, state, message)
            self._sync_prompts()
            self._sync_dialogs()
            self.refresh_status()
        elif kind == "notice":
            slot.was_ending = state.ending
        self._mark_fleet_dirty()

    # -- toasts: every state change says so once (D22); the status row keeps what persists --

    def _toast(self, text: str, title: str, severity: str = "information") -> None:
        self.app.toast(text, title=title, severity=severity)

    def _target(self, slot: SessionSlot | None = None) -> str:
        slot = slot or self._front
        if slot is None:
            return self.app.initial_target or ""
        return slot.target

    def _toast_for(self, slot: SessionSlot, kind: str, state: AttachmentState, message: dict) -> None:
        if kind == "stale":
            if state.stale_state == "pending":
                self._toast("The screen may be wrong: output was lost.", "stale", "warning")
            elif state.stale_state == "chosen":
                by = (message.get("by") or {}).get("user") or "someone"
                what = _STALE_CHOSEN.get(state.stale_choice or "", state.stale_choice or "a choice")
                self._toast(f"{by} chose to {what}.", "stale")
        elif kind == "quiet_prompt":
            self._toast(f"{self._target(slot)} asks: {message.get('text', 'Kill the session?')}", "question",
                        "warning")
        elif kind == "notice":
            if state.ending and not slot.was_ending:
                self._toast("This session is in a warning window: see the status row.", "ending",
                            "warning")
            elif not state.ending and slot.was_ending:
                self._toast("The warning was withdrawn.", "ending")
            slot.was_ending = state.ending
        elif kind == "data_path":
            if state.data_path == "lost":
                self._toast("The data path was lost; input is refused for now.", "data path", "warning")
            elif state.data_path == "restored":
                self._toast("The data path is restored.", "data path")
        elif kind == "input_refused":
            reason = state.last_input_refused
            text = REFUSAL_TEXT.get(reason, "input was refused").lstrip("◐◌ ")
            self._toast(text[:1].upper() + text[1:] + ".", "refused", "warning")

    def _on_attached(self, slot: SessionSlot, state: AttachmentState, attempt: object) -> None:
        if self._unmounted or slot.closed:
            return
        slot.was_ending = state.ending
        slot.input_notice = ""
        if slot is self._front:
            if isinstance(attempt, int) and attempt > 1:
                self._toast("Reattached.", "session")
            self._sync_prompts()
            self.refresh_status()
        self._mark_fleet_dirty()

    def account_login_ended(self) -> None:
        """End this login's views together; drive observes each attachment before the stack is removed."""
        from ..model.attachment import CLOSE_ACCOUNT_LOGIN_ENDED
        from .accounts import LOGIN_ENDED

        for slot in self.slots:
            # Every slot of this login leaves, a slot that never attached included (its close was
            # already applied by the 4017 path). The end is applied to an attached slot that is not
            # closed yet, so drive observes each attachment before the stack is removed.
            slot.leaving = True
            if slot.pump is not None and slot.pump.state.client_id is not None and not slot.pump.state.closed:
                slot.pump.state.apply_close(CLOSE_ACCOUNT_LOGIN_ENDED)
        self.app.notify_api_error(ApiError(401, "unauthenticated", LOGIN_ENDED))

    def _on_login_needed(self, slot: SessionSlot) -> None:
        """A 401 on the reattach path (DT13): the same rule as the first attach's 401 above, told through
        `notify_api_error` and routed to Login. The slot is marked leaving here because the pump ends with close
        4003 straight after this hook, and the end dialog must not be put on top of the login page."""
        if self._unmounted or slot.leaving:
            return
        if slot.pump is not None and slot.pump.state.close is not None and slot.pump.state.close.go_login:
            self.account_login_ended()
            return
        exc = ApiError(401, "unauthenticated", REATTACH_LOGIN_GONE)
        slot.leaving = True
        slot.left = str(exc)
        self.app.notify_api_error(exc)

    def _on_backoff(self, slot: SessionSlot, state: AttachmentState, attempt: object) -> None:
        if self._unmounted or slot.closed:
            return
        if slot is self._front:
            if attempt == 1:
                self._toast("The connection was lost; reattaching. Esc stops.", "session", "warning")
            self.refresh_status()
        self._mark_fleet_dirty()

    def _tick(self) -> None:
        """Once a second the row is read again: the countdown, the reattach wait and the recording text all move
        with the clock. The sidebar's clocks move by re-laying out the right-hand fields of the rows it paints;
        its model is rebuilt only when the records changed since the last build. The full view formats every row
        of its model, so while it is open its own model is rebuilt at the new clock."""
        self.refresh_status()
        if self._fleet_dirty:
            self._sync_fleet_widgets()
            return
        self._refresh_painted_clocks()
        self._refresh_view_clocks()

    def _refresh_view_clocks(self) -> None:
        """The full view's clocks: its model formats every row it lists, so the only way to move them is to rebuild
        that model at the new clock. Only while the view is open; a closed view is never rebuilt by a tick."""
        if self._unmounted or self.fleet is None or self.fleet_view is None or not self.view_open:
            return
        self.fleet.set_own_user(self._me())
        live = self._live()
        stale, asks = self._attention()
        open_ids = [slot.session_id for slot in self.slots]
        scan = self.fleet.scan(open_here=open_ids, stale_with_me=stale, question_for_me=asks, live=live)
        self.fleet_view.set_model(self._fleet_view_model(live, scan, stale, asks))

    def _refresh_painted_clocks(self) -> None:
        """The clocks of the rows the sidebar paints, read from the records at the new `now`. No entry is built
        and no model is rebuilt here: a tick changes rows with a clock, not 14,000 entries."""
        sidebar = self.sidebar
        if self._unmounted or sidebar is None or not self.sidebar_open or self.fleet is None:
            return
        rows = sidebar.view.rows
        if not rows:
            return
        merged = {**self.fleet.records, **self._live()}
        stale, asks = self._attention()
        now = self.app.wall_clock()
        times = {(group, sid): self._time_state(merged[sid], sid, stale, asks, now)
                 for group, sid in rows if sid in merged}
        if sidebar.refresh_times(times):
            # A painted row's right-hand fields changed width (a clock that grew, a REC that no longer fits), so
            # that row's login width is decided with them and only a rebuild paints it. The tick marks the model
            # dirty; the coalesced rebuild runs at the next refresh of the screen.
            self._mark_fleet_dirty()

    def _tell_keyboard_moved(self, slot: SessionSlot, state: AttachmentState) -> None:
        """Tell the operator when the keyboard comes to this client or leaves it (D22; Frontend §9). Coming to this
        client is the session frame's one notice (`_note_keyboard_gained`), with no toast beside it; leaving is a toast.
        The state already holds the move, with the holder before it."""
        move = state.token_history[-1]
        before = move["previous"]
        had = before is not None and before.get("client_id") == state.client_id
        has = state.holds_keyboard
        if has and not had:
            self._note_keyboard_gained(slot, move["reason"], before)
            return
        if had and not has:
            # The same slot losing the keyboard clears the frame's notice at once (any later token move away
            # from you); leaving keeps its toast.
            slot.keyboard_notice = ""
            slot.keyboard_notice_until = 0.0
            self.refresh_status()
            holder = state.holder
            who = "nobody" if holder is None else str(holder.get("user") or holder.get("client_id"))
            if holder is None:
                text = "The keyboard was put aside."
            elif move["reason"] == "takeover":
                text = f"{who} took the keyboard (owner)."
            else:
                text = f"{who} now holds the keyboard."
        else:
            return
        self.app.notify(text, title="keyboard", markup=False)

    def _note_keyboard_gained(self, slot: SessionSlot, reason: str, before: dict | None) -> None:
        """The session frame's one line for the keyboard coming to this client (Frontend §9): `you type now: ana left`.
        It shows for `toasts.seconds`, on the session it concerns, wherever the keys are."""
        who = "nobody" if before is None else str(before.get("user") or before.get("client_id"))
        detail = {"detach": f"{who} left", "handoff": f"{who} handed it to you", "owner": "the owner gave it to you",
                  "release": f"{who} gave it back", "takeover": f"you took it from {who}"}.get(reason, "")
        slot.keyboard_notice = "you type now" + (f": {detail}" if detail else "")
        slot.keyboard_notice_until = self.app.wall_clock() + self.app.cfg["toasts.seconds"]
        self.refresh_status()

    def _on_reattach(self, slot: SessionSlot, state: AttachmentState, step: object) -> None:
        # A new attachment starts clean: whatever dump the dropped one was owed will never arrive.
        slot.awaiting_dump = False
        if slot is self._front:
            self.refresh_status()

    # -- the prompts and alerts over the canvas --

    def _stale_wanted(self) -> bool:
        """The stale dialog is the keyboard holder's alone (stale-screen step 4); a token move voids it."""
        state = self.pump.state if self.pump is not None else None
        return (self.ended is None and state is not None and not state.closed
                and state.stale_state == "pending" and state.stale_prompt is not None
                and state.holds_keyboard)

    def _sync_prompts(self) -> None:
        if self._unmounted or self._stale_panel is None or self._stale_banner is None:
            return
        panel, layer, box = self._stale_panel, self._stale_layer, self._quiet_box
        slot = self._front
        state = slot.pump.state if slot is not None and slot.pump is not None else None
        if state is not None and self._stale_wanted():
            prompt = state.stale_prompt
            if panel.prompt_id != prompt["prompt_id"]:
                panel.open_for(state, prompt, self._target(), self.app.cfg["prompts.input_guard_ms"])
                slot.refusals_seen = state.refusal_count
            elif state.refusal_count != slot.refusals_seen:
                slot.refusals_seen = state.refusal_count
                refused = state.last_request_refused or {}
                if refused.get("request") == "stale_answer":
                    panel.refused(str(refused.get("reason")))
            layer.display = True
        else:
            layer.display = False
            panel.prompt_id = None
        # The notice is every attached client's, not the holder's alone (stale-screen rule 18).
        self._stale_banner.display = (state is not None and self.ended is None and not state.closed
                                      and state.stale_state == "pending")
        asked = state.quiet_prompt if state is not None and self.ended is None and not state.closed else None
        if asked is not None:
            holder = None if state.holds_keyboard or state.holder is None else state.holder.get("user")
            box.show_for(self._target(), asked, holder and str(holder),
                         A.blocked("take_back", self.facts()) is None)
        box.display = asked is not None

    def _sync_alerts(self) -> None:
        if self._unmounted or self._alert_stack is None or not self._alert_stack.is_attached:
            return
        model = self.app.alerts
        shown = ([a for a in reversed(list(model.active.values())) if a.alert_id not in model.dismissed]
                 if model.popup and model.allowed else [])
        self._alert_stack.show(shown)

    def stale_active(self) -> bool:
        return self._stale_layer is not None and bool(self._stale_layer.display)

    async def answer_stale(self, choice: str) -> None:
        """The holder's choice, sent with the outstanding `prompt_id` (stale-screen step 11). Choosing
        `fresh_session` also opens New session on this target; the old session is left running (rule 14)."""
        panel, pump = self._stale_panel, self.pump
        if panel is None or pump is None or panel.answered or panel.prompt_id is None:
            return
        panel.answered = True
        try:
            await pump.answer_stale(panel.prompt_id, choice)
        except ConnectionClosed:
            return  # the pump's read loop sees the close and handles it
        if choice == "fresh_session":
            slot = self._front
            target = self._target()
            self._leave(slot, "detached — the session lives on", warn=False)
            self._new_session_dialog(target)

    async def answer_quiet(self, kill: bool) -> None:
        """Answer the question with its own `prompt_id` (quiet-prompt rule 9)."""
        pump = self.pump
        if pump is None or pump.state.quiet_prompt is None:
            return
        try:
            await pump.answer_quiet_prompt(pump.state.quiet_prompt["prompt_id"], kill)
        except ConnectionClosed:
            return
        pump.state.quiet_answered()
        self._sync_prompts()
        self._sync_dialogs()
        self.refresh_status()
        self._mark_fleet_dirty()

    def ask_kill(self) -> None:
        def decided(kill: bool | None) -> None:
            if kill:
                self.run_worker(self.answer_quiet(True), exclusive=False)
            elif kill is False:
                self.run_worker(self.answer_quiet(False), exclusive=False)

        self._push_session_dialog(ConfirmKillScreen(self, self._target()), self.session_id, decided)

    # -- the end of a session for this client (F10, D36) --

    def _show_end(self, slot: SessionSlot, state: AttachmentState) -> None:
        """The pump stopped for good. Reattaching that was stopped leaves the screen as it is, with its row;
        anything else is a state the operator reads in a dialog, over the last screen. A session that was not in
        front shows ✕ on its chip and its dialog when it comes to the front."""
        if state.reattach_stopped:
            if slot is self._front:
                self.refresh_status()
            return
        view = ended_view(state, self._target(slot))
        if view is None:
            return
        slot.ended = view
        slot.keyboard_notice = ""  # an ended session shows no keyboard notice
        slot.keyboard_notice_until = 0.0
        slot.canvas.dimmed = view.ended
        if slot is self._front:
            self.close_scroll_view()
            self._sync_prompts()
            self._show_end_dialog(slot)
        self._mark_fleet_dirty()

    def _show_end_dialog(self, slot: SessionSlot) -> None:
        if self.app.screen_lock.locked:
            # The lock refuses a pop, so the screens over the workspace cannot be cleared for the dialog now: it waits
            # for the unlock and is shown after a re-check of the slot (it may have been closed, or left the front).
            self.app.screen_lock.after_unlock(lambda: self._show_end_dialog_after_lock(slot))
            return
        self._prune_dialog_sessions()
        self._pop_session_dialogs(slot)  # pop only this session's dialogs; leave the operator's unrelated ones open
        self.refresh_status()  # the end is said in the status row at once, whether a dialog is open
        if self.app.screen is not self:
            # An unrelated dialog is still open over the workspace: the ended screen comes up when it closes, and only
            # if this session is still the front one then (D36). The end words are already in the row.
            self._deferred_end_slot = slot
            return
        self._show_ended_screen(slot)

    def _show_ended_screen(self, slot: SessionSlot) -> None:
        slot.ended_dialog_shown = True
        self._toast(slot.ended.title, "session", "warning")
        self.app.push_screen(EndedScreen(self, slot.ended, self._target(slot)))
        self.refresh_status()

    def _pop_session_dialogs(self, slot: SessionSlot) -> None:
        """Pop the screens recorded for this session's id from the top of the stack; stop at any screen that is not
        one of them (the operator's unrelated dialog), so it stays open."""
        while (self.app.screen is not self and len(self.app.screen_stack) > 1
               and self._dialog_session.get(self.app.screen) == slot.session_id):
            self._dialog_session.pop(self.app.screen, None)
            self.app.pop_screen()

    def _prune_dialog_sessions(self) -> None:
        """Drop recorded dialogs that have left the stack (the operator closed them)."""
        stack = self.app.screen_stack
        for screen in list(self._dialog_session):
            if screen not in stack:
                del self._dialog_session[screen]

    def _push_session_dialog(self, screen: Any, session_id: str, callback: Any = None) -> None:
        """Push a dialog and record which session it belongs to, so a session's end
        pops only its own dialogs and leaves the operator's unrelated ones open."""
        self.app.push_screen(screen, callback)
        self._dialog_session[screen] = session_id

    def on_screen_resume(self) -> None:
        self._complete_deferred_end()

    def _complete_deferred_end(self) -> None:
        """A stack change may expose the ended session's dialogs beneath an unrelated dialog (D36)."""
        slot = self._deferred_end_slot
        if (slot is not None and slot is self._front and not slot.closed and slot.ended is not None
                and not slot.ended_dialog_shown):
            self._deferred_end_slot = None
            self._show_end_dialog(slot)

    def _show_end_dialog_after_lock(self, slot: SessionSlot) -> None:
        if (self.is_attached and self.app.workspace() is self and slot is self._front and not slot.closed
                and slot.ended is not None and not slot.ended_dialog_shown):
            self._show_end_dialog(slot)

    def _sync_size(self, slot: SessionSlot) -> None:
        """The grid has the session's size: from `attached`, `prefix` and `size`, never the window's (D3)."""
        if slot.closed or slot.pump is None or slot.awaiting_dump:
            return
        cols, rows = slot.pump.state.size_in_effect
        if cols and rows:
            canvas = slot.canvas
            before = (canvas.backend.cols, canvas.backend.rows)
            canvas.resize_grid(cols, rows)
            if slot is self._front and (canvas.backend.cols, canvas.backend.rows) != before:
                if self._scroll_mode:
                    # The engine moved its viewport with the grid: the view is no longer on the rows it showed.
                    self.close_scroll_view()
                    self._toast("The size changed; back to live.", "scroll")
                self.refresh_status()

    def _sync_typist(self, slot: SessionSlot) -> None:
        if slot.pump is not None and not slot.closed:
            slot.canvas.typist = slot.pump.state.holds_keyboard

    # -- the window changed: at most one request, debounced (D18, terminal-size §4) --

    def window_changed(self, size: Size) -> None:
        """Called by the app on an *outer* window change, and only then: a widget's own resize, a
        dialog opening, a token move or the sidebar opening never reach here (D18, D44)."""
        cfg = self.app.cfg
        # The size the app reports is the one the event carries; `app.size` may not have caught up when
        # this runs, and the dialog must show the size it will ask for.
        self._window = size
        self._chrome_width = size.width
        self._layout_chrome()
        if self.pump is not None:
            # A clamped answer was final only until now (terminal-size §3).
            self.pump.state.window_changed()
        self._sync_dialogs()
        self.refresh_status()
        if not cfg["size.auto_request"] or self.pump is None:
            return
        if self._auto_timer is not None:
            self._auto_timer.stop()
        # Bind the request to the session in front now: if another comes to the front before it
        # fires, it is dropped (bringing a session to the front asks for nothing, D44).
        self._auto_slot = self._front
        self._auto_timer = self.set_timer(cfg["size.debounce_ms"] / 1000.0, self._fire_auto_request)

    async def _fire_auto_request(self) -> None:
        """Ask for the window minus the rail and the status row, once, if this client still types.
        Whatever the session answers — applied, or clamped to its own bounds — is final until the
        window changes again: nothing here re-asks after an answer (terminal-size §4)."""
        slot, self._auto_slot = self._auto_slot, None
        if slot is None or slot is not self._front:
            # Another session came to the front since the window changed: the request it owes is
            # dropped, never sent to the session now in front (§4: bringing one forward asks nothing).
            return
        pump = slot.pump
        if slot.device_gate:
            return
        if self._unmounted or pump is None or pump.state.closed or not pump.state.holds_keyboard:
            return
        cols, rows = self.fit_size()
        try:
            # timeout=0 (DT17): the `size` answer comes back through the pump, not through a read here.
            await pump.resize(cols, rows, timeout=0)
        except ConnectionClosed:
            pass  # the pump's read loop sees the close and handles it

    def fit_size(self) -> tuple[int, int]:
        """The window minus the rail, the session frame (its borders and one blank column each side) and the status
        row: what an explicit or an automatic request asks for, and what a new session is created with
        (terminal-size §4: session open carries the creator's size). The sidebar is not subtracted: opening it asks
        for nothing (D44)."""
        window = self._window or self.app.size
        cfg = self.app.cfg
        rail = self.rail.rail_width if self.rail is not None else int(cfg["rail.width"])
        return (max(window.width - rail - FRAME_COLUMNS, 1),
                max(window.height - (STATUS_ROWS if cfg["status.show"] else 0) - FRAME_ROWS, 1))

    @property
    def auto_size_on(self) -> bool:
        return bool(self.app.cfg["size.auto_request"])

    def toggle_auto_size(self) -> bool:
        """The operator's switch, for this run only (D18). Switching it on asks for nothing: the next
        window change does."""
        self.app.cfg.set_runtime("size.auto_request", not self.auto_size_on)
        self._sync_dialogs()
        self.refresh_status()
        return self.auto_size_on

    async def ask_size(self) -> str | None:
        """An explicit request for the window's size, labelled as one (terminal-size §4). None when
        sent; else why it was not. The answer arrives through the pump (DT17)."""
        why = A.blocked("ask_size", self.facts())
        if why is not None:
            return why
        cols, rows = self.fit_size()
        try:
            await self.pump.resize(cols, rows, timeout=0)
        except ConnectionClosed:
            # The socket closed between the typist check and the send: not sent, and say so, as the
            # automatic path treats it, rather than letting the exception escape a dialog or drive.
            return "the session's connection closed"
        return None

    # -- leaving a session (it lives on), and taking one off the screen --

    def _release_slot(self, slot: SessionSlot, *, cancel: bool = True) -> None:
        """Nothing the engine says after this is answered: the feed thread and the reply callback go
        before the grid does (DT20). A feed slice still running finishes under the backend lock, and the
        engine is freed only after it, so nothing ever writes to a freed terminal. `cancel` stops the
        attach worker too; a worker that is releasing its own slot is already on its way out."""
        if slot.closed:
            return
        if slot is self._front:
            self.close_scroll_view()
        slot.closed = True
        if slot.device_login is not None:
            slot.device_login.dispose()
            slot.device_login.remove()
        if cancel and slot.worker is not None:
            slot.worker.cancel()
        if slot.pump is None:
            # The worker never ran its body, so nothing owns the socket the device login handed over: close it
            # here, and close the never-started coroutine so its collection leaves no "never awaited" warning.
            if slot.attach_coro is not None:
                slot.attach_coro.close()
                slot.attach_coro = None
            if slot.device_attachment is not None:
                self._close_attachment(slot.device_attachment)
                slot.device_attachment = None
        if slot.pump is not None:
            # The pump's feed thread (DT20): told to end before the grid is freed. A worker already
            # inside `stop` has ended it, which is harmless.
            slot.pump.shutdown_feed()
        slot.canvas.backend.set_reply_callback(None)
        self._free_canvas(slot)
        self.app.tapped(slot.session_id, TAP_SLOT_CLOSED, slot)

    def _free_canvas(self, slot: SessionSlot) -> None:
        """Free the engine's grid after the feed thread has ended (DT20). With no slice running that is
        now. With one running, the join happens off the loop and the free follows it, so the loop (and
        with it every drive command) is not held for the length of a slice."""
        pump, canvas = slot.pump, slot.canvas
        if pump is None or not pump.feed_running():
            canvas.close()
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            pump.join_feed()
            canvas.close()
            return

        async def free() -> None:
            # Shield the join so a cancellation of this task does not stop the feed thread; the grid closes only
            # after the join returned. If the task is cancelled before that, it never closes here (the process
            # exit releases the grid), and the cancellation propagates (DT20).
            await asyncio.shield(pump.feed_stopped())
            canvas.close()

        task = loop.create_task(free())
        self._freeing.add(task)
        task.add_done_callback(self._freeing.discard)

    def _close_slot(self, slot: SessionSlot, *, cancel: bool = True) -> None:
        """Stop this session's attachment and take it off the screen. The session lives on. When it was in front,
        the next session open comes to the front; with none left the sidebar opens (`sidebar.open_when_no_session`)."""
        if slot not in self.slots:
            return
        index = self.slots.index(slot)
        self.slots.remove(slot)
        slot.leaving = True
        self._release_slot(slot, cancel=cancel)
        slot.canvas.remove()
        if slot is self._front:
            self._front = None
            if self.slots:
                self.show_front(self.slots[min(index, len(self.slots) - 1)])
            else:
                self._sync_prompts()
                if self.app.cfg["sidebar.open_when_no_session"]:
                    self.open_sidebar()
                self.refresh_status()
        self._mark_fleet_dirty()

    def _leave(self, slot: SessionSlot | None, message: str, *, warn: bool = True, cancel: bool = True) -> None:
        """The session could not be kept (an attach that failed) or is being left: say so, and take it off
        the screen. It lives on in the broker."""
        if slot is None or slot.leaving:
            return
        slot.leaving = True
        slot.left = message
        self.app.notify(message, title="session", severity="warning" if warn else "information", markup=False)
        self._close_slot(slot, cancel=cancel)

    def action_detach(self) -> None:
        """Leave the session in front, which lives on."""
        self._leave(self._front, "detached — the session lives on")

    async def detach_all(self) -> list[str]:
        """Leave every session open here (each lives on) and return their ids, in the order they were opened, only
        once every attach worker and pending attachment close has finished: the worker's `finally` closes its WebSocket,
        while a handoff whose worker never started is closed separately, so by then the
        close has been sent for each of them (sign out's order: the detaches first, then `logout()`). No toast per
        session: the caller says one thing."""
        self._logout_began = True  # sign-out's first step on this screen: every later poll reply is dropped
        detached: list[str] = []
        # Until no slot remains: a slot admitted before sign-out's gate closed (`_refuse_while_signing_out`) may
        # still appear while a worker is awaited, and each pass leaves it too.
        while self.slots or self._attachment_closes:
            slots = list(self.slots)
            workers = [slot.worker for slot in slots if slot.worker is not None]
            for slot in slots:
                slot.leaving = True
                slot.left = "signed out — the session lives on"
                self._close_slot(slot)
            detached.extend(slot.session_id for slot in slots)
            for worker in workers:
                with contextlib.suppress(Exception):  # a cancelled worker raises `WorkerCancelled`: that is the detach
                    await worker.wait()
            if self._attachment_closes:
                await asyncio.gather(*(asyncio.shield(task) for task in self._attachment_closes),
                                     return_exceptions=True)
        return detached

    # -- input: one path out (DT4) --

    async def send_input(self, source: str, data: bytes, slot: SessionSlot | None = None,
                         *, drive_gate: object | None = None) -> bool:
        """The one way bytes leave this screen for a session (the one in front unless `slot` says another). True
        when they were handed to the socket; False when DT4 held them back (typed input under the guard, derived
        input outside its conditions) or there is nothing to send to. The decision is made here, immediately
        before the write, against the state as it is now: a hand-off sent a moment ago has already set
        `handoff_in_flight`, so a reply that was waiting behind it is dropped, not sent as the keyboard
        moves away."""
        if self.app.under_drive and source in _TYPED and drive_gate is not _DRIVE_GATE:
            self.dropped_inputs += 1
            return False
        slot = slot or self._front
        pump = slot.pump if slot is not None else None
        if not data or pump is None or self._unmounted or slot.closed:
            return False
        if slot.device_gate:
            return False
        state = pump.state
        if state.client_id is None or state.closed:
            self._drop_unattached_input(source, data, slot, "not_attached")
            return False  # not attached (yet, or any more): there is no one to send to
        if self._scroll_mode and slot is self._front and source != SOURCE_REPLY:
            # The viewport is scrolled: no key, paste, mouse or focus report leaves for the session until the view is
            # closed. Dropped, never held. The engine's answers to the session's own queries are computed from the
            # active area, not the viewport, and a program waiting for one must not hang: they go as when live.
            self.dropped_inputs += 1
            state.log.add(KIND_INPUT_DROPPED, time.monotonic(), source=source, bytes=len(data),
                          reason=SCROLL_DROPPED)
            if source in _TYPED:
                self._scroll_notice = SCROLL_DROPPED_NOTE
                self.refresh_status()
            return False
        if source in _TYPED:
            if not state.may_type and self.app.cfg["input.guard"]:
                self.suppressed_inputs += 1
                state.log.add(KIND_INPUT_SUPPRESSED, time.monotonic(), source=source, bytes=len(data))
                if not slot.keys_not_sent:
                    slot.keys_not_sent = True
                    if slot is self._front:
                        self.refresh_status()
                return False
        else:
            reason = self._derived_input_blocked(slot, state)
            if reason is not None:
                self.dropped_inputs += 1
                state.log.add(KIND_INPUT_DROPPED, time.monotonic(), source=source, bytes=len(data),
                              reason=reason)
                return False
        if source in _TYPED and slot.mark_input:
            slot.canvas.backend.set_mark(MARK_INPUT)  # before the write: the echo may be read before it returns
        try:
            await pump.send(data)
        except ConnectionClosed:
            self._drop_unattached_input(source, data, slot, "connection_closed")
            return False  # the pump's read loop sees the close and handles it
        if source in _TYPED and state.refusal_active and state.refusal_at is not None and (
                state.now() - state.refusal_at >= self.app.cfg["toasts.seconds"]):
            # A refusal stays until a later input goes unrefused (G11): if the core refuses this one
            # too, its `input_refused` puts the line back at once.
            state.clear_refusal()
            if slot is self._front:
                self.refresh_status()
        return True

    def _drop_unattached_input(self, source: str, data: bytes, slot: SessionSlot, reason: str) -> None:
        if source not in _TYPED:
            return
        self.dropped_inputs += 1
        slot.pump.state.log.add(KIND_INPUT_DROPPED, time.monotonic(), source=source, bytes=len(data), reason=reason)
        slot.input_notice = RECONNECT_DROPPED_NOTE
        if slot is self._front:
            self.refresh_status()

    def _derived_input_blocked(self, slot: SessionSlot, state: AttachmentState) -> str | None:
        """Why derived input may not go out now (DT4 b), or None when it may. Not the guard's business:
        the harness profile may switch the guard off, and still a client that is only watching must
        never answer a query, report a focus or click, because that would take the keyboard from its
        holder (terminal-size §5: the owner takes it "by typing") or arm a false quiet prompt (session
        model §9, §11: any input from the holder counts as E1)."""
        if not state.holds_keyboard:
            return "not_holder"
        if state.handoff_in_flight:
            return "handoff_in_flight"
        if state.stale_state == "pending":
            return "stale_pending"
        if slot.awaiting_dump:
            return "awaiting_dump"
        return None

    def _close_attachment(self, attachment: Any) -> None:
        task = asyncio.get_running_loop().create_task(attachment.close())
        self._attachment_closes.add(task)
        task.add_done_callback(self._attachment_close_done)

    def _attachment_close_done(self, task: asyncio.Task[None]) -> None:
        self._attachment_closes.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            # Type and frames only, never the message: it can carry device text (as in `device_login`).
            LOG.warning("an attachment close failed: %s\n%s", type(error).__name__,
                        "".join(traceback.format_tb(error.__traceback__)))

    def _spawn(self, coro: Coroutine[Any, Any, None]) -> None:
        """Run a write from a callback that cannot await. Tasks start in the order they were made and
        the socket's send lock is fair, so replies leave in the order the session asked."""
        task = asyncio.get_running_loop().create_task(coro)
        self._writes.add(task)
        task.add_done_callback(self._write_done)

    def _write_done(self, task: asyncio.Task[None]) -> None:
        self._writes.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            asyncio.get_running_loop().call_exception_handler(
                {"message": "an input write failed", "exception": error, "task": task})

    def _on_reply(self, slot: SessionSlot, data: bytes) -> None:
        """The engine answered a query the session asked (a status report, the device attributes): the answer goes
        to the session that asked, under that attachment's own DT4 (b) state."""
        self._spawn(self.send_input(SOURCE_REPLY, data, slot))

    def _on_outer_focus(self, focused: bool) -> None:
        if (self._unmounted or self.canvas is None or self.pump is None
                or not self.app.cfg["input.focus_reports"]):
            return
        data = encode_focus(self.backend, focused)  # empty unless the session set mode 1004
        if data:
            self._spawn(self.send_input(SOURCE_FOCUS, data))

    async def on_key(self, event: events.Key) -> None:
        """The leader opens the Menu immediately; it owns subsequent shortcuts until Esc.

        Ordinary keys outside the Menu reach the session. A doubled leader sends the literal key.
        """
        from ..app import MenuPalette

        if isinstance(self.app.screen, MenuPalette):
            await self.app.screen.handle_menu_key(event)
            return
        leader = event.key == self.app.cfg["keys.leader"]
        if event.key == A.DETACH_KEY and not leader and not self._leader_pending:
            # Ctrl+] alone leaves the front session (it lives on), from the canvas and from the lists; with none open it
            # is nothing, and it is never the session's.
            event.stop()
            self._end_pan()
            self.close_scroll_view()
            if self._front is not None:
                self.action_detach()
            return
        if self.pump is None and not leader and not self._leader_pending:
            return  # nothing to send to yet: the key goes on to the app (Ctrl-Q quits while attaching)
        if (event.key == "escape" and self.pump is not None and self.pump.state.reattach is not None
                and not self._leader_pending and not self._scroll_mode):
            event.stop()
            self.pump.stop_reattach()  # Esc stops the reattaching: no further attempt (F12)
            return
        if event.key == "slash" and not self._leader_pending:
            # Ruling 18 (2026-11-22): `/` enters the filter of the list that holds the keys; while the session pane
            # holds them it is input to the target, as every other key. The widget posts the command, the screen acts.
            # It runs before `event.stop()` so the focused list's own handler stays the single path: a list not
            # focused gets the key here.
            if self._sidebar_has_keys():
                self._sidebar_command(CMD_FILTER)
                return
            if self._view_has_keys():
                self._fleet_view_command(CMD_FILTER)
                return
        event.stop()
        if leader:
            self._end_pan()
            self.close_scroll_view()
            if self._leader_pending:
                self._cancel_leader()
                await self._send_key(event)
            else:
                self._start_leader()
            return
        if self._scroll_mode:
            self._scroll_key(event)  # the view's, or dropped: no key reaches the session while the view is open
            return
        if self._pan_mode:
            if self._pan_key(event.key):
                return
            self._end_pan()  # any other key ends Pan and is the session's, as ever (D17)
        if self._front is None:
            return
        if self.ended is not None:
            # Nothing is left to type into: `n` starts a new session on the same target (F10), `c` its
            # unadvertised alias, and → and ← move to the next and previous open session.
            if not self.dialogs and event.character in ("n", "c"):
                await self.run_action_id("new_session")
            elif not self.dialogs and event.key in ("right", "left"):
                self._step(1 if event.key == "right" else -1)
            else:
                await self._send_key(event)
            return
        if self.stale_active():
            # Only a digit that names a choice is taken, and only after the guard (F7, D23): a keystroke
            # aimed at the session must not choose by accident. Every other key goes to the session as ever
            # (D17), where the core refuses it and the row says why.
            panel = self._stale_panel
            if (not panel.guarded(self.app.cfg["prompts.input_guard_ms"]) and event.character
                    and event.character.isdigit() and 1 <= int(event.character) <= len(panel.choices)):
                await self.answer_stale(panel.choices[int(event.character) - 1])
                return
        await self._send_key(event)

    async def _send_key(self, event: events.Key) -> None:
        if self.pump is None:
            return  # still attaching: there is no session to send to (the leader still works)
        try:
            data = encode_key(self.backend, _key_name(event))
        except UnknownKey:
            self.dropped_inputs += 1
            self.pump.state.log.add(KIND_INPUT_DROPPED, time.monotonic(), source=SOURCE_KEY,
                                    reason="unknown_key", key=event.key)
            return
        await self.send_input(SOURCE_KEY, data)

    async def on_paste(self, event: events.Paste) -> None:
        if self.replay_open:
            event.stop()  # the replay view sends nothing on a session (§7): a paste while it is open is dropped
            return
        if self.pump is None or self.canvas is None or not event.text:
            return
        event.stop()
        if self._scroll_mode:
            self._drop_while_scrolled(SOURCE_PASTE, len(event.text))
            return
        try:
            data = encode_paste(self.backend, event.text)
        except RuntimeError as exc:
            self.dropped_inputs += 1
            self.pump.state.log.add(KIND_INPUT_DROPPED, time.monotonic(), source=SOURCE_PASTE,
                                    reason="encode_failed", error=str(exc))
            return
        await self.send_input(SOURCE_PASTE, data)

    async def on_canvas_mouse_report(self, event: Canvas.MouseReport) -> None:
        """A click, drag or wheel on the canvas goes to the session only when the session asked for
        mouse reporting (the encoder returns nothing otherwise) and `mouse.enabled` is on. Shift keeps
        the mouse for the operator's own terminal (D13), so a shifted event is never reported. A click on the
        session is the operator turning to it, so the keys go back to it from an open sidebar."""
        event.stop()
        if self._sidebar_has_keys() and event.canvas is self.canvas:
            self.set_focus(None)
        cfg = self.app.cfg
        if not cfg["mouse.enabled"] or self.canvas is None or event.canvas is not self.canvas:
            return
        if self._scroll_mode:
            # The canvas's mouse belongs to the view: the wheel moves it, and nothing is reported to the session.
            if event.button in (WHEEL_UP, WHEEL_DOWN) and event.action == G.MOUSE_ACTION_PRESS:
                self._scroll_wheel(event.button == WHEEL_UP)
            else:
                self._scroll_pointer(event)
            return
        reported = False
        if not event.shift and cfg["mouse.canvas_clicks"] == "session_if_asked":
            data = encode_mouse(self.backend, action=event.action, button=event.button, x=event.x,
                                y=event.y, mods=event.mods)
            if data:
                reported = await self.send_input(SOURCE_MOUSE, data)
        if not reported and event.button in (WHEEL_UP, WHEEL_DOWN):
            # The session did not take the wheel (it never asked for the mouse, or the report is held back): it moves
            # this client's own window over the grid, and when that window already shows the grid from its top, a wheel
            # up opens the scroll view over the scrollback the engine holds. Older output than this client holds
            # arrives with broker pages, which extend the view; they do not replace it.
            if (event.button == WHEEL_UP and self.canvas.view_y == 0 and A.blocked("scroll", self.facts()) is None
                    and self.backend.scrollback_position().offset > 0):
                self.do_scroll()
                self._scroll_wheel(True)
                return
            step = cfg["view.pan_step"]
            self.canvas.pan_to(self.canvas.view_x, self.canvas.view_y + (-step if event.button == WHEEL_UP else step))

    # -- the leader --

    def _start_leader(self) -> None:
        self._leader_pending = True
        self.app.open_menu()
        self.refresh_status()

    def _cancel_leader(self) -> None:
        self._leader_pending = False
        if not self._unmounted:
            self.refresh_status()

    # -- actions: the one table, run from a key, a click or the Menu --

    def facts(self, selected: str | None = None) -> A.Facts:
        state = self.pump.state if self.pump is not None else None
        row = self.targets.row(state.session.get("target_id")) if state is not None else None
        replay = self.replay_view.facts() if self.replay_open and self.replay_view is not None else None
        return A.Facts(state, selected, open_sessions=len(self.slots), under_drive=self.app.under_drive,
                       alternate_screen=self.canvas is not None and self.backend.active_screen() == G.SCREEN_ALTERNATE,
                       target_type=row.type if row is not None else None, permissions=self.app.permissions,
                       replay=replay)

    async def run_action_id(self, action_id: str) -> None:
        """Run one session action, or say why it is not available now. Every action of the table
        has a handler here or in its dialog (a test proves it)."""
        action = A.BY_ID[action_id]
        why = A.blocked(action_id, self.facts())
        if why is not None:
            self.app.notify(f"{action.label}: {why}.", title="not available", severity="warning",
                            markup=False)
            return
        if action.scope == A.SCOPE_REPLAY:
            if self.replay_view is not None and self.replay_open:
                self.replay_view.run(action_id)  # the view's own keys, from the Menu or a hint (§6.2)
            return
        handler = getattr(self, f"do_{action_id}")
        outcome = handler()
        if outcome is not None:
            await outcome

    def do_menu(self) -> None:
        self.app.open_menu()

    def do_who(self) -> None:
        self._push_session_dialog(WhosHereScreen(self), self.session_id)

    def do_size(self) -> None:
        self._push_session_dialog(SizeDialog(self), self.session_id)

    def do_auto_size(self) -> None:
        on = self.toggle_auto_size()
        self.app.notify(f"Auto size is {'on' if on else 'off'}.", title="size", markup=False)

    def do_detach(self) -> None:
        self.action_detach()

    def do_answer(self) -> None:
        self._push_session_dialog(AnswerScreen(self, self._target(), self.pump.state.quiet_prompt), self.session_id)

    async def do_take_back(self) -> None:
        """Hand the keyboard to this client: the owner takes it back from whoever types (D45)."""
        if self._front is not None:
            await self._take_back(self._front)

    def do_new_session(self) -> None:
        """New session on the target of the session in front, else the one `--target` named. Every session open here
        stays open: the dialog is over the workspace."""
        self._new_session_dialog(self._target() if self._front is not None else self.app.initial_target)

    async def do_new_on_connection(self) -> None:
        from ..vault_flow import call
        from .new_session import TERM, NewSessionScreen, create_size

        if self._refuse_while_signing_out() or self._front is None or self._front.pump is None:
            return
        size = create_size(self.app)
        session = self._front.pump.state.session
        if self.facts().target_type == "telnet":  # stale: a telnet connection carries one session, nothing to reuse
            return
        try:
            created = await call(self.app, self.app.client.create_session, session["target_id"], "reuse", TERM,
                                 *size, session["connection_id"])
        except ApiError as exc:
            if exc.status == 401:
                self.app.notify_api_error(exc)
            else:
                self.app.push_screen(NewSessionScreen(session["target_id"], session.get("target_type"),
                                                      refusal=exc.message))
            return
        except (HttpError, OSError) as exc:
            self.app.notify_api_error(exc)
            return
        self.open_session(created["session"], created.get("hostkey"))

    def set_login_status(self, slot: SessionSlot, message: str) -> None:
        slot.login_status = message
        slot.login_status_until = self.app.wall_clock() + self.app.cfg["toasts.seconds"]
        until = slot.login_status_until

        def clear():
            if slot.login_status_until == until:
                slot.login_status = ""
                slot.login_status_until = 0.0
                self.refresh_status()

        self.set_timer(self.app.cfg["toasts.seconds"], clear)
        self.refresh_status()

    def _new_session_dialog(self, target: str | None, target_type: str | None = None) -> None:
        from .new_session import NewSessionScreen

        self.app.push_screen(NewSessionScreen(target=target, target_type=target_type))

    def do_fleet(self) -> None:
        self.toggle_sidebar()

    def do_full_view(self) -> None:
        self.open_fleet_view()

    def do_end(self) -> None:
        """End the session in front, after a confirmation naming it."""
        if self._front is not None:
            self.end_session(self._front.session_id)

    def do_event_log(self) -> None:
        self._push_session_dialog(EventLogScreen(self, f"Event log · {self._target()} · this client's view of the session",
                                                 lambda: event_log_lines(self), follow=True), self.session_id)

    def do_settings(self) -> None:
        self.app.push_screen(TextScreen(self, "Settings · the knobs in force, and where each came from",
                                        lambda: settings_lines(self.app.cfg)))

    def _open_target_details(self, target_id: str | None) -> None:
        """`i` on a target row (rule 10, 2026-11-21): the record the row shows, from the loaded pages."""
        record = self.targets.record(target_id)
        if record is None:
            return
        from .target_details import TargetDetailsScreen

        self.app.push_screen(TargetDetailsScreen(self, record))

    def do_keys(self) -> None:
        self.app.push_screen(TextScreen(self, "All keys", lambda: keys_lines(self.app.cfg, self.facts())))

    def do_about(self) -> None:
        self.app.push_screen(TextScreen(self, "About tsb-tui", lambda: about_lines(self.app)))

    def do_credentials(self) -> None:
        from .credentials import CredentialsScreen

        self.app.push_screen(CredentialsScreen())

    def do_target_import(self) -> None:
        from .target_import import TargetImportScreen

        self.app.push_screen(TargetImportScreen())

    def do_target_import_resume(self) -> None:
        from .target_import import TargetImportScreen

        self.app.push_screen(TargetImportScreen(resume=True))

    def do_accounts(self) -> None:
        from .accounts import AccountsScreen

        self.app.push_screen(AccountsScreen())

    def do_password_change(self) -> None:
        from .accounts import AccountFormScreen

        def changed(result) -> None:
            if result is not None:
                self.app.notify("Password changed. Your other logins ended; this one stays.", markup=False)

        self.app.push_screen(AccountFormScreen("own"), changed)

    def do_devices(self) -> None:
        from .devices import DevicesScreen

        self.app.push_screen(DevicesScreen())

    def do_lock_now(self) -> None:
        """Purge every vault unlock this user holds and lock this screen (cred §5.5; vault-lock step 6)."""
        self.app.screen_lock.lock_now()

    async def do_quit(self) -> None:
        await self.app.action_quit()

    async def do_sign_out(self) -> None:
        """Detach everything here, sign out and return to Login (no confirmation, as Quit has none)."""
        await self.app.sign_out()

    def do_pan(self) -> None:
        """`^\\ v`: the arrow keys move the window over the grid by `view.pan_step` until Esc (D4, D28)."""
        self._pan_mode = True
        self.refresh_status()

    def do_scroll(self) -> None:
        """`^\\ [`: PageUp, PageDown and the wheel move the viewport through the scrollback this client's engine holds,
        until Esc. The session keeps running into the engine meanwhile; the view stays on the rows it shows."""
        self._end_pan()
        if self.view_open:
            self.close_fleet_view()  # run from the Menu over the full view: the terminal gets the keys back first
        if self._sidebar_has_keys():
            self.set_focus(None)
        self._scroll_mode = True
        self._scroll_notice = None
        if self.canvas is not None:
            self.canvas.follow_paused = True
        slot = self._front
        older = None if slot is None else self.older_for(slot)  # validated against the attachment's current prefix
        if older is not None and older.pages and not older.busy and slot.canvas.older_drawn != len(older.pages):
            self._start_older_task(older, self._redraw_older(slot, older))  # a resize or a dropped render left pages undrawn
        self.refresh_status()

    def close_scroll_view(self) -> None:
        """Close the view and put the session's viewport back on the live screen. Safe whatever state the slot is in."""
        if not self._scroll_mode:
            return
        self._scroll_mode = False
        self._scroll_notice = None
        self._search = self._search_at = None
        self._selection = self._drag_from = None
        front = self._front
        if front is not None and not front.closed:
            front.canvas.clear_highlights()
            front.canvas.follow_paused = False
            front.canvas.clear_selection()
            front.canvas.scroll_to_bottom()
        self.refresh_status()

    def _scroll_key(self, event: events.Key) -> None:
        if event.key == "escape":
            if self._selection is not None:
                self._clear_selection()
            else:
                self.close_scroll_view()
        elif event.key in ("pageup", "pagedown", "up", "down"):
            direction = -1 if event.key in ("pageup", "up") else 1
            pages = event.key in ("pageup", "pagedown")
            if self._selection is not None and self.canvas is not None:
                self._move_selection(direction * (self.canvas.page_rows if pages else 1))
            else:
                self._scroll_by(direction, pages=pages, rows=1)
        elif event.character == "v":
            self._toggle_selection()
        elif event.character == "y" or (event.key == "enter" and self._selection is not None):
            self._copy()
        elif event.key == "enter":
            self.do_load_older()  # no selection: Enter asks the broker for older output; with one it copies
        elif event.character == "/":
            self.do_search()
        elif event.character in ("n", "N"):
            self._search_step(older=event.character == "n")
        else:
            self._drop_while_scrolled(SOURCE_KEY, 0, key=event.key)

    # -- older output from the broker's pages --

    def older_for(self, slot: SessionSlot) -> OlderPages | None:
        """The pages loaded above this session's screen, started afresh when the attachment's screen is a new one, or None
        for a session that never carries scrollback (scroll-control rule 13: such a session is never paged)."""
        prefix = slot.pump.state.prefix if slot.pump is not None else None
        if not has_scrollback(prefix):
            return None
        if slot.older is None or slot.older.prefix is not prefix:
            slot.older = OlderPages(prefix, before_seq=int(prefix.get("through_seq") or 0) + 1)
        return slot.older

    def do_load_older(self) -> None:
        """Enter in the scroll view with nothing selected: ask for the page of output before the oldest this client holds."""
        slot = self._front
        if not self._scroll_mode or slot is None:
            return
        older = self.older_for(slot)
        if older is None:
            self._say_in_view(NO_SCROLLBACK_NOTE)
        elif older.exhausted:
            self._say_in_view(NO_OLDER_NOTE)  # nothing to ask: an empty ring, or a page that said `More` false
        elif not older.busy:
            self._start_older_task(older, self._load_older(slot, older))

    def _start_older_task(self, older: OlderPages, work: Coroutine[Any, Any, None]) -> None:
        """Reserve the pager now, before the task's first step, and release it when the task is done however it ends: a
        task cancelled before its body runs has no `finally` of its own, but its done callback still runs."""
        older.busy = True
        task = asyncio.get_running_loop().create_task(work)
        self._older_tasks.add(task)
        task.add_done_callback(lambda done: self._older_task_done(done, older))

    def _older_task_done(self, task: asyncio.Task[None], older: OlderPages) -> None:
        self._older_tasks.discard(task)
        older.busy = False
        if not task.cancelled() and (error := task.exception()) is not None:
            asyncio.get_running_loop().call_exception_handler(
                {"message": "loading older output failed", "exception": error, "task": task})

    def _owns_older_view(self, slot: SessionSlot, older: OlderPages) -> bool:
        """The scroll view open now is the one `older` was asked for: the same session, still in front, its pages not
        replaced by a new screen."""
        return (not slot.closed and slot.older is older and self._scroll_mode and slot is self._front
                and slot.pump is not None and slot.pump.state.prefix is older.prefix)

    async def _render_older_here(self, slot: SessionSlot, older: OlderPages) -> list[Strip] | None:
        """The loaded pages drawn for the grid's width as it is when they are ready to publish: a render that a resize
        overtook is drawn again, and None when the view is no longer the one `older` was asked for."""
        backend = slot.canvas.backend
        while True:
            cols, rows = backend.cols, backend.rows
            strips = await asyncio.to_thread(render_older, slot.canvas, older, cols=cols, rows=rows)
            if not self._owns_older_view(slot, older):
                return None
            if backend.cols == cols:
                return strips

    async def _load_older(self, slot: SessionSlot, older: OlderPages) -> None:
        client, session_id, generation = self.app.client, slot.session_id, self.app._login_gen

        async def fetch(before_seq: int) -> tuple[bytes, Mapping[str, str]]:
            return await asyncio.to_thread(client.output_page, session_id, before_seq)

        try:
            result = await older.load(fetch)
        except (ApiError, HttpError, OSError) as exc:
            if isinstance(exc, ApiError) and exc.status == 401:
                # The login this client held ended, whichever view is in front: the app's one login-error path.
                self.app.notify_api_error(exc, client=client, generation=generation)
                return
            if self._owns_older_view(slot, older):
                self._say_in_view(f"could not load older output ({exc})")
            return
        if not self._owns_older_view(slot, older):
            return
        if result.page is None:
            self._say_in_view(result.stalled or NO_OLDER_NOTE)
            return
        canvas = slot.canvas
        strips = await self._render_older_here(slot, older)
        if strips is None:
            return
        canvas.set_older(strips, min(len(strips), canvas.page_rows), pages=len(older.pages))
        self._scroll_notice = None
        self._check_selection()
        self.refresh_status()

    async def _redraw_older(self, slot: SessionSlot, older: OlderPages) -> None:
        """The pages kept for this screen, drawn again for the grid's new geometry: nothing is asked of the broker and the
        walk keeps its state (a page that said `More` false stays the end)."""
        strips = await self._render_older_here(slot, older)
        if strips is not None and slot.canvas.older_drawn != len(older.pages):
            slot.canvas.set_older(strips, 0, pages=len(older.pages))
            self.refresh_status()

    def _scroll_wheel(self, up: bool) -> None:
        self._scroll_by(-1 if up else 1, rows=self.app.cfg["scroll.wheel_lines"])

    def _scroll_by(self, direction: int, *, pages: bool = False, rows: int = 1) -> None:
        """Move the view `direction` (-1 older, 1 newer) by a page, or by `rows` rows."""
        canvas = self.canvas
        if canvas is None:
            return
        self._scroll_notice = None
        canvas.scroll_by(direction * (canvas.page_rows if pages else rows))
        self.refresh_status()

    def _drop_while_scrolled(self, source: str, size: int, **detail: Any) -> None:
        """A key or paste the view does not use: dropped, said so in the status row and the event log."""
        self.dropped_inputs += 1
        if self.pump is not None:
            self.pump.state.log.add(KIND_INPUT_DROPPED, time.monotonic(), source=source, bytes=size,
                                    reason=SCROLL_DROPPED, **detail)
        self._scroll_notice = SCROLL_DROPPED_NOTE
        self.refresh_status()

    # -- search in the view --

    def do_search(self) -> None:
        """`/` in the view: ask for the text to find. The view stays open under the prompt, and Esc in the prompt
        returns to it where it was."""
        if self._scroll_mode and not self.dialogs:
            self._push_session_dialog(SearchPrompt(self), self.session_id, self._searched)

    def _searched(self, query: str | None) -> None:
        """The prompt's answer. Nothing typed, or nothing left to search in: the view is as it was. Otherwise the
        search runs from the top row on view toward older output."""
        if not query or not self._scroll_mode or self.canvas is None:
            return
        self._search = search(self.canvas.view_rows, query)
        self._search_at = None
        if not self._search.matches:
            self.canvas.clear_highlights()
            self._say_in_view(f"not found: {query}")
            return
        index = self._search.at_or_before_row(self.canvas.view_top)
        if index is None:
            self._mark_matches()
            self._say_in_view(SEARCH_NOT_OLDER)
        else:
            self._show_match(index)

    def _search_step(self, *, older: bool) -> None:
        """`n` (older) and `N` (newer): the next match from the one the view stands on. New output since the query was
        run means the rows it read are not the engine's now, so it is run again first."""
        if self._search is None or self.canvas is None:
            self._say_in_view(SEARCH_NONE_YET)
            return
        moved = False
        if self._search.generation != self.canvas.view_rows.generation:
            fresh = search(self.canvas.view_rows, self._search.query)
            if self._search_at is not None:
                row = reanchor(fresh.rows, self._search_at[0] + fresh.older_rows - self._search.older_rows,
                               self._search_text)
                if row is None:
                    self._search_at = None  # its row is not held any more: step from the view
                    moved = True
                else:
                    self._search_at = (row, self._search_at[1])
            self._search = fresh
        result = self._search
        if not result.matches:
            self.canvas.clear_highlights()
            self._say_in_view(f"not found: {result.query}")
            return
        if self._search_at is not None:
            index = result.before(self._search_at) if older else result.after(self._search_at)
        else:
            top = self.canvas.view_top
            index = result.at_or_before_row(top) if older else result.after((top, 1 << 62))
        if index is None:
            self._mark_matches()
            self._say_in_view(SEARCH_NOT_OLDER if older else SEARCH_NOT_NEWER)
        else:
            self._show_match(index)
            if moved:
                self._say_in_view(SEARCH_HISTORY_MOVED)

    def _show_match(self, index: int) -> None:
        """Stand on match `index`: its row in the window, every match marked and this one marked as the current."""
        result = self._search
        canvas = self.canvas
        if result is None or canvas is None:
            return
        match = result.matches[index]
        self._search_at = match.key
        self._search_text = result.rows[match.row]
        self._scroll_notice = None
        canvas.scroll_to_row(match.row)
        if not canvas.older_shown:
            canvas.show_row(match.row - self.canvas.view_top)
        self._mark_matches()
        self.refresh_status()

    def _mark_matches(self) -> None:
        result, canvas = self._search, self.canvas
        if result is None or canvas is None:
            return
        cfg = self.app.cfg
        other, current = Style.parse(cfg["scroll.match_style"]), Style.parse(cfg["scroll.current_match_style"])
        canvas.set_highlights([Highlight(m.row, m.start, m.end, current if m.key == self._search_at else other)
                               for m in result.matches], result.generation)

    # -- selecting and copying in the view --

    def _toggle_selection(self) -> None:
        """`v`: with no selection, start one on the current match's row when a match is shown, else on the first row on
        view; with one, take it off."""
        canvas = self.canvas
        if canvas is None:
            return
        if self._selection is not None:
            self._clear_selection()
            return
        shown = self._search is not None and self._search_at is not None \
            and self._search.generation == canvas.view_rows.generation
        row = self._search_at[0] if shown and self._search_at is not None \
            else canvas.view_row(0)  # the window may be panned down the grid
        self._begin_selection(row, row)
        self._show_row(row)

    def _begin_selection(self, anchor: int, cursor: int) -> None:
        """Select rows `anchor`..`cursor`, in place of any selection there was, keeping the text they hold now."""
        total = self.canvas.view_rows.total
        selection = Selection(min(max(anchor, 0), total - 1), min(max(cursor, 0), total - 1))
        if not selection.fit(self.canvas.view_rows):
            self._clear_selection(SELECT_MOVED)
            return
        self._selection = selection
        self._paint_selection()

    def _move_selection(self, rows: int) -> None:
        """Move the selection's loose end `rows` rows (older is negative), with the view following it."""
        selection = self._selection
        if selection is None:
            return
        total = self.canvas.view_rows.total
        selection.cursor = min(max(selection.cursor + rows, 0), total - 1)
        if not selection.fit(self.canvas.view_rows):
            self._clear_selection(SELECT_MOVED)
            return
        self._paint_selection()
        self._show_row(selection.cursor)

    def _show_row(self, row: int) -> None:
        """Scroll the view, and pan the window, the least that brings engine row `row` on screen."""
        canvas = self.canvas
        if canvas is None:
            return
        position = self.backend.scrollback_position()
        top = canvas.view_top
        if row < top:
            canvas.scroll_to_row(row)
        elif canvas.older_shown and row >= top + canvas.view_y + min(
                position.length + canvas.older_shown - canvas.view_y, canvas.size.height):
            canvas.scroll_to_row(row - min(position.length + canvas.older_shown, canvas.size.height) + 1)
        elif not canvas.older_shown and row >= top + position.length:
            canvas.scroll_to_row(row - position.length + 1)
        if not canvas.older_shown:
            canvas.show_row(row - self.canvas.view_top)
        elif row >= top + canvas.older_shown and row < top + canvas.older_shown + canvas.view_y:
            canvas.show_row(row - top - canvas.older_shown)
        self._scroll_notice = None
        self.refresh_status()

    def _paint_selection(self) -> None:
        selection, canvas = self._selection, self.canvas
        if selection is None or canvas is None:
            return
        canvas.set_selection(selection.lo, selection.hi, Style.parse(self.app.cfg["scroll.selection_style"]))
        self._scroll_notice = None
        self.refresh_status()

    def _clear_selection(self, note: str | None = None) -> None:
        self._selection = self._drag_from = None
        if self.canvas is not None:
            self.canvas.clear_selection()
        self._scroll_notice = note
        self.refresh_status()

    def _check_selection(self) -> None:
        """Output arrived: if the selection's first or last row no longer holds the text it was selected with (the history
        was trimmed or a row rewritten), the selection is cleared now, so the mark never sits on other text. Every row is
        read again only at copy; this reads two."""
        selection = self._selection
        if selection is None:
            return
        for y in {selection.lo, selection.hi}:
            if self.canvas.view_rows.row_texts(y, y)[0] != selection.rows.get(y):
                self._clear_selection(SELECT_MOVED)
                return

    def _copy(self) -> None:
        """`y` or Enter: send the selected lines to the operator's clipboard, and keep the selection. Nothing is sent when
        copying is off, when the rows are not the text they were selected with, or when the text is over the limit."""
        selection, cfg = self._selection, self.app.cfg
        if selection is None:
            self._say_in_view(SELECT_NOTHING)
            return
        if not cfg["copy.osc52"]:
            self._say_in_view(COPY_OFF)
            self._toast(COPY_OFF, "copy")  # the note is clipped by a narrow status row; the toast is read whole
            return
        limit = cfg["copy.max_bytes"]
        state, text = selection.read_for_copy(self.canvas.view_rows, cfg["copy.join_wrapped"], limit)
        if state == "moved":
            self._clear_selection(SELECT_MOVED)
            return
        if state == "over":
            self._say_in_view(f"too large to copy (over {limit} bytes; copy.max_bytes is {limit})")
            return
        if not text.strip():
            self._say_in_view(COPY_BLANK)  # an empty OSC 52 write can clear the clipboard: nothing is sent
            return
        self.app.copy_out(text)
        lines = text.count("\n") + 1
        self._toast(f"Sent {lines} {'line' if lines == 1 else 'lines'} to your terminal's clipboard.", "copy")
        self._scroll_notice = None
        self.refresh_status()

    def _scroll_pointer(self, event: Canvas.MouseReport) -> None:
        """The pointer in the view, with the left button: a drag from one row to another selects the rows it covers, in
        place of any selection, and releasing copies them. A press and release on one row does nothing. Every left-button
        release ends the drag, but only an unshifted one copies; motion extends a drag only while the left button is
        held."""
        if event.action == G.MOUSE_ACTION_RELEASE and event.button == G.MOUSE_BUTTON_LEFT:
            dragged, self._drag_from, self._dragged = self._dragged, None, False
            if dragged and not event.shift and self._selection is not None:
                self._copy()
            return
        if event.shift:
            return  # the operator's own terminal's, as ever
        row = self.canvas.view_row(event.y - self.canvas.view_y)
        if event.action == G.MOUSE_ACTION_PRESS and event.button == G.MOUSE_BUTTON_LEFT:
            self._drag_from, self._dragged = row, False
        elif self._drag_from is None:
            return
        elif event.action == G.MOUSE_ACTION_MOTION and event.button == G.MOUSE_BUTTON_LEFT:
            if not self._dragged:
                if row != self._drag_from:
                    self._dragged = True
                    self._begin_selection(self._drag_from, row)
            elif self._selection is not None and self._selection.cursor != row:
                self._move_selection(row - self._selection.cursor)

    def _say_in_view(self, note: str) -> None:
        self._scroll_notice = note
        self.refresh_status()

    def _scroll_note(self) -> str:
        """Where the viewport is, from the engine's own position: rows back of the rows held, and a word at the top."""
        if self._scroll_notice:
            return self._scroll_notice
        position = self.backend.scrollback_position()
        held = position.total - position.length
        back = held - position.offset
        canvas = self.canvas
        if canvas is not None and canvas.older_rows:
            older = self._front.older if self._front is not None else None
            held, back = held + canvas.older_rows, back + canvas.older_shown
            note = f"⇡ {_spaced(back)} rows back of {_spaced(held)}"
            if canvas.older_shown == canvas.older_rows:
                return note + (" · the oldest output the broker holds" if older is not None and older.more is False
                               else " · Enter loads older")
            return note
        note = f"⇡ {_spaced(back)} rows back of {_spaced(held)}"
        return f"{note} · the oldest output this client holds" if position.offset == 0 else note

    def do_theme(self) -> None:
        """`^\\ T`: the Theme picker, previewing as the highlight moves (B5)."""
        from .theme_picker import ThemePicker

        self.app.push_screen(ThemePicker(self))

    def _end_pan(self) -> None:
        if self._pan_mode:
            self._pan_mode = False
            self.refresh_status()

    def _pan_key(self, key: str) -> bool:
        """A key while Pan has the keys: an arrow moves the window, Esc or Enter ends Pan. False for any other key."""
        if key in ("escape", "enter"):
            self._end_pan()
            return True
        moves = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}
        if key not in moves:
            return False
        self._pan_by(*moves[key])
        return True

    def _pan_by(self, dx: int, dy: int) -> None:
        canvas = self.canvas
        if canvas is not None:
            step = self.app.cfg["view.pan_step"]
            canvas.pan_to(canvas.view_x + dx * step, canvas.view_y + dy * step)

    def running_sessions(self) -> list[str]:
        """The sessions open here, which keep running when the TUI quits (D38): `target  id`, in rail order."""
        ids = [slot.session_id for slot in self.slots]
        return [f"{slot.target}  {display_id(slot.session_id, ids)}" for slot in self.slots if not slot.closed]

    def do_switch(self) -> None:
        """`^\\ s`: the sidebar takes the keys, for picking another session."""
        if self.sidebar_open and self.sidebar is not None:
            self.sidebar.focus_pane(PANE_SESSIONS)
            self.refresh_status()
        else:
            self.open_sidebar(pane=PANE_SESSIONS)

    def do_next(self) -> None:
        self._step(1)

    def do_prev(self) -> None:
        self._step(-1)

    async def on_status_row_activated(self, message: StatusRow.Activated) -> None:
        message.stop()
        if message.action.startswith(SIDEBAR_HINT):
            name = message.action.removeprefix(SIDEBAR_HINT)
            self._sidebar_command(name)
            return
        if message.action.startswith(RAIL_HINT):
            name = message.action.removeprefix(RAIL_HINT)
            row = self.rail.selected_row if self.rail is not None else None
            if name == "enter" and row is not None and row.action is not None:
                self.on_rail_activated(Rail.Activated(row.action, row.arg, by_key=True))
            elif name == CMD_NEW:
                await self.run_action_id("new_session")
            elif name == CMD_BACK:
                self.return_to_canvas()
            return
        if message.action.startswith(FLEET_VIEW_HINT):
            name = message.action.removeprefix(FLEET_VIEW_HINT)
            if name == CMD_TAB:
                self.fleet_view.next_tab()
            elif name == CMD_ENDED:
                self.fleet_view.toggle_show_ended()
            elif name == CMD_FILTER:
                self.fleet_view.start_filter()
                self.fleet_view.focus()
            elif name == CMD_MARK:
                self.fleet_view.toggle_mark()
            elif name.startswith(CMD_RETRY + ":"):
                self._fleet_view_command(CMD_RETRY, name.split(":", 1)[1])
            else:
                self._fleet_view_command(name)
            return
        if message.action.startswith(REPLAY_HINT):
            name = message.action.removeprefix(REPLAY_HINT)
            view = self.replay_view
            if view is None or not view.is_open:
                return
            moves = {"pan_left": (-1, 0), "pan_right": (1, 0), "pan_up": (0, -1), "pan_down": (0, 1)}
            if name in moves:
                view.pan_by(*moves[name])
            elif name == "pan_done":
                view.pan_mode = False
                view.changed()
            else:
                await self.run_action_id(name)
            return
        if message.action.startswith(SCROLL_HINT):
            move = message.action.removeprefix(SCROLL_HINT)
            if move == "done":
                self.close_scroll_view()
            elif move == "search":
                self.do_search()
            elif move == "select":
                self._toggle_selection()
            elif move == "copy":
                self._copy()
            elif move == "older":
                self.do_load_older()
            else:
                self._scroll_by(-1 if move == "up" else 1, pages=True)
            return
        if message.action.startswith(PAN_HINT):
            move = message.action.removeprefix(PAN_HINT)
            if move == "done":
                self._end_pan()
            else:
                self._pan_by(*{"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}[move])
            return
        await self.run_action_id(message.action)

    def menu_entries(self) -> list[tuple[A.Action, str, str | None]]:
        """What the Menu lists: each action, its key as it is typed ("" for an action with no key of its own: the
        leader alone is the Menu itself), and why it is not available now."""
        facts = self.facts()
        leader = A.leader_label(self.app.cfg["keys.leader"])
        keys = A.leader_keys(self.app.cfg.leader_overrides())
        # An action with a key of its own shows it (Detach is Ctrl+]; its leader letter still works, unadvertised).
        return [(action, action.direct_key or (f"{leader} {keys[action.id]}" if action.id in keys else ""),
                 A.blocked(action.id, facts)) for action in (*A.replay_menu(facts), *A.menu_actions())
                if A.permitted(action, facts)]

    def menu_group(self, action: A.Action) -> str:
        """The group a Menu line names: the replay's is `This recording · rtr-core-01 · s.7f3a2c` (§6.2)."""
        view = self.replay_view
        if action.group == A.GROUP_RECORDING and view is not None and view.record is not None:
            return " · ".join(part for part in (A.GROUP_RECORDING, view.target_name or str(view.record.get(
                "target_id", "")), view.id_label) if part)
        return action.group

    def set_menu_open(self, is_open: bool) -> None:
        self._menu_open = is_open
        self.refresh_status()

    # -- the status row --

    def _sync_dialogs(self) -> None:
        for dialog in list(self.dialogs):
            dialog.sync()

    def _keys_target(self) -> KeysTarget | None:
        """Where the keys go when it is not the session (D14): the leader waiting, a dialog, the Menu, the sidebar."""
        if self._leader_pending:
            keys = A.leader_keys(self.app.cfg.leader_overrides())
            facts = self.facts()
            hints = [Hint(keys[a.id], a.hint or a.label, a.id) for a in A.leader_actions()
                     if a.hint and a.direct_key is None and A.blocked(a.id, facts) is None]
            hints.append(Hint(A.leader_label(self.app.cfg["keys.leader"]), "sends the key itself"))
            return KeysTarget("the leader", tuple(hints))
        if self.dialogs:
            return self.dialogs[-1].status_target()
        if self._menu_open:
            return MENU_KEYS
        if self._scroll_mode:
            return self._scroll_keys_target()
        if self._pan_mode:
            return self._pan_keys_target()
        if self._view_has_keys():
            return self._fleet_view_keys_target()
        if self._replay_has_keys() and self.replay_view is not None:
            return self.replay_view.keys_target()
        if self._sidebar_has_keys():
            return self._sidebar_keys_target()
        if self._rail_has_keys():
            return self._rail_keys_target()
        return None

    def _scroll_keys_target(self) -> KeysTarget:
        """The scroll view's own keys as hints, each a click, so a touch screen can scroll too."""
        click = SCROLL_HINT
        select = Hint("y", "Copy", click + "copy") if self._selection is not None else Hint("v", "Select",
                                                                                          click + "select")
        hints = (Hint("PgUp", "Older", click + "up"), Hint("PgDn", "Newer", click + "down"),
                 Hint("/", "Search", click + "search"), select, Hint("Esc", "Live", click + "done"))
        front = self._front
        if self._selection is None and front is not None and has_scrollback(
                front.pump.state.prefix if front.pump is not None else None):
            hints = (Hint("⏎", "Load older", click + "older"), *hints)  # Enter copies while rows are selected
        return KeysTarget("scroll", hints, self._scroll_note())

    def _pan_keys_target(self) -> KeysTarget:
        """Pan's own keys as hints, each a click, so a touch screen can pan too (D13)."""
        click = PAN_HINT
        canvas = self.canvas
        note = canvas.view_range.label if canvas is not None else ""
        return KeysTarget("pan", (Hint("←", "Left", click + "left"), Hint("→", "Right", click + "right"),
                                  Hint("↑", "Up", click + "up"), Hint("↓", "Down", click + "down"),
                                  Hint("Esc", "Done", click + "done")), note)

    def _fleet_view_keys_target(self) -> KeysTarget:
        """The full view's row actions as hints, each a click (mockup F1): the status row is where they live."""
        click = FLEET_VIEW_HINT
        view = self.fleet_view
        if view is not None and view.tab == TAB_RECORDINGS:
            listing = self.recordings
            enter = (Hint("⏎", "More", click + CMD_RECORDINGS_MORE) if view.selected_session == MORE_ROW
                     else Hint("⏎", "Replay", click + CMD_REPLAY))  # what ⏎ does on the selected row
            hints = [enter, Hint("/", "Query", click + CMD_FILTER),
                     Hint("m", "Mine│all", click + CMD_RECORDINGS_MODE)]
            if listing.note and listing.retry:
                hints.append(Hint("r", "Retry", click + CMD_RETRY + ":recordings"))
            hints += [Hint("Tab", "Next tab", click + CMD_TAB), Hint("Esc", "Back", click + CMD_CLOSE)]
            return KeysTarget("recordings", tuple(hints), listing.query_error or listing.note)
        if view is not None and view.tab == TAB_ALERTS:
            return KeysTarget("full view", (Hint("n", "New session", click + CMD_NEW),
                                             Hint("Tab", "Next tab", click + CMD_TAB),
                                             Hint("Esc", "Back", click + CMD_CLOSE)))
        if view is not None and view.tab == TAB_TARGETS:
            writes = ()
            row = self.targets.row(view.selected_session)
            editable = row is not None and self._target_writable(row)[0]
            if self._may_write_targets():
                writes = (Hint("a", "Add target", click + CMD_TARGET_NEW),
                          Hint("e", "Edit target", click + CMD_TARGET_EDIT if editable else None),
                          Hint("D", "Delete target…", click + CMD_TARGET_DELETE if editable else None))
            return KeysTarget("targets", (Hint("n", "New session", click + CMD_NEW), *writes,
                Hint("⏎", "New session here", click + CMD_OPEN_TARGET), Hint("/", "Filter", click + CMD_FILTER),
                Hint("Space", "Mark", click + CMD_MARK), Hint("l", "Save login…", click + CMD_SAVE_LOGIN),
                Hint("p", "Map…", click + CMD_MAP),
                Hint("Tab", "Next tab", click + CMD_TAB), Hint("Esc", "Back", click + CMD_CLOSE)),
                self._targets_query_error)
        if self.compact:
            return KeysTarget("full view", (Hint("n", "New session", click + CMD_NEW),
                                             Hint("t", "Take back", click + CMD_TAKE_BACK),
                                             Hint("Esc", "Back", click + CMD_CLOSE)), "tap a row")
        return KeysTarget("full view", (
            Hint("⏎", "Open", click + CMD_PICK), Hint("n", "New session", click + CMD_NEW),
            Hint("t", "Take back", click + CMD_TAKE_BACK), Hint("w", "Who's here", click + CMD_WHOS_HERE),
            Hint("x", "End…", click + CMD_END), Hint("/", "Filter", click + CMD_FILTER),
            Hint("Esc", "Back", click + CMD_CLOSE)))

    def _rail_keys_target(self) -> KeysTarget:
        """The rail's own keys as hints, each a click: Enter runs the row, `n` is New session."""
        click = RAIL_HINT
        return KeysTarget("rail", (Hint("↑↓", "Choose", None), Hint("⏎", "Open", click + "enter"),
                                   Hint("n", "New session", click + CMD_NEW),
                                   Hint("Esc", "Back", click + CMD_BACK)))

    def _sidebar_keys_target(self) -> KeysTarget:
        """The side panel's own keys as hints, each a click (design §2.3), by the list the keys are on: the whole row on a
        laptop, `t` and Esc on a phone (mockups S1, S2, S3)."""
        cfg = self.app.cfg
        click = SIDEBAR_HINT
        pane = self.sidebar.pane if self.sidebar is not None else PANE_SESSIONS
        fold = Hint("z", "Fold", click + CMD_FOLD)
        back = Hint("Esc", "Back", click + CMD_BACK)
        range_label = self.canvas.view_range.label if self.canvas is not None else ""
        note = f"{self._target()} shows {range_label}" if range_label and self._front is not None else ""
        if pane == PANE_TARGETS:
            if self.sidebar is not None and self.sidebar.editing:
                # While the filter is edited typing stays typing (`n` is a letter there, Enter ends editing),
                # so the row advertises the editing keys only: no list key that does not work there.
                return KeysTarget("targets", (Hint("⏎", "Done", None), Hint("Esc", "Clear", None)), note)
            hints = [Hint("⏎", "New session here", click + CMD_OPEN_TARGET), Hint("n", "New session", click + CMD_NEW),
                     Hint("/", "Filter", click + CMD_FILTER), back, fold]
            if not self.compact and self._window_width() >= cfg["sidebar.wide_from"]:
                hints.append(Hint("F", "Full view", click + CMD_FULL_VIEW))
            return KeysTarget("targets", tuple(hints), note)
        if self.compact:
            return KeysTarget("sessions", (Hint("t", "Take back", click + CMD_TAKE_BACK), back), "tap a row")
        hints = [Hint("⏎", "Open", click + CMD_PICK), Hint("t", "Take back", click + CMD_TAKE_BACK),
                 Hint("w", "Who's here", click + CMD_WHOS_HERE), Hint("/", "Filter", click + CMD_FILTER), back, fold]
        if self._window_width() >= cfg["sidebar.wide_from"]:
            hints.append(Hint("F", "Full view", click + CMD_FULL_VIEW))
        return KeysTarget("sessions", tuple(hints), note)

    def status_inputs(self) -> StatusInputs:
        cfg = self.app.cfg
        front = self._front
        state = self.pump.state if self.pump is not None else None
        session = self._target() if front is not None else ""
        target = self._keys_target()
        if not self.dialogs and self.replay_open and self.replay_view is not None:
            # The replay's moved words ride on whatever target holds the keys, the sidebar's, the rail's, the leader's
            # or the Menu's, with the replay's own click (the 12-29 rulings on #243, 2(a) and A): they are in no other
            # row. A dialog owns the row (ruling 3 of 12-28): the words wait for it to close.
            if target is None:
                # Nothing holds the keys (a focused sidebar just closed): the replay's own target takes the row.
                target = self.replay_view.keys_target()
            elif not target.indicator:
                indicator, indicator_action = self.replay_view.moved_words()
                if indicator:
                    # Marked as the replay's, so the row of a session behind it that ended or is reattaching does not
                    # replace the words; the target's own hints stay.
                    target = replace(target, indicator=indicator, indicator_action=indicator_action, replay=True)
        return StatusInputs(
            state=state, session=session,
            range_label=self.canvas.view_range.label if self.canvas is not None else "",
            keys_not_sent=self.keys_not_sent, leader=A.leader_label(cfg["keys.leader"]),
            leader_keys=A.leader_keys(cfg.leader_overrides()),
            hint_priority=cfg["status.hint_priority"], keys_indicator=cfg["status.keys_indicator"],
            target=target, attaching=front is not None and state is None,
            input_notice=(front.input_notice if front is not None and state is not None
                          and state.reattach is not None and not state.reattach_stopped
                          and front.ended is None else ""),
            now=self.app.wall_clock(), recording_bar=self._recording_text(front, state),
            ended=self._ended_status(state), reattach=self._reattach_status(state),
            reattach_stopped=state is not None and state.reattach_stopped,
            chrome=cfg["view.chrome"], glyph_set=glyphs.check(cfg["glyphs.set"]),
            open_sessions=len(self.slots), login_status=(front.login_status if front is not None and (front.device_gate
                           or self.app.wall_clock() < front.login_status_until) else ""))

    def _recording_text(self, slot: SessionSlot | None, state: AttachmentState | None) -> str | None:
        if slot is None or state is None or not slot.bar_until or self.app.wall_clock() >= slot.bar_until:
            return None
        return (state.recording or {}).get("warning_text")

    def _ended_status(self, state: AttachmentState | None) -> EndedStatus | None:
        if self.ended is None or state is None:
            return None
        cfg = self.app.cfg
        leader = A.leader_label(cfg["keys.leader"])
        keys = A.leader_keys(cfg.leader_overrides())
        # `n` is New session (`c` its unadvertised alias); → and ← move to the next and previous open session.
        hints = [Hint("n", "New session here", "new_session")]
        if len(self.slots) > 1:
            hints.append(Hint("→", "Next open session", "next"))
            hints.append(Hint("←", "Previous open session", "prev"))
        hints.append(Hint(f"{leader} {keys['fleet']}", "Targets", "fleet"))
        if self.dialogs:
            hints.append(Hint("Esc", "close"))
        return EndedStatus(f"✕ {self.ended.row}", bool((state.recording or {}).get("active"))
                           and self.ended.ended, tuple(hints))

    def _reattach_status(self, state: AttachmentState | None) -> ReattachStatus | None:
        if state is None or state.reattach is None:
            return None
        wait = state.reattach
        why = _REATTACH_WHY.get(wait.get("cause"), _REATTACH_WHY["transport_lost"])
        return ReattachStatus(wait["attempt"], max(wait["due"] - state.now(), 0.0), why)

    def _styled_title(self, title: str) -> Text:
        """The frame's title, its who-types words in the accent the pill carried (white on the accent)."""
        text = Text(title)
        roles = role_colours(self.app.cfg)
        start = 0
        for part in title.split(" · "):
            if part.endswith(" types") or part == "you type":
                text.stylize(Style(color=roles["on_accent"], bgcolor=roles["accent"], bold=True), start, start + len(part))
            start += len(part) + 3
        return text

    def _styled_notice(self, notice: str, width: int) -> Text:
        """The one-line keyboard notice for the frame's bottom border, in the accent the who-types words carry."""
        roles = role_colours(self.app.cfg)
        text = Text(notice[:width] if len(notice) <= width else notice[:max(width - 1, 0)] + "…")
        text.stylize(Style(color=roles["on_accent"], bgcolor=roles["accent"], bold=True))
        return text

    def refresh_status(self) -> None:
        if self._unmounted:
            return
        inputs = self.status_inputs()
        if self.status is not None:
            self.status.set_inputs(inputs)
        if self.is_mounted:
            try:
                frame = self.query_one("#canvases")
            except NoMatches:  # the terminal is being torn down (logout's screen-swap): nothing to paint
                return
            focused = (not self._sidebar_has_keys() and not self._view_has_keys() and not self._rail_has_keys()
                       and not self._replay_has_keys() and not self.dialogs)
            frame.styles.border = ("heavy" if focused else "solid", role_colours(self.app.cfg)["border_on_surface"])
            number = self.slots.index(self._front) + 1 if self._front in self.slots else 0
            title = frame_title(inputs, number, max(frame.outer_size.width - 6, 0))
            if self.replay_open and self.replay_view is not None:
                view = self.replay_view
                title = " · ".join(part for part in ("Replay", view.target_name or str((view.record or {}).get(
                    "target_id", "")), view.id_label) if part)[:max(frame.outer_size.width - 6, 0)]
            frame.border_title = self._styled_title(title)
            front = self._front
            notice = (front.keyboard_notice if front is not None and front.ended is None
                      and self.app.wall_clock() < front.keyboard_notice_until else "")
            frame.border_subtitle = self._styled_notice(notice, max(frame.outer_size.width - 6, 0))
            frame.styles.border_subtitle_align = "left"
            self._no_session_card.display = (self._front is None and not self.view_open and not self.replay_open
                                             and not self.dialogs)



def _spaced(count: int) -> str:
    """A row count with a space between thousands: `9 870`."""
    return f"{count:,}".replace(",", " ")


def _key_name(event: events.Key) -> str:
    """The name `encode_key` takes for a Textual key event. A printable key is its character, so a
    punctuation mark never depends on a name table; a modified key (`ctrl+a`, `alt+left`, `f5`) is
    named by Textual and passed through."""
    if event.is_printable and event.character is not None and "+" not in event.key:
        return event.character
    return event.key

