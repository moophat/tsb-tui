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
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

from textual.widget import Widget

STILL_BUSY = "The form is still busy; try again."
"""What a form says, in its own error or status line, when its submit's wait ran out and nothing was read or sent."""

KEYS_HANDLED_WITHIN_S = 10.0
"""How long a submit waits for its fields. Past it the submit reads nothing (its caller says the form is still busy)."""


def settled_values(fields: Iterable[Widget], stamp: Callable[[Widget], Any] | None = None
                   ) -> Awaitable[dict[Widget, Any] | None]:
    """Each field's value as it stood once it had handled the keys handed to it before this call, read in that
    field's own callback, so a key handed to it after this call is not in it. The callbacks are queued now, at the
    call; await the result for the values, or None if a field did not get there within `KEYS_HANDLED_WITHIN_S` of the
    call, however late it is awaited: an action that reaches its await past that, behind other work, reads nothing
    and sends nothing even if its fields have since caught up. With `stamp`, each field's entry is `(value,
    stamp(field))`, the stamp read in the same callback as the value. A field that runs no callbacks takes no keys either, and is read as
    it is: in Textual 8.2.8 one whose pump is not running (`is_running`, true only while its `_process_messages`
    runs), or is closing or closed (`_closing`, set by `_close_messages`; `_closed`, set once its queue is done)."""
    values: dict[Widget, Any] = {}
    taken = []
    deadline = asyncio.get_running_loop().time() + KEYS_HANDLED_WITHIN_S  # from the call, not from the await
    def read(field: Widget) -> Any:
        value = getattr(field, "value", None)
        return (value, stamp(field)) if stamp is not None else value

    for field in fields:
        if _runs_no_callbacks(field):
            values[field] = read(field)
            continue
        done = asyncio.Event()

        def take(field: Widget = field, done: asyncio.Event = done) -> None:
            values[field] = read(field)
            done.set()

        if field.call_later(take):
            taken.append(done)
        else:  # closing since the check: it takes no more keys
            values[field] = read(field)

    async def settled() -> dict[Widget, Any] | None:
        waiting = [done for done in taken if not done.is_set()]
        if waiting:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining > 0:
                try:
                    await asyncio.wait_for(asyncio.gather(*(done.wait() for done in waiting)), remaining)
                except TimeoutError:
                    return None
        if asyncio.get_running_loop().time() > deadline:
            return None  # reached past its bound from the call, whether or not its fields have caught up since
        return values

    return settled()


async def keys_handled(fields: Iterable[Widget]) -> bool:
    """True once every field in `fields` has handled the keys handed to it before this call; False if that did not
    happen within `KEYS_HANDLED_WITHIN_S`, and the caller then reads nothing. A field that runs no callbacks is not
    waited for (`_runs_no_callbacks`). `settled_values` is the same wait, with each field's value read as it ends."""
    handled = []
    for field in fields:
        if _runs_no_callbacks(field):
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


def _runs_no_callbacks(field: Widget) -> bool:
    """In Textual 8.2.8: its pump is not running (`is_running`, true only while its `_process_messages` runs), or it is
    closing or closed (`_closing`, set by `_close_messages`; `_closed`, set once its queue is done). It takes no keys
    either: one never mounted, not yet started, or being torn down."""
    return not field.is_running or field._closing or field._closed
