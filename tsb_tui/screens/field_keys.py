"""A form's submit reads its fields only once each has handled the keys already handed to it (tsb-tui #197).

Textual queues each widget's keys in that widget's own queue. A submit that runs in another widget (a Save button, an
Enter in the last field) right after the last key, before a field has handled it (keys read together, a Save from a
Tab and Enter typed with them), would read that field as it was. A callback queued on each field runs once what was
queued before it has been handled, so the read after it sees every key typed before the submit.

Await it from a worker or an async handler of the screen, never from a field's own handler: that field's queue waits on
the handler, and the handler on the queue.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable

from textual.widget import Widget


async def keys_handled(fields: Iterable[Widget]) -> None:
    """Return once every field in `fields` has handled the keys handed to it before this call. A field that is closing
    takes no more messages and is not waited for."""
    handled = []
    for field in fields:
        done = asyncio.Event()
        if field.call_later(done.set):
            handled.append(done.wait())
    await asyncio.gather(*handled)
