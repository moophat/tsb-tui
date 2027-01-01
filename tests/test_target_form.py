"""Target writes use the published client and fixture server; refusals preserve the editor's work."""
from __future__ import annotations

import asyncio
import threading
from pathlib import Path

import pytest
from textual import events
from textual.widgets import Button, Input, RadioButton, Select, Static
from tsb_contract_client import ApiError, Client
from tsbc import _serve
from tsbc._serve import ServeApp
from workspace_support import fixture_login

from tsb_tui.app import TsbTuiApp
from tsb_tui.drive.prompt_pattern import ParseError, compile_pattern
from tsb_tui.screens import field_keys, target_details, target_form
from tsb_tui.screens.fleet_view import TAB_TARGETS
from tsb_tui.screens.login import LoginScreen
from tsb_tui.screens.target_details import TargetDetailsScreen
from tsb_tui.screens.target_form import (
    CREDENTIAL_NOTE,
    STILL_BUSY,
    ConfirmTargetDeleteScreen,
    TargetFormScreen,
)

# The condition, not the bound, is what each test proves; 60 s bounds a wait on a loaded CI runner.
TARGET_FORM_WAIT_S = 60.0
TARGET_RIGHTS = ("target.edit", "target.private")


class TargetRights(ServeApp):
    """The fixture server with the two target-write rights replaced, per login, by `held`; every other right
    stays the fixture's."""

    def __init__(self, held: dict[str, tuple[str, ...]]) -> None:
        super().__init__()
        self._permissions = lambda user: ([p for p in ServeApp._permissions(user) if p not in TARGET_RIGHTS]
                                          + list(held.get(user, ())))


def seed_target(url: str, user: str, definition: dict) -> dict:
    """A target created through the core's own route as `user`, before the TUI logs in: an own one when
    `definition` carries `share`, a shared one otherwise. Returns the record the core answered."""
    client = Client(url)
    client.login(user, _serve.PASSWORD)
    return client.create_target(definition)


def choose_shared(form: TargetFormScreen) -> None:
    """A login holding both target-write rights gets Own preselected (ruling Q2): pick Shared. Through the form's
    own setter, so a Save pressed at once reads the new kind (the RadioSet's own message comes a turn later)."""
    assert form.query_one("#target-kind-own", RadioButton).value, "Own is preselected"
    form.set_own(False)
    assert form.query_one("#target-kind-shared", RadioButton).value


def posted(server, method: str, path: str) -> list[dict]:
    return [body for m, p, body in server.requests if m == method and p == path]


def last_body(server, method: str, path: str) -> dict:
    return posted(server, method, path)[-1]


async def select_target(view, pilot, wait_until, target_id: str) -> None:
    await wait_until(pilot, lambda: any(row[1] == target_id for row in view.layout.rows), f"{target_id}'s row",
                     timeout_s=TARGET_FORM_WAIT_S)
    view.selected = ("targets", target_id)
    await pilot.pause()


def hint_actions(screen) -> dict[str, str | None]:
    """The Targets tab's write hints, each key with its click (None: shown but not offered)."""
    return {hint.key: hint.action for hint in screen._fleet_view_keys_target().hints if hint.key in ("a", "e", "D")}


async def wait_for_target_workers(app, pilot, step):
    deadline = asyncio.get_event_loop().time() + TARGET_FORM_WAIT_S
    while True:
        await pilot.pause()
        if app.workers:
            remaining = max(0.1, deadline - asyncio.get_event_loop().time())
            try:
                await asyncio.wait_for(app.workers.wait_for_complete(), remaining)
            except TimeoutError as exc:
                raise AssertionError(f"{step}: target workers did not complete within {TARGET_FORM_WAIT_S} s") from exc
            await pilot.pause()
        else:
            break


async def open_targets(app, pilot, wait_until):
    screen = await fixture_login(app, pilot)
    screen.open_fleet_view(TAB_TARGETS)
    await wait_until(pilot, lambda: screen.targets.fetched, "targets", timeout_s=TARGET_FORM_WAIT_S)
    return screen, screen.fleet_view


def test_create_edit_and_delete_with_confirmation(serve, wait_until, screen_text):
    """A person's keys write the target, preserve its immutable id and confirm before deleting it."""
    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, view = await open_targets(app, pilot, wait_until)
            await pilot.press("a")
            await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen), "new form", timeout_s=TARGET_FORM_WAIT_S)
            form = app.screen
            assert CREDENTIAL_NOTE in str(form.query_one("#target-credential-note", Static).content)
            assert not form.query("#target-credential-note Input, #target-credential-note Button")
            choose_shared(form)
            form.query_one("#target-id", Input).value = "form-target"
            form.query_one("#target-host", Input).value = "router.example"
            form.query_one("#target-tags", Input).value = " prod , core "
            form.query_one("#target-user", Input).value = "operator"
            form.query_one("#target-save", Button).press()
            await wait_for_target_workers(app, pilot, "created row")
            await wait_until(pilot, lambda: app.screen is screen and view.selected_session == "form-target", "created row selected", timeout_s=TARGET_FORM_WAIT_S)
            assert app.screen is screen and view.selected_session == "form-target"
            assert server.target_definitions["form-target"] == {
                "id": "form-target", "type": "ssh", "host": "router.example", "tags": ["prod", "core"], "user": "operator"}
            await pilot.press("e")
            await wait_for_target_workers(app, pilot, "edit form")
            await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen), "edit form", timeout_s=TARGET_FORM_WAIT_S)
            form = app.screen
            assert form.query_one("#target-id", Input).disabled
            assert form.query_one("#target-user", Input).value == "operator"
            form.query_one("#target-name", Input).value = "Renamed"
            form.query_one("#target-telnet", RadioButton).value = True
            await pilot.pause()
            assert not form.query_one("#target-account").display
            form.query_one("#target-save", Button).press()
            await wait_for_target_workers(app, pilot, "edited target")
            await wait_until(pilot, lambda: app.screen is screen and server.targets["form-target"].get("name") == "Renamed", "edited target", timeout_s=TARGET_FORM_WAIT_S)
            assert "user" not in server.target_definitions["form-target"]
            assert ("GET", "/targets/form-target/definition") in [(m, p) for m, p, _ in server.requests]
            await wait_until(pilot, lambda: view.selected_session == "form-target", "edited row", timeout_s=TARGET_FORM_WAIT_S)
            await pilot.press("D")
            await wait_for_target_workers(app, pilot, "delete confirmation")
            await wait_until(pilot, lambda: isinstance(app.screen, ConfirmTargetDeleteScreen), "delete confirmation", timeout_s=TARGET_FORM_WAIT_S)
            assert "form-target" in screen_text(app) and "Open sessions stay open" in screen_text(app)
            await pilot.press("escape")
            assert "form-target" in server.targets
            await pilot.press("D")
            await wait_for_target_workers(app, pilot, "delete confirmation again")
            await wait_until(pilot, lambda: isinstance(app.screen, ConfirmTargetDeleteScreen), "delete confirmation again", timeout_s=TARGET_FORM_WAIT_S)
            app.screen.query_one("#target-delete-confirm", Button).press()
            await wait_for_target_workers(app, pilot, "deleted target")
            await wait_until(pilot, lambda: "form-target" not in server.targets and screen.targets.row("form-target") is None, "deleted target", timeout_s=TARGET_FORM_WAIT_S)
    asyncio.run(check())


def test_duplicate_keeps_every_field_and_core_message(serve, wait_until):
    """A 409 must not discard the target a person is still editing."""
    async def check():
        _, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(100, 40)) as pilot:
            await open_targets(app, pilot, wait_until)
            await pilot.press("a")
            await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen), "form", timeout_s=TARGET_FORM_WAIT_S)
            form = app.screen
            choose_shared(form)
            form.fill({"id": "normal", "type": "ssh", "host": "example", "name": "Keep me", "group": "g",
                       "tags": ["a", "b"], "port": 2222, "user": "account"})
            before = form.definition()
            form.query_one("#target-save", Button).press()
            await wait_until(pilot, lambda: bool(form.query_one("#target-error", Static).content), "duplicate refusal", timeout_s=TARGET_FORM_WAIT_S)
            assert app.screen is form and form.definition() == before
            assert str(form.query_one("#target-error", Static).content) == "a source already holds that target id"
    asyncio.run(check())


@pytest.mark.parametrize("rights", [("target.edit",), ("target.private",), ()],
                         ids=["target.edit", "target.private", "none"])
def test_keys_follow_auth_me_permission(serve, wait_until, rights):
    """The login response grants nothing: the post-login Me permissions control keys and click hints. Either
    target-write right offers them: `target.edit` for a shared target, `target.private` for the caller's own."""
    permission = bool(rights)

    class Policy(ServeApp):
        @staticmethod
        def _permissions(user):
            return list(rights)

    async def check():
        server, url = serve(Policy())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, _ = await open_targets(app, pilot, wait_until)
            hints = screen._fleet_view_keys_target().hints
            assert {"n", "e", "D"}.issubset({hint.key for hint in hints}) == permission
            assert any(m == "GET" and p == "/auth/me" for m, p, _ in server.requests)
            await pilot.press("a")
            await pilot.pause()
            assert isinstance(app.screen, TargetFormScreen) == permission
    asyncio.run(check())


def test_other_source_disables_edit_and_delete_with_reason(serve, wait_until):
    """A manual/discovery row cannot launch either write, and says why in the status line."""
    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, view = await open_targets(app, pilot, wait_until)
            view.selected = ("targets", "normal")
            for key in ("e", "d"):
                await pilot.press(key)
                assert app.screen is screen
                assert "not edited through TSB" in screen._targets_query_error
            assert not any(p.endswith("/definition") or m in ("PUT", "DELETE") for m, p, _ in server.requests)
    asyncio.run(check())


@pytest.mark.parametrize("field,value", [("port", "0"), ("port", "65536"), ("port", "abc"), ("tags", "a,,b"), ("tags", " ")])
def test_invalid_port_or_empty_tag_is_refused_without_write(serve, wait_until, field, value):
    """Local form validation refuses invalid ports and empty comma-separated tags before a POST."""
    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(100, 40)) as pilot:
            await open_targets(app, pilot, wait_until)
            await pilot.press("a")
            await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen), "form", timeout_s=TARGET_FORM_WAIT_S)
            form = app.screen
            form.fill({"id": "validate", "host": "example", "type": "ssh"})
            form.query_one(f"#target-{field}", Input).value = value
            form.query_one("#target-save", Button).press()
            await wait_until(pilot, lambda: bool(form.query_one("#target-error", Static).content), "validation", timeout_s=TARGET_FORM_WAIT_S)
            assert not any(m == "POST" and p == "/targets" for m, p, _ in server.requests)
    asyncio.run(check())


def test_hot_policy_refusal_keeps_the_form(serve, wait_until):
    """Keys are a guardrail: a revoked permission still displays the core's 403 message."""
    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(100, 40)) as pilot:
            await open_targets(app, pilot, wait_until)
            await pilot.press("a")
            await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen), "form", timeout_s=TARGET_FORM_WAIT_S)
            form = app.screen
            form.fill({"id": "revoked", "host": "example", "type": "ssh"})
            server._permissions = lambda user: []
            form.query_one("#target-save", Button).press()
            await wait_until(pilot, lambda: bool(form.query_one("#target-error", Static).content), "403", timeout_s=TARGET_FORM_WAIT_S)
            assert str(form.query_one("#target-error", Static).content) == "target write permission is required"
            assert form.query_one("#target-id", Input).value == "revoked"
    asyncio.run(check())


def test_target_edit_refusal_keeps_the_form(serve, wait_until):
    """With every other permission kept, a missing target.edit still refuses the write and keeps the form."""
    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(100, 40)) as pilot:
            await open_targets(app, pilot, wait_until)
            await pilot.press("a")
            await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen), "form", timeout_s=TARGET_FORM_WAIT_S)
            form = app.screen
            choose_shared(form)
            form.fill({"id": "revoked-edit", "host": "example", "type": "ssh"})
            server._permissions = lambda user: [p for p in ServeApp._permissions(user) if p != "target.edit"]
            form.query_one("#target-save", Button).press()
            await wait_until(pilot, lambda: bool(form.query_one("#target-error", Static).content), "403", timeout_s=TARGET_FORM_WAIT_S)
            assert str(form.query_one("#target-error", Static).content).startswith("target.edit is required")
            assert form.query_one("#target-id", Input).value == "revoked-edit"
    asyncio.run(check())


def test_a_saved_target_that_leaves_the_filter_moves_the_selection_by_rule_6(serve, wait_until):
    """Rule 6 + rule 1 (2026-11-22, ruling 21): a free-text filter the target matches; edit so it no longer
    matches; save. The saved target leaves the filtered list and the selection moves to the next surviving row
    below where it stood (rule 6), the title naming that row; clearing the filter (Esc, rule 5) shows the saved
    target with its new values."""
    async def check():
        server, url = serve()
        server.targets["two-client"]["tags"] = ["prod"]  # a survivor that sorts after `query-target`
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, view = await open_targets(app, pilot, wait_until)
            await pilot.press("a")
            await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen), "form", timeout_s=TARGET_FORM_WAIT_S)
            choose_shared(app.screen)
            app.screen.fill({"id": "query-target", "type": "ssh", "host": "example"})
            app.screen.query_one("#target-tags", Input).value = "prod"
            app.screen.query_one("#target-save", Button).press()
            await wait_for_target_workers(app, pilot, "new row")
            await wait_until(pilot, lambda: app.screen is screen and view.selected_session == "query-target",
                             "new row selected", timeout_s=TARGET_FORM_WAIT_S)
            # rule 1: the filter is free text matched against the loaded rows; `prod` matches two targets
            view.filter_text = "prod"
            view._relayout()
            await wait_until(pilot, lambda: [row[1] for row in view.layout.rows] == ["query-target", "two-client"],
                             "the filter's survivors")
            assert view.selected_session == "query-target", view.selected
            # edit so the target no longer matches the filter (change the matched tag) and save
            await pilot.press("e")  # `e` opens the editor while the keys are not in filter-editing
            await wait_for_target_workers(app, pilot, "editor")
            await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen), "editor", timeout_s=TARGET_FORM_WAIT_S)
            app.screen.query_one("#target-tags", Input).value = "gone"
            app.screen.query_one("#target-save", Button).press()
            await wait_for_target_workers(app, pilot, "saved row outside the filter")
            # rule 6: the saved target left the filtered list; the selection is the next surviving row below its place
            # the rows and the selection move in separate steps: wait for both states the assertion reads
            await wait_until(pilot, lambda: [row[1] for row in view.layout.rows] == ["two-client"]
                             and view.selected_session == "two-client",
                             "the saved target left the filter and the selection moved")
            assert view.selected_session == "two-client", (view.selected, view.layout.rows)
            title = next(ln for ln in view.text.splitlines() if ln.startswith(" Targets ·"))
            assert "Targets · 1/1 of 9 · 'prod'" in title, title
            # rule 5: Esc clears the filter; the saved target returns with its new values
            view.editing = True  # as slash enters the filter, so Esc clears it
            await pilot.press("escape")
            await wait_until(pilot, lambda: view.filter_text == "" and screen.targets.row("query-target") is not None
                             and "gone" in screen.targets.row("query-target").tags, "the cleared filter shows the edit")
    asyncio.run(check())


def test_saved_target_selection_survives_relayout_before_fleet_flush(serve, wait_until, monkeypatch):
    """A delayed fleet rebuild must not let a resize discard the saved selection."""
    async def check():
        _, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, view = await open_targets(app, pilot, wait_until)
            screen._stop_targets_timer()
            original_reply = screen._targets_reply
            dirty = screen._mark_fleet_dirty
            interleaved = False

            def reply(*args):
                nonlocal interleaved
                if screen._target_select != "delayed-target":
                    return original_reply(*args)
                # Hold the after-refresh model rebuild until a resize has laid out
                # the view using its previous rows, as on a slow event loop.
                with monkeypatch.context() as patch:
                    patch.setattr(screen, "_mark_fleet_dirty", lambda: None)
                    original_reply(*args)
                    assert view.selected_session == "delayed-target"
                    assert screen._target_select is None
                    view._relayout()
                    interleaved = True
                dirty()

            monkeypatch.setattr(screen, "_targets_reply", reply)
            await pilot.press("a")
            await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen), "form")
            choose_shared(app.screen)
            app.screen.fill({"id": "delayed-target", "type": "ssh", "host": "example"})
            app.screen.query_one("#target-save", Button).press()
            await wait_for_target_workers(app, pilot, "saved row")
            await wait_until(pilot, lambda: interleaved and screen.targets.row("delayed-target") is not None,
                             "delayed reply")
            screen._sync_fleet_widgets()
            assert view.selected_session == "delayed-target"
    asyncio.run(check())


async def back_on(app, pilot, wait_until, screen, form, step: str) -> None:
    """The save finished: the form closed onto `screen`, or it shows why it did not."""
    await wait_for_target_workers(app, pilot, step)
    await wait_until(pilot, lambda: app.screen is screen or bool(str(form.query_one("#target-error", Static).content)),
                     step, timeout_s=TARGET_FORM_WAIT_S)
    assert app.screen is screen, str(form.query_one("#target-error", Static).content)


def test_an_own_create_sends_the_share_list_with_the_caller_and_no_id(serve, wait_until):
    """A login holding only `target.private` creates an own target: the request carries `share` with the caller
    first and never an `id` (target-write § Share list and generated IDs), and the record names its owner."""
    async def check():
        server, url = serve(TargetRights({_serve.USER: ("target.private",)}))
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, _view = await open_targets(app, pilot, wait_until)
            await pilot.press("a")
            await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen), "new form", timeout_s=TARGET_FORM_WAIT_S)
            form = app.screen
            assert not form.query("#target-kind"), "one right held: the kind is fixed, not a choice"
            assert form.own
            assert not form.query_one("#target-id-box").display, "an own create has no Id"
            assert _serve.USER in str(form.query_one("#target-share-you", Static).content)
            form.query_one("#target-host", Input).value = "own.example"
            form.query_one("#target-share", Input).value = _serve.PEER
            form.query_one("#target-save", Button).press()
            await back_on(app, pilot, wait_until, screen, form, "own create")
            body = last_body(server, "POST", "/targets")
            assert "id" not in body, body
            assert body["share"] == [_serve.USER, _serve.PEER], body
            (record,) = [r for r in server.targets.values() if r.get("host") == "own.example"]
            assert record["owner"] == _serve.USER and record["id"].startswith("g-"), record
    asyncio.run(check())


def test_keys_follow_the_target_rights_and_the_owner(serve, wait_until):
    """`target.private` alone offers Add, and Edit and Delete on the caller's own row; not on a row another login
    owns, and not on a shared row, which needs `target.edit`."""
    async def check():
        server, url = serve(TargetRights({_serve.USER: ("target.private",),
                                          _serve.PEER: ("target.edit", "target.private")}))
        mine = seed_target(url, _serve.USER, {"type": "ssh", "host": "mine.example", "share": [_serve.USER]})["id"]
        theirs = seed_target(url, _serve.PEER, {"type": "ssh", "host": "theirs.example",
                                                "share": [_serve.PEER, _serve.USER]})["id"]
        shared = seed_target(url, _serve.PEER, {"id": "shared-row", "type": "ssh", "host": "shared.example"})["id"]
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, view = await open_targets(app, pilot, wait_until)
            await select_target(view, pilot, wait_until, mine)
            actions = hint_actions(screen)
            assert actions["a"] and actions["e"] and actions["D"], actions
            await pilot.press("e")
            await wait_for_target_workers(app, pilot, "own row's editor")
            await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen), "own row's editor",
                             timeout_s=TARGET_FORM_WAIT_S)
            await pilot.press("escape")
            await wait_until(pilot, lambda: app.screen is screen, "editor closed", timeout_s=TARGET_FORM_WAIT_S)
            await pilot.press("D")
            await wait_until(pilot, lambda: isinstance(app.screen, ConfirmTargetDeleteScreen), "own row's delete",
                             timeout_s=TARGET_FORM_WAIT_S)
            await pilot.press("escape")
            await wait_until(pilot, lambda: app.screen is screen, "delete kept", timeout_s=TARGET_FORM_WAIT_S)
            for other in (theirs, shared):
                await select_target(view, pilot, wait_until, other)
                actions = hint_actions(screen)
                assert actions["a"] and actions["e"] is None and actions["D"] is None, (other, actions)
                before = list(server.requests)
                for key in ("e", "D"):
                    await pilot.press(key)
                    await pilot.pause()
                    assert app.screen is screen, (other, key, app.screen)
                assert not any(p.endswith("/definition") or m in ("PUT", "DELETE")
                               for m, p, _ in server.requests[len(before):]), other
    asyncio.run(check())


def test_an_edit_read_answered_after_the_login_changed_opens_no_form(serve, wait_until):
    """An edit's reads answered only after the login that started it ended, and another logged in, open no form: the
    next login never sees the previous login's own target (its host, account and share list)."""
    entered, release = threading.Event(), threading.Event()
    held: dict[str, str] = {}

    class Delayed(ServeApp):
        def http(self, method, path, headers, body):
            result = super().http(method, path, headers, body)
            if method == "GET" and path == f"/targets/{held.get('id')}":
                entered.set()
                assert release.wait(10)
            return result

    async def check():
        _server, url = serve(Delayed())
        held["id"] = seed_target(url, _serve.USER, {"type": "ssh", "host": "mine.example",
                                                    "share": [_serve.USER]})["id"]
        app = TsbTuiApp(url)
        try:
            async with app.run_test(size=(120, 40)) as pilot:
                _screen, view = await open_targets(app, pilot, wait_until)
                await select_target(view, pilot, wait_until, held["id"])
                await pilot.press("e")
                await wait_until(pilot, entered.is_set, "the edit's reads answered, the last one held")
                app._to_login()
                await wait_until(pilot, lambda: isinstance(app.screen, LoginScreen), "login lost")
                await wait_until(pilot, lambda: bool(app.screen.query("#username")), "login mounted")
                replacement = await fixture_login(app, pilot, _serve.PEER)
                release.set()
                await wait_for_target_workers(app, pilot, "the old login's reads settled")
                await pilot.pause(0.3)
                assert not any(isinstance(item, TargetFormScreen) for item in app.screen_stack), (
                    "the previous login's target opened under the next login")
                assert app.screen is replacement and app.username == _serve.PEER
        finally:
            release.set()
    asyncio.run(check())


def test_editing_an_own_target_keeps_its_kind_and_its_owner(serve, wait_until):
    """An own target's editor has no kind control, keeps the caller on the share list whatever is typed, and sends
    `share`; a shared target's editor never sends `share`."""
    async def check():
        server, url = serve()
        mine = seed_target(url, _serve.USER, {"type": "ssh", "host": "mine.example",
                                              "share": [_serve.USER, _serve.PEER]})["id"]
        seed_target(url, _serve.USER, {"id": "shared-row", "type": "ssh", "host": "shared.example"})
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, view = await open_targets(app, pilot, wait_until)
            await select_target(view, pilot, wait_until, mine)
            await pilot.press("e")
            await wait_for_target_workers(app, pilot, "own editor")
            await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen), "own editor",
                             timeout_s=TARGET_FORM_WAIT_S)
            form = app.screen
            assert not form.query("#target-kind"), "no move between shared and own"
            assert form.own and form.query_one("#target-id", Input).disabled
            assert _serve.USER in str(form.query_one("#target-share-you", Static).content)
            assert form.query_one("#target-share", Input).value == _serve.PEER
            form.query_one("#target-name", Input).value = "Mine"
            form.query_one("#target-share", Input).value = ""
            form.query_one("#target-save", Button).press()
            await back_on(app, pilot, wait_until, screen, form, "own edit")
            assert last_body(server, "PUT", f"/targets/{mine}")["share"] == [_serve.USER]
            assert server.targets[mine]["owner"] == _serve.USER and server.targets[mine]["name"] == "Mine"
            await select_target(view, pilot, wait_until, "shared-row")
            await pilot.press("e")
            await wait_for_target_workers(app, pilot, "shared editor")
            await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen), "shared editor",
                             timeout_s=TARGET_FORM_WAIT_S)
            form = app.screen
            assert not form.query("#target-kind") and not form.own
            assert not form.query_one("#target-share-box").display
            form.query_one("#target-name", Input).value = "Shared"
            form.query_one("#target-save", Button).press()
            await back_on(app, pilot, wait_until, screen, form, "shared edit")
            assert "share" not in last_body(server, "PUT", "/targets/shared-row")
    asyncio.run(check())


def test_a_named_non_owner_is_not_offered_edit_or_delete_and_sees_why(serve, wait_until):
    """A login named on another's share list, holding `target.private`, sees the row but may not write it: the keys
    are not offered, and the reason names the owner (not the row's source)."""
    async def check():
        server, url = serve(TargetRights({_serve.USER: ("target.edit", "target.private"),
                                          _serve.PEER: ("target.private",)}))
        theirs = seed_target(url, _serve.USER, {"type": "ssh", "host": "owned.example",
                                                "share": [_serve.USER, _serve.PEER]})["id"]
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await fixture_login(app, pilot, _serve.PEER)
            screen.open_fleet_view(TAB_TARGETS)
            await wait_until(pilot, lambda: screen.targets.fetched, "targets", timeout_s=TARGET_FORM_WAIT_S)
            view = screen.fleet_view
            await select_target(view, pilot, wait_until, theirs)
            actions = hint_actions(screen)
            assert actions["a"] and actions["e"] is None and actions["D"] is None, actions
            for key in ("e", "D"):
                await pilot.press(key)
                await pilot.pause()
                assert app.screen is screen, (key, app.screen)
                reason = screen._targets_query_error
                assert _serve.USER in reason and "comes from" not in reason, reason
            assert not any(p.endswith("/definition") or m in ("PUT", "DELETE") for m, p, _ in server.requests)
    asyncio.run(check())


def test_a_shared_create_with_no_id_gets_a_generated_one_and_a_g_id_is_refused(serve, wait_until):
    """Ruling Q4 (c): a shared create's Id is optional (blank: the core generates one); an Id starting `g-` is
    refused in the form and nothing is sent."""
    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, _view = await open_targets(app, pilot, wait_until)
            await pilot.press("a")
            await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen), "form", timeout_s=TARGET_FORM_WAIT_S)
            form = app.screen
            assert form.own and not form.query_one("#target-id-box").display, "Own is preselected"
            # The kind is the form's first control: Shared is one choice away, by keys.
            assert form.query_one("#target-kind").has_focus
            await pilot.press("down", "enter")
            await wait_until(pilot, lambda: not form.own, "Shared chosen")
            assert form.query_one("#target-id-box").display and not form.query_one("#target-share-box").display
            form.query_one("#target-host", Input).value = "generated.example"
            form.query_one("#target-save", Button).press()
            await back_on(app, pilot, wait_until, screen, form, "shared create, no id")
            body = last_body(server, "POST", "/targets")
            assert "id" not in body and "share" not in body, body
            (record,) = [r for r in server.targets.values() if r.get("host") == "generated.example"]
            assert record["id"].startswith("g-") and record["discovered_by"] == "tsb", record
            await pilot.press("a")
            await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen), "form", timeout_s=TARGET_FORM_WAIT_S)
            form = app.screen
            choose_shared(form)
            form.query_one("#target-id", Input).value = "g-mine"
            form.query_one("#target-host", Input).value = "mine.example"
            posts = [r for r in server.requests if r[:2] == ("POST", "/targets")]
            form.query_one("#target-save", Button).press()
            await wait_until(pilot, lambda: bool(str(form.query_one("#target-error", Static).content)), "the refusal",
                             timeout_s=TARGET_FORM_WAIT_S)
            assert app.screen is form and form.query_one("#target-id", Input).value == "g-mine"
            assert [r for r in server.requests if r[:2] == ("POST", "/targets")] == posts
    asyncio.run(check())


@pytest.mark.parametrize("own,status,code,message", [
    (False, 403, "forbidden", "same origin is required"),
    (False, 422, "invalid_request", "invalid target id"),
    (True, 422, "invalid_request", "the owner must be included in the share list"),
])
def test_the_compatibility_refusals_keep_the_form(serve, wait_until, own, status, code, message):
    """The core's refusal of a create (a 403 before shape, a 422 an Id or a share list earns) is shown with every
    field kept, own or shared."""
    class Refusing(ServeApp):
        def _write_target(self, user, method, tid, body, query):
            if method == "POST":
                return self._err(status, code, message)
            return super()._write_target(user, method, tid, body, query)

    async def check():
        _, url = serve(Refusing())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await open_targets(app, pilot, wait_until)
            await pilot.press("a")
            await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen), "form", timeout_s=TARGET_FORM_WAIT_S)
            form = app.screen
            if not own:
                choose_shared(form)
                form.query_one("#target-id", Input).value = "plain-id"
            else:
                form.query_one("#target-share", Input).value = _serve.PEER
            form.query_one("#target-host", Input).value = "kept.example"
            form.query_one("#target-name", Input).value = "Kept"
            form.query_one("#target-tags", Input).value = "a, b"
            await pilot.pause()
            before = form.definition()
            assert ("share" in before) == own, before
            form.query_one("#target-save", Button).press()
            await wait_until(pilot, lambda: bool(str(form.query_one("#target-error", Static).content)), "the refusal",
                             timeout_s=TARGET_FORM_WAIT_S)
            assert app.screen is form
            assert str(form.query_one("#target-error", Static).content) == message
            assert form.definition() == before
    asyncio.run(check())


async def details_body(screen, pilot, wait_until) -> str:
    """The open details dialog's text, read once the dialog has registered (its body is composed by then)."""
    await wait_until(pilot, lambda: any(isinstance(d, TargetDetailsScreen) for d in screen.dialogs), "the details")
    details = next(d for d in screen.dialogs if isinstance(d, TargetDetailsScreen))
    return str(details.query_one("#detail-body", Static).content)


def test_the_details_show_owner_and_share_of_an_own_target_only(serve, wait_until):
    """`i` on an own target lists its `owner` and `share`; on a shared target neither line appears."""
    async def check():
        _, url = serve()
        mine = seed_target(url, _serve.USER, {"type": "ssh", "host": "mine.example",
                                              "share": [_serve.USER, _serve.PEER]})["id"]
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await fixture_login(app, pilot)
            await wait_until(pilot, lambda: screen.targets.record(mine) is not None, "the own target",
                             timeout_s=TARGET_FORM_WAIT_S)
            screen._open_target_details(mine)
            body = await details_body(screen, pilot, wait_until)
            assert f"owner: {_serve.USER}" in body, body
            assert f"share: {', '.join(sorted([_serve.USER, _serve.PEER]))}" in body, body
            await pilot.press("escape")
            await wait_until(pilot, lambda: not any(isinstance(d, TargetDetailsScreen) for d in screen.dialogs),
                             "details closed")
            screen._open_target_details("normal")
            body = await details_body(screen, pilot, wait_until)
            assert "id: normal" in body and "owner:" not in body and "share:" not in body, body
    asyncio.run(check())


def test_an_own_row_carries_the_own_marker_on_the_targets_tab_at_80_columns(serve, wait_until):
    """Ruling Q5 (c), placed 2026-12-10: an own target's row on the Targets tab starts its name with `own · `, so the
    mark survives the name's truncation and shows at 80x24; a shared row has no mark, and the free-text filter still
    matches names only, not the mark."""
    async def check():
        _, url = serve()
        seed_target(url, _serve.USER, {"type": "ssh", "host": "mine.example", "name": "mine",
                                       "share": [_serve.USER]})
        app = TsbTuiApp(url)
        async with app.run_test(size=(80, 24)) as pilot:
            _screen, view = await open_targets(app, pilot, wait_until)
            await wait_until(pilot, lambda: "own · mine" in view.text, "the own row's mark",
                             timeout_s=TARGET_FORM_WAIT_S)
            assert not any("own · " in line for line in view.text.splitlines() if "normal" in line), view.text
            view.filter_text = "own"
            view._relayout()
            await pilot.pause()
            assert not any(row[1].startswith("g-") for row in view.layout.rows), view.layout.rows
    asyncio.run(check())


@pytest.mark.parametrize("size", [(80, 24), (160, 45)])
def test_the_own_create_form_scrolls_and_squeezes_no_field(serve, wait_until, size):
    """Ruling Q6 (a): past the window's height the panel scrolls; no field is squeezed away. Moving the focus to each
    field brings it into view inside the window, where it is the widget shown at its own place (a field whose box
    has no rows is still sized, but drawn over by the next one)."""
    async def check():
        _, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=size) as pilot:
            await open_targets(app, pilot, wait_until)
            await pilot.press("a")
            await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen), "the form",
                             timeout_s=TARGET_FORM_WAIT_S)
            form = app.screen
            await pilot.pause()
            assert form.own, "both rights: Own preselected"
            for name in ("target-name", "target-group", "target-tags", "target-host", "target-port", "target-user",
                         "target-share", "target-save"):
                widget = form.query_one(f"#{name}")
                widget.focus()
                await pilot.pause()
                region = widget.region
                assert region.height >= 1 and region.y >= 0 and region.bottom <= size[1], (name, region)
                shown, _ = form.get_widget_at(region.x + 1, region.y)
                assert shown is widget, (name, region, shown)
    asyncio.run(check())


# -- vendor and prompt pattern (target-write step 3 and § Vendor prompt catalogue; Storage §3.6) --

# An invented catalogue: a choice the TUI offers that is not here came from somewhere other than the core.
ONE_VENDOR = {"fixture-vendor": "fx[>#]"}


def serve_one_vendor(monkeypatch) -> None:
    """The fixture server's release catalogue replaced by `ONE_VENDOR`: its list, its single reads and the effective
    pattern it serves all answer from it."""
    monkeypatch.setattr(_serve, "VENDOR_PROMPT_TEMPLATES", dict(ONE_VENDOR))


def vendor_choices(form: TargetFormScreen) -> list[tuple[str, str]]:
    return [(str(label), value) for label, value in form.query_one("#target-vendor", Select)._options]


def effective_text(form: TargetFormScreen) -> str:
    return str(form.query_one("#target-prompt-effective", Static).content)


def prompt_state(form: TargetFormScreen) -> str | None:
    """The pressed one of follow, own and none, by the button's id."""
    pressed = [button.id.removeprefix("target-prompt-") for button in form.query("#target-prompt RadioButton")
               if button.value and button.display]
    return pressed[0] if pressed else None


def follow_offered(form: TargetFormScreen) -> bool:
    return any(button.display for button in form.query("#target-prompt-follow"))


async def vendor_ready(form: TargetFormScreen, pilot, wait_until) -> Select:
    """The catalogue was read: the vendor control is enabled."""
    vendor = form.query_one("#target-vendor", Select)
    await wait_until(pilot, lambda: not vendor.disabled, "the vendor choices", timeout_s=TARGET_FORM_WAIT_S)
    return vendor


async def open_new_form(app, pilot, wait_until) -> TargetFormScreen:
    await pilot.press("a")
    await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen), "new form", timeout_s=TARGET_FORM_WAIT_S)
    return app.screen


async def open_editor(app, pilot, wait_until, view, target_id: str) -> TargetFormScreen:
    await select_target(view, pilot, wait_until, target_id)
    await pilot.press("e")
    await wait_for_target_workers(app, pilot, f"{target_id}'s editor")
    await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen), f"{target_id}'s editor",
                     timeout_s=TARGET_FORM_WAIT_S)
    return app.screen


async def press_save(app, pilot, wait_until, screen, form, step: str) -> None:
    form.query_one("#target-save", Button).press()
    await back_on(app, pilot, wait_until, screen, form, step)


def seed_shared(url: str, target_id: str, **fields) -> dict:
    return seed_target(url, _serve.USER, {"id": target_id, "type": "ssh", "host": f"{target_id}.example", **fields})


def test_the_vendor_choices_are_the_cores_catalogue(serve, wait_until, monkeypatch):
    """Requirement 1: the vendor control offers exactly the catalogue the core serves, and no vendor. The server's
    catalogue is one invented vendor, so a vendor the TUI listed itself, or one of the release's ten, would show here."""
    serve_one_vendor(monkeypatch)

    async def check():
        _, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await open_targets(app, pilot, wait_until)
            form = await open_new_form(app, pilot, wait_until)
            vendor = await vendor_ready(form, pilot, wait_until)
            assert vendor_choices(form) == [("No vendor", target_form.NO_VENDOR), ("fixture-vendor", "fixture-vendor")]
            assert vendor.value == target_form.NO_VENDOR
    asyncio.run(check())


def test_the_catalogue_is_read_once_per_login(serve, wait_until, monkeypatch):
    """The catalogue is read once per login and kept; a new login reads it again."""
    serve_one_vendor(monkeypatch)

    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, _view = await open_targets(app, pilot, wait_until)
            for _ in range(2):
                form = await open_new_form(app, pilot, wait_until)
                await vendor_ready(form, pilot, wait_until)
                await pilot.press("escape")
                await wait_until(pilot, lambda: app.screen is screen, "form closed", timeout_s=TARGET_FORM_WAIT_S)
            reads = [p for m, p, _ in server.requests if (m, p) == ("GET", "/vendor-prompt-templates")]
            assert len(reads) == 1, reads
            app._to_login()  # the login ends, as after a 401 or a sign-out
            await wait_until(pilot, lambda: bool(app.screen.query("#username")), "login mounted")
            screen = await fixture_login(app, pilot)
            screen.open_fleet_view(TAB_TARGETS)
            await wait_until(pilot, lambda: screen.targets.fetched, "targets", timeout_s=TARGET_FORM_WAIT_S)
            form = await open_new_form(app, pilot, wait_until)
            await vendor_ready(form, pilot, wait_until)
            reads = [p for m, p, _ in server.requests if (m, p) == ("GET", "/vendor-prompt-templates")]
            assert len(reads) == 2, reads
    asyncio.run(check())


def test_an_unreadable_catalogue_disables_the_vendor_and_the_rest_saves(serve, wait_until, monkeypatch):
    """The catalogue read fails; the vendor control is disabled with the reason, and the form saves
    the rest without sending `vendor`."""
    serve_one_vendor(monkeypatch)

    class NoCatalogue(ServeApp):
        def http(self, method, path, headers, body):
            if path.startswith("/vendor-prompt-templates"):
                return 503, [], {"error": {"code": "inventory_unavailable", "message": "catalogue down"}}
            return super().http(method, path, headers, body)

    async def check():
        server, url = serve(NoCatalogue())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, _view = await open_targets(app, pilot, wait_until)
            form = await open_new_form(app, pilot, wait_until)
            note = form.query_one("#target-vendor-note", Static)
            await wait_until(pilot, lambda: "catalogue down" in str(note.content), "the reason",
                             timeout_s=TARGET_FORM_WAIT_S)
            assert form.query_one("#target-vendor", Select).disabled
            choose_shared(form)
            form.query_one("#target-id", Input).value = "no-catalogue"
            form.query_one("#target-host", Input).value = "no-catalogue.example"
            await press_save(app, pilot, wait_until, screen, form, "save without a catalogue")
            body = last_body(server, "POST", "/targets")
            assert "vendor" not in body and "prompt_pattern" not in body, body
    asyncio.run(check())


def test_an_unreadable_catalogue_says_a_create_saves_without_a_vendor_and_an_edit_keeps_its_own(
        serve, wait_until, monkeypatch):
    """With the catalogue unreadable the form omits `vendor`: a create saves without one, and a replace keeps the
    stored one (target-write step 3). The note says which: an edit's never says its vendor is lost."""
    serve_one_vendor(monkeypatch)

    class NoCatalogue(ServeApp):
        def http(self, method, path, headers, body):
            if path.startswith("/vendor-prompt-templates"):
                return 503, [], {"error": {"code": "inventory_unavailable", "message": "catalogue down"}}
            return super().http(method, path, headers, body)

    async def check():
        server, url = serve(NoCatalogue())
        seed_target(url, _serve.USER, {"id": "vendored", "type": "ssh", "host": "vendored.example",
                                       "vendor": "fixture-vendor"})
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, view = await open_targets(app, pilot, wait_until)
            form = await open_new_form(app, pilot, wait_until)
            note = form.query_one("#target-vendor-note", Static)
            await wait_until(pilot, lambda: "catalogue down" in str(note.content), "the create's reason",
                             timeout_s=TARGET_FORM_WAIT_S)
            assert str(note.content) == "Vendors unavailable: catalogue down. The target saves without a vendor."
            form.dismiss(None)
            await wait_until(pilot, lambda: app.screen is screen, "the create closed", timeout_s=TARGET_FORM_WAIT_S)

            form = await open_editor(app, pilot, wait_until, view, "vendored")
            note = form.query_one("#target-vendor-note", Static)
            await wait_until(pilot, lambda: "catalogue down" in str(note.content), "the edit's reason",
                             timeout_s=TARGET_FORM_WAIT_S)
            assert str(note.content) == "Vendors unavailable: catalogue down. The target's vendor stays as it is."
            form.query_one("#target-name", Input).value = "Kept"
            await press_save(app, pilot, wait_until, screen, form, "edit without a catalogue")
            assert "vendor" not in last_body(server, "PUT", "/targets/vendored")
            assert server.targets["vendored"].get("vendor") == "fixture-vendor"
    asyncio.run(check())


def test_the_guide_says_an_unreadable_catalogue_keeps_an_edited_targets_vendor():
    """The person's guide says what the note says: a new target saves without a vendor, an edited one keeps its."""
    guide = " ".join((Path(__file__).resolve().parents[1] / "docs/using-tsb-tui.md").read_text().split())
    assert ("if TSB cannot give it, the form says why: a new target saves without a vendor, and an edited one keeps "
            "the vendor it has.") in guide


@pytest.mark.parametrize("read", ["catalogue", "template"])
def test_a_vendor_read_answered_401_sends_the_person_to_login(serve, wait_until, monkeypatch, read):
    """A 401 on the catalogue or a template read is the login ending, not the vendors being unavailable: it goes
    where every 401 goes, back to Login, rather than leaving a form that says the vendors cannot be read."""
    serve_one_vendor(monkeypatch)
    path = "/vendor-prompt-templates" if read == "catalogue" else "/vendor-prompt-templates/fixture-vendor"

    class LoginEnded(ServeApp):
        def http(self, method, path_, headers, body):
            if method == "GET" and path_ == path:
                return 401, [], {"error": {"code": "unauthenticated", "message": "log in first"}}
            return super().http(method, path_, headers, body)

    async def check():
        _server, url = serve(LoginEnded())
        seed_target(url, _serve.USER, {"id": "vendored", "type": "ssh", "host": "vendored.example",
                                       "vendor": "fixture-vendor"})
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            _screen, view = await open_targets(app, pilot, wait_until)
            await select_target(view, pilot, wait_until, "vendored")
            await pilot.press("e")
            await wait_until(pilot, lambda: isinstance(app.screen, LoginScreen), f"Login after the {read} read's 401",
                             timeout_s=TARGET_FORM_WAIT_S)
            assert not any(isinstance(item, TargetFormScreen) for item in app.screen_stack)
    asyncio.run(check())


def test_a_save_answered_401_sends_the_person_to_login(serve, wait_until):
    """A 401 on Save means the login ended: the person goes back to Login, the form with it, as every 401 does, and no
    line is written on the form."""
    class LoginEnded(ServeApp):
        def _write_target(self, user, method, tid, body, query):
            if method == "POST":
                return self._err(401, "unauthenticated", "log in first")
            return super()._write_target(user, method, tid, body, query)

    async def check():
        _, url = serve(LoginEnded())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await open_targets(app, pilot, wait_until)
            form = await open_new_form(app, pilot, wait_until)
            form.fill({"host": "ended.example", "type": "ssh"})
            line = form.query_one("#target-error", Static)
            form.query_one("#target-save", Button).press()
            await wait_until(pilot, lambda: isinstance(app.screen, LoginScreen), "Login after the save's 401",
                             timeout_s=TARGET_FORM_WAIT_S)
            assert not any(isinstance(item, TargetFormScreen) for item in app.screen_stack)
            assert not str(line.content), line.content
    asyncio.run(check())


def test_a_save_answered_401_after_the_login_changed_changes_nothing(serve, wait_until, monkeypatch):
    """Drive awaits a save outside the form, so a login change does not cancel it. A 401 answered for the login that
    already ended is stale: the next login stays where it is, and no line is written on the form it took away."""
    entered, release = threading.Event(), threading.Event()
    create = Client.create_target

    def held(client, *args, **kwargs):  # the save is sent once the next login holds the app
        entered.set()
        release.wait(10)
        return create(client, *args, **kwargs)

    monkeypatch.setattr(Client, "create_target", held)

    class LoginEnded(ServeApp):
        def _write_target(self, user, method, tid, body, query):
            if method == "POST":
                return self._err(401, "unauthenticated", "log in first")
            return super()._write_target(user, method, tid, body, query)

    async def check():
        _, url = serve(LoginEnded())
        app = TsbTuiApp(url)
        try:
            async with app.run_test(size=(120, 40)) as pilot:
                await open_targets(app, pilot, wait_until)
                form = await open_new_form(app, pilot, wait_until)
                form.fill({"host": "ended.example", "type": "ssh"})
                line = form.query_one("#target-error", Static)
                save = asyncio.ensure_future(form.save())  # awaited as drive awaits it
                await wait_until(pilot, entered.is_set, "the save sent", timeout_s=TARGET_FORM_WAIT_S)
                app._to_login()
                await wait_until(pilot, lambda: isinstance(app.screen, LoginScreen) and bool(app.screen.query(
                    "#username")), "the login screen", timeout_s=TARGET_FORM_WAIT_S)
                await fixture_login(app, pilot, user=_serve.PEER)
                assert app.username == _serve.PEER
                release.set()
                with pytest.raises(ApiError) as caught:
                    await save
                assert caught.value.status == 401
                await pilot.pause()
                assert not isinstance(app.screen, LoginScreen), "a stale 401 ended the next login"
                assert app.username == _serve.PEER
                assert not str(line.content), line.content
        finally:
            release.set()
    asyncio.run(check())


def test_a_save_refused_otherwise_keeps_the_form_and_shows_the_refusal(serve, wait_until):
    """Only a 401 goes back to Login. Any other refusal is the save's own: the core's message on the form's line, and
    the form left open, under the same login, for the person to correct."""
    class Refused(ServeApp):
        def _write_target(self, user, method, tid, body, query):
            if method == "POST":
                return self._err(403, "forbidden", "target write permission is required")
            return super()._write_target(user, method, tid, body, query)

    async def check():
        _, url = serve(Refused())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await open_targets(app, pilot, wait_until)
            form = await open_new_form(app, pilot, wait_until)
            form.fill({"host": "refused.example", "type": "ssh"})
            line = form.query_one("#target-error", Static)
            form.query_one("#target-save", Button).press()
            await wait_until(pilot, lambda: bool(str(line.content)), "the refusal", timeout_s=TARGET_FORM_WAIT_S)
            assert str(line.content) == "target write permission is required"
            assert app.screen is form, app.screen
            assert app.username == _serve.USER
    asyncio.run(check())


def test_a_failed_catalogue_read_is_tried_again_at_the_next_form_open(serve, wait_until, monkeypatch):
    """Only a catalogue that was read is kept for the login: a failed read disables the vendor control with its reason
    for that form, and the next form open reads again, so a passing failure does not leave vendors off for the login.
    The read that succeeds is kept: a third open reads nothing."""
    serve_one_vendor(monkeypatch)

    class FlakyCatalogue(ServeApp):
        reads = 0

        def http(self, method, path, headers, body):
            if (method, path) == ("GET", "/vendor-prompt-templates"):
                self.reads += 1
                if self.reads == 1:
                    return 503, [], {"error": {"code": "inventory_unavailable", "message": "catalogue down"}}
            return super().http(method, path, headers, body)

    async def check():
        server, url = serve(FlakyCatalogue())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, _view = await open_targets(app, pilot, wait_until)

            async def closed(form):
                form.action_cancel()
                await wait_until(pilot, lambda: app.screen is screen, "the form to close", timeout_s=TARGET_FORM_WAIT_S)

            form = await open_new_form(app, pilot, wait_until)
            note = form.query_one("#target-vendor-note", Static)
            await wait_until(pilot, lambda: "catalogue down" in str(note.content), "the reason",
                             timeout_s=TARGET_FORM_WAIT_S)
            assert form.query_one("#target-vendor", Select).disabled
            await closed(form)
            form = await open_new_form(app, pilot, wait_until)
            await vendor_ready(form, pilot, wait_until)
            assert "fixture-vendor" in [value for _label, value in vendor_choices(form)]
            assert "catalogue down" not in str(form.query_one("#target-vendor-note", Static).content)
            assert server.reads == 2
            await closed(form)
            form = await open_new_form(app, pilot, wait_until)
            await vendor_ready(form, pilot, wait_until)
            assert server.reads == 2, "a catalogue that was read was read again in the same login"
    asyncio.run(check())


def test_a_create_follows_the_picked_vendors_template_and_sends_no_pattern(serve, wait_until, monkeypatch):
    """Requirements 2, 4 and 5: picking a vendor shows its template, read from the core, as the effective pattern; a
    create that follows it sends the vendor and no `prompt_pattern`, so the stored target follows."""
    serve_one_vendor(monkeypatch)

    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, _view = await open_targets(app, pilot, wait_until)
            form = await open_new_form(app, pilot, wait_until)
            vendor = await vendor_ready(form, pilot, wait_until)
            assert prompt_state(form) == "follow"
            choose_shared(form)
            form.query_one("#target-id", Input).value = "follower"
            form.query_one("#target-host", Input).value = "follower.example"
            vendor.value = "fixture-vendor"
            await wait_until(pilot, lambda: ONE_VENDOR["fixture-vendor"] in effective_text(form), "the template",
                             timeout_s=TARGET_FORM_WAIT_S)
            assert ("GET", "/vendor-prompt-templates/fixture-vendor") in [(m, p) for m, p, _ in server.requests]
            await press_save(app, pilot, wait_until, screen, form, "following create")
            body = last_body(server, "POST", "/targets")
            assert body["vendor"] == "fixture-vendor" and "prompt_pattern" not in body, body
            assert "effective_prompt_pattern" not in body, body
            assert server.target_definitions["follower"]["vendor"] == "fixture-vendor"
            assert "prompt_pattern" not in server.target_definitions["follower"]
    asyncio.run(check())


@pytest.mark.parametrize("state,expected", [("own", "fx-own#"), ("none", "")])
def test_a_create_with_an_own_pattern_or_no_detection_sends_it(serve, wait_until, monkeypatch, state, expected):
    """Requirements 3 and 5: an own pattern is sent as typed, and No detection as a present, empty pattern."""
    serve_one_vendor(monkeypatch)

    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, _view = await open_targets(app, pilot, wait_until)
            form = await open_new_form(app, pilot, wait_until)
            await vendor_ready(form, pilot, wait_until)
            choose_shared(form)
            form.query_one("#target-id", Input).value = f"pattern-{state}"
            form.query_one("#target-host", Input).value = "pattern.example"
            form.set_prompt_state(state)
            if state == "own":
                form.query_one("#target-prompt-pattern", Input).value = expected
            await press_save(app, pilot, wait_until, screen, form, f"{state} create")
            body = last_body(server, "POST", "/targets")
            assert body["prompt_pattern"] == expected and "vendor" not in body, body
    asyncio.run(check())


def test_the_effective_pattern_is_shown_apart_and_never_sent(serve, wait_until, monkeypatch):
    """Requirement 4: editing a target that follows its vendor shows the record's effective pattern read-only; a save
    sends neither `effective_prompt_pattern` nor `prompt_pattern`."""
    serve_one_vendor(monkeypatch)

    async def check():
        server, url = serve()
        seed_shared(url, "follows", vendor="fixture-vendor")
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, view = await open_targets(app, pilot, wait_until)
            form = await open_editor(app, pilot, wait_until, view, "follows")
            await vendor_ready(form, pilot, wait_until)
            assert ("GET", "/targets/follows") in [(m, p) for m, p, _ in server.requests]
            assert prompt_state(form) == "follow"
            assert ONE_VENDOR["fixture-vendor"] in effective_text(form)
            assert not form.query_one("#target-prompt-pattern", Input).display
            await press_save(app, pilot, wait_until, screen, form, "unchanged save")
            body = last_body(server, "PUT", "/targets/follows")
            assert "prompt_pattern" not in body and "effective_prompt_pattern" not in body, body
            assert "vendor" not in body, "an unchanged vendor is omitted"
    asyncio.run(check())


OWN_BETWEEN = "between[$]"


def owned_between_the_reads(monkeypatch, url: str, target_id: str) -> None:
    """Another client gives `target_id` an own pattern after the editor's definition read and before its record
    read, once: the record then answers that own pattern as its effective one, beside a definition that follows."""
    read = Client.get_target_definition
    left = [True]

    def read_then_owned(client, tid, *args, **kwargs):
        definition = read(client, tid, *args, **kwargs)
        if tid == target_id and left:
            left.clear()
            other = Client(url)
            other.login(_serve.USER, _serve.PASSWORD)
            other.replace_target(tid, {**definition, "prompt_pattern": OWN_BETWEEN})
        return definition

    monkeypatch.setattr(Client, "get_target_definition", read_then_owned)


def test_an_own_pattern_set_between_the_edits_reads_is_not_shown_as_the_template(serve, wait_until, monkeypatch):
    """The editor reads the definition, then the record for its effective pattern. An own pattern another client sets
    between the two is the record's effective pattern but not the definition's state: the form, which follows the
    vendor as the definition does, shows the vendor's template, and Own starts from the template."""
    serve_one_vendor(monkeypatch)

    async def check():
        server, url = serve()
        seed_shared(url, "follows", vendor="fixture-vendor")
        owned_between_the_reads(monkeypatch, url, "follows")
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            _screen, view = await open_targets(app, pilot, wait_until)
            form = await open_editor(app, pilot, wait_until, view, "follows")
            await vendor_ready(form, pilot, wait_until)
            assert server.target_definitions["follows"].get("prompt_pattern") == OWN_BETWEEN, "no write between"
            assert prompt_state(form) == "follow"
            await wait_until(pilot, lambda: ONE_VENDOR["fixture-vendor"] in effective_text(form),
                             "the vendor's template on the effective line", timeout_s=TARGET_FORM_WAIT_S)
            assert OWN_BETWEEN not in effective_text(form), effective_text(form)
            form.set_prompt_state("own")
            await pilot.pause()
            assert form.query_one("#target-prompt-pattern", Input).value == ONE_VENDOR["fixture-vendor"]
    asyncio.run(check())


def test_no_detection_sends_an_empty_pattern_and_following_is_never_offered_again(serve, wait_until, monkeypatch):
    """Requirement 3: clearing a following target's pattern (No detection) sends `""`, never `null`; the target is
    detached for good, so its editor offers no way back to following."""
    serve_one_vendor(monkeypatch)

    async def check():
        server, url = serve()
        seed_shared(url, "clears", vendor="fixture-vendor")
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, view = await open_targets(app, pilot, wait_until)
            form = await open_editor(app, pilot, wait_until, view, "clears")
            await vendor_ready(form, pilot, wait_until)
            assert follow_offered(form)
            form.set_prompt_state("none")
            await press_save(app, pilot, wait_until, screen, form, "no detection")
            body = last_body(server, "PUT", "/targets/clears")
            assert "prompt_pattern" in body and body["prompt_pattern"] == "", body
            assert server.target_definitions["clears"]["prompt_pattern"] == ""
            form = await open_editor(app, pilot, wait_until, view, "clears")
            await vendor_ready(form, pilot, wait_until)
            assert prompt_state(form) == "none"
            assert not follow_offered(form), "a detached target offered following again"
    asyncio.run(check())


async def press_save_kept(app, pilot, wait_until, form, step: str) -> str:
    """Save pressed and refused before anything was sent: the form stays, with the reason on its error line."""
    form.query_one("#target-save", Button).press()
    await wait_for_target_workers(app, pilot, step)
    assert app.screen is form, f"{step}: the form closed"
    return str(form.query_one("#target-error", Static).content)


def new_shared(form: TargetFormScreen, target_id: str) -> None:
    choose_shared(form)
    form.query_one("#target-id", Input).value = target_id
    form.query_one("#target-host", Input).value = f"{target_id}.example"


def test_a_pattern_the_tui_cannot_build_is_sent_only_after_save_anyway(serve, wait_until, monkeypatch):
    """The form compiles an own pattern with the TUI's compiler. One it refuses is not sent: the compiler's error is on
    the error line and Save becomes Save anyway; the second press sends it as typed. Editing the pattern asks again."""
    serve_one_vendor(monkeypatch)
    with pytest.raises(ParseError) as refusal:
        compile_pattern("(")

    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, _view = await open_targets(app, pilot, wait_until)
            form = await open_new_form(app, pilot, wait_until)
            await vendor_ready(form, pilot, wait_until)
            new_shared(form, "unbuildable")
            form.set_prompt_state("own")
            pattern = form.query_one("#target-prompt-pattern", Input)
            pattern.value = "("
            save = form.query_one("#target-save", Button)
            error = await press_save_kept(app, pilot, wait_until, form, "the first save")
            assert str(refusal.value) in error, error
            assert str(save.label) == "Save anyway"
            assert not posted(server, "POST", "/targets")
            pattern.value = "(("
            await pilot.pause()
            assert str(save.label) == "Save target", "an edited pattern kept the earlier confirmation"
            await press_save_kept(app, pilot, wait_until, form, "the edited pattern's save")
            assert str(save.label) == "Save anyway" and not posted(server, "POST", "/targets")
            await press_save(app, pilot, wait_until, screen, form, "save anyway")
            assert last_body(server, "POST", "/targets")["prompt_pattern"] == "(("
    asyncio.run(check())


def test_an_own_pattern_left_empty_is_refused_and_only_no_detection_sends_an_empty_one(serve, wait_until, monkeypatch):
    """An own pattern with no text is refused before sending; `""` is sent only by No detection."""
    serve_one_vendor(monkeypatch)

    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, _view = await open_targets(app, pilot, wait_until)
            form = await open_new_form(app, pilot, wait_until)
            await vendor_ready(form, pilot, wait_until)
            new_shared(form, "empty-own")
            form.set_prompt_state("own")
            form.query_one("#target-prompt-pattern", Input).value = ""
            error = await press_save_kept(app, pilot, wait_until, form, "an empty own pattern")
            assert error == "Type a pattern, or choose No detection.", error
            assert not posted(server, "POST", "/targets")
            form.set_prompt_state("none")
            await press_save(app, pilot, wait_until, screen, form, "no detection")
            assert last_body(server, "POST", "/targets")["prompt_pattern"] == ""
    asyncio.run(check())


def test_following_then_own_starts_from_the_templates_text(serve, wait_until, monkeypatch):
    """Choosing Own pattern while the form follows a vendor's template fills the text with that template, on an edit
    (the record's effective pattern) and on a create (the picked vendor's template)."""
    serve_one_vendor(monkeypatch)
    template = ONE_VENDOR["fixture-vendor"]

    async def check():
        _, url = serve()
        seed_shared(url, "follows", vendor="fixture-vendor")
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            _screen, view = await open_targets(app, pilot, wait_until)
            form = await open_editor(app, pilot, wait_until, view, "follows")
            await vendor_ready(form, pilot, wait_until)
            form.set_prompt_state("own")
            assert form.query_one("#target-prompt-pattern", Input).value == template
            form.action_cancel()
            await wait_until(pilot, lambda: not isinstance(app.screen, TargetFormScreen), "the editor to close",
                             timeout_s=TARGET_FORM_WAIT_S)
            form = await open_new_form(app, pilot, wait_until)
            vendor = await vendor_ready(form, pilot, wait_until)
            vendor.value = "fixture-vendor"
            await wait_until(pilot, lambda: template in effective_text(form), "the picked vendor's template",
                             timeout_s=TARGET_FORM_WAIT_S)
            form.set_prompt_state("own")
            assert form.query_one("#target-prompt-pattern", Input).value == template
    asyncio.run(check())


@pytest.mark.parametrize("typed", [[], ["my#"], ["x", ""]], ids=["nothing-typed", "typed", "typed-then-erased"])
def test_own_chosen_while_the_template_is_read_takes_it_when_it_arrives(serve, wait_until, monkeypatch, typed):
    """Own pattern chosen while the picked vendor's template is still being read: when the template arrives it fills
    the field if the person has typed nothing into it; anything typed meanwhile, even typed and erased, is left."""
    serve_one_vendor(monkeypatch)
    template = ONE_VENDOR["fixture-vendor"]
    entered, release = threading.Event(), threading.Event()
    original = Client.get_vendor_prompt_template

    def delayed(self, vendor):
        entered.set()
        release.wait(10)
        return original(self, vendor)

    monkeypatch.setattr(Client, "get_vendor_prompt_template", delayed)

    async def check():
        _, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await open_targets(app, pilot, wait_until)
            form = await open_new_form(app, pilot, wait_until)
            vendor = await vendor_ready(form, pilot, wait_until)
            vendor.value = "fixture-vendor"
            await wait_until(pilot, entered.is_set, "the template read to start", timeout_s=TARGET_FORM_WAIT_S)
            form.set_prompt_state("own")
            pattern = form.query_one("#target-prompt-pattern", Input)
            assert pattern.value == "", "the template was not read yet, so there was nothing to copy"
            for value in typed:
                pattern.value = value
                await pilot.pause()
            release.set()
            await wait_until(pilot, lambda: "fixture-vendor" in form._templates, "the template to arrive",
                             timeout_s=TARGET_FORM_WAIT_S)
            await pilot.pause()
            assert pattern.value == (typed[-1] if typed else template)
    try:
        asyncio.run(check())
    finally:
        release.set()


TWO_VENDORS = {"vendor-a": "aa[>]", "vendor-b": "bb[#]"}


@pytest.mark.parametrize(("then", "typed", "held"), [
    ("vendor-b", None, False), ("vendor-b", "mine[$]", False), ("vendor-b", None, True),
    (target_form.NO_VENDOR, None, False)], ids=["untouched", "typed", "untouched-next-template-still-read",
                                                "untouched-then-no-vendor"])
def test_an_untouched_template_follows_the_vendor_and_typed_text_stays(serve, wait_until, monkeypatch, then, typed,
                                                                         held):
    """Own chosen while following vendor A starts from A's template. Back to Follow, another vendor picked, and Own
    again: text the form put there that the person never touched starts from the vendor now followed (empty for no
    vendor, so the save asks for a pattern; empty while that template is read, then filled when it arrives), and text
    the person typed stays. The save sends what the field holds, never A's template under another vendor."""
    monkeypatch.setattr(_serve, "VENDOR_PROMPT_TEMPLATES", dict(TWO_VENDORS))
    entered, release = threading.Event(), threading.Event()
    original = Client.get_vendor_prompt_template

    def gated(self, vendor):
        if held and vendor == "vendor-b":
            entered.set()
            release.wait(10)
        return original(self, vendor)

    monkeypatch.setattr(Client, "get_vendor_prompt_template", gated)
    expected = typed if typed is not None else TWO_VENDORS.get(then, "")

    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, _view = await open_targets(app, pilot, wait_until)
            form = await open_new_form(app, pilot, wait_until)
            vendor = await vendor_ready(form, pilot, wait_until)
            new_shared(form, "reseeded")
            vendor.value = "vendor-a"
            await wait_until(pilot, lambda: TWO_VENDORS["vendor-a"] in effective_text(form), "A's template",
                             timeout_s=TARGET_FORM_WAIT_S)
            form.set_prompt_state("own")
            pattern = form.query_one("#target-prompt-pattern", Input)
            assert pattern.value == TWO_VENDORS["vendor-a"]
            if typed is not None:
                pattern.value = typed
            await pilot.pause()
            form.set_prompt_state("follow")
            vendor.value = then
            if held:
                await wait_until(pilot, entered.is_set, "B's template read to start", timeout_s=TARGET_FORM_WAIT_S)
            else:
                shown = TWO_VENDORS.get(then, "none: no vendor")
                await wait_until(pilot, lambda: shown in effective_text(form), "the vendor now followed",
                                 timeout_s=TARGET_FORM_WAIT_S)
            form.set_prompt_state("own")
            if held:
                assert pattern.value == "", "A's template stayed while B's was read"
                release.set()
                await wait_until(pilot, lambda: "vendor-b" in form._templates, "B's template to arrive",
                                 timeout_s=TARGET_FORM_WAIT_S)
                await pilot.pause()
            if expected:
                await press_save(app, pilot, wait_until, screen, form, "own pattern saved")
                body = last_body(server, "POST", "/targets")
                assert (body["vendor"], body["prompt_pattern"]) == (then, expected), body
            else:
                error = await press_save_kept(app, pilot, wait_until, form, "an empty own pattern")
                assert error == target_form.OWN_PATTERN_EMPTY, error
                assert not posted(server, "POST", "/targets")
    try:
        asyncio.run(check())
    finally:
        release.set()


# Ruling G22's sequences, each run from Own holding vendor A's template as the form copied it: a step is a prompt
# state pressed or a vendor picked. "held" sequences read B's template behind a gate the test opens.
SEED_SEQUENCES = {
    "own-none-b-own": [("state", "none"), ("vendor", "vendor-b"), ("state", "own")],
    "b-while-own": [("vendor", "vendor-b")],
    "no-vendor-while-own": [("vendor", target_form.NO_VENDOR)],
    "no-vendor-then-b-while-own": [("vendor", target_form.NO_VENDOR), ("vendor", "vendor-b")],
}
SEED_RUNS = [(name, False) for name in SEED_SEQUENCES] + [("b-while-own", True), ("no-vendor-then-b-while-own", True)]


@pytest.mark.parametrize("typed", [None, "mine[$]"], ids=["untouched", "typed"])
@pytest.mark.parametrize(("sequence", "held"), SEED_RUNS,
                         ids=[name + ("-template-still-read" if held else "") for name, held in SEED_RUNS])
def test_an_untouched_template_follows_the_vendor_selected_in_every_transition(serve, wait_until, monkeypatch,
                                                                                sequence, held, typed):
    """Ruling G22: an own pattern the form copied from vendor A's template, untouched, always follows the vendor now
    selected: through No detection and back, and on a vendor picked while Own is chosen (B's template; a template still
    being read leaves the field empty and fills it when it arrives, as G16). No vendor clears it to an empty Own field,
    which Save refuses, and that field still follows a vendor picked after. Text the person typed never changes."""
    monkeypatch.setattr(_serve, "VENDOR_PROMPT_TEMPLATES", dict(TWO_VENDORS))
    entered, release = threading.Event(), threading.Event()
    original = Client.get_vendor_prompt_template

    def gated(self, vendor):
        if held and vendor == "vendor-b":
            entered.set()
            release.wait(10)
        return original(self, vendor)

    monkeypatch.setattr(Client, "get_vendor_prompt_template", gated)
    final_vendor = [value for kind, value in SEED_SEQUENCES[sequence] if kind == "vendor"][-1]
    expected = typed if typed is not None else TWO_VENDORS.get(final_vendor, "")

    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, _view = await open_targets(app, pilot, wait_until)
            form = await open_new_form(app, pilot, wait_until)
            vendor = await vendor_ready(form, pilot, wait_until)
            new_shared(form, "followed")
            vendor.value = "vendor-a"
            await wait_until(pilot, lambda: TWO_VENDORS["vendor-a"] in effective_text(form), "A's template",
                             timeout_s=TARGET_FORM_WAIT_S)
            form.set_prompt_state("own")
            pattern = form.query_one("#target-prompt-pattern", Input)
            assert pattern.value == TWO_VENDORS["vendor-a"]
            if typed is not None:
                pattern.value = typed
            await pilot.pause()
            for kind, value in SEED_SEQUENCES[sequence]:
                if kind == "state":
                    form.set_prompt_state(value)
                    await pilot.pause()
                    continue
                vendor.value = value
                await wait_until(pilot, lambda value=value: form._wanted_vendor == value,
                                 f"{value or 'no vendor'} picked", timeout_s=TARGET_FORM_WAIT_S)
                if held and value == "vendor-b":
                    await wait_until(pilot, entered.is_set, "B's template read to start", timeout_s=TARGET_FORM_WAIT_S)
                    await pilot.pause()
                    assert pattern.value == (typed or ""), "while B's template was read, the field held another"
                    release.set()
                if value != target_form.NO_VENDOR:
                    await wait_until(pilot, lambda value=value: value in form._templates, f"{value}'s template",
                                     timeout_s=TARGET_FORM_WAIT_S)
                await pilot.pause()
            assert form.prompt_state == "own"
            if expected:
                await press_save(app, pilot, wait_until, screen, form, "own pattern saved")
                body = last_body(server, "POST", "/targets")
                assert (body.get("vendor"), body["prompt_pattern"]) == (final_vendor or None, expected), body
            else:
                error = await press_save_kept(app, pilot, wait_until, form, "an empty own pattern")
                assert error == target_form.OWN_PATTERN_EMPTY, error
                assert not posted(server, "POST", "/targets")
    try:
        asyncio.run(check())
    finally:
        release.set()


def test_clearing_the_vendor_sends_null_and_an_unchanged_vendor_is_omitted(serve, wait_until, monkeypatch):
    """Requirement 5: an unchanged vendor is not sent on a replace; No vendor sends `null`, which clears it."""
    serve_one_vendor(monkeypatch)

    async def check():
        server, url = serve()
        seed_shared(url, "vendored", vendor="fixture-vendor")
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, view = await open_targets(app, pilot, wait_until)
            form = await open_editor(app, pilot, wait_until, view, "vendored")
            await vendor_ready(form, pilot, wait_until)
            form.query_one("#target-name", Input).value = "Renamed"
            await press_save(app, pilot, wait_until, screen, form, "rename")
            assert "vendor" not in last_body(server, "PUT", "/targets/vendored")
            form = await open_editor(app, pilot, wait_until, view, "vendored")
            vendor = await vendor_ready(form, pilot, wait_until)
            assert vendor.value == "fixture-vendor"
            vendor.value = target_form.NO_VENDOR
            await pilot.pause()
            await press_save(app, pilot, wait_until, screen, form, "vendor cleared")
            body = last_body(server, "PUT", "/targets/vendored")
            assert "vendor" in body and body["vendor"] is None, body
            assert "vendor" not in server.target_definitions["vendored"]
    asyncio.run(check())


def test_an_unrelated_edit_keeps_following_and_detached_state(serve, wait_until, monkeypatch):
    """Requirement 5, a green-first guard: editing another field sends no `prompt_pattern`, so a following target
    still follows and a detached one keeps its own pattern. It touches only the fields every form has, so it holds on
    a form without the pattern controls too."""
    serve_one_vendor(monkeypatch)

    async def check():
        server, url = serve()
        seed_shared(url, "following", vendor="fixture-vendor")
        seed_shared(url, "detached", vendor="fixture-vendor", prompt_pattern="mine[$]")
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, view = await open_targets(app, pilot, wait_until)
            form = await open_editor(app, pilot, wait_until, view, "following")
            form.query_one("#target-tags", Input).value = "edge"
            await press_save(app, pilot, wait_until, screen, form, "tags edited")
            assert "prompt_pattern" not in last_body(server, "PUT", "/targets/following")
            assert "prompt_pattern" not in server.target_definitions["following"]
            assert server.targets["following"].get("prompt_pattern") is None
            form = await open_editor(app, pilot, wait_until, view, "detached")
            form.query_one("#target-name", Input).value = "Renamed"
            await press_save(app, pilot, wait_until, screen, form, "name edited")
            assert "prompt_pattern" not in last_body(server, "PUT", "/targets/detached")
            assert server.target_definitions["detached"]["prompt_pattern"] == "mine[$]"
    asyncio.run(check())


def test_an_own_patterns_editor_shows_it_and_never_offers_following(serve, wait_until, monkeypatch):
    """Requirement 3: a detached target's editor opens on its own pattern, with no control that follows again."""
    serve_one_vendor(monkeypatch)

    async def check():
        _, url = serve()
        seed_shared(url, "detached", vendor="fixture-vendor", prompt_pattern="mine[$]")
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            _, view = await open_targets(app, pilot, wait_until)
            form = await open_editor(app, pilot, wait_until, view, "detached")
            await vendor_ready(form, pilot, wait_until)
            assert prompt_state(form) == "own" and not follow_offered(form)
            assert form.query_one("#target-prompt-pattern", Input).value == "mine[$]"
    asyncio.run(check())


def test_a_vendor_outside_the_catalogue_is_shown_and_kept(serve, wait_until, monkeypatch):
    """A vendor the running catalogue lacks (set by an import or an older release) is the selected
    value, with a note that this release has no template for it, and a save that leaves it alone keeps it."""
    serve_one_vendor(monkeypatch)

    async def check():
        server, url = serve()
        seed_shared(url, "retired", vendor="retired-vendor")
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, view = await open_targets(app, pilot, wait_until)
            form = await open_editor(app, pilot, wait_until, view, "retired")
            vendor = await vendor_ready(form, pilot, wait_until)
            assert vendor.value == "retired-vendor"
            note = form.query_one("#target-vendor-note", Static)
            await wait_until(pilot, lambda: "no template" in str(note.content), "the note", timeout_s=TARGET_FORM_WAIT_S)
            assert "retired-vendor" in str(note.content)
            assert not str(form.query_one("#target-error", Static).content)
            form.query_one("#target-name", Input).value = "Kept"
            await press_save(app, pilot, wait_until, screen, form, "outside vendor kept")
            assert "vendor" not in last_body(server, "PUT", "/targets/retired")
            assert server.target_definitions["retired"]["vendor"] == "retired-vendor"
    asyncio.run(check())


def test_the_details_show_the_vendor_the_own_pattern_and_the_effective_one(serve, wait_until, monkeypatch):
    """Requirement 7: the details list the vendor, the own pattern or that the target follows its vendor's template,
    and the effective pattern, each as text (requirement 8: a pattern's brackets are not markup)."""
    serve_one_vendor(monkeypatch)

    async def check():
        _, url = serve()
        seed_shared(url, "d-follow", vendor="fixture-vendor")
        seed_shared(url, "d-own", vendor="fixture-vendor", prompt_pattern="[b]mine[/b][$]")
        seed_shared(url, "d-none", vendor="fixture-vendor", prompt_pattern="")
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await fixture_login(app, pilot)
            await wait_until(pilot, lambda: screen.targets.record("d-none") is not None, "the targets",
                             timeout_s=TARGET_FORM_WAIT_S)
            expected = {
                "d-follow": ("prompt_pattern: follows the vendor's template", "effective_prompt_pattern: fx[>#]"),
                "d-own": ("prompt_pattern: [b]mine[/b][$]", "effective_prompt_pattern: [b]mine[/b][$]"),
                "d-none": ("prompt_pattern: empty: no prompt detection", "effective_prompt_pattern: empty: no prompt detection"),
            }
            for target_id, lines in expected.items():
                screen._open_target_details(target_id)
                body = await details_body(screen, pilot, wait_until)
                assert "vendor: fixture-vendor" in body, body
                for line in lines:
                    assert line in body, (target_id, line, body)
                await pilot.press("escape")
                await wait_until(pilot, lambda: not any(isinstance(d, TargetDetailsScreen) for d in screen.dialogs),
                                 "details closed")
    asyncio.run(check())


@pytest.mark.parametrize("size", [(80, 24), (160, 45)])
def test_every_detail_of_a_long_pattern_is_reachable(serve, wait_until, screen_text, size):
    """An own target with a 256-character pattern shows it twice, as its own and as the effective one. At 80x24 that
    is more lines than the dialog has rows: the panel scrolls, and `End` brings `last_seen` into view, so every field
    is read at its place; each line stays wrapped within the body beside the scrollbar. At 160x45 it all fits."""
    pattern = "a" * 252 + "[#>]"
    compile_pattern(pattern)  # a pattern the TUI can use: only its length is out of the ordinary
    labels = {f"{field}:" for field in target_details.FIELDS}

    async def check():
        _, url = serve()
        long = seed_target(url, _serve.USER, {"type": "ssh", "host": "long.example", "prompt_pattern": pattern,
                                              "share": [_serve.USER]})["id"]
        app = TsbTuiApp(url)
        async with app.run_test(size=size) as pilot:
            screen = await fixture_login(app, pilot)
            await wait_until(pilot, lambda: screen.targets.record(long) is not None, "the own target",
                             timeout_s=TARGET_FORM_WAIT_S)
            screen._open_target_details(long)
            await details_body(screen, pilot, wait_until)
            details = next(d for d in screen.dialogs if isinstance(d, TargetDetailsScreen))
            body = details.query_one("#detail-body", Static)
            shown: set[str] = set()

            def wrapped() -> bool:
                width = body.size.width
                return width > 1 and all(len(line) <= width for line in str(body.content).splitlines())

            def shown_now() -> set[str]:
                """The field labels at the start of a row of the dialog's panel as drawn (`prompt_pattern:` is also
                inside `effective_prompt_pattern:`)."""
                panel = details.query_one(".panel").region
                rows = (row[panel.x:panel.right].lstrip(" │")
                        for row in screen_text(app).splitlines()[panel.y:panel.bottom])
                shown.update(label for row in rows for label in labels if row.startswith(label))
                return shown

            await wait_until(pilot, lambda: wrapped() and "id:" in shown_now(), "the fields wrapped at the body's width")
            if size == (160, 45):
                await wait_until(pilot, lambda: shown_now() == labels, "every field, unscrolled, at 160x45")
            await pilot.press("end")
            await wait_until(pilot, lambda: "last_seen:" in shown_now(), "last_seen scrolled into view")
            assert shown == labels, labels - shown
            assert wrapped(), body.size
    asyncio.run(check())


@pytest.mark.parametrize("size", [(80, 24), (160, 45)])
def test_the_form_buttons_draw_their_labels(serve, wait_until, screen_text, size):
    """A button's label is on the row the button takes: a one-row button whose top and bottom borders fill that row
    shows a blank bar, and the person cannot tell Save target from Cancel."""
    async def check():
        _, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=size) as pilot:
            await open_targets(app, pilot, wait_until)
            await pilot.press("a")
            # The vendor reads answer after the form opens and change its height: the rows are read once they did.
            await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen) and app.screen.loaded,
                             "the form and its vendor reads", timeout_s=TARGET_FORM_WAIT_S)
            form = app.screen
            for name, label in (("target-save", "Save target"), ("target-cancel", "Cancel")):
                button = form.query_one(f"#{name}", Button)
                button.focus()
                # Focus scrolls the button into view as an animation: its row is read once the form shows all of it.
                await wait_until(pilot, lambda button=button: form.can_view_entire(button), f"{name} scrolled into view")
                region = button.region
                row = screen_text(app).splitlines()[region.y]
                assert label in row[region.x:region.right], (name, region, row)
    asyncio.run(check())


def test_one_click_on_save_sends_the_pattern_typed_in_the_focused_input(serve, wait_until, monkeypatch):
    """A person who types the own pattern and then clicks Save with the pointer gets the save on that one click.
    Today the pattern input is two rows tall while focused and one when blurred, so the mouse-down on Save blurs it,
    the buttons move up a row, and the mouse-up lands beside the button: no click, no write (issue 197, item 1)."""
    serve_one_vendor(monkeypatch)

    async def check():
        server, url = serve()
        seed_shared(url, "following", vendor="fixture-vendor")
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            _screen, view = await open_targets(app, pilot, wait_until)
            form = await open_editor(app, pilot, wait_until, view, "following")
            await vendor_ready(form, pilot, wait_until)
            form.query_one("#target-prompt").focus()
            await pilot.pause()
            await pilot.press("down", "space", "tab", *"^lab#$")  # Own pattern, then the typed text, input focused
            await wait_until(pilot, lambda: form.query_one("#target-prompt-pattern", Input).value == "^lab#$",
                             "the typed pattern", timeout_s=TARGET_FORM_WAIT_S)
            await pilot.pause()
            assert form.focused is form.query_one("#target-prompt-pattern", Input)
            await pilot.click("#target-save")
            await wait_for_target_workers(app, pilot, "one click on Save")
            assert posted(server, "PUT", "/targets/following"), "one click on Save sent nothing"
            assert last_body(server, "PUT", "/targets/following")["prompt_pattern"] == "^lab#$"
    asyncio.run(check())


def test_a_focused_input_keeps_its_height_and_shows_focus_without_a_border(serve, wait_until):
    """Focus never moves the form's layout: every Input is one row, focused or not, with no border, and the focused
    one is told apart by its background."""
    async def check():
        _, url = serve()
        seed_shared(url, "t")
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            _screen, view = await open_targets(app, pilot, wait_until)
            form = await open_editor(app, pilot, wait_until, view, "t")
            await vendor_ready(form, pilot, wait_until)
            for field in [w for w in form.focus_chain if isinstance(w, Input)]:
                other = form.query_one("#target-save", Button)
                other.focus()
                await pilot.pause()
                blurred = (field.region.height, field.styles.border.top[0], field.rich_style.bgcolor)
                field.focus()
                await pilot.pause()
                assert field.region.height == 1 and field.styles.border.top[0] == "", field.id
                assert field.rich_style.bgcolor != blurred[2], f"{field.id}: focus shows no cue"
                assert blurred[0] == 1, field.id
    asyncio.run(check())


def test_enter_in_the_pattern_field_moves_to_the_next_field_without_saving(serve, wait_until):
    async def check():
        server, url = serve()
        mine = seed_target(url, _serve.USER, {"type": "ssh", "host": "mine.example",
                                              "share": [_serve.USER], "prompt_pattern": "old#"})["id"]
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            _screen, view = await open_targets(app, pilot, wait_until)
            await select_target(view, pilot, wait_until, mine)
            await pilot.press("e")
            await wait_for_target_workers(app, pilot, "own editor")
            await wait_until(pilot, lambda: isinstance(app.screen, TargetFormScreen), "own editor",
                             timeout_s=TARGET_FORM_WAIT_S)
            form = app.screen
            await vendor_ready(form, pilot, wait_until)
            form.query_one("#target-prompt-pattern", Input).focus()
            await pilot.pause()
            await pilot.press("enter")
            await wait_for_target_workers(app, pilot, "enter")
            assert form.focused is form.query_one("#target-share", Input)
            assert not posted(server, "PUT", f"/targets/{mine}")
            assert isinstance(app.screen, TargetFormScreen)
    asyncio.run(check())


def test_enter_in_the_last_field_presses_save(serve, wait_until, monkeypatch):
    serve_one_vendor(monkeypatch)

    async def check():
        server, url = serve()
        seed_shared(url, "t", vendor="fixture-vendor", prompt_pattern="old#")
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, view = await open_targets(app, pilot, wait_until)
            form = await open_editor(app, pilot, wait_until, view, "t")
            await vendor_ready(form, pilot, wait_until)
            field = form.query_one("#target-prompt-pattern", Input)
            field.focus()
            await pilot.pause()
            field.value = "^lab#$"
            await pilot.press("enter")  # a shared target's pattern is the last field before the buttons
            await back_on(app, pilot, wait_until, screen, form, "enter in the last field")
            assert last_body(server, "PUT", "/targets/t")["prompt_pattern"] == "^lab#$"
    asyncio.run(check())


def _hold_the_pattern_until_save(monkeypatch) -> None:
    """The pattern field holds the keys handed to it until the form's save starts: a Save that comes right after the
    last key, before the field has handled it, every run (keys read together; a Save from a Tab and Enter typed with
    them). Whatever the save reads before the field has handled them is the field as it was."""
    gate = asyncio.Event()
    dispatch = Input._dispatch_message

    async def held(self, message) -> None:
        if isinstance(message, events.Key) and self.id == "target-prompt-pattern":
            await gate.wait()
        await dispatch(self, message)

    monkeypatch.setattr(Input, "_dispatch_message", held)
    save = TargetFormScreen.save

    async def saving(self) -> dict:
        gate.set()
        return await save(self)

    monkeypatch.setattr(TargetFormScreen, "save", saving)


@pytest.mark.parametrize("kind", ["shared", "own"])
def test_a_save_right_after_the_pattern_is_typed_sends_the_typed_pattern(serve, wait_until, monkeypatch, kind):
    """The pattern edited to `^lab#$` and Save pressed right after the last key, before the field has handled the
    keys: the write carries `^lab#$`. It read the field as it was, `old#`, the pattern the form opened with, so the
    write sent no `prompt_pattern` and the form closed as if saved (issue 197, item 1)."""
    serve_one_vendor(monkeypatch)

    async def check():
        server, url = serve()
        if kind == "shared":
            target = seed_shared(url, "t", vendor="fixture-vendor", prompt_pattern="old#")["id"]
        else:
            target = seed_target(url, _serve.USER, {"type": "ssh", "host": "mine.example", "share": [_serve.USER],
                                                    "prompt_pattern": "old#"})["id"]
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, view = await open_targets(app, pilot, wait_until)
            form = await open_editor(app, pilot, wait_until, view, target)
            await vendor_ready(form, pilot, wait_until)
            field = form.query_one("#target-prompt-pattern", Input)
            field.focus()
            await wait_until(pilot, lambda: form.focused is field, "the pattern field focused")
            _hold_the_pattern_until_save(monkeypatch)
            for char in "^lab#$":  # the field selects `old#` as it takes the focus: typing replaces it
                app.post_message(events.Key(char, char))
            form.query_one("#target-save", Button).press()
            await back_on(app, pilot, wait_until, screen, form, "the save right after the typing")
            body = last_body(server, "PUT", f"/targets/{target}")
            assert body.get("prompt_pattern") == "^lab#$", f"the write sent {body}"
    asyncio.run(check())


@pytest.mark.parametrize("then", ["save_again", "form_dismissed", "app_exits"])
def test_a_save_whose_wait_for_the_fields_runs_out_reads_nothing_and_sends_nothing(serve, wait_until, monkeypatch, then):
    """The pattern field takes the wait's callback and never runs it (torn down after taking it, or its loop ended):
    the wait runs out at its bound, the save reads nothing and sends nothing, and the form says it is still busy. Save
    pressed again, with the field running again, sends the pattern. The form dismissed, or the app exiting, while the
    save waits with the callback taken: the pending save is cancelled, long before its bound, and nothing is sent.
    Each check is bounded well under the run's own limit."""
    serve_one_vendor(monkeypatch)
    # Save again: the bound runs out. Dismissed or exiting: a bound far past the check, so only the cancel can end it.
    bound = 0.3 if then == "save_again" else 20.0
    monkeypatch.setattr(field_keys, "KEYS_HANDLED_WITHIN_S", bound)

    async def check():
        server, url = serve()
        target = seed_shared(url, "t", vendor="fixture-vendor", prompt_pattern="old#")["id"]
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, view = await open_targets(app, pilot, wait_until)
            form = await open_editor(app, pilot, wait_until, view, target)
            await vendor_ready(form, pilot, wait_until)
            field = form.query_one("#target-prompt-pattern", Input)
            field.value = "^lab#$"
            real_call_later = field.call_later
            taken: list[object] = []

            def takes_and_drops_the_wait(callback, *args, **kwargs) -> bool:
                """The wait's callback (an event's `set`) is taken and never queued; any other, the pilot's own,
                runs as ever."""
                if isinstance(getattr(callback, "__self__", None), asyncio.Event):
                    taken.append(callback)
                    return True
                return real_call_later(callback, *args, **kwargs)

            field.call_later = takes_and_drops_the_wait
            form.query_one("#target-save", Button).press()
            if then == "save_again":
                await wait_until(pilot, lambda: STILL_BUSY in str(form.query_one("#target-error", Static).content),
                                 "the busy line")
                assert not posted(server, "PUT", f"/targets/{target}"), "a save that ran out sent a write"
                assert app.screen is form, "a save that ran out closed the form"
                del field.call_later
                await press_save(app, pilot, wait_until, screen, form, "Save pressed again")
                assert last_body(server, "PUT", f"/targets/{target}")["prompt_pattern"] == "^lab#$"
            else:
                await wait_until(pilot, lambda: bool(taken) and form.busy,
                                 "the save waiting in keys_handled, the field holding its callback")
                saves = [worker for worker in app.workers if worker.node is form and not worker.is_finished]
                assert saves, "no save in flight"
                stopped = asyncio.get_running_loop().time()
                if then == "form_dismissed":
                    form.dismiss(None)
                    await wait_until(pilot, lambda: app.screen is screen, "the form dismissed")
                    await wait_until(pilot, lambda: all(worker.is_finished for worker in saves), "the pending save ended")
                    assert asyncio.get_running_loop().time() - stopped < bound / 2, "the save ended only at its bound"
                    assert not posted(server, "PUT", f"/targets/{target}"), "a save dismissed while it waited sent a write"
                else:
                    app.exit()
        if then == "app_exits":
            assert asyncio.get_running_loop().time() - stopped < bound / 2, "the app exited only at the save's bound"
            assert all(worker.is_finished for worker in saves), "the pending save outlived the app"
            assert not posted(server, "PUT", f"/targets/{target}"), "a save pending at exit sent a write"
    asyncio.run(asyncio.wait_for(check(), 45.0))
