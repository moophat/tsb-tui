"""Tab and Shift+Tab that move the focus as the app reads them, for a form with several fields (tsb-tui #218, #270).

Textual's own Tab and Shift+Tab are the screen's ordinary bindings: they move the focus only once the key has gone
through the focused field, and by then the app has handed the keys read with it (a paste, a script's keys, keys a busy
TUI reads together) to that same field. As priority bindings the focus moves before the next key is handed on, so
each key lands where it would have with a pause between them. A form with a widget that wants Tab for itself does not
use them.
"""

from __future__ import annotations

from textual.binding import Binding

TAB_AT_ONCE: tuple[Binding, ...] = (
    Binding("tab", "app.focus_next", "Focus Next", show=False, priority=True),
    Binding("shift+tab", "app.focus_previous", "Focus Previous", show=False, priority=True),
)
