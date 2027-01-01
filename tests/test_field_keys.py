"""`screens/field_keys.keys_handled`: a submit's wait for its fields, bounded, in every state a field can be in.

Why these matter (Rule 9): the wait stands between a Save and the fields it reads. A wait that never returns leaves the
form busy for ever, and one that returns before the fields have handled their keys reads a field as it was. Each test
bounds the whole check well under the test run's own limit, so a wait that hangs fails rather than stalls the run.
"""

from __future__ import annotations

import asyncio
import time

from textual.app import App, ComposeResult
from textual.widgets import Input

from tsb_tui.screens import field_keys
from tsb_tui.screens.field_keys import keys_handled

GUARD_S = 5.0  # each check's own bound: far past the shortened wait, far short of any run limit


class OneField(App):
    def compose(self) -> ComposeResult:
        yield Input(id="field")


def test_a_field_never_mounted_is_not_waited_for(monkeypatch) -> None:
    """Its pump never started, so it runs no callback: the wait returns at once, and True."""
    monkeypatch.setattr(field_keys, "KEYS_HANDLED_WITHIN_S", 3.0)

    async def check() -> None:
        started = time.monotonic()
        assert await keys_handled([Input()]) is True
        assert time.monotonic() - started < 1.0

    asyncio.run(asyncio.wait_for(check(), GUARD_S))


def test_a_callback_taken_and_never_run_ends_the_wait_at_its_bound(monkeypatch) -> None:
    """A field that takes the callback and never runs it (torn down after taking it, or its loop ended): the wait
    returns False at its bound, and the caller reads nothing."""
    monkeypatch.setattr(field_keys, "KEYS_HANDLED_WITHIN_S", 0.3)

    async def check() -> None:
        app = OneField()
        async with app.run_test() as pilot:
            field = app.query_one("#field", Input)
            await pilot.pause()
            field.call_later = lambda *args, **kwargs: True  # taken, never queued
            started = time.monotonic()
            assert await keys_handled([field]) is False
            assert 0.3 <= time.monotonic() - started < 2.0

    asyncio.run(asyncio.wait_for(check(), GUARD_S))


def test_a_field_stuck_and_removed_while_the_wait_runs_ends_it_at_its_bound(monkeypatch) -> None:
    """A field stuck in a handler, then removed while the wait runs: the callback behind the handler never runs in time,
    and the wait returns False at its bound rather than waiting on the field."""
    monkeypatch.setattr(field_keys, "KEYS_HANDLED_WITHIN_S", 0.3)

    async def check() -> None:
        app = OneField()
        async with app.run_test() as pilot:
            field = app.query_one("#field", Input)
            await pilot.pause()
            release = asyncio.Event()
            field.call_later(release.wait)  # the field's loop waits in this handler
            waiting = asyncio.create_task(keys_handled([field]))
            await asyncio.sleep(0.05)
            removal = asyncio.ensure_future(field.remove())
            try:
                assert await waiting is False
            finally:
                release.set()
                await removal

    asyncio.run(asyncio.wait_for(check(), GUARD_S))


def test_a_running_field_is_waited_for_until_it_has_handled_what_came_before(monkeypatch) -> None:
    """The wait returns only after the field has handled the messages queued on it before the wait began."""
    monkeypatch.setattr(field_keys, "KEYS_HANDLED_WITHIN_S", 3.0)

    async def check() -> None:
        app = OneField()
        async with app.run_test() as pilot:
            field = app.query_one("#field", Input)
            await pilot.pause()
            handled: list[str] = []

            async def earlier() -> None:
                await asyncio.sleep(0.2)
                handled.append("earlier")

            field.call_later(earlier)
            assert await keys_handled([field]) is True
            assert handled == ["earlier"]

    asyncio.run(asyncio.wait_for(check(), GUARD_S))


class TwoFields(App):
    def compose(self) -> ComposeResult:
        yield Input(id="first")
        yield Input(id="second")


def test_the_wait_is_for_every_field_given(monkeypatch) -> None:
    """Two fields, each still handling what came before the wait: it returns only once both have."""
    monkeypatch.setattr(field_keys, "KEYS_HANDLED_WITHIN_S", 3.0)

    async def check() -> None:
        app = TwoFields()
        async with app.run_test() as pilot:
            await pilot.pause()
            handled: list[str] = []
            for name, delay in (("first", 0.1), ("second", 0.3)):
                async def earlier(name=name, delay=delay) -> None:
                    await asyncio.sleep(delay)
                    handled.append(name)

                app.query_one(f"#{name}", Input).call_later(earlier)
            assert await keys_handled(app.query(Input)) is True
            assert sorted(handled) == ["first", "second"]

    asyncio.run(asyncio.wait_for(check(), GUARD_S))


def test_a_snapshot_whose_fields_caught_up_after_its_bound_reads_nothing(monkeypatch) -> None:
    """A field stuck past the bound, then caught up before the snapshot is awaited: the snapshot is None, as past
    its bound from the call, though nothing is left to wait for."""
    monkeypatch.setattr(field_keys, "KEYS_HANDLED_WITHIN_S", 0.3)

    async def check() -> None:
        app = OneField()
        async with app.run_test() as pilot:
            field = app.query_one("#field", Input)
            await pilot.pause()
            release = asyncio.Event()
            field.call_later(release.wait)  # the field's loop waits in this handler
            snapshot = field_keys.settled_values([field])
            await asyncio.sleep(0.4)  # past the bound
            release.set()
            caught_up = asyncio.Event()
            field.call_later(caught_up.set)
            await asyncio.wait_for(caught_up.wait(), 2.0)  # the snapshot's callback has run, after the bound
            assert await snapshot is None

    asyncio.run(asyncio.wait_for(check(), GUARD_S))
