"""The gate before an attach (design G2, D24): what the operator must see before the first attach to a session
in this TUI run — the recording text exactly as the record carries it (session-attach CR1; open_decisions §5,
LOCKED), and a first-use host key with its tick (session-open step 22). Only the create response carries a host
key, so a re-attach never shows one.

The recording text is a warning, not a question: it is shown and nothing has to be ticked for it. Only a host
key needs a tick, and Attach stays greyed until it is given. The tick is Space alone: Enter before it says so
beside the box and ticks nothing, and Enter after it attaches. The keys line names only keys that do what it says
in the state the gate is in (tsb-tui #135). Later attaches to the same session in this run
skip the gate and show the text in the status row for `gates.recording_bar_s` instead; with
`gates.recording = "every-attach"` the gate shows every time. `open_attach` is the one place that decides.
"""

from __future__ import annotations

from typing import Any, ClassVar

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Static

from ..model.fleet import display_id

HOSTKEY_TICK = "I checked the host key"
HOSTKEY_HINT = "Tick “I checked the host key” with Space first."
GATE_KEYS_HEAD = "keys → the gate"


def open_attach(app: Any, session: dict, hostkey: dict | None = None) -> None:
    """Open `session` in the workspace: through the gate or straight to the terminal. The gate is for the first
    attach to this session in this run, a first-use host key, or every attach when `gates.recording` says so
    (D24); `TerminalScreen.open_session` is the one place that decides."""
    app.workspace().open_session(session, hostkey)


def gate_keys(*, hostkey: bool, ticked: bool, on_back: bool) -> str:
    """The gate's keys as they act in this state; no key is named that would not do what the line says. Space is
    named only while the host key is unticked: it ticks then from any focus (a button binds only Enter, so Space
    reaches the gate's own tick), and once ticked it would untick. Enter attaches once nothing is left to tick, except
    on Back, where Enter is Back."""
    parts = [GATE_KEYS_HEAD]
    if hostkey and not ticked:
        parts.append("Space tick the host key")
    if ticked and not on_back:
        parts.append("⏎ Attach")
    parts.append("Esc Back")
    return "   ".join(parts)


class HostKeyTick(Checkbox):
    """The host-key tick. Space ticks it; Enter is the gate's own (the hint before the tick, Attach after it), never a
    second toggle that would untick it."""

    BINDINGS: ClassVar[list[Binding]] = [Binding("enter", "screen.attach", show=False)]


class AttachConfirmScreen(ModalScreen[bool]):
    """The gate over the workspace (mockup G2): the rail stays on screen, and the session is attached only when
    this dialog returns True."""

    DEFAULT_CSS = """
    AttachConfirmScreen { align: center middle; }
    #attach-confirm-keys { dock: bottom; width: 100%; color: $text-muted; }
    """
    BINDINGS: ClassVar[list[Binding]] = [
        Binding("escape", "back", "Back"),
        Binding("space", "tick", "Tick", show=False),
        Binding("enter", "attach", "Attach", show=False),
    ]

    def __init__(self, session: dict, hostkey: dict | None = None) -> None:
        super().__init__()
        self._session = session
        self._hostkey = hostkey
        self._recording = bool((session.get("recording") or {}).get("active"))

    @property
    def session_id(self) -> str:
        return self._session["id"]

    def compose(self) -> ComposeResult:
        if not self.app.cfg["gates.hostkey_tick"]:
            # Config refuses `false` at load: a first-use host key must be acknowledged (session-open step 22).
            raise ValueError("gates.hostkey_tick: only true is built")
        with Vertical(id="attach-confirm-panel"):
            yield Static("Before you attach", id="attach-confirm-heading", markup=False)
            yield Static(
                f"{self._session['target_id']} · {display_id(self.session_id, [self.session_id])} · "
                f"{self._session['state']}", id="attach-confirm-title", markup=False)
            if self._hostkey is not None:
                yield Static(
                    f"Host key accepted on first use\n{self._hostkey['fingerprint']}\n"
                    "Check it out of band before you trust this host.",
                    id="attach-hostkey-notice", markup=False)
            if self._recording:
                # The contract fixes this wording; a surface renders it, never drafts its own.
                yield Static("● REC\n" + self._session["recording"]["warning_text"],
                             id="attach-recording-warning", markup=False)
            if self._hostkey is not None:
                yield HostKeyTick(HOSTKEY_TICK, id="hostkey-ack")
                hint = Static(HOSTKEY_HINT, id="attach-hostkey-hint", markup=False)
                hint.display = False  # shown by Enter before the tick
                yield hint
            yield Button("Attach", id="attach-button", variant="primary", disabled=self._hostkey is not None)
            yield Button("Back", id="back-button")
        # As the gate opens: the focus on the host-key tick when there is one, unticked; on Attach otherwise.
        yield Static(gate_keys(hostkey=self._hostkey is not None, ticked=self._hostkey is None, on_back=False),
                     id="attach-confirm-keys", markup=False)

    def on_mount(self) -> None:
        self.call_after_refresh(self._focus_initial)

    def _focus_initial(self) -> None:
        target = self.query("#hostkey-ack" if self._hostkey is not None else "#attach-button")
        if target:
            target.first().focus()

    def _ticked(self) -> bool:
        return self._hostkey is None or self.query_one("#hostkey-ack", Checkbox).value

    def _show_keys(self) -> None:
        keys, back = self.query("#attach-confirm-keys"), self.query("#back-button")
        if not (keys and back):
            return  # the gate is closing: a blur can come after its widgets are gone
        keys.first(Static).update(
            gate_keys(hostkey=self._hostkey is not None, ticked=self._ticked(), on_back=self.focused is back.first()))

    def on_descendant_focus(self, _event) -> None:
        self._show_keys()

    def on_descendant_blur(self, _event) -> None:
        self._show_keys()

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        # Attach stays greyed until the host key is ticked: the one acknowledgement the gate asks for.
        self.query_one("#attach-button", Button).disabled = not event.value
        if event.value:
            self.query_one("#attach-hostkey-hint", Static).display = False
        self._show_keys()

    def action_tick(self) -> None:
        if self._hostkey is not None:
            self.query_one("#hostkey-ack", Checkbox).toggle()

    def action_attach(self) -> None:
        if self.query_one("#attach-button", Button).disabled:
            # Enter before the tick answers with what to do, and ticks nothing: the tick stays Space alone.
            self.query_one("#attach-hostkey-hint", Static).display = True
            return
        self.app.gated_sessions.add(self.session_id)
        self.dismiss(True)

    def action_back(self) -> None:
        self.dismiss(False)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "attach-button":
            self.action_attach()
        elif event.button.id == "back-button":
            self.action_back()
