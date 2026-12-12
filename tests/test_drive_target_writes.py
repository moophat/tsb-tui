"""Drive target writes submit the same target form against the contract fixture server."""
from __future__ import annotations

import asyncio
import threading
from pathlib import Path

import pytest
from drive_support import Rig
from textual.widgets import Input, Static
from tsb_contract_client import ApiError, Client
from tsbc import _serve

from tsb_tui.drive.prompt_pattern import ParseError, compile_pattern
from tsb_tui.screens.target_form import PROMPT_OWN, TargetFormScreen


def seed_target(url, user, definition):
    """A target made through the core's own route as `user`: own when `definition` carries `share`."""
    client = Client(url)
    client.login(user, _serve.PASSWORD)
    return client.create_target(definition)


async def create(rig, **fields):
    # target_new's id is also its correlation id, so execute through the real runner with
    # a string id rather than Rig.cmd's generated numeric correlation id.
    return await rig.app_call(rig.driver.execute, {"op": "target_new", **fields})


def test_drive_target_new_edit_and_delete(serve, tmp_path):
    """Partial edits keep absent fields, null clears optionals, and a confirmed delete answers its id."""
    async def check():
        server, url = serve()
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            made = await create(rig, id="drive-target", type="ssh", host="router.example", user="operator",
                                tags=["prod"], name="Before", group="core", port=2222)
            assert made["ok"], made
            assert made["id"] == "drive-target" and made["target"] == server.targets["drive-target"]
            changed = await rig.cmd("target_edit", target="drive-target", name="After")
            assert changed["ok"], changed
            assert changed["target"]["name"] == "After"
            assert server.target_definitions["drive-target"]["user"] == "operator"
            assert server.target_definitions["drive-target"]["port"] == 2222
            cleared = await rig.cmd("target_edit", target="drive-target", name=None, group=None, tags=None,
                                    port=None, user=None)
            assert cleared["ok"], cleared
            assert server.target_definitions["drive-target"] == {"id": "drive-target", "type": "ssh", "host": "router.example"}
            assert cleared["target"]["port"] == 22
            before = list(server.requests)
            refused = await rig.cmd("target_delete", target="drive-target")
            assert not refused["ok"] and refused["error"] == "bad_request"
            assert not any(m == "DELETE" for m, _, _ in server.requests[len(before):])
            deleted = await rig.cmd("target_delete", target="drive-target", confirm=True)
            assert deleted["ok"] and deleted["target"] == "drive-target"
            assert "drive-target" not in server.targets
    asyncio.run(check())


def test_drive_duplicate_and_forbidden_return_core_errors(serve, tmp_path):
    """Errors retain the core's code/message; a duplicate leaves its form available for correction."""
    async def check():
        _, url = serve()
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            duplicate = await create(rig, id="normal", type="ssh", host="example")
            assert not duplicate["ok"] and duplicate["error"] == "target_id_taken"
            assert duplicate["why"] == "a source already holds that target id"
            assert await rig.app_call(lambda: isinstance(rig.app.screen, TargetFormScreen))
            assert await rig.app_call(lambda: rig.app.screen.query_one("#target-host", Input).value) == "example"
            edit = await rig.cmd("target_edit", target="normal", name="No")
            assert not edit["ok"] and edit["error"] == "forbidden"
            assert edit["why"].startswith("This target comes from ")
            delete = await rig.cmd("target_delete", target="normal", confirm=True)
            assert delete["error"] == "forbidden" and delete["why"] == edit["why"]
    asyncio.run(check())


@pytest.mark.parametrize("field", ["host", "type"])
def test_drive_edit_null_required_field_sends_nothing(serve, tmp_path, field):
    """Null required fields fail before even reading a definition."""
    async def check():
        server, url = serve()
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            before = len(server.requests)
            result = await rig.cmd("target_edit", target="normal", **{field: None})
            assert result["error"] == "bad_request"
            assert not any(p.startswith("/targets") for _, p, _ in server.requests[before:])
    asyncio.run(check())


def test_drive_switch_to_telnet_drops_account(serve, tmp_path):
    """Changing protocol through drive behaves like changing the form's radio button."""
    async def check():
        server, url = serve()
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            assert (await create(rig, id="switch-type", type="ssh", host="example", user="account"))["ok"]
            changed = await rig.cmd("target_edit", target="switch-type", type="telnet")
            assert changed["ok"], changed
            assert changed["target"]["type"] == "telnet"
            assert "user" not in server.target_definitions["switch-type"]
    asyncio.run(check())


def test_drive_edit_keeps_empty_optional_values_until_null_clears_them(serve, tmp_path):
    """An absent edit field keeps even an explicitly empty account or tag list; null removes the key."""
    async def check():
        server, url = serve()
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            assert (await create(rig, id="empty-optionals", type="ssh", host="example", user="", tags=[]))["ok"]
            edited = await rig.cmd("target_edit", target="empty-optionals", name="Changed")
            assert edited["ok"], edited
            assert server.target_definitions["empty-optionals"]["user"] == ""
            assert server.target_definitions["empty-optionals"]["tags"] == []
            cleared = await rig.cmd("target_edit", target="empty-optionals", user=None, tags=None)
            assert cleared["ok"], cleared
            assert "user" not in server.target_definitions["empty-optionals"]
            assert "tags" not in server.target_definitions["empty-optionals"]
    asyncio.run(check())


def test_drive_target_writes_while_locked_send_nothing_and_queue_no_form(serve, tmp_path):
    """Each target write refuses a locked screen before any read, mutation or queued form."""
    from tsb_tui.screens.lock import LockScreen

    async def check():
        server, url = serve()
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            await rig.app_call(rig.app.screen_lock.lock)
            await rig.pilot.pause()
            lock = await rig.app_call(lambda: rig.app.screen)
            assert not isinstance(lock, LockScreen)
            assert rig.driver.screen_lock.locked
            before = list(server.requests)
            for command in (
                {"op": "target_new", "id": "locked-target", "type": "ssh", "host": "example"},
                {"op": "target_edit", "target": "normal", "name": "Must not read"},
                {"op": "target_delete", "target": "normal", "confirm": True},
            ):
                result = await rig.app_call(rig.driver.execute, command)
                assert result["ok"] is False and result["error"] == "not_available", result
                assert "screen is locked" in result["why"], result
                assert await rig.app_call(lambda: rig.app.screen) is lock
                assert await rig.app_call(lambda: len(rig.app.screen_lock._held)) == 0
                assert await rig.app_call(lambda: len(rig.app.screen_lock._after)) == 0
                assert server.requests == before, "a locked target command sent a request to TSB"
            await rig.cmd("snapshot")
            await rig.pilot.pause()
            assert not await rig.app_call(lambda: isinstance(rig.app.screen, TargetFormScreen))
            assert "locked-target" not in server.targets

    asyncio.run(check())


def test_drive_edits_an_own_targets_share_list_and_the_caller_stays_on_it(serve, tmp_path):
    """`share` on target_edit names who else sees an own target; the caller stays on the list whatever is sent, and
    an absent `share` keeps the list. A null `share`, a malformed one, or `share` on a shared target is bad_request
    and nothing is written."""
    async def check():
        server, url = serve()
        mine = seed_target(url, _serve.USER, {"type": "ssh", "host": "mine.example", "share": [_serve.USER]})["id"]
        seed_target(url, _serve.USER, {"id": "shared-row", "type": "ssh", "host": "shared.example"})
        both = sorted([_serve.USER, _serve.PEER])
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            shared = await rig.cmd("target_edit", target=mine, share=[_serve.PEER])
            assert shared["ok"], shared
            puts = [body for m, p, body in server.requests if (m, p) == ("PUT", f"/targets/{mine}")]
            assert puts[-1]["share"] == [_serve.USER, _serve.PEER], puts[-1]
            assert shared["target"]["owner"] == _serve.USER and shared["target"]["share"] == both
            kept = await rig.cmd("target_edit", target=mine, name="Kept")
            assert kept["ok"], kept
            assert server.target_definitions[mine]["share"] == both
            assert server.target_definitions[mine]["name"] == "Kept"
            before = list(server.requests)
            for command in ({"target": mine, "share": None}, {"target": mine, "share": "fixture-peer"},
                            {"target": mine, "share": [""]}, {"target": mine, "share": ["a,b"]},
                            {"target": "shared-row", "share": [_serve.PEER]}):
                refused = await rig.cmd("target_edit", **command)
                assert not refused["ok"] and refused["error"] == "bad_request", (command, refused)
            assert not any(m in ("PUT", "POST", "DELETE") for m, _, _ in server.requests[len(before):])
            assert server.target_definitions[mine]["share"] == both
            assert "share" not in server.target_definitions["shared-row"]
    asyncio.run(check())


def test_drive_target_new_with_share_makes_an_own_target_and_refuses_an_id(serve, tmp_path):
    """Ruled 2026-12-10: `share` on target_new makes an own target with the caller on its list and a generated id; an
    `id` beside `share` is bad_request and nothing is sent (an own target's id is generated)."""
    async def check():
        server, url = serve()
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            made = await rig.app_call(rig.driver.execute, {"op": "target_new", "type": "ssh", "host": "own.example",
                                                           "share": [_serve.PEER]})
            assert made["ok"], made
            assert "id" not in made, "a command without an id answers without one"
            body = [b for m, p, b in server.requests if (m, p) == ("POST", "/targets")][-1]
            assert "id" not in body and body["share"] == [_serve.USER, _serve.PEER], body
            record = made["target"]
            assert record["id"].startswith("g-") and record["owner"] == _serve.USER, record
            assert server.targets[record["id"]]["share"] == sorted([_serve.USER, _serve.PEER])
            posts = [r for r in server.requests if r[:2] == ("POST", "/targets")]
            for command in ({"op": "target_new", "id": "own-with-id", "type": "ssh", "host": "x.example",
                             "share": []},
                            {"op": "target_new", "type": "ssh", "host": "x.example", "share": None},
                            {"op": "target_new", "type": "ssh", "host": "x.example", "share": ["a,b"]}):
                refused = await rig.app_call(rig.driver.execute, command)
                assert not refused["ok"] and refused["error"] == "bad_request", (command, refused)
            assert [r for r in server.requests if r[:2] == ("POST", "/targets")] == posts
    asyncio.run(check())


def test_drive_shared_target_new_without_an_id_gets_a_generated_one_and_a_g_id_is_refused(serve, tmp_path):
    """Ruled 2026-12-10: as in the form, a shared create's id is optional (the core generates one) and a `g-` id is
    refused before anything is sent."""
    async def check():
        server, url = serve()
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            # Without Rig.cmd's numeric correlation id: in target_new an `id` is the target's.
            made = await rig.app_call(rig.driver.execute, {"op": "target_new", "type": "ssh",
                                                           "host": "generated.example"})
            assert made["ok"], made
            body = [b for m, p, b in server.requests if (m, p) == ("POST", "/targets")][-1]
            assert "id" not in body and "share" not in body, body
            assert made["target"]["id"].startswith("g-") and made["target"]["discovered_by"] == "tsb", made
            posts = [r for r in server.requests if r[:2] == ("POST", "/targets")]
            refused = await create(rig, id="g-mine", type="ssh", host="x.example")
            assert not refused["ok"] and refused["error"] == "bad_request", refused
            assert [r for r in server.requests if r[:2] == ("POST", "/targets")] == posts
    asyncio.run(check())


# -- vendor and prompt_pattern --

ONE_VENDOR = {"fixture-vendor": "fx[>#]"}


def posted(server, method):
    return [body for m, _p, body in server.requests if m == method]


@pytest.mark.parametrize("fields,pattern", [({}, None), ({"prompt_pattern": "fx-own#"}, "fx-own#"),
                                            ({"prompt_pattern": ""}, "")])
def test_drive_target_new_takes_a_vendor_and_a_pattern(serve, tmp_path, monkeypatch, fields, pattern):
    """`target_new` with `vendor` from the core's catalogue: without `prompt_pattern` the target follows the vendor's
    template (none is sent); a string is its own pattern, `""` no detection."""
    monkeypatch.setattr(_serve, "VENDOR_PROMPT_TEMPLATES", dict(ONE_VENDOR))

    async def check():
        server, url = serve()
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            made = await create(rig, id="vp-target", type="ssh", host="vp.example", vendor="fixture-vendor", **fields)
            assert made["ok"], made
            body = posted(server, "POST")[-1]
            assert body["vendor"] == "fixture-vendor", body
            if pattern is None:
                assert "prompt_pattern" not in body, body
                assert made["target"]["effective_prompt_pattern"] == ONE_VENDOR["fixture-vendor"]
            else:
                assert body["prompt_pattern"] == pattern, body
                assert made["target"]["effective_prompt_pattern"] == pattern
    asyncio.run(check())


def test_drive_target_edit_sets_clears_and_keeps_vendor_and_pattern(serve, tmp_path, monkeypatch):
    """`target_edit`: absent `vendor` and `prompt_pattern` are not sent (the state kept); `prompt_pattern` `""` detaches
    with no detection; `vendor` `null` clears the vendor."""
    monkeypatch.setattr(_serve, "VENDOR_PROMPT_TEMPLATES", dict(ONE_VENDOR))

    async def check():
        server, url = serve()
        seed_target(url, _serve.USER, {"id": "vp-edit", "type": "ssh", "host": "vp.example", "vendor": "fixture-vendor"})
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            renamed = await rig.cmd("target_edit", target="vp-edit", name="Renamed")
            assert renamed["ok"], renamed
            body = posted(server, "PUT")[-1]
            assert "vendor" not in body and "prompt_pattern" not in body, body
            assert renamed["target"]["effective_prompt_pattern"] == ONE_VENDOR["fixture-vendor"]
            detached = await rig.cmd("target_edit", target="vp-edit", prompt_pattern="")
            assert detached["ok"], detached
            assert posted(server, "PUT")[-1]["prompt_pattern"] == ""
            assert server.target_definitions["vp-edit"]["prompt_pattern"] == ""
            cleared = await rig.cmd("target_edit", target="vp-edit", vendor=None)
            assert cleared["ok"], cleared
            body = posted(server, "PUT")[-1]
            assert "vendor" in body and body["vendor"] is None and "prompt_pattern" not in body, body
            assert "vendor" not in server.target_definitions["vp-edit"]
            assert server.target_definitions["vp-edit"]["prompt_pattern"] == ""
    asyncio.run(check())


@pytest.mark.parametrize("field,value", [("prompt_pattern", None), ("prompt_pattern", 3), ("vendor", 3),
                                         ("vendor", "")])
def test_drive_refuses_a_malformed_vendor_or_pattern_and_sends_nothing(serve, tmp_path, monkeypatch, field, value):
    """A `null` pattern is invalid in the contract (an empty one detaches); a non-string either is `bad_request`, and
    nothing is sent."""
    monkeypatch.setattr(_serve, "VENDOR_PROMPT_TEMPLATES", dict(ONE_VENDOR))

    async def check():
        server, url = serve()
        seed_target(url, _serve.USER, {"id": "vp-bad", "type": "ssh", "host": "vp.example"})
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            before = len(server.requests)
            answer = await rig.cmd("target_edit", target="vp-bad", **{field: value})
            assert not answer["ok"] and answer["error"] == "bad_request", answer
            assert answer["why"].startswith(field), answer
            assert not any(m in ("PUT", "POST") for m, _p, _b in server.requests[before:])
    asyncio.run(check())


@pytest.mark.parametrize("op", ["target_new", "target_edit"])
def test_drive_saves_a_pattern_the_tui_cannot_build_only_with_confirm(serve, tmp_path, monkeypatch, op):
    """A pattern the TUI's compiler refuses is `bad_request`, naming the compiler's error, and nothing is sent; with
    `confirm: true` it is saved as given (the core stores any pattern; the TUI only warns)."""
    monkeypatch.setattr(_serve, "VENDOR_PROMPT_TEMPLATES", dict(ONE_VENDOR))
    with pytest.raises(ParseError) as refusal:
        compile_pattern("(")

    async def check():
        server, url = serve()
        seed_target(url, _serve.USER, {"id": "vp-raw", "type": "ssh", "host": "vp.example"})
        async def write(**more):
            if op == "target_new":
                return await create(rig, id="vp-new", type="ssh", host="vp.example", **more)
            return await rig.cmd(op, target="vp-raw", **more)

        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            before = len(server.requests)
            answer = await write(prompt_pattern="(")
            assert not answer["ok"] and answer["error"] == "bad_request", answer
            assert answer["why"].startswith("prompt_pattern") and str(refusal.value) in answer["why"], answer
            assert "confirm" in answer["why"], answer
            assert not any(m in ("PUT", "POST") for m, _p, _b in server.requests[before:])
            saved = await write(prompt_pattern="(", confirm=True)
            assert saved["ok"], saved
            assert posted(server, "POST" if op == "target_new" else "PUT")[-1]["prompt_pattern"] == "("
    asyncio.run(check())


def test_drive_refuses_a_vendor_outside_the_catalogue_and_sends_nothing(serve, tmp_path, monkeypatch):
    """Drive drives the form, whose vendor control offers only the core's catalogue: another vendor is `bad_request`
    and nothing is sent."""
    monkeypatch.setattr(_serve, "VENDOR_PROMPT_TEMPLATES", dict(ONE_VENDOR))

    async def check():
        server, url = serve()
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            before = len(server.requests)
            answer = await create(rig, id="vp-other", type="ssh", host="vp.example", vendor="not-in-the-catalogue")
            assert not answer["ok"] and answer["error"] == "bad_request", answer
            assert answer["why"].startswith("vendor"), answer
            assert not any(m in ("PUT", "POST") for m, _p, _b in server.requests[before:])
    asyncio.run(check())


@pytest.mark.parametrize("held", ["definition", "record"])
def test_a_drive_edit_whose_reads_outlive_the_login_opens_no_form_under_the_next(serve, tmp_path, held):
    """Drive's edit reads the target under the login that sent it. A read answered after that login ended and another
    logged in opens no form: the next login never sees the previous login's own target, and nothing is sent."""
    from tsb_tui.screens.login import LoginScreen
    from tsb_tui.screens.terminal import TerminalScreen

    entered, release = threading.Event(), threading.Event()
    mine: dict[str, str] = {}

    class Delayed(_serve.ServeApp):
        def http(self, method, path, headers, body):
            result = super().http(method, path, headers, body)
            wanted = f"/targets/{mine.get('id')}" + ("/definition" if held == "definition" else "")
            if method == "GET" and path == wanted:
                entered.set()
                assert release.wait(10)
            return result

    async def check():
        server, url = serve(Delayed())
        mine["id"] = seed_target(url, _serve.USER, {"type": "ssh", "host": "mine.example",
                                                    "share": [_serve.USER]})["id"]
        try:
            async with Rig(url, tmp_path=tmp_path) as rig:
                await rig.login()
                answer = rig.send("target_edit", target=mine["id"], name="Late")
                for _ in range(200):
                    if entered.is_set():
                        break
                    await asyncio.sleep(0.05)
                assert entered.is_set(), (answer.done() and answer.result())
                await rig.app_call(rig.app._to_login)
                for _ in range(200):
                    if await rig.app_call(lambda: isinstance(rig.app.screen, LoginScreen)
                                          and bool(rig.app.screen.query("#username"))):
                        break
                    await asyncio.sleep(0.05)
                # The next login, through the login form as a person fills it (drive's own login waits its turn).
                await rig.app_call(rig.driver.log_in, _serve.PEER, _serve.PASSWORD)
                assert await rig.app_call(lambda: isinstance(rig.app.screen, TerminalScreen))
                release.set()
                result = await asyncio.wait_for(answer, 20)
                assert not result["ok"] and result["error"] == "not_logged_in", result
                assert result["why"] == "the login changed", result
                assert not await rig.app_call(lambda: any(isinstance(item, TargetFormScreen)
                                                          for item in rig.app.screen_stack)), (
                    "the previous login's target opened under the next login")
                assert rig.app.username == _serve.PEER
                assert not [p for m, p, _b in server.requests if m == "PUT"], "nothing is sent"
        finally:
            release.set()
    asyncio.run(check())


def test_a_drive_edit_read_answered_401_sends_the_person_to_login(serve, tmp_path):
    """A 401 on drive's edit reads is the login ending: it goes where every 401 goes, back to Login, and the command
    answers not_logged_in rather than the core's 401 code."""
    from tsb_tui.screens.login import LoginScreen

    class LoginEnded(_serve.ServeApp):
        def http(self, method, path, headers, body):
            if method == "GET" and path == "/targets/ended-edit/definition":
                return 401, [], {"error": {"code": "unauthenticated", "message": "log in first"}}
            return super().http(method, path, headers, body)

    async def check():
        server, url = serve(LoginEnded())
        seed_target(url, _serve.USER, {"id": "ended-edit", "type": "ssh", "host": "ended.example"})
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            result = await rig.cmd("target_edit", target="ended-edit", name="Ended")
            assert not result["ok"] and result["error"] == "not_logged_in", result
            for _ in range(200):
                if await rig.app_call(lambda: isinstance(rig.app.screen, LoginScreen)):
                    break
                await asyncio.sleep(0.05)
            assert await rig.app_call(lambda: isinstance(rig.app.screen, LoginScreen)), "Login after the 401"
            assert not [p for m, p, _b in server.requests if m == "PUT"], "nothing is sent"
    asyncio.run(check())


@pytest.mark.parametrize("op", ["target_new", "target_edit"])
def test_a_drive_target_write_answered_401_sends_the_person_to_login(serve, tmp_path, op):
    """A 401 on drive's target write is the login ending, as on its reads: the form's save goes back to Login, and the
    command answers not_logged_in rather than the core's 401 code."""
    from tsb_tui.screens.login import LoginScreen

    class LoginEnded(_serve.ServeApp):
        ended = False  # set once the target to edit is seeded

        def _write_target(self, user, method, tid, body, query):
            if self.ended and method in ("POST", "PUT"):  # the edit's definition read comes here too, and passes
                return self._err(401, "unauthenticated", "log in first")
            return super()._write_target(user, method, tid, body, query)

    async def check():
        server, url = serve(LoginEnded())
        seed_target(url, _serve.USER, {"id": "ended-write", "type": "ssh", "host": "ended.example"})
        server.ended = True
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            if op == "target_new":
                result = await create(rig, id="ended-new", type="ssh", host="ended.example")
            else:
                result = await rig.cmd("target_edit", target="ended-write", name="Ended")
            assert not result["ok"] and result["error"] == "not_logged_in", result
            for _ in range(200):
                if await rig.app_call(lambda: isinstance(rig.app.screen, LoginScreen)):
                    break
                await asyncio.sleep(0.05)
            assert await rig.app_call(lambda: isinstance(rig.app.screen, LoginScreen)), "Login after the 401"
    asyncio.run(check())


def test_a_login_that_ends_while_drive_waits_for_the_catalogue_answers_not_logged_in(serve, tmp_path, monkeypatch):
    """A 401 elsewhere ends the login while drive's target edit waits for the vendor catalogue: Login takes the form
    away, and the command answers that the login changed, with nothing sent, never an internal error."""
    monkeypatch.setattr(_serve, "VENDOR_PROMPT_TEMPLATES", dict(ONE_VENDOR))
    entered, release = threading.Event(), threading.Event()

    class HeldCatalogue(_serve.ServeApp):
        def http(self, method, path, headers, body):
            if method == "GET" and path == "/vendor-prompt-templates":
                entered.set()
                assert release.wait(10)
            return super().http(method, path, headers, body)

    async def check():
        server, url = serve(HeldCatalogue())
        seed_target(url, _serve.USER, {"id": "held-edit", "type": "ssh", "host": "held.example"})
        try:
            async with Rig(url, tmp_path=tmp_path) as rig:
                await rig.login()
                answer = rig.send("target_edit", target="held-edit", name="Held")
                for _ in range(200):
                    if entered.is_set():
                        break
                    await asyncio.sleep(0.05)
                assert entered.is_set(), ("the catalogue read was never sent", answer.done() and answer.result())
                await rig.app_call(rig.app.notify_api_error, ApiError(401, "unauthenticated", "log in first"))
                release.set()
                result = await asyncio.wait_for(answer, 20)
                assert not result["ok"] and result["error"] == "not_logged_in", result
                assert result["why"] == "the login changed", result
                assert not [p for m, p, _b in server.requests if m == "PUT"], "nothing is sent"
        finally:
            release.set()
    asyncio.run(check())


def test_a_form_closed_while_drive_waits_for_the_catalogue_answers_not_available(serve, tmp_path, monkeypatch):
    """A person closes the target form while drive's edit waits for the vendor catalogue, the login unchanged: the
    command answers that the form was closed, with nothing sent, never an internal error."""
    monkeypatch.setattr(_serve, "VENDOR_PROMPT_TEMPLATES", dict(ONE_VENDOR))
    entered, release = threading.Event(), threading.Event()

    class HeldCatalogue(_serve.ServeApp):
        def http(self, method, path, headers, body):
            if method == "GET" and path == "/vendor-prompt-templates":
                entered.set()
                assert release.wait(10)
            return super().http(method, path, headers, body)

    async def check():
        server, url = serve(HeldCatalogue())
        seed_target(url, _serve.USER, {"id": "held-edit", "type": "ssh", "host": "held.example"})
        try:
            async with Rig(url, tmp_path=tmp_path) as rig:
                await rig.login()
                answer = rig.send("target_edit", target="held-edit", name="Held")
                for _ in range(200):
                    if entered.is_set() and await rig.app_call(lambda: isinstance(rig.app.screen, TargetFormScreen)):
                        break
                    await asyncio.sleep(0.05)
                form = await rig.app_call(lambda: rig.app.screen)
                assert entered.is_set() and isinstance(form, TargetFormScreen), (answer.done() and answer.result())
                await rig.app_call(form.action_cancel)  # the person's Cancel
                release.set()
                result = await asyncio.wait_for(answer, 20)
                assert not result["ok"] and result["error"] == "not_available", result
                assert result["why"] == "the target form was closed; nothing was sent", result
                assert not [p for m, p, _b in server.requests if m == "PUT"], "nothing is sent"
        finally:
            release.set()
    asyncio.run(check())


def test_a_refused_drive_edit_leaves_a_form_showing_the_records_effective_pattern(serve, tmp_path, monkeypatch):
    """Drive's edit opens the form as a person's editor does, with the record's effective pattern: a refused edit of a
    target following its vendor leaves a form whose effective line is the template, and Own there starts from it."""
    monkeypatch.setattr(_serve, "VENDOR_PROMPT_TEMPLATES", dict(ONE_VENDOR))

    class RefusesTheWrite(_serve.ServeApp):
        def http(self, method, path, headers, body):
            if method == "PUT" and path == "/targets/vp-follow":
                return 422, [], {"error": {"code": "invalid_request", "message": "refused for the test"}}
            return super().http(method, path, headers, body)

    async def check():
        _server, url = serve(RefusesTheWrite())
        seed_target(url, _serve.USER, {"id": "vp-follow", "type": "ssh", "host": "vp.example",
                                       "vendor": "fixture-vendor"})
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            refused = await rig.cmd("target_edit", target="vp-follow", name="Refused")
            assert not refused["ok"] and refused["error"] == "invalid_request", refused
            form = await rig.app_call(lambda: rig.app.screen)
            assert isinstance(form, TargetFormScreen)
            for _ in range(200):
                if "fixture-vendor" in form._templates:
                    break
                await asyncio.sleep(0.05)
            effective = await rig.app_call(lambda: str(form.query_one("#target-prompt-effective", Static).content))
            assert effective == f"Effective (read-only, never saved) · {ONE_VENDOR['fixture-vendor']}", effective
            await rig.app_call(form.set_prompt_state, PROMPT_OWN)
            typed = await rig.app_call(lambda: form.query_one("#target-prompt-pattern", Input).value)
            assert typed == ONE_VENDOR["fixture-vendor"], "Follow -> Own starts from the template (G11)"
    asyncio.run(check())


def test_a_drive_edit_with_an_own_pattern_set_between_its_reads_shows_the_template(serve, tmp_path, monkeypatch):
    """Drive's edit reads the definition, then the record. An own pattern another client sets between the two is
    the record's effective pattern but not the definition's state: the form left by a refused edit shows the
    vendor's template on its effective line, and Own there starts from the template."""
    monkeypatch.setattr(_serve, "VENDOR_PROMPT_TEMPLATES", dict(ONE_VENDOR))
    between = "between[$]"

    class RefusesTheWrite(_serve.ServeApp):
        def http(self, method, path, headers, body):
            if method == "PUT" and path == "/targets/vp-follow" and body.get("name") == "Refused":
                return 422, [], {"error": {"code": "invalid_request", "message": "refused for the test"}}
            return super().http(method, path, headers, body)

    async def check():
        server, url = serve(RefusesTheWrite())
        seed_target(url, _serve.USER, {"id": "vp-follow", "type": "ssh", "host": "vp.example",
                                       "vendor": "fixture-vendor"})
        read = Client.get_target_definition
        left = [True]

        def read_then_owned(client, tid, *args, **kwargs):
            definition = read(client, tid, *args, **kwargs)
            if tid == "vp-follow" and left:
                left.clear()
                other = Client(url)
                other.login(_serve.USER, _serve.PASSWORD)
                other.replace_target(tid, {**definition, "prompt_pattern": between})
            return definition

        monkeypatch.setattr(Client, "get_target_definition", read_then_owned)
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            refused = await rig.cmd("target_edit", target="vp-follow", name="Refused")
            assert not refused["ok"] and refused["error"] == "invalid_request", refused
            assert server.target_definitions["vp-follow"].get("prompt_pattern") == between, "no write between"
            form = await rig.app_call(lambda: rig.app.screen)
            assert isinstance(form, TargetFormScreen)
            for _ in range(200):
                if "fixture-vendor" in form._templates:
                    break
                await asyncio.sleep(0.05)
            effective = await rig.app_call(lambda: str(form.query_one("#target-prompt-effective", Static).content))
            assert effective == f"Effective (read-only, never saved) · {ONE_VENDOR['fixture-vendor']}", effective
            await rig.app_call(form.set_prompt_state, PROMPT_OWN)
            typed = await rig.app_call(lambda: form.query_one("#target-prompt-pattern", Input).value)
            assert typed == ONE_VENDOR["fixture-vendor"], typed
    asyncio.run(check())


def test_drive_keeps_a_stored_vendor_outside_the_catalogue_and_refuses_another(serve, tmp_path, monkeypatch):
    """A target whose stored vendor this release's catalogue lacks (an import or an older release set it): an edit
    naming that same vendor is the unchanged value and saves, sending no `vendor`; another vendor outside the
    catalogue is `bad_request`, nothing sent."""
    monkeypatch.setattr(_serve, "VENDOR_PROMPT_TEMPLATES", dict(ONE_VENDOR))

    async def check():
        server, url = serve()
        seed_target(url, _serve.USER, {"id": "vp-retired", "type": "ssh", "host": "vp.example",
                                       "vendor": "retired-vendor"})
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            kept = await rig.cmd("target_edit", target="vp-retired", vendor="retired-vendor", name="Kept")
            assert kept["ok"], kept
            body = posted(server, "PUT")[-1]
            assert "vendor" not in body and body["name"] == "Kept", body
            assert server.target_definitions["vp-retired"]["vendor"] == "retired-vendor"
            before = len(server.requests)
            other = await rig.cmd("target_edit", target="vp-retired", vendor="other-retired-vendor")
            assert not other["ok"] and other["error"] == "bad_request", other
            assert other["why"].startswith("vendor"), other
            assert not any(m in ("PUT", "POST") for m, _p, _b in server.requests[before:])
            assert server.target_definitions["vp-retired"]["vendor"] == "retired-vendor"
    asyncio.run(check())


def test_the_guide_refuses_only_another_vendor_outside_the_catalogue_on_an_edit():
    """The guide's `target_edit` row says what the test above pins: a vendor outside the catalogue is refused only
    when it is not the stored one; the stored one named again is kept, with no `vendor` sent."""
    guide = (Path(__file__).resolve().parents[1] / "tsb_tui/drive/GUIDE.md").read_text()
    row = next(line for line in guide.splitlines() if line.startswith("| `target_edit` |"))
    assert "a `vendor` outside the catalogue other than the target's stored one" in row
    assert "the stored vendor named again is the unchanged value, kept with no `vendor` sent" in row
