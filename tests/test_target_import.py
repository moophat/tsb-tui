"""The import screen (target-import): a declared format and a file read only for each request, a preview of what the
core planned, the person's own save or discard, a save that unlocks first, progress and resume by the ID alone, the
import IDs kept across a restart, and drive's `target_import`. Served by the contract's fixture server, its import
answers reshaped where a test needs a failure the fixture never gives on its own."""
from __future__ import annotations

import asyncio
import errno
import http.client
import json
import os
import threading
import time
from types import SimpleNamespace

import pytest
from drive_support import Rig
from import_support import (
    EXPORT_PLAIN,
    EXPORT_WITH_LOGIN,
    TARGET_RIGHTS,
    Reads,
    Sent,
    ShapedImports,
    choose,
    fixture_export,
    live_exports,
    open_import,
    press,
    previewed,
    progress_of,
    rows,
    write_export,
)
from test_vault_unlock import _answer, _prompt
from textual.widgets import Button, Input, RadioButton, RadioSet, Static
from tsb_contract_client import Client, HttpError
from tsbc import _serve
from vault_support import CHAIN
from workspace_support import fixture_login

from tsb_tui.app import TsbTuiApp
from tsb_tui.screens import target_import
from tsb_tui.screens.fleet_view import TAB_TARGETS
from tsb_tui.screens.target_import import TargetImportScreen
from tsb_tui.screens.vault_prompts import InitScreen, PassphraseScreen

FORMATS = ("yaml", "tabby", "securecrt", "mobaxterm")
COMMIT_BUTTONS = {"import-save", "import-save-org", "import-discard", "import-write", "import-org-confirm"}


def unlock_logins(server) -> None:
    server.unlocked.update(server.logins)


def planned(target: dict) -> str:
    """An entry's planned record as its row shows it: type, then the address."""
    user = f"{target['user']}@" if target.get("user") else ""
    port = f":{target['port']}" if target.get("port") else ""
    return f"{target['type']} {user}{target['host']}{port}"


def mapping_cell(mapping: dict | None) -> str:
    if mapping is None:
        return ""
    return f"{mapping['state']} {mapping['reference']}" if "reference" in mapping else mapping["state"]


def detail_cell(issue: dict) -> str:
    parts = ([f"fields {', '.join(issue['fields'])}"] if issue.get("fields") else []) + (
        [f"position {issue['position']}"] if "position" in issue else [])
    return " · ".join(parts)


@pytest.mark.parametrize("fmt", FORMATS)
def test_a_preview_shows_what_the_core_planned(fmt, serve, wait_until, screen_text, monkeypatch, tmp_path):
    """Each of the four fixture exports, declared in its format: the import ID, every entry's locator, change,
    planned target and mapping, every issue and every credential, as the core answered them."""
    sent = Sent(monkeypatch)
    answers = []
    original = Client.preview_import

    def keep_answer(client, *args, **kwargs):
        answer = original(client, *args, **kwargs)
        answers.append(answer)
        return answer

    monkeypatch.setattr(Client, "preview_import", keep_answer)
    path = write_export(tmp_path, fixture_export(fmt), name=f"export.{fmt}")

    async def check():
        _server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            await previewed(pilot, wait_until, screen, path, fmt)
            (answer,) = answers
            assert sent.named("preview_import")[0][0] == [fmt]
            await wait_until(pilot, lambda: answer["import_id"] in screen_text(app), "the import ID drawn")
            assert screen.import_id == answer["import_id"]
            assert rows(screen, "import-entries") == [
                (str(entry["entry"]["index"]), entry["entry"].get("name", ""), entry["change"],
                 entry["target"]["id"], planned(entry["target"]), mapping_cell(entry["mapping"]))
                for entry in answer["targets"]]
            assert rows(screen, "import-issues") == [
                (str(issue["locator"]["index"]), issue["locator"].get("name", ""), issue["kind"], issue["reason"],
                 detail_cell(issue)) for issue in answer["not_carried"]]
            assert rows(screen, "import-credentials") == [
                (item["reference"], item["kind"], item["login_name"], ", ".join(item["target_ids"]))
                for item in answer["credentials"]]
            assert answer["targets"], "the fixture plans at least one target"

    asyncio.run(check())


def test_the_format_is_declared_never_guessed(serve, wait_until, monkeypatch, tmp_path):
    """Nothing is selected at first and Preview waits for a format; a file named hosts.yaml, declared Tabby, is sent as
    `tabby`, and the core's 422 import_format_unsupported names the declared format and leaves the choice open."""
    sent = Sent(monkeypatch)
    path = write_export(tmp_path, fixture_export("yaml"), name="hosts.yaml")

    async def check():
        _server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            formats = screen.query_one("#import-format", RadioSet)
            assert formats.pressed_button is None
            screen.query_one("#import-path", Input).value = str(path)
            await pilot.pause()
            assert screen.query_one("#import-preview", Button).disabled
            await choose(pilot, screen, path, "tabby")
            assert not screen.query_one("#import-preview", Button).disabled
            await press(pilot, wait_until, screen, "import-preview", then="choose")
            assert [args for args, _ in sent.named("preview_import")] == [["tabby"]]
            assert "Tabby" in screen.error_text and "format" in screen.error_text
            assert not formats.disabled and not screen.query_one("#import-preview", Button).disabled
            await choose(pilot, screen, path, "yaml")
            await press(pilot, wait_until, screen, "import-preview", then="preview")
            assert [args for args, _ in sent.named("preview_import")] == [["tabby"], ["yaml"]]

    asyncio.run(check())


@pytest.mark.parametrize("choice", ["save", "discard"])
def test_no_credential_choice_is_made_for_the_person(choice, serve, wait_until, monkeypatch, tmp_path):
    """A preview that lists credentials: no Save or Discard has the focus, Enter commits nothing, and the commit carries
    the choice the person pressed."""
    sent = Sent(monkeypatch)
    path = write_export(tmp_path)

    async def check():
        server, url = serve(ShapedImports())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            unlock_logins(server)
            await previewed(pilot, wait_until, screen, path)
            assert rows(screen, "import-credentials")
            assert app.focused is None or app.focused.id not in COMMIT_BUTTONS
            for _ in range(3):
                await pilot.press("enter")
                await pilot.pause(0.1)
            assert sent.named("commit_import") == [] and screen.view == "preview"
            await press(pilot, wait_until, screen, f"import-{choice}", then="result")
            ((_, kwargs),) = sent.named("commit_import")
            assert kwargs["credential_choice"] == choice
            assert kwargs.get("credential_destination") is None and kwargs.get("unlock_class") is None

    asyncio.run(check())


def test_discard_writes_abort_answers_aborted_and_a_spent_token_offers_a_new_preview(
        serve, wait_until, screen_text, monkeypatch, tmp_path):
    """Discard writes the targets and says the credential was discarded; Abort answers `aborted`; a commit of a preview
    aborted meanwhile (C1/target-import-abort) shows the stale answer and offers a new preview."""
    sent = Sent(monkeypatch)
    path = write_export(tmp_path)
    tokens = []
    original = Client.preview_import

    def keep_token(client, *args, **kwargs):
        answer = original(client, *args, **kwargs)
        tokens.append(answer["preview_token"])
        return answer

    monkeypatch.setattr(Client, "preview_import", keep_token)

    async def check():
        server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            await previewed(pilot, wait_until, screen, path)
            planned = [row[3] for row in rows(screen, "import-entries")]
            await press(pilot, wait_until, screen, "import-discard", then="result")
            assert all(target_id in server.targets for target_id in planned)
            await wait_until(pilot, lambda: "Credentials: discard" in screen_text(app), "the result drawn")
            app.pop_screen()

            screen = await open_import(app, pilot, wait_until, login=False)
            await previewed(pilot, wait_until, screen, path)
            await press(pilot, wait_until, screen, "import-abort", then="result")
            await wait_until(pilot, lambda: "Aborted" in screen_text(app), "the abort drawn")
            assert [args for args, _ in sent.named("abort_import")] == [[tokens[-1]]]
            app.pop_screen()

            screen = await open_import(app, pilot, wait_until, login=False)
            await previewed(pilot, wait_until, screen, path)
            other = Client(url)
            other.login(_serve.USER, _serve.PASSWORD)
            assert other.abort_import(tokens[-1])["outcome"] == "aborted"
            await press(pilot, wait_until, screen, "import-discard", then="choose")
            assert "Preview again" in screen.error_text
            await press(pilot, wait_until, screen, "import-preview", then="preview")

    asyncio.run(check())


def test_a_save_on_a_locked_vault_unlocks_and_reads_the_file_again(serve, wait_until, monkeypatch, tmp_path):
    """A save answered 409 vault_locked forgets the export, brings up the passphrase, holds no export while it is up,
    and after the unlock reads the file again and sends the commit again."""
    sent = Sent(monkeypatch)
    reads = Reads(monkeypatch, tracked=True)
    path = write_export(tmp_path)

    async def check():
        server, url = serve(ShapedImports())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            await previewed(pilot, wait_until, screen, path)
            assert reads.count == 1
            screen.query_one("#import-save", Button).press()
            await _prompt(app, pilot, wait_until)
            assert isinstance(app.screen, PassphraseScreen)
            assert reads.count == 2 and live_exports() == 0
            await _answer(app, pilot, CHAIN.passphrase)
            await wait_until(pilot, lambda: app.screen is screen and screen.view == "result" and not screen.busy,
                             "the result after the unlock", timeout_s=20)
            assert reads.count == 3 and live_exports() == 0
            assert [kwargs["credential_choice"] for _, kwargs in sent.named("commit_import")] == ["save", "save"]
            assert server.creds.get(_serve.USER)

    asyncio.run(check())


def test_a_save_on_a_vault_never_initialised_offers_initialisation(serve, wait_until, monkeypatch, tmp_path):
    """409 vault_not_initialized goes through the same flow, which offers initialisation; cancelling it sends
    nothing more."""
    sent = Sent(monkeypatch)
    path = write_export(tmp_path)

    async def check():
        server, url = serve(ShapedImports())
        server.vault_users.clear()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            await previewed(pilot, wait_until, screen, path)
            screen.query_one("#import-save", Button).press()
            await _prompt(app, pilot, wait_until, kind=InitScreen)
            await pilot.press("escape")
            await wait_until(pilot, lambda: app.screen is screen and not screen.busy, "back on the preview")
            assert len(sent.named("commit_import")) == 1
            assert screen.view == "preview" and screen.error_text

    asyncio.run(check())


def test_progress_is_shown_and_resume_sends_the_import_id_alone(serve, wait_until, screen_text, monkeypatch, tmp_path):
    """A 503 carrying import_progress shows each stage and offers Resume, which sends `{"action": "resume",
    "import_id": …}` and nothing else; a 503 without progress says no effect is known and keeps the preview, whose
    commit can be sent again."""
    sent = Sent(monkeypatch)
    path = write_export(tmp_path, EXPORT_PLAIN)
    late = {"progress": True}

    def shape(action, status, headers, body):
        if action == "commit" and status == 200:
            if late["progress"]:
                return server.error(503, "inventory_unavailable", progress_of(body))
            return server.error(503, "inventory_unavailable")
        return status, headers, body

    async def check():
        nonlocal server
        server, url = serve(ShapedImports(shape))
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            await previewed(pilot, wait_until, screen, path)
            written = [row[3] for row in rows(screen, "import-entries")]
            await press(pilot, wait_until, screen, "import-write", then="progress")
            await wait_until(pilot, lambda: "Effects known: yes" in screen_text(app), "the progress drawn")
            text = screen_text(app)
            for line in ("Credentials stored: none", f"Targets written: {len(written)}", "Mapping: not_requested",
                         "Audit: complete", "Index: pending", "Effects known: yes"):
                assert line in text, line
            await press(pilot, wait_until, screen, "import-resume", then="result")
            assert server.resume_bodies == [{"action": "resume", "import_id": screen.import_id}]
            assert sent.named("resume_import") == [([screen.import_id], {})]
            app.pop_screen()

            late["progress"] = False
            path.write_bytes(EXPORT_PLAIN.replace(b"lab-c", b"lab-d"))
            screen = await open_import(app, pilot, wait_until, login=False)
            await previewed(pilot, wait_until, screen, path)
            await press(pilot, wait_until, screen, "import-write", then="preview")
            assert "No effect is known" in screen.error_text

    server = None
    asyncio.run(check())


def test_a_conflict_offers_to_resume_the_unfinished_import(serve, wait_until, screen_text, monkeypatch, tmp_path):
    """409 import_conflict naming another unfinished import of the caller: its ID and progress are shown, and Resume
    resumes that import."""
    path = write_export(tmp_path, EXPORT_PLAIN)
    earlier = {}

    def shape(action, status, headers, body):
        if action == "commit" and earlier.get("result") is not None:
            result = earlier["result"]
            return server.error(409, "import_conflict", progress_of(result, audit="unknown", index="unknown",
                                                                     effects_known=False))
        return status, headers, body

    async def check():
        nonlocal server
        server, url = serve(ShapedImports(shape))
        other = Client(url)
        other.login(_serve.USER, _serve.PASSWORD)
        preview = other.preview_import("tabby", EXPORT_WITH_LOGIN)
        earlier["result"] = other.commit_import(preview["preview_token"], "tabby", EXPORT_WITH_LOGIN,
                                                credential_choice="discard")
        unfinished = earlier["result"]["import_id"]
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            await previewed(pilot, wait_until, screen, path)
            own = screen.import_id
            await press(pilot, wait_until, screen, "import-write", then="progress")
            await wait_until(pilot, lambda: unfinished in screen_text(app), "the unfinished import drawn")
            assert unfinished != own
            assert f"Targets written: {len(earlier['result']['targets'])}" in screen_text(app)
            await press(pilot, wait_until, screen, "import-resume", then="result")
            assert server.resume_bodies == [{"action": "resume", "import_id": unfinished}]

    server = None
    asyncio.run(check())


def test_ambiguous_is_rendered_in_a_preview_mapping_and_a_result_mapping(
        serve, wait_until, screen_text, monkeypatch, tmp_path):
    """No core produces `ambiguous` in this release; when an answer carries it, the preview row and the result say
    so."""
    path = write_export(tmp_path)

    def shape(action, status, headers, body):
        if status == 200 and action == "preview":
            for entry in body["targets"]:
                if entry["mapping"] is not None:
                    entry["mapping"] = {"state": "ambiguous"}
        if status == 200 and action == "commit":
            body["credentials"]["mappings"] = [{"target_id": body["targets"][0]["id"], "state": "ambiguous"}]
        return status, headers, body

    async def check():
        server, url = serve(ShapedImports(shape))
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            unlock_logins(server)
            await previewed(pilot, wait_until, screen, path)
            assert "ambiguous" in [row[5] for row in rows(screen, "import-entries")]
            await press(pilot, wait_until, screen, "import-save", then="result")
            await wait_until(pilot, lambda: "ambiguous" in screen_text(app), "the result's mapping drawn")

    asyncio.run(check())


def test_an_own_import_sends_its_share_list_and_a_shared_one_none(serve, wait_until, monkeypatch, tmp_path):
    """Own is preselected for a login holding both rights; its list always names the caller first; Shared sends no
    `share`, at preview and at commit alike."""
    sent = Sent(monkeypatch)
    path = write_export(tmp_path, EXPORT_PLAIN)

    async def check():
        _server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            assert screen.query_one("#import-kind-own", RadioButton).value
            await previewed(pilot, wait_until, screen, path, share=_serve.PEER)
            await press(pilot, wait_until, screen, "import-write", then="result")
            app.pop_screen()
            path.write_bytes(EXPORT_PLAIN.replace(b"lab-c", b"lab-e"))
            screen = await open_import(app, pilot, wait_until, login=False)
            await previewed(pilot, wait_until, screen, path, kind="shared")
            await press(pilot, wait_until, screen, "import-write", then="result")
        shares = [kwargs.get("share") for name, _, kwargs in sent.calls if name in ("preview_import", "commit_import")]
        assert shares == [[_serve.USER, _serve.PEER]] * 2 + [None] * 2

    asyncio.run(check())


def test_one_write_right_fixes_the_kind(serve, wait_until, tmp_path):
    """With `target.private` alone the import is own, shown and not offered as a choice."""

    async def check():
        _server, url = serve(ShapedImports(held={_serve.USER: ("target.private",)}))
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            assert not screen.query("#import-kind") and screen.query("#import-kind-fixed")
            assert screen.query_one("#import-share-box").display

    asyncio.run(check())


def test_counts_come_first_and_the_filter_narrows_the_list(serve, wait_until, screen_text, monkeypatch, tmp_path):
    """Counts of create, update, skipped (row issues) and credentials; the filter matches the name, the source
    reference and the planned target ID, case-insensitively, in the core's order."""
    path = write_export(tmp_path)

    async def check():
        _server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            await previewed(pilot, wait_until, screen, path)
            await wait_until(pilot, lambda: "2 to create · 0 to update · 1 skipped · 1 credential" in screen_text(app),
                             "the counts drawn")
            entries = rows(screen, "import-entries")
            filtering = screen.query_one("#import-filter", Input)
            for typed, wanted in (("lab a", ["Lab A"]), ("LAB-B", ["Lab B"]), (entries[1][3][:12], ["Lab B"]),
                                  ("", ["Lab A", "Lab B"]), ("nothing", [])):
                filtering.value = typed
                await pilot.pause()
                assert [row[1] for row in rows(screen, "import-entries")] == wanted, typed

    asyncio.run(check())


def test_save_to_org_is_offered_to_vault_admins_and_asks_the_class_with_none_chosen(
        serve, wait_until, monkeypatch, tmp_path):
    """Save, Save to org…, Discard and Abort, none preselected; Save to org… asks the unlock class with none chosen,
    and the commit carries the class picked. A login without vault.admin is not offered Save to org…."""
    sent = Sent(monkeypatch)
    path = write_export(tmp_path)

    async def check():
        server, url = serve(ShapedImports())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            unlock_logins(server)
            await previewed(pilot, wait_until, screen, path)
            assert all(screen.query(f"#{button}") for button in
                       ("import-save", "import-save-org", "import-discard", "import-abort"))
            screen.query_one("#import-save-org", Button).press()
            await wait_until(pilot, lambda: screen.view == "org-class", "the class choice")
            assert screen.query_one("#import-class", RadioSet).pressed_button is None
            assert screen.query_one("#import-org-confirm", Button).disabled
            await pilot.press("enter")
            await pilot.pause(0.1)
            assert sent.named("commit_import") == []
            screen.query_one("#import-class-broker_unlocked", RadioButton).value = True
            await pilot.pause()
            await press(pilot, wait_until, screen, "import-org-confirm", then="result")
            ((_, kwargs),) = sent.named("commit_import")
            assert (kwargs["credential_choice"], kwargs["credential_destination"], kwargs["unlock_class"]) == (
                "save", "org", "broker_unlocked")

        server, url = serve(ShapedImports(held={_serve.USER: TARGET_RIGHTS}))
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            await previewed(pilot, wait_until, screen, path)
            assert screen.query("#import-save") and not screen.query("#import-save-org")

    asyncio.run(check())


def test_a_file_swapped_for_a_pipe_after_its_check_is_refused_without_waiting(monkeypatch, tmp_path):
    """The file checked is the file read: a regular file replaced by a link to a pipe between the check and the open
    is refused as not a file, at once, rather than leaving the read waiting for a writer (and the screen busy)."""
    export = write_export(tmp_path, EXPORT_PLAIN)
    pipe = tmp_path / "pipe"
    os.mkfifo(pipe)
    stat_path, swapped = os.stat, []

    def stat_then_swap(path, *args, **kwargs):
        info = stat_path(path, *args, **kwargs)
        if os.fspath(path) == str(export) and not swapped:
            swapped.append(True)
            export.unlink()
            export.symlink_to(pipe)
        return info

    monkeypatch.setattr(os, "stat", stat_then_swap)
    outcome: dict[str, object] = {}

    def read() -> None:
        try:
            outcome["data"] = target_import.read_export(export, 1 << 20)
        except target_import.ExportRefused as exc:
            outcome["refused"] = str(exc)

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    reader.join(5)
    waiting = reader.is_alive()
    if waiting:  # end the stuck open and read: a writer comes and goes
        with open(pipe, "wb"):
            pass
        reader.join(5)
    assert swapped and not waiting, "the read waited on a pipe swapped in after the check"
    assert outcome == {"refused": "That path is not a file: name the export file itself."}


def test_a_file_over_the_cap_is_refused_before_it_is_read(serve, wait_until, monkeypatch, tmp_path):
    """`import.max_file_bytes` bounds the read: a larger file is refused with fixed text and nothing is sent."""
    sent = Sent(monkeypatch)
    monkeypatch.setenv("TSB_TUI_IMPORT_MAX_FILE_BYTES", "64")
    path = write_export(tmp_path, EXPORT_PLAIN)
    assert len(EXPORT_PLAIN) > 64

    async def check():
        _server, url = serve()
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            await choose(pilot, screen, path, "tabby")
            await press(pilot, wait_until, screen, "import-preview", then="choose")
            assert "import.max_file_bytes" in screen.error_text
            assert sent.calls == []

    asyncio.run(check())


def test_a_committed_import_id_is_kept_until_a_complete_result(serve, wait_until, tmp_path):
    """The ID is kept once a commit was sent, survives a new screen (Resume import… lists it), and goes with the
    written result; a kept ID whose resume is answered stale goes too. A preview alone keeps nothing."""
    path = write_export(tmp_path, EXPORT_PLAIN)

    def shape(action, status, headers, body):
        if action == "commit" and status == 200:
            return server.error(503, "inventory_unavailable", progress_of(body))
        return status, headers, body

    async def check():
        nonlocal server
        server, url = serve(ShapedImports(shape))
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            await previewed(pilot, wait_until, screen, path)
            assert target_import.kept_imports(app) == []
            await press(pilot, wait_until, screen, "import-write", then="progress")
            committed = screen.import_id
            assert target_import.kept_imports(app) == [committed]
            app.pop_screen()

            gone = "imp-" + "a" * 25 + "a"
            target_import.keep_import(app, gone)
            screen = await open_import(app, pilot, wait_until, login=False, resume=True)
            assert screen.view == "resume"
            assert screen.kept_shown() == [committed, gone]
            screen.query_one("#import-resume-id", Input).value = gone
            await press(pilot, wait_until, screen, "import-resume-go")
            assert target_import.kept_imports(app) == [committed]
            screen.query_one("#import-resume-id", Input).value = committed
            await press(pilot, wait_until, screen, "import-resume-go", then="result")
            assert target_import.kept_imports(app) == []

    server = None
    asyncio.run(check())


@pytest.mark.parametrize("step", ["commit", "resume", "abort"])
def test_an_outcome_this_tui_does_not_know_is_not_taken_as_written_and_keeps_the_id(
        step, serve, wait_until, tmp_path):
    """The core answers 200 with an outcome other than `written` or `aborted`: the result says nothing is taken as
    written and the ID stays kept, for a commit, a resume and an abort alike (a consumer infers no success from an
    unknown response value)."""
    path = write_export(tmp_path, EXPORT_PLAIN)
    committed = {}

    def shape(action, status, headers, body):
        if step == "resume" and action == "commit" and status == 200:
            return server.error(503, "inventory_unavailable", progress_of(body))
        if step == "abort" and action == "commit":
            committed["import_id"] = body["import_id"]
            return server.error(422, "invalid_request")  # refused, the preview held: its ID kept (G18)
        if step == "abort" and action == "abort":
            return 200, [], {"outcome": "pending", "import_id": committed["import_id"], "targets": []}
        if action == step and status == 200:
            return status, headers, {**body, "outcome": "pending"}
        return status, headers, body

    async def check():
        nonlocal server
        server, url = serve(ShapedImports(shape))
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            await previewed(pilot, wait_until, screen, path)
            import_id = screen.import_id
            if step == "commit":
                await press(pilot, wait_until, screen, "import-write", then="result")
            elif step == "abort":
                await press(pilot, wait_until, screen, "import-write", then="preview")
                assert next_start(app) == [import_id]
                await press(pilot, wait_until, screen, "import-abort", then="result")
            else:
                await press(pilot, wait_until, screen, "import-write", then="progress")
                app.pop_screen()
                screen = await open_import(app, pilot, wait_until, login=False, resume=True)
                screen.query_one("#import-resume-id", Input).value = import_id
                await press(pilot, wait_until, screen, "import-resume-go", then="result")
            result = str(screen.query_one("#import-result", Static).content)
            assert result == (f"Import {import_id}: the core answered an outcome this TUI does not know (pending). "
                              "Nothing is taken as written, and its ID stays kept for Resume import…."), result
            assert next_start(app) == [import_id]

    server = None
    asyncio.run(check())


def next_start(app) -> list[str]:
    """The import IDs a TUI started again would find for this core and login: the state file on disk, read anew."""
    return target_import.kept_imports(SimpleNamespace(_broker_url=app._broker_url, username=app.username))


def test_a_keep_and_a_forget_from_two_threads_lose_neither_update(monkeypatch):
    """A commit's worker keeps its ID while a background abort forgets another one on the event loop: each change to
    the state file is whole, so the forgotten ID stays gone and the kept one stays kept."""
    login = SimpleNamespace(_broker_url="https://core.example", username="fixture-user")
    target_import.keep_import(login, "imp-left")
    writing, go_on = threading.Event(), threading.Event()
    write = target_import._write_state

    def held(state):
        if threading.current_thread().name == "keeper":
            writing.set()
            assert go_on.wait(10)
        write(state)

    monkeypatch.setattr(target_import, "_write_state", held)
    keeper = threading.Thread(target=target_import.keep_import, args=(login, "imp-committed"), name="keeper")
    keeper.start()
    assert writing.wait(10)
    forgetter = threading.Thread(target=target_import.forget_import, args=(login, "imp-left"), name="forgetter")
    forgetter.start()
    forgetter.join(0.5)  # with nothing ordering the two, the forget reads the file before the keep has written it
    go_on.set()
    keeper.join(10)
    forgetter.join(10)
    assert target_import.kept_imports(login) == ["imp-committed"]


def test_the_import_id_is_on_disk_before_the_commit_is_answered(serve, wait_until, tmp_path):
    """The ID is written before the commit leaves: while the core holds the commit (its receipt may already be
    recorded) without answering, the state file already names it, so a TUI killed at that moment finds the import
    again at its next start. The written answer then removes it."""
    path = write_export(tmp_path, EXPORT_PLAIN)
    arrived, release = threading.Event(), threading.Event()

    def shape(action, status, headers, body):
        if action == "commit":
            arrived.set()
            release.wait(30)
        return status, headers, body

    async def check():
        _server, url = serve(ShapedImports(shape))
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            await previewed(pilot, wait_until, screen, path)
            import_id = screen.import_id
            try:
                screen.query_one("#import-write", Button).press()
                await wait_until(pilot, arrived.is_set, "the commit held at the core")
                assert next_start(app) == [import_id]
            finally:
                release.set()
            await wait_until(pilot, lambda: screen.view == "result" and not screen.busy, "the written result")
            assert next_start(app) == []

    asyncio.run(check())


def test_the_unlock_class_is_asked_with_none_chosen_each_time(serve, wait_until, tmp_path):
    """Save to org… asks the class afresh every time: a class picked, then Back or Esc, and the question opens again
    with none chosen and its confirm disabled."""
    path = write_export(tmp_path)

    async def check():
        server, url = serve(ShapedImports())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            unlock_logins(server)
            await previewed(pilot, wait_until, screen, path)
            for leave in ("import-org-back", "escape"):
                screen.query_one("#import-save-org", Button).press()
                await wait_until(pilot, lambda: screen.view == "org-class", "the class question")
                screen.query_one("#import-class-user_unlocked", RadioButton).value = True
                await wait_until(pilot, lambda: not screen.query_one("#import-org-confirm", Button).disabled,
                                 "a class chosen")
                if leave == "escape":
                    await pilot.press("escape")
                else:
                    screen.query_one(f"#{leave}", Button).press()
                await wait_until(pilot, lambda: screen.view == "preview", "back on the preview")
                screen.query_one("#import-save-org", Button).press()
                await wait_until(pilot, lambda: screen.view == "org-class", "the class question again")
                await pilot.pause()
                assert screen.query_one("#import-class", RadioSet).pressed_button is None, leave
                assert not any(button.value for button in screen.query("#import-class RadioButton")), leave
                assert screen.query_one("#import-org-confirm", Button).disabled, leave
                screen.query_one("#import-org-back", Button).press()
                await wait_until(pilot, lambda: screen.view == "preview", "back on the preview")

    asyncio.run(check())


def test_a_quit_abort_answered_aborted_forgets_the_kept_import_id(serve, wait_until, tmp_path):
    """A commit the core refused keeps its ID (vault_locked here); quitting then aborts the preview, and the aborted
    answer removes the ID from the state file."""
    path = write_export(tmp_path)

    async def check():
        server, url = serve(ShapedImports())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            await previewed(pilot, wait_until, screen, path)
            import_id = screen.import_id
            answer = await screen.commit("save", unlock=False)
            assert answer.code == "vault_locked" and screen.holds_preview
            assert next_start(app) == [import_id]
            await app.action_quit()
        assert (_serve.USER, import_id) in server.import_aborted
        assert next_start(app) == []

    asyncio.run(check())


@pytest.mark.parametrize("words", ["from-the-os", "strerror-from-the-raiser", "none-from-the-os"])
def test_a_state_file_that_cannot_be_written_keeps_no_export_alive(words, serve, wait_until, monkeypatch, tmp_path):
    """A state file that refuses the ID (its replace fails) is told in a warning naming the ID, and when the person is
    told, the commit answered, nothing reaches the export: of the error that met the commit's bytes only its type and
    the OS's table text for its errno are kept, never the exception, its traceback, a frame, its text or its strerror
    (both the raiser's to write); an error without an errno is told in fixed words."""
    reads = Reads(monkeypatch, tracked=True)
    path = write_export(tmp_path, EXPORT_PLAIN)
    told: list[tuple[str, int]] = []
    raised_text = "text a raiser put in the error, not the OS"

    def refuse(_src, _dst):
        if words == "from-the-os":
            raise PermissionError(errno.EACCES, "Permission denied")
        if words == "strerror-from-the-raiser":
            raise PermissionError(errno.EACCES, raised_text)
        raise OSError(raised_text)

    async def check():
        _server, url = serve(ShapedImports())
        app = TsbTuiApp(url)
        notify = app.notify

        def counted(message, *args, **kwargs):
            if kwargs.get("title") == "import":
                told.append((message, live_exports()))
            return notify(message, *args, **kwargs)

        app.notify = counted
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            await previewed(pilot, wait_until, screen, path)
            import_id = screen.import_id
            monkeypatch.setattr(os, "replace", refuse)
            await press(pilot, wait_until, screen, "import-write", then="result")
            ((message, alive),) = [(text, alive) for text, alive in told if import_id in text]
            if words != "none-from-the-os":
                assert "(PermissionError: Permission denied)" in message and raised_text not in message, message
            else:
                assert "(the state file could not be written)" in message and raised_text not in message, message
            assert alive == 0, "the warning is raised while an object still reaches the export"
            assert reads.count == 2 and live_exports() == 0

    asyncio.run(check())


@pytest.mark.parametrize("step", ["preview", "commit", "commit-recorded"])
def test_a_request_that_crashes_keeps_no_export_and_previews_again(step, serve, wait_until, monkeypatch, tmp_path):
    """An exception the request has no answer for (a TypeError in the client) is not an answer: only its type is
    kept, on the failure line, no export is held, and the chooser, its path and format still filled, previews
    again. A commit that crashed drops its preview and sends the abort behind: answered aborted, the ID kept before
    the commit left goes (nothing was recorded); refused as a conflict because the core recorded the commit (an abort
    never undoes one), the ID stays and the person is told the import may have been written and Resume finishes it."""
    reads = Reads(monkeypatch, tracked=True)
    path = write_export(tmp_path, EXPORT_PLAIN)
    name = "preview_import" if step == "preview" else "commit_import"
    original = getattr(Client, name)
    crashes = [TypeError("the client met a value it cannot send")]

    def crashing(client, *args, **kwargs):
        if not crashes:
            return original(client, *args, **kwargs)
        if step == "commit-recorded":
            original(client, *args, **kwargs)
        raise crashes.pop()  # popped: the test itself keeps no reference to the raised exception

    monkeypatch.setattr(Client, name, crashing)
    line = "The import request failed: TypeError. Nothing was confirmed; preview again."

    async def check():
        server, url = serve(ShapedImports())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            if step == "preview":
                await choose(pilot, screen, path, "tabby")
                await press(pilot, wait_until, screen, "import-preview", then="choose")
            else:
                await previewed(pilot, wait_until, screen, path)
                import_id = screen.import_id
                await press(pilot, wait_until, screen, "import-write", then="choose")
                assert not screen.holds_preview
            assert screen.error_text == line
            assert live_exports() == 0
            assert screen.query_one("#import-path", Input).value == str(path)
            assert screen.query_one("#import-format-tabby", RadioButton).value
            if step == "commit":
                await wait_until(pilot, lambda: (_serve.USER, import_id) in server.import_aborted, "the abort")
                await wait_until(pilot, lambda: next_start(app) == [], "the aborted ID forgotten")
            elif step == "commit-recorded":
                written = (f"Import {import_id} may have been written before the request failed. Use Resume "
                           "import… to finish it.")
                await wait_until(pilot, lambda: any(note.message == written for note in app._notifications),
                                 "the abort refused, said as a possibly written import")
                assert not any("was not aborted" in note.message for note in app._notifications)
                assert (_serve.USER, import_id) not in server.import_aborted
                assert next_start(app) == [import_id]
            await press(pilot, wait_until, screen, "import-preview", then="preview")
            assert screen.holds_preview and live_exports() == 0
            assert reads.count == (2 if step == "preview" else 3)

    asyncio.run(check())


EXPORT_MARKS = ("profiles:", "lab-c.invalid")  # in the export's bytes, never in a line the screen draws of a crash


def _crash_with_the_export(monkeypatch, names, raiser=lambda export: ValueError(export)):
    """The client raises an exception whose words are the export it was given (`raiser` builds it, or raises it),
    once per request named."""
    for name in names:
        original = getattr(Client, name)
        left = [True]

        def crashing(client, *args, _original=original, _left=left, **kwargs):
            if not _left:
                return _original(client, *args, **kwargs)
            _left.clear()
            export = next(arg for arg in args if isinstance(arg, bytes))
            raise raiser(export)

        monkeypatch.setattr(Client, name, crashing)


@pytest.mark.parametrize("step", ["preview", "commit"])
def test_a_crash_that_carries_the_export_shows_only_its_type(step, serve, wait_until, monkeypatch, tmp_path):
    """An exception the client raises with the export in it is named by its type alone: no byte of the export reaches
    the failure line or a toast, and no export is held after it."""
    reads = Reads(monkeypatch, tracked=True)
    path = write_export(tmp_path, EXPORT_PLAIN)
    _crash_with_the_export(monkeypatch, ["preview_import" if step == "preview" else "commit_import"])

    async def check():
        _server, url = serve(ShapedImports())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            if step == "preview":
                await choose(pilot, screen, path, "tabby")
                await press(pilot, wait_until, screen, "import-preview", then="choose")
            else:
                await previewed(pilot, wait_until, screen, path)
                await press(pilot, wait_until, screen, "import-write", then="choose")
            assert screen.error_text == "The import request failed: ValueError. Nothing was confirmed; preview again."
            told = [screen.error_text, *(str(note.message) for note in app._notifications)]
            assert not [mark for mark in EXPORT_MARKS for text in told if mark in text], told
            assert live_exports() == 0
            assert reads.count == (1 if step == "preview" else 2)

    asyncio.run(check())


def test_drive_answers_a_crash_that_carries_the_export_with_its_type_only(serve, tmp_path, monkeypatch):
    """Under drive the same crash answers `request_failed` naming the type alone: no byte of the export in the
    answer."""
    path = write_export(tmp_path, EXPORT_PLAIN)
    _crash_with_the_export(monkeypatch, ["preview_import", "commit_import"])
    line = "The import request failed: ValueError. Nothing was confirmed; preview again."

    async def check():
        _server, url = serve(ShapedImports())
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            crashed = await drive_import(rig, step="preview", path=str(path), format="tabby")
            assert not crashed["ok"] and crashed["why"] == line, crashed
            assert not [mark for mark in EXPORT_MARKS if mark in json.dumps(crashed)], crashed
            assert (await drive_import(rig, step="preview", path=str(path), format="tabby"))["ok"]
            crashed = await drive_import(rig, step="commit")
            assert not crashed["ok"] and crashed["why"] == line, crashed
            assert not [mark for mark in EXPORT_MARKS if mark in json.dumps(crashed)], crashed

    asyncio.run(check())


def _failing(kind: str):
    """A failed request, as a client may raise it, its words holding the export: an `OSError` with or without an
    errno, and an `HttpError` raised over its cause (`from None`, the cause kept as the context), or with none."""
    def raiser(export: bytes) -> BaseException:
        if kind == "oserror":
            return OSError(export)
        if kind == "oserror-strerror":
            return OSError(errno.EPIPE, "Broken pipe", export)
        if kind == "oserror-eio-export":
            return OSError(errno.EIO, export.decode())  # its strerror is whatever the raiser wrote: the export
        cause = {"http-oserror-cause": ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused", export),
                 "http-oserror-cause-export": ConnectionRefusedError(errno.ECONNREFUSED, export.decode()),
                 "http-other-cause": http.client.BadStatusLine(repr(export)),
                 "http-no-cause": None}[kind]
        if cause is None:
            return HttpError(f"POST /targets/import: {export!r}")
        try:
            raise cause
        except (OSError, http.client.HTTPException):  # as the transport catches it
            raise HttpError(f"POST /targets/import: {type(cause).__name__}: {cause}") from None
    return raiser


FAILED = "the request failed and its outcome is unknown"  # a POST may be recorded before its answer is lost
FAILED_WORDS = {"oserror": FAILED,
                "oserror-strerror": f"{FAILED}: BrokenPipeError: Broken pipe",
                "oserror-eio-export": f"{FAILED}: OSError: Input/output error",
                "http-oserror-cause": f"{FAILED}: ConnectionRefusedError: Connection refused",
                "http-oserror-cause-export": f"{FAILED}: ConnectionRefusedError: Connection refused",
                "http-other-cause": f"{FAILED}: BadStatusLine",
                "http-no-cause": FAILED}


@pytest.mark.parametrize("kind", list(FAILED_WORDS))
@pytest.mark.parametrize("step", ["preview", "commit"])
def test_a_request_that_failed_is_told_with_no_byte_of_the_export(step, kind, serve, wait_until, monkeypatch,
                                                                    tmp_path):
    """A request that carried the export and failed is told in neutral words (the core may have recorded it before
    its answer was lost), with its type, or its cause's, and the OS's own table text for its errno; never the
    exception's text or its strerror, which the raiser writes. No byte of the export reaches the screen, and none is
    held after."""
    reads = Reads(monkeypatch, tracked=True)
    path = write_export(tmp_path, EXPORT_PLAIN)
    _crash_with_the_export(monkeypatch, ["preview_import" if step == "preview" else "commit_import"], _failing(kind))
    words = FAILED_WORDS[kind]

    async def check():
        _server, url = serve(ShapedImports())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            if step == "preview":
                await choose(pilot, screen, path, "tabby")
                await press(pilot, wait_until, screen, "import-preview", then="choose")
                assert screen.error_text == words
            else:
                await previewed(pilot, wait_until, screen, path)
                await press(pilot, wait_until, screen, "import-write", then="preview")
                assert screen.error_text.startswith(f"The core did not answer ({words}): "), screen.error_text
            told = [screen.error_text, *(str(note.message) for note in app._notifications)]
            assert not [mark for mark in EXPORT_MARKS for text in told if mark in text], told
            assert live_exports() == 0
            assert reads.count == (1 if step == "preview" else 2)

    asyncio.run(check())


def test_drive_answers_a_request_that_failed_with_no_byte_of_the_export(serve, tmp_path, monkeypatch):
    """Under drive the same failures answer `request_failed` with the same words: no byte of the export."""
    path = write_export(tmp_path, EXPORT_PLAIN)
    _crash_with_the_export(monkeypatch, ["preview_import"], _failing("http-oserror-cause-export"))
    _crash_with_the_export(monkeypatch, ["commit_import"], _failing("oserror-eio-export"))

    async def check():
        _server, url = serve(ShapedImports())
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            unsent = await drive_import(rig, step="preview", path=str(path), format="tabby")
            assert not unsent["ok"] and unsent["error"] == "request_failed", unsent
            assert unsent["why"] == FAILED_WORDS["http-oserror-cause-export"], unsent
            assert not [mark for mark in EXPORT_MARKS if mark in json.dumps(unsent)], unsent
            assert (await drive_import(rig, step="preview", path=str(path), format="tabby"))["ok"]
            unsent = await drive_import(rig, step="commit")
            assert not unsent["ok"] and unsent["error"] == "request_failed", unsent
            assert unsent["why"] == FAILED_WORDS["oserror-eio-export"], unsent
            assert not [mark for mark in EXPORT_MARKS if mark in json.dumps(unsent)], unsent

    asyncio.run(check())


def _refused_below_the_client(monkeypatch):
    """The connection refused under the client's own HTTP layer, for an import request only, the OS error's text
    holding the export: the failure the application meets is the one the real client raises from it."""
    request = http.client.HTTPConnection.request

    def refused(connection, method, url, *args, **kwargs):
        if method == "POST" and url.endswith("/target-imports"):
            raise ConnectionRefusedError(errno.ECONNREFUSED, EXPORT_PLAIN.decode())
        return request(connection, method, url, *args, **kwargs)

    monkeypatch.setattr(http.client.HTTPConnection, "request", refused)


@pytest.mark.parametrize("step", ["preview", "commit"])
def test_a_transport_failure_through_the_real_client_is_told_in_the_neutral_words(step, serve, wait_until,
                                                                                  monkeypatch, tmp_path):
    """The real client keeps only a failure's text and raises a fresh `HttpError` with no cause: what the screen
    shows of it is the neutral words alone, with no byte of the export the OS error's text carried."""
    path = write_export(tmp_path, EXPORT_PLAIN)

    async def check():
        _server, url = serve(ShapedImports())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            if step == "commit":
                await previewed(pilot, wait_until, screen, path)
            _refused_below_the_client(monkeypatch)
            with pytest.raises(HttpError) as caught:
                app.client.preview_import("tabby", EXPORT_PLAIN)
            assert caught.value.__cause__ is None and caught.value.__context__ is None
            assert "lab-c.invalid" in str(caught.value), "the client's own error carries the OS error's text"
            caught = None
            if step == "preview":
                await choose(pilot, screen, path, "tabby")
                await press(pilot, wait_until, screen, "import-preview", then="choose")
                assert screen.error_text == FAILED
            else:
                await press(pilot, wait_until, screen, "import-write", then="preview")
                assert screen.error_text.startswith(f"The core did not answer ({FAILED}): "), screen.error_text
            told = [screen.error_text, *(str(note.message) for note in app._notifications)]
            assert not [mark for mark in EXPORT_MARKS for text in told if mark in text], told

    asyncio.run(check())


def test_drive_answers_a_transport_failure_through_the_real_client_in_the_neutral_words(serve, tmp_path,
                                                                                        monkeypatch):
    """Under drive the same failure answers `request_failed` in the neutral words: no byte of the export."""
    path = write_export(tmp_path, EXPORT_PLAIN)

    async def check():
        _server, url = serve(ShapedImports())
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            assert (await drive_import(rig, step="preview", path=str(path), format="tabby"))["ok"]
            _refused_below_the_client(monkeypatch)
            failed = await drive_import(rig, step="commit")
            assert not failed["ok"] and failed["error"] == "request_failed" and failed["why"] == FAILED, failed
            assert not [mark for mark in EXPORT_MARKS if mark in json.dumps(failed)], failed

    asyncio.run(check())


@pytest.mark.parametrize("step", ["abort", "resume"])
def test_an_unknown_outcome_for_an_id_never_kept_says_to_note_it(step, serve, wait_until, tmp_path):
    """An unknown outcome for an import this TUI never recorded (a fresh preview's Abort; a typed Resume ID never
    saved) promises no kept ID: it asks the person to note the ID, and nothing is recorded."""
    path = write_export(tmp_path, EXPORT_PLAIN)
    typed = "imp-" + "a" * 26

    def shape(action, status, headers, body):
        if action == "abort" and step == "abort":
            return 200, [], {**body, "outcome": "pending"}
        if action == "resume" and step == "resume":
            return 200, [], {"outcome": "pending", "import_id": typed, "targets": []}
        return status, headers, body

    async def check():
        _server, url = serve(ShapedImports(shape))
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            if step == "abort":
                screen = await open_import(app, pilot, wait_until)
                await previewed(pilot, wait_until, screen, path)
                import_id = screen.import_id
                await press(pilot, wait_until, screen, "import-abort", then="result")
            else:
                screen = await open_import(app, pilot, wait_until, resume=True)
                import_id = typed
                screen.query_one("#import-resume-id", Input).value = import_id
                await press(pilot, wait_until, screen, "import-resume-go", then="result")
            result = str(screen.query_one("#import-result", Static).content)
            assert result == (f"Import {import_id}: the core answered an outcome this TUI does not know (pending). "
                              f"Nothing is taken as written. Note this import ID: {import_id}."), result
            assert next_start(app) == []

    asyncio.run(check())


def test_a_login_switch_during_the_commits_file_read_keeps_the_id_under_the_login_that_sent_it(
        serve, wait_until, monkeypatch, tmp_path):
    """The commit keeps its ID for the login that sent it: a sign-out and another login while the commit's file read
    runs keep it under the first login only, never in the next login's list."""
    from tsb_tui.screens.login import LoginScreen

    path = write_export(tmp_path, EXPORT_PLAIN)
    original = target_import.read_export
    reads, entered, release = [0], threading.Event(), threading.Event()

    def read(file, limit):
        reads[0] += 1
        if reads[0] == 2:  # the commit's read
            entered.set()
            assert release.wait(10)
        return original(file, limit)

    monkeypatch.setattr(target_import, "read_export", read)

    def kept_for(app, user):
        return target_import.kept_imports(SimpleNamespace(_broker_url=app._broker_url, username=user))

    async def check():
        _server, url = serve(ShapedImports())
        app = TsbTuiApp(url)
        try:
            async with app.run_test(size=(120, 40)) as pilot:
                screen = await open_import(app, pilot, wait_until)
                await previewed(pilot, wait_until, screen, path)
                import_id = screen.import_id
                screen.query_one("#import-write", Button).press()
                await wait_until(pilot, entered.is_set, "the commit's file read")
                app._to_login()
                await wait_until(pilot, lambda: isinstance(app.screen, LoginScreen) and bool(app.screen.query(
                    "#username")), "the login screen")
                await fixture_login(app, pilot, user=_serve.PEER)
                assert app.username == _serve.PEER
                release.set()
                await wait_until(pilot, lambda: import_id in kept_for(app, _serve.USER) or import_id in kept_for(
                    app, _serve.PEER), "the commit's ID kept")
                assert kept_for(app, _serve.USER) == [import_id]
                assert kept_for(app, _serve.PEER) == [], "the next login's list holds the previous login's import"
        finally:
            release.set()

    asyncio.run(check())


def test_the_abort_after_a_crashed_commit_forgets_the_id_under_the_login_that_sent_the_commit(
        serve, wait_until, monkeypatch, tmp_path):
    """Drive awaits a commit outside the screen, so a login change does not cancel it. When that commit crashes, the
    abort sent behind forgets the ID under the login that sent the commit, never under the login the app holds by
    then."""
    path = write_export(tmp_path, EXPORT_PLAIN)

    def kept_for(app, user):
        return target_import.kept_imports(SimpleNamespace(_broker_url=app._broker_url, username=user))

    async def check():
        _server, url = serve(ShapedImports())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            await previewed(pilot, wait_until, screen, path)
            import_id, user = screen.import_id, app.username

            def another_login(export):  # the app's login changes while the commit is out, then the client crashes
                app.username = _serve.PEER
                return ValueError("the client crashed")

            _crash_with_the_export(monkeypatch, ["commit_import"], raiser=another_login)
            answer = await screen.commit(None)
            assert answer.crashed, answer
            await wait_until(pilot, lambda: import_id not in kept_for(app, user),
                             "the commit's ID forgotten once its abort answered aborted")
            assert kept_for(app, _serve.PEER) == []

    asyncio.run(check())


READ_FAILED = "The file could not be read (OSError: Input/output error); nothing was sent."


def _read_fails_with_the_export_in_its_words(monkeypatch, export):
    """The export's own open fails with an I/O error whose strerror holds the export: the OS's words are the type and
    its table text for the errno, never what the raiser wrote."""
    real_open = os.open

    def failing(path, flags, *args, **kwargs):
        if os.fspath(path) == str(export):
            raise OSError(errno.EIO, f"<sensitive> {EXPORT_PLAIN.decode()}")
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", failing)


@pytest.mark.parametrize("step", ["preview", "commit"])
def test_a_file_that_cannot_be_read_is_refused_with_the_os_words_only(step, serve, wait_until, monkeypatch, tmp_path):
    """The export's read failing is refused locally with the error's type and the OS's table text for its errno: no
    byte of what the raiser put in its strerror reaches the screen, and nothing is sent."""
    path = write_export(tmp_path, EXPORT_PLAIN)

    async def check():
        _server, url = serve(ShapedImports())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            if step == "commit":
                await previewed(pilot, wait_until, screen, path)
            _read_fails_with_the_export_in_its_words(monkeypatch, path)
            if step == "preview":
                await choose(pilot, screen, path, "tabby")
                await press(pilot, wait_until, screen, "import-preview", then="choose")
            else:
                await press(pilot, wait_until, screen, "import-write", then="preview")
            assert screen.error_text == READ_FAILED, screen.error_text
            told = [screen.error_text, *(str(note.message) for note in app._notifications)]
            assert not [mark for mark in ("<sensitive>", *EXPORT_MARKS) for text in told if mark in text], told

    asyncio.run(check())


def test_drive_answers_a_file_that_cannot_be_read_with_the_os_words_only(serve, tmp_path, monkeypatch):
    path = write_export(tmp_path, EXPORT_PLAIN)

    async def check():
        _server, url = serve(ShapedImports())
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            _read_fails_with_the_export_in_its_words(monkeypatch, path)
            refused = await drive_import(rig, step="preview", path=str(path), format="tabby")
            assert refused == {**refused, "ok": False, "error": "bad_request", "why": READ_FAILED}, refused

    asyncio.run(check())


def test_drive_resume_answers_its_result_when_the_import_screen_was_removed_meanwhile(serve, tmp_path, monkeypatch):
    """Drive awaits a resume outside the screen, so a 401 elsewhere that takes the person to Login removes the import
    screen while it waits. The resume still answers the core's result, and forgets the ID under the login that sent
    it."""
    path = write_export(tmp_path)
    entered, release = threading.Event(), threading.Event()
    resume = Client.resume_import

    def held(client, *args, **kwargs):
        entered.set()
        release.wait(10)
        return resume(client, *args, **kwargs)

    def shape(action, status, headers, body):
        if action == "commit" and status == 200:  # written, but the answer says how far it got: the ID stays kept
            return server.error(503, "inventory_unavailable", progress_of(body))
        return status, headers, body

    def kept(app):
        return target_import.kept_imports(SimpleNamespace(_broker_url=app._broker_url, username=_serve.USER))

    async def check():
        nonlocal server
        server, url = serve(ShapedImports(shape))
        try:
            async with Rig(url, tmp_path=tmp_path) as rig:
                await rig.login()
                previewed = await drive_import(rig, step="preview", path=str(path), format="tabby")
                import_id = previewed["preview"]["import_id"]
                failed = await drive_import(rig, step="commit", choice="discard")
                assert failed["error"] == "inventory_unavailable" and kept(rig.app) == [import_id], failed
                monkeypatch.setattr(Client, "resume_import", held)
                resuming = asyncio.ensure_future(drive_import(rig, step="resume", import_id=import_id))
                for _ in range(200):
                    if entered.is_set():
                        break
                    await asyncio.sleep(0.05)
                assert entered.is_set(), "the resume was not sent"
                await rig.app_call(rig.app._to_login)
                assert not any(isinstance(item, TargetImportScreen) for item in rig.app.screen_stack)
                release.set()
                resumed = await asyncio.wait_for(resuming, 20)
                assert resumed["ok"] and resumed["result"]["outcome"] == "written", resumed
                assert kept(rig.app) == []
        finally:
            release.set()

    server = None
    asyncio.run(check())


def test_an_abort_left_behind_answered_an_unknown_outcome_is_a_failed_abort(serve, wait_until, tmp_path):
    """The abort a left preview sends behind, answered with an outcome other than aborted, did not abort it: the ID a
    refused commit kept stays, and the failed abort's toast says so."""
    path = write_export(tmp_path, EXPORT_PLAIN)

    def shape(action, status, headers, body):
        if action == "commit":
            return server.error(422, "invalid_request")  # refused, the preview held: its ID kept (G18)
        if action == "abort":
            return 200, [], {**body, "outcome": "pending"}
        return status, headers, body

    async def check():
        nonlocal server
        server, url = serve(ShapedImports(shape))
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            await previewed(pilot, wait_until, screen, path)
            import_id = screen.import_id
            await press(pilot, wait_until, screen, "import-write", then="preview")
            assert next_start(app) == [import_id]
            await pilot.press("escape")
            assert not isinstance(app.screen, TargetImportScreen)
            toast = (f"Import preview {import_id} was not aborted: the core answered an outcome this TUI does not know "
                     "(pending). It expires on its own.")
            await wait_until(pilot, lambda: any(str(note.message) == toast for note in app._notifications),
                             "the failed abort's toast")
            assert next_start(app) == [import_id]

    server = None
    asyncio.run(check())


def test_leaving_a_preview_aborts_it_and_a_failed_abort_is_a_toast(serve, wait_until, tmp_path):
    """Esc on a preview closes the screen at once and aborts the preview behind it; an abort that fails says so."""
    path = write_export(tmp_path, EXPORT_PLAIN)
    failing = {"abort": False}

    def shape(action, status, headers, body):
        if action == "abort" and failing["abort"]:
            return server.error(500, "internal_error")
        return status, headers, body

    async def check():
        nonlocal server
        server, url = serve(ShapedImports(shape))
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            await previewed(pilot, wait_until, screen, path)
            import_id = screen.import_id
            await pilot.press("escape")
            assert not isinstance(app.screen, TargetImportScreen)
            await wait_until(pilot, lambda: (_serve.USER, import_id) in server.import_aborted, "the abort")

            failing["abort"] = True
            screen = await open_import(app, pilot, wait_until, login=False)
            await previewed(pilot, wait_until, screen, path)
            await pilot.press("escape")
            await wait_until(pilot, lambda: any(f"{screen.import_id} was not aborted" in str(n.message)
                                                for n in app._notifications), "the failed abort's toast")

    server = None
    asyncio.run(check())


def test_quitting_with_a_preview_open_aborts_it_waiting_at_most_two_seconds(serve, wait_until, tmp_path):
    """Quit sends the open preview's abort and leaves; a core slow to answer holds the quit no longer than 2 s."""
    path = write_export(tmp_path, EXPORT_PLAIN)
    slow = {"abort": 0.0}

    def shape(action, status, headers, body):
        if action == "abort":
            time.sleep(slow["abort"])
        return status, headers, body

    async def run(delay: float) -> tuple[float, str]:
        server, url = serve(ShapedImports(shape))
        slow["abort"] = delay
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            await previewed(pilot, wait_until, screen, path)
            import_id = screen.import_id
            started = time.monotonic()
            await app.action_quit()
            elapsed = time.monotonic() - started
        return elapsed, (_serve.USER, import_id) in server.import_aborted

    elapsed, aborted = asyncio.run(run(0.0))
    assert aborted and elapsed < 2
    elapsed, _ = asyncio.run(run(4.0))
    assert 1.5 < elapsed < 3


def test_import_is_offered_with_a_write_right_on_the_targets_tab_the_leader_and_the_menu(serve, wait_until):
    """`I` on the Targets tab and after the leader open Import; the Menu lists Import targets… and Resume import…;
    a login with neither write right is offered none of them."""

    async def check():
        _server, url = serve(ShapedImports(held={_serve.USER: TARGET_RIGHTS}))
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            workspace = await fixture_login(app, pilot)
            menu = [action.label for action, _key, _why in workspace.menu_entries()]
            assert "Import targets…" in menu and "Resume import…" in menu
            workspace.open_fleet_view(TAB_TARGETS)
            await wait_until(pilot, lambda: workspace.targets.fetched, "targets")
            await pilot.press("I")
            await wait_until(pilot, lambda: isinstance(app.screen, TargetImportScreen) and app.screen.is_mounted,
                             "Import from the Targets tab")
            await pilot.press("escape")
            await wait_until(pilot, lambda: not isinstance(app.screen, TargetImportScreen), "closed")
            await workspace.run_action_id("target_import")
            await wait_until(pilot, lambda: isinstance(app.screen, TargetImportScreen) and app.screen.is_mounted,
                             "Import from the leader")

        _server, url = serve(ShapedImports(held={}))
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            workspace = await fixture_login(app, pilot)
            menu = [action.label for action, _key, _why in workspace.menu_entries()]
            assert "Import targets…" not in menu and "Resume import…" not in menu
            workspace.open_fleet_view(TAB_TARGETS)
            await wait_until(pilot, lambda: workspace.targets.fetched, "targets")
            await pilot.press("I")
            await pilot.pause(0.2)
            assert not isinstance(app.screen, TargetImportScreen)

    asyncio.run(check())


# -- drive: one op, `target_import`, with a step --

async def drive_import(rig, **fields):
    return await rig.cmd("target_import", **fields)


def test_drive_previews_commits_aborts_and_resumes_and_never_answers_the_token(serve, tmp_path, monkeypatch):
    """`step: preview` answers the core's preview without its token; `commit` and `abort` act on the preview the
    screen holds; `resume` sends the ID alone."""
    sent = Sent(monkeypatch)
    path = write_export(tmp_path)

    async def check():
        server, url = serve(ShapedImports())
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            previewed = await drive_import(rig, step="preview", path=str(path), format="tabby")
            assert previewed["ok"], previewed
            assert "preview_token" not in json.dumps(previewed)
            preview = previewed["preview"]
            assert preview["credentials"] and preview["import_id"].startswith("imp-")
            written = await drive_import(rig, step="commit", choice="discard")
            assert written["ok"], written
            assert written["result"]["outcome"] == "written" and written["result"]["credentials"]["choice"] == "discard"
            again = await drive_import(rig, step="preview", path=str(path), format="tabby", share=[_serve.PEER])
            aborted = await drive_import(rig, step="abort")
            assert aborted["ok"] and aborted["result"] == {"outcome": "aborted", "import_id": again["preview"]["import_id"],
                                                           "targets": []}
            resumed = await drive_import(rig, step="resume", import_id=preview["import_id"])
            assert resumed["ok"] and resumed["result"]["outcome"] == "written"
            assert server.resume_bodies == [{"action": "resume", "import_id": preview["import_id"]}]
            assert [kwargs.get("share") for name, _, kwargs in sent.calls if name == "preview_import"] == [
                None, [_serve.USER, _serve.PEER]]

    asyncio.run(check())


def test_drive_refuses_what_has_no_preview_and_answers_a_locked_vault_without_unlocking(
        serve, tmp_path, monkeypatch):
    """A commit or abort with no preview open is bad_request; a save on a locked vault answers the core's
    vault_locked and sends nothing more; a refusal carrying progress answers it as `import_progress`."""
    reads = Reads(monkeypatch)
    path = write_export(tmp_path)

    def shape(action, status, headers, body):
        if action == "commit" and status == 200:
            return server.error(503, "inventory_unavailable", progress_of(body))
        return status, headers, body

    async def check():
        nonlocal server
        server, url = serve(ShapedImports(shape))
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            for step, fields in (("commit", {"choice": "discard"}), ("abort", {})):
                refused = await drive_import(rig, step=step, **fields)
                assert not refused["ok"] and refused["error"] == "bad_request", refused
            bad = await drive_import(rig, step="preview", path=str(path), format="Tabby")
            assert not bad["ok"] and bad["error"] == "bad_request"
            assert reads.count == 0
            await drive_import(rig, step="preview", path=str(path), format="tabby")
            locked = await drive_import(rig, step="commit", choice="save")
            assert not locked["ok"] and locked["error"] == "vault_locked", locked
            assert reads.count == 2
            assert not any(isinstance(screen, PassphraseScreen) for screen in rig.app.screen_stack)
            pending = await drive_import(rig, step="commit", choice="discard")
            assert not pending["ok"] and pending["error"] == "inventory_unavailable"
            assert pending["import_progress"]["import_id"].startswith("imp-")

    server = None
    asyncio.run(check())


def test_drive_answers_a_crashed_preview_or_commit_request_failed_with_the_failure_line(serve, tmp_path, monkeypatch):
    """Under drive a preview or commit that crashed in the client answers `request_failed`, its words the failure line;
    the crashed commit leaves no preview held, so the next step is a new preview."""
    path = write_export(tmp_path, EXPORT_PLAIN)
    line = "The import request failed: TypeError. Nothing was confirmed; preview again."
    for name in ("preview_import", "commit_import"):
        original = getattr(Client, name)
        crashes = [TypeError("the client met a value it cannot send")]

        def crashing(client, *args, _original=original, _crashes=crashes, **kwargs):
            if _crashes:
                raise _crashes.pop()
            return _original(client, *args, **kwargs)

        monkeypatch.setattr(Client, name, crashing)

    async def check():
        _server, url = serve(ShapedImports())
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            crashed = await drive_import(rig, step="preview", path=str(path), format="tabby")
            assert not crashed["ok"] and crashed["error"] == "request_failed" and crashed["why"] == line, crashed
            assert (await drive_import(rig, step="preview", path=str(path), format="tabby"))["ok"]
            crashed = await drive_import(rig, step="commit")
            assert not crashed["ok"] and crashed["error"] == "request_failed" and crashed["why"] == line, crashed
            refused = await drive_import(rig, step="commit")
            assert not refused["ok"] and refused["error"] == "bad_request", refused
            assert (await drive_import(rig, step="preview", path=str(path), format="tabby"))["ok"]

    asyncio.run(check())
