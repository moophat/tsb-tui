"""The fixtures U7 owes, graded here by stable file and test IDs.

tsb-core's phase 13 runs this suite from the pinned TUI release and passes its JUnit XML to `tsbc verify`, which
matches a case by file and test ID; tsb-core has no file of this name. Once the graders PR cites a test here, its name
never changes. Each test loads its fixture through `tsbc.fixtures.load_fixtures` and serves the fixture's documents,
so a fixture change at a later pin shows up as a change here.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from input_server import InputRecordingApp, make_session
from tsbc import _serve
from tsbc.fixtures import load_fixtures
from workspace_support import fixture_login, open_here

from tsb_tui.app import TsbTuiApp
from tsb_tui.screens.fleet_view import TAB_SESSIONS
from tsb_tui.screens.whos_here import WhosHereScreen
from tsb_tui.widgets.sidebar import SidebarEntry

CONTRACT = Path(__file__).resolve().parents[1] / "contract"


def _fixture_docs() -> dict[str, dict]:
    loaded, errors = load_fixtures(CONTRACT)
    assert not errors, f"the contract tree does not load: {errors}"
    return {f"{fx.seam}/{fx.name}": fx.doc for fx in loaded}


FIXTURE_DOCS = _fixture_docs()


def _valid(name: str, note: str | None = None) -> dict:
    """The fixture's valid instance document (the one with `note`, when the fixture has several)."""
    return next(case["doc"] for case in FIXTURE_DOCS[name]["case"]["instances"]
                if case["valid"] and (note is None or case.get("note") == note))


def test_target_private_session_disclosure(serve, wait_until, screen_text):
    """C1/target-private-session-disclosure: a principal allowed to see a session on a target its list does not
    name sees that target's ID and nothing else of it, in every session view and the attached pane; and a target
    seen on one refresh and gone on the next leaves its sessions with the ID alone, nothing remembered."""
    session_doc = _valid("C1/target-private-session-disclosure")
    target_doc = _valid("C1/target-share-record-shape", "valid own target record with share and owner")
    hidden = session_doc["target_id"]
    assert target_doc["id"] == hidden, "the two fixtures name one target"
    # What the views must never show of the hidden target: everything its record carries but the ID.
    secrets_of_target = (target_doc["name"], target_doc["host"], target_doc["discovered_by"], target_doc["type"])

    async def check():
        server, url = serve(InputRecordingApp())
        # The fixture server's own `fixture-target` shares the record-shape fixture's documentation address; move it
        # so the address on screen can only be the hidden target's.
        server.targets[_serve.TARGET]["host"] = "192.0.2.99"
        # The target: the owner's own, on a share list that names only the owner (not the viewer).
        server.targets[hidden] = {**target_doc, "share": [target_doc["owner"]], "last_seen": _serve.SEEN}
        server.private_owners[hidden] = {"owner": target_doc["owner"], "share": [target_doc["owner"]]}
        # The session: the fixture's document, served under the server's own session and connection IDs.
        sid = make_session(url, _serve.USER, 80, 24, target="normal")
        server.sessions[sid].update({key: value for key, value in session_doc.items()
                                     if key not in ("id", "connection_id", "state", "cols", "rows")})
        app = TsbTuiApp(url)
        async with app.run_test(size=(160, 45)) as pilot:
            # A login holding target.discover and session.join.ro, and nothing that names it on the share list.
            screen = await fixture_login(app, pilot, _serve.VIEWER)
            assert {"target.discover", "session.join.ro"} <= app.permissions
            await wait_until(pilot, lambda: screen.targets.fetched, "the viewer's targets")
            assert screen.targets.row(hidden) is None, "the target is not in this login's list"
            await open_here(app, pilot, wait_until, sid)

            async def views(step: str) -> None:
                """Every session view, each showing the ID and nothing else of the target."""
                await pilot.pause()

                def sidebar() -> str:
                    return "\n".join(screen.sidebar.render_line(y).text for y in range(screen.sidebar.size.height))

                def sidebar_names() -> str:
                    """The name each sidebar session row is drawn from (a narrow row cuts it to fit, `…` at the
                    least); the painted sidebar is checked below for the rest of the target."""
                    model = screen.sidebar.model
                    return "\n".join(item.target if isinstance(item, SidebarEntry) else model.record_fields(item)[0]
                                     for _group, items in model.groups for item in items)

                screen.open_sidebar(pane="sessions")
                await wait_until(pilot, lambda: hidden in sidebar_names(), f"{step}: the sidebar's sessions")
                texts = {
                    "the attached pane": str(screen.query_one("#canvases").border_title),
                    # The name the status row gives the session wherever it shows one: on this recorded session the
                    # recording notice takes its place (D24), and a narrow row drops it first; the painted row is
                    # checked below for the rest of the target.
                    "the status row": screen.status_inputs().session,
                    "the sidebar's session rows": sidebar_names(),
                }
                for view, text in texts.items():
                    assert hidden in text, (step, view, text)
                texts["the status row as painted"] = screen.status.text
                texts["the sidebar as painted"] = sidebar()
                texts["the workspace"] = screen_text(app)
                screen.open_fleet_view(TAB_SESSIONS)
                screen.fleet.filter_mode = "all"
                screen._mark_fleet_dirty()
                await wait_until(pilot, lambda: hidden in screen_text(app), f"{step}: the Sessions tab")
                texts["the Sessions tab"] = screen_text(app)
                screen.close_fleet_view()
                await pilot.pause()
                await screen.run_action_id("who")
                await wait_until(pilot, lambda: isinstance(app.screen, WhosHereScreen)
                                 and hidden in screen_text(app), f"{step}: who's here")
                texts["who's here"] = screen_text(app)
                await pilot.press("escape")
                await wait_until(pilot, lambda: app.screen is screen, f"{step}: who's here closed")
                for view, text in texts.items():
                    for secret in secrets_of_target:
                        assert secret not in text, (step, view, secret, text)

            await views("never listed")

            # Seen on one refresh (the share list now names the viewer) ...
            server.private_owners[hidden]["share"] = sorted([target_doc["owner"], _serve.VIEWER])
            screen._fetch_targets()
            await wait_until(pilot, lambda: screen.targets.row(hidden) is not None, "the target listed")
            assert screen.targets.record(hidden)["name"] == target_doc["name"]
            # ... and gone on the next: its sessions fall back to the ID alone, nothing kept from the record.
            server.private_owners[hidden]["share"] = [target_doc["owner"]]
            screen._fetch_targets()
            await wait_until(pilot, lambda: screen.targets.row(hidden) is None, "the target gone")
            await views("listed, then gone")
    asyncio.run(check())


def test_vendor_prompt_template_reads(serve, wait_until):
    """C1/vendor-prompt-template-reads: the surface reads the core's catalogue without a local override. The fixture's
    list and single-template answers are served as written: the form offers the listed vendor, and picking it shows
    the served pattern as the target's; the fixture's 404 for a missing vendor is shown as no template, the form still
    usable. And `tsb_tui/` holds none of the release catalogue's vendor IDs or patterns."""
    from test_target_form import (
        TARGET_FORM_WAIT_S,
        effective_text,
        open_editor,
        open_new_form,
        open_targets,
        seed_shared,
        vendor_choices,
        vendor_ready,
    )
    from textual.widgets import Static

    from tsb_tui.screens import target_form

    doc = FIXTURE_DOCS["C1/vendor-prompt-template-reads"]
    answers = {(step["http"]["method"], step["http"]["path"]): (step["expect"]["status"], step["expect"]["example"])
               for step in doc["case"]["steps"]}
    listed = answers[("GET", "/vendor-prompt-templates")][1]["templates"]
    (template,) = listed
    missing = next(path.rsplit("/", 1)[1] for (_m, path), (status, _b) in answers.items() if status == 404)

    class FixtureCatalogue(_serve.ServeApp):
        """The fixture's three answers, as written; every other route is the fixture server's."""

        def http(self, method, path, headers, body):
            if (method, path) in answers:
                self.requests.append((method, path, body))
                status, answer = answers[(method, path)]
                return status, [], answer
            return super().http(method, path, headers, body)

    async def check():
        server, url = serve(FixtureCatalogue())
        seed_shared(url, "missing-vendor", vendor=missing)
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen, view = await open_targets(app, pilot, wait_until)
            form = await open_new_form(app, pilot, wait_until)
            vendor = await vendor_ready(form, pilot, wait_until)
            assert vendor_choices(form) == [("No vendor", target_form.NO_VENDOR), (template["vendor"], template["vendor"])]
            vendor.value = template["vendor"]
            await wait_until(pilot, lambda: template["prompt_pattern"] in effective_text(form), "the served template",
                             timeout_s=TARGET_FORM_WAIT_S)
            assert ("GET", f"/vendor-prompt-templates/{template['vendor']}") in [(m, p) for m, p, _ in server.requests]
            await pilot.press("escape")
            await wait_until(pilot, lambda: app.screen is screen, "form closed", timeout_s=TARGET_FORM_WAIT_S)
            form = await open_editor(app, pilot, wait_until, view, "missing-vendor")
            await vendor_ready(form, pilot, wait_until)
            note = form.query_one("#target-vendor-note", Static)
            await wait_until(pilot, lambda: "no template" in str(note.content), "no template",
                             timeout_s=TARGET_FORM_WAIT_S)
            assert ("GET", f"/vendor-prompt-templates/{missing}") in [(m, p) for m, p, _ in server.requests]
            assert not str(form.query_one("#target-error", Static).content), "the 404 is not a failure of the form"
            assert not form.query_one("#target-save").disabled
    asyncio.run(check())

    proposals = FIXTURE_DOCS["C1/vendor-prompt-catalogue-proposals"]["case"]["steps"][0]["expect"]["match"]
    catalogue = {(entry["some"]["/vendor"], entry["some"]["/prompt_pattern"]) for entry in proposals}
    catalogue.add((template["vendor"], template["prompt_pattern"]))
    package = Path(__file__).resolve().parents[1] / "tsb_tui"
    for path in sorted(package.rglob("*")):
        if not path.is_file() or path.suffix not in (".py", ".md", ".tcss", ".toml", ".json", ".txt"):
            continue
        text = path.read_text(encoding="utf-8")
        for vendor_id, pattern in catalogue:
            assert vendor_id not in text and pattern not in text, (path, vendor_id)


def test_target_import_surface_memory(serve, wait_until, screen_text, monkeypatch, tmp_path):
    """C1/target-import-surface-memory: the import screen previews the fixture's credential document as metadata, reads
    the file freshly for every request (preview, commit, the commit repeated after an unlock), holds no export once an
    answer is in or while the passphrase is asked, sends the file's new bytes when it changed (the core answers them
    stale), and never opens a key file the export names."""
    from import_support import (
        Reads,
        ShapedImports,
        live_exports,
        open_import,
        press,
        previewed,
        rows,
        watch_opens,
    )
    from test_vault_unlock import _answer, _prompt
    from vault_support import CHAIN

    from tsb_tui.screens.vault_prompts import PassphraseScreen

    credential = _valid("C1/target-import-surface-memory")
    key = tmp_path / "id_fixture"
    key.write_bytes(b"not a key\n")
    opened = watch_opens(key)
    export = (b"version: 1\nprofiles:\n  - id: lab-k\n    type: ssh\n    name: Lab K\n    options:\n"
              b"      host: lab-k.invalid\n      user: ops\n      password: fixture-import-secret\n"
              b"      privateKeys:\n        - " + str(key).encode() + b"\n")
    path = tmp_path / "export.yaml"
    path.write_bytes(export)
    reads = Reads(monkeypatch, tracked=True)

    def shape(action, status, headers, body):
        if action == "preview" and status == 200:
            body["credentials"] = [credential]
        return status, headers, body

    async def check():
        _server, url = serve(ShapedImports(shape))
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            await previewed(pilot, wait_until, screen, path)
            assert reads.count == 1 and live_exports() == 0
            assert rows(screen, "import-credentials") == [
                (credential["reference"], credential["kind"], credential["login_name"],
                 ", ".join(credential["target_ids"]))]

            screen.query_one("#import-save").press()
            await _prompt(app, pilot, wait_until)
            assert isinstance(app.screen, PassphraseScreen)
            assert reads.count == 2 and live_exports() == 0, "nothing holds the export while the passphrase is asked"
            await _answer(app, pilot, CHAIN.passphrase)
            await wait_until(pilot, lambda: app.screen is screen and screen.view == "result" and not screen.busy,
                             "the save after the unlock", timeout_s=20)
            assert reads.count == 3 and live_exports() == 0
            app.pop_screen()

            screen = await open_import(app, pilot, wait_until, login=False)
            await previewed(pilot, wait_until, screen, path)
            assert reads.count == 4 and live_exports() == 0
            path.write_bytes(export.replace(b"Lab K", b"Lab L"))
            await press(pilot, wait_until, screen, "import-discard", then="choose")
            assert reads.count == 5 and live_exports() == 0
            assert "Preview again" in screen.error_text, "the changed file was sent and answered stale"
        assert opened == [], "the key file the export names was never opened"

    asyncio.run(check())


def test_target_import_key_file_report(serve, wait_until, screen_text, tmp_path):
    """C1/target-import-key-file-report: a preview whose `not_carried` holds the fixture's key-file issue shows its
    locator and reason; the fixture's invalid issue, carrying a `path`, never puts that path on screen (the screen
    renders the issue's known fields only)."""
    from import_support import (
        EXPORT_PLAIN,
        ShapedImports,
        open_import,
        previewed,
        rows,
        write_export,
    )

    instances = FIXTURE_DOCS["C1/target-import-key-file-report"]["case"]["instances"]
    valid = next(case["doc"] for case in instances if case["valid"])
    invalid = next(case["doc"] for case in instances if not case["valid"])
    path = write_export(tmp_path, EXPORT_PLAIN)
    served = {"issue": valid}

    def shape(action, status, headers, body):
        if action == "preview" and status == 200:
            body["not_carried"] = [served["issue"]]
        return status, headers, body

    async def check():
        _server, url = serve(ShapedImports(shape))
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await open_import(app, pilot, wait_until)
            await previewed(pilot, wait_until, screen, path)
            assert rows(screen, "import-issues") == [
                (str(valid["locator"]["index"]), valid["locator"].get("name", ""), valid["kind"], valid["reason"], "")]
            await wait_until(pilot, lambda: "key_file_reference" in screen_text(app), "the issue drawn")
            app.pop_screen()

            served["issue"] = invalid
            screen = await open_import(app, pilot, wait_until, login=False)
            await previewed(pilot, wait_until, screen, path)
            await wait_until(pilot, lambda: "key_file_reference" in screen_text(app), "the issue drawn")
            shown = screen_text(app) + "".join("".join(row) for row in rows(screen, "import-issues"))
            assert "key_file_reference" in shown
            assert invalid["path"] not in shown

    asyncio.run(check())
