"""A form's submit reads its fields only once each has handled the keys already handed to it (tsb-tui #197).

Textual queues each widget's keys in that widget's own queue. A submit that runs in another widget (a Save button, an
Enter in the last field) right after the last key, before a field has handled it (keys read together, a Save from a
Tab and Enter typed with them), would read that field as it was. A callback queued on each field runs once what was
queued before it has been handled, so the read after it sees every key typed before the submit.

A callback a field has taken can still never run: a field stuck in a handler, or whose loop ends on an error or is
cancelled, never reaches it. So the wait is bounded, and a submit whose wait ran out reads nothing and sends nothing.

Await it from a worker or an async handler of the screen, never from a field's own handler: that field's queue waits on
the handler, and the handler on the queue.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable

from textual.widget import Widget

STILL_BUSY = "The form is still busy; try again."
"""What a form says, in its own error or status line, when its submit's wait ran out and nothing was read or sent."""

KEYS_HANDLED_WITHIN_S = 10.0
"""How long a submit waits for its fields. Past it the submit reads nothing (its caller says the form is still busy)."""


async def keys_handled(fields: Iterable[Widget]) -> bool:
    """True once every field in `fields` has handled the keys handed to it before this call; False if that did not
    happen within `KEYS_HANDLED_WITHIN_S`, and the caller then reads nothing. A field that runs no callbacks is not
    waited for. In Textual 8.2.8 that is one whose pump is not running (`is_running`, true only while its
    `_process_messages` runs), or is closing or closed (`_closing`, set by `_close_messages`; `_closed`, set once its
    queue is done): one never mounted, not yet started, or being torn down."""
    handled = []
    for field in fields:
        if not field.is_running or field._closing or field._closed:
            continue
        done = asyncio.Event()
        if field.call_later(done.set):
            handled.append(done.wait())
    if not handled:
        return True
    try:
        await asyncio.wait_for(asyncio.gather(*handled), KEYS_HANDLED_WITHIN_S)
    except TimeoutError:
        return False
    return True
