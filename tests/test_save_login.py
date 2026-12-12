"""Saving a login for a target (phase 12 § C; plan D15, DEFAULT 68; the operator's 2026-10-29 12:15 ruling; OPEN-12.2 (b)).

Why it matters (Rule 9): this is the one function login-at-connect will call, and the only path by which a target
password or private key leaves the TUI towards the vault. What must hold: (1) the steps run in the plan's order and ask
for what they need: the salt is read; an uninitialised vault is offered init first; a login holding no unlock is asked
the passphrase and the store repeated; the store carries the username and the secret exactly once each; then one mapping
call names every picked target. (2) A username is required, so a password entry without one cannot be sent. (3) A failed
mapping after a stored credential is told as exactly that, and the credential stays (listed, and left to map or delete).
(4) A reference the user already uses is refused by the core (O32) and shown; nothing is replaced, nothing mapped. (5) A
private key is pasted into a masked multi-line field or read once from a regular file of at most 16 KiB the user names;
an encrypted key is refused with the core's own message (DEFAULT 11); neither the path nor the text is logged, kept
after the send, or written anywhere (OPEN-12.2 (b)). (6) Cancelling the passphrase ends the save as `cancelled`.
(7) A save's reply that lands while its form is going (Esc, or the app shutting down) is dropped, and the TUI keeps
running (#182).
Server: `tsbc serve` (`VaultServe`). Every secret is synthetic.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Awaitable, Callable

import pytest
from test_screen_lock import _locked, _unlock_with, _wire
from test_vault_unlock import _answer, _prompt
from textual import events
from textual.widgets import Button, Input, RadioButton, Static
from textual.worker import WorkerState
from tsb_contract_client import Client
from tsbc import _serve
from vault_support import CHAIN, RECORDING_LINE, VaultServe, flat
from workspace_support import fixture_login

from tsb_tui import vault_flow
from tsb_tui.app import TsbTuiApp
from tsb_tui.screens import credentials
from tsb_tui.screens.credentials import CredentialsScreen, KeyField, SaveLoginScreen
from tsb_tui.screens.vault_prompts import InitScreen, PassphraseScreen
from tsb_tui.vault_flow import SaveOutcome, save_login

VAULT_PATHS = ("/vault/salt", "/vault/credentials", "/vault/unlock", "/vault/init", "/profiles/batch")
PASSWORD = "FIXTURE-TARGET-PASSWORD-1"
KEY = "-----BEGIN OPENSSH PRIVATE KEY-----\nRklYVFVSRS1OT1QtQS1LRVk=\n-----END OPENSSH PRIVATE KEY-----\n"


def _vault_calls(serve_app: VaultServe) -> list[tuple[str, str]]:
    """The save's own requests: what it reads and writes, not the credentials screen's list."""
    return [(m, p) for m, p, _ in serve_app.requests if p in VAULT_PATHS and (m, p) != ("GET", "/vault/credentials")]


def _locked_vault_serve() -> VaultServe:
    return VaultServe(salt=CHAIN.salt, accept=CHAIN.wire)


def test_an_uninitialised_vault_is_offered_init_first_and_the_store_and_one_mapping_follow(
        serve, wait_until, screen_text) -> None:
    async def check() -> None:
        serve_app, url = serve(_locked_vault_serve())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await fixture_login(app, pilot, _serve.PEER)
            task = asyncio.create_task(save_login(app, ["normal", "fixture-target"], "oper", password=PASSWORD,
                                                  reference="mine", label="the lab pair"))
            await _prompt(app, pilot, wait_until, InitScreen)
            await _answer(app, pilot, CHAIN.passphrase, CHAIN.passphrase)
            outcome = await asyncio.wait_for(task, 20)
            assert isinstance(outcome, SaveOutcome)
            assert (outcome.status, outcome.reference, outcome.stored, outcome.mapped) == ("saved", "mine", True, True)
            assert _vault_calls(serve_app) == [
                ("GET", "/vault/salt"), ("POST", "/vault/salt"), ("POST", "/vault/init"),
                ("POST", "/vault/credentials"), ("POST", "/profiles/batch")]
            assert serve_app.calls("POST", "/vault/credentials") == [
                {"reference": "mine", "kind": "password", "login_name": "oper", "secret": PASSWORD,
                 "label": "the lab pair"}]
            assert serve_app.calls("POST", "/profiles/batch") == [
                {"mappings": [{"target_id": "normal", "credential_ref": "mine"},
                              {"target_id": "fixture-target", "credential_ref": "mine"}]}], (
                "one mapping call names every picked target")

    asyncio.run(check())


def test_a_login_holding_no_unlock_is_asked_the_passphrase_and_the_store_is_repeated(
        serve, wait_until, screen_text) -> None:
    async def check() -> None:
        serve_app, url = serve(_locked_vault_serve())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await fixture_login(app, pilot)
            task = asyncio.create_task(save_login(app, "normal", "oper", password=PASSWORD, reference="mine"))
            await _prompt(app, pilot, wait_until)
            assert RECORDING_LINE in screen_text(app)
            await _answer(app, pilot, CHAIN.passphrase)
            outcome = await asyncio.wait_for(task, 20)
            assert outcome.status == "saved" and outcome.stored and outcome.mapped
            assert _vault_calls(serve_app) == [
                ("GET", "/vault/salt"), ("POST", "/vault/credentials"), ("POST", "/vault/unlock"),
                ("POST", "/vault/credentials"), ("POST", "/profiles/batch")]
            first, second = serve_app.calls("POST", "/vault/credentials")
            assert first == second == {"reference": "mine", "kind": "password", "login_name": "oper",
                                       "secret": PASSWORD}
            assert serve_app.unlock_bodies == [{"mode": "untrusted", "part1": CHAIN.wire[0], "part2": CHAIN.wire[1]}]

    asyncio.run(check())


def test_a_login_already_unlocked_is_never_asked(serve, wait_until) -> None:
    async def check() -> None:
        serve_app, url = serve(_locked_vault_serve())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await fixture_login(app, pilot)
            serve_app.unlocked.update(serve_app.logins)
            outcome = await asyncio.wait_for(
                save_login(app, "normal", "oper", password=PASSWORD, reference="mine"), 20)
            assert outcome.status == "saved"
            assert serve_app.unlock_bodies == []

    asyncio.run(check())


def test_a_save_without_a_username_cannot_be_sent(serve, wait_until, screen_text) -> None:
    async def check() -> None:
        serve_app, url = serve(_locked_vault_serve())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await fixture_login(app, pilot)
            outcome = await save_login(app, "normal", "", password=PASSWORD, reference="mine")
            assert outcome.status == "error" and not outcome.stored
            assert "username" in outcome.message.lower()
            assert not _vault_calls(serve_app), "nothing reaches the core"
            # and the form refuses it the same way
            await app.workspace().run_action_id("credentials")
            await wait_until(pilot, lambda: bool(app.screen.query("#cred-save")), "the credentials screen")
            app.screen.query_one("#cred-save", Button).press()
            await wait_until(pilot, lambda: isinstance(app.screen, SaveLoginScreen) and bool(app.screen.query("#save-send")),
                             "the form")
            form = app.screen
            form.query_one("#save-targets", Input).value = "normal"
            form.query_one("#save-password", Input).value = PASSWORD
            form.query_one("#save-reference", Input).value = "mine"
            form.query_one("#save-send", Button).press()
            await wait_until(pilot, lambda: "username is required" in screen_text(app).lower(), "the refusal")
            assert not _vault_calls(serve_app)

    asyncio.run(check())


def test_a_failed_mapping_after_a_stored_credential_is_told_and_the_credential_stays(serve, wait_until) -> None:
    class RefusesMapping(VaultServe):
        def vault_http(self, method, path, headers, body, query, user):
            if (method, path) == ("POST", "/profiles/batch"):
                return self._err(422, "invalid_request", "a target is not yours to map")
            return super().vault_http(method, path, headers, body, query, user)

    async def check() -> None:
        serve_app, url = serve(RefusesMapping(salt=CHAIN.salt, accept=CHAIN.wire))
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await fixture_login(app, pilot)
            serve_app.unlocked.update(serve_app.logins)
            outcome = await save_login(app, "normal", "oper", password=PASSWORD, reference="mine")
            assert outcome.status == "error" and outcome.stored and not outcome.mapped
            assert "stored" in outcome.message and "not mapped" in outcome.message
            assert "mine" in serve_app.creds[_serve.USER], "the credential stays"
            assert [c["reference"] for c in app.client.credentials()] == ["mine"]

    asyncio.run(check())


def test_a_reference_already_in_use_is_refused_and_shown_and_nothing_is_mapped(serve, wait_until) -> None:
    async def check() -> None:
        serve_app, url = serve(_locked_vault_serve())
        serve_app.hold_credential(_serve.USER, "mine", secret="THE-FIRST")
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await fixture_login(app, pilot)
            serve_app.unlocked.update(serve_app.logins)
            outcome = await save_login(app, "normal", "oper", password=PASSWORD, reference="mine")
            assert outcome.status == "error" and not outcome.stored
            assert outcome.message == "that reference is in use", "the core's own words"
            assert serve_app.creds[_serve.USER]["mine"]["secret"] == "THE-FIRST", "nothing is replaced"
            assert not serve_app.calls("POST", "/profiles/batch")

    asyncio.run(check())


def test_cancelling_the_passphrase_ends_the_save_as_cancelled(serve, wait_until) -> None:
    async def check() -> None:
        serve_app, url = serve(_locked_vault_serve())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await fixture_login(app, pilot)
            task = asyncio.create_task(save_login(app, "normal", "oper", password=PASSWORD, reference="mine"))
            await _prompt(app, pilot, wait_until)
            await pilot.press("escape")
            outcome = await asyncio.wait_for(task, 20)
            assert outcome.status == "cancelled" and not outcome.stored and not outcome.mapped
            assert not serve_app.calls("POST", "/profiles/batch") and not serve_app.unlock_bodies

    asyncio.run(check())


def test_a_key_is_stored_as_kind_key_with_its_text(serve, wait_until) -> None:
    async def check() -> None:
        serve_app, url = serve(_locked_vault_serve())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await fixture_login(app, pilot)
            serve_app.unlocked.update(serve_app.logins)
            outcome = await save_login(app, "normal", "oper", key=KEY, reference="mykey")
            assert outcome.status == "saved"
            assert serve_app.calls("POST", "/vault/credentials") == [
                {"reference": "mykey", "kind": "key", "login_name": "oper", "secret": KEY}]

    asyncio.run(check())


def test_an_encrypted_key_is_refused_with_the_cores_message(serve, wait_until) -> None:
    async def check() -> None:
        serve_app, url = serve(_locked_vault_serve())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await fixture_login(app, pilot)
            serve_app.unlocked.update(serve_app.logins)
            outcome = await save_login(app, "normal", "oper", key=KEY + "ENCRYPTED", reference="mykey")
            assert outcome.status == "error" and not outcome.stored
            assert outcome.message == "an encrypted private key is not accepted: decrypt it first"
            assert not serve_app.calls("POST", "/profiles/batch")

    asyncio.run(check())


async def _open_form(app, pilot, wait_until) -> SaveLoginScreen:
    await app.workspace().run_action_id("credentials")
    await wait_until(pilot, lambda: bool(app.screen.query("#cred-save")), "the credentials screen")
    app.screen.query_one("#cred-save", Button).press()
    await wait_until(pilot, lambda: isinstance(app.screen, SaveLoginScreen) and bool(app.screen.query("#save-send")),
                     "the form")
    return app.screen


def _fill(form: SaveLoginScreen, **fields: str) -> None:
    for name, value in fields.items():
        form.query_one(f"#save-{name}", Input).value = value


def test_the_form_reads_a_key_from_a_regular_file_once_and_keeps_neither_path_nor_text(
        serve, wait_until, tmp_path) -> None:
    async def check() -> None:
        key_file = tmp_path / "id_fixture"
        key_file.write_text(KEY)
        serve_app, url = serve(_locked_vault_serve())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await fixture_login(app, pilot)
            serve_app.unlocked.update(serve_app.logins)
            form = await _open_form(app, pilot, wait_until)
            _fill(form, targets="normal", username="oper", reference="mykey")
            form.query_one("#kind-key", RadioButton).value = True
            await pilot.pause()
            _fill(form, **{"key-path": str(key_file)})
            key_file.write_text("REPLACED-AFTER-TYPING")     # read when the save is sent, not when the path is typed
            key_file.write_text(KEY)
            form.query_one("#save-send", Button).press()
            await wait_until(pilot, lambda: bool(serve_app.calls("POST", "/profiles/batch")), "the save")
            assert serve_app.calls("POST", "/vault/credentials")[0]["secret"] == KEY
            await wait_until(pilot, lambda: app.screen is not form, "the form to close")
            for holder in (form, *form.query(Input), *form.query(KeyField)):
                assert not _holds(vars(holder), KEY) and not _holds(vars(holder), str(key_file)), type(holder).__name__

    asyncio.run(check())


def test_a_key_pasted_into_the_masked_field_is_sent_and_dropped(serve, wait_until, screen_text) -> None:
    async def check() -> None:
        serve_app, url = serve(_locked_vault_serve())
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            await fixture_login(app, pilot)
            serve_app.unlocked.update(serve_app.logins)
            form = await _open_form(app, pilot, wait_until)
            _fill(form, targets="normal", username="oper", reference="mykey")
            form.query_one("#kind-key", RadioButton).value = True
            await pilot.pause()
            field = form.query_one("#save-key", KeyField)
            field.focus()
            await pilot.pause()
            field.post_message(events.Paste(KEY))
            await pilot.pause()
            assert "OPENSSH PRIVATE KEY" not in screen_text(app) and "RklYVFVSRS1" not in screen_text(app), "masked"
            assert "•" in screen_text(app)
            form.query_one("#save-send", Button).press()
            await wait_until(pilot, lambda: bool(serve_app.calls("POST", "/profiles/batch")), "the save")
            assert serve_app.calls("POST", "/vault/credentials")[0] == {
                "reference": "mykey", "kind": "key", "login_name": "oper", "secret": KEY}
            assert field.value == "" and not _holds(vars(field), KEY)

    asyncio.run(check())


def test_a_key_path_that_is_not_a_regular_file_of_at_most_16_kib_is_refused_before_anything_is_sent(
        serve, wait_until, screen_text, tmp_path) -> None:
    async def check() -> None:
        big = tmp_path / "big"
        big.write_text("A" * (16 * 1024 + 1))
        small = tmp_path / "small"
        small.write_text("A" * (16 * 1024))      # exactly 16 KiB is allowed
        binary = tmp_path / "binary"
        binary.write_bytes(b"\xff\xfe\x00\x01")
        serve_app, url = serve(_locked_vault_serve())
        app = TsbTuiApp(url)
        async with app.run_test(size=(140, 40)) as pilot:
            await fixture_login(app, pilot)
            serve_app.unlocked.update(serve_app.logins)
            form = await _open_form(app, pilot, wait_until)
            _fill(form, targets="normal", username="oper", reference="mykey")
            form.query_one("#kind-key", RadioButton).value = True
            await pilot.pause()
            for path, words in ((tmp_path, "regular file"), (big, "16 KiB"), (tmp_path / "absent", "cannot read"),
                                (binary, "text")):
                _fill(form, **{"key-path": str(path)})
                form.query_one("#save-send", Button).press()
                await wait_until(pilot, lambda w=words: w in screen_text(app), f"the refusal naming {words}")
                assert not _vault_calls(serve_app), "nothing reaches the core"
            _fill(form, **{"key-path": str(small)})
            form.query_one("#save-send", Button).press()
            await wait_until(pilot, lambda: bool(serve_app.calls("POST", "/vault/credentials")), "16 KiB is accepted")
            # The save goes on to its mapping and then closes the form. The test ends only once it has, so the app is
            # never shut down with this save in flight (#182).
            await wait_until(pilot, lambda: not isinstance(app.screen, SaveLoginScreen), "the save ends: the form closes")

    asyncio.run(check())


def _hold_the_reply_until_the_form_is_pruned(monkeypatch) -> list[str]:
    """The save's reply, held until its form is being pruned: the screen still has its parent, and its widgets are
    gone. A reply that reaches the form late lands there when the form is dismissed, or the app shut down, in between
    (#182). The list says when the core answered ("answered") and whether the reply landed there ("landed")."""
    seen: list[str] = []
    real = credentials.save_login

    async def held(app, *args, **kw):
        form = app.screen
        outcome = await real(app, *args, **kw)
        seen.append("answered")
        deadline = asyncio.get_running_loop().time() + 10
        while asyncio.get_running_loop().time() < deadline:
            if form.parent is not None and not form.query("#save-send"):
                seen.append("landed")
                break
            await asyncio.sleep(0)
        return outcome

    monkeypatch.setattr(credentials, "save_login", held)
    return seen


async def _send_a_save(app, pilot, serve_app, wait_until) -> None:
    await fixture_login(app, pilot)
    serve_app.unlocked.update(serve_app.logins)
    form = await _open_form(app, pilot, wait_until)
    _fill(form, targets="normal", username="oper", password=PASSWORD, reference="mine")
    form.query_one("#save-send", Button).press()
    await wait_until(pilot, lambda: bool(serve_app.calls("POST", "/vault/credentials")), "the save is sent")


def test_a_reply_landing_while_esc_takes_the_form_away_leaves_the_tui_running(serve, wait_until, monkeypatch) -> None:
    """Esc while a save is in flight: the form goes. A reply landing while it was pruned (still attached, its widgets
    gone) passed the form's attached check, raised NoMatches in the save's worker and ended the TUI (#182)."""
    seen = _hold_the_reply_until_the_form_is_pruned(monkeypatch)

    async def check() -> None:
        serve_app, url = serve(_locked_vault_serve())
        app = TsbTuiApp(url)
        async with app.run_test(size=(140, 40)) as pilot:
            await _send_a_save(app, pilot, serve_app, wait_until)
            worker = next(w for w in app.workers if w.name == "save-login")
            await wait_until(pilot, lambda: "answered" in seen, "the core answers the save")
            await pilot.press("escape")
            await wait_until(pilot, lambda: worker.is_finished, "the save's worker ends")
            assert seen == ["answered", "landed"], "the reply landed while the form was being pruned"
            assert worker.state is WorkerState.SUCCESS, worker.error
            assert app.is_running and app.return_code is None, "the TUI keeps running"
            assert not isinstance(app.screen, SaveLoginScreen)

    asyncio.run(check())


def test_a_reply_landing_while_the_app_shuts_down_is_dropped(serve, wait_until, monkeypatch) -> None:
    """The app shut down while a save is in flight, as `run_test` does when a test ends: the reply lands while the form
    is pruned and must be dropped, not raise NoMatches in the save's worker (#182, CI's failure). The quit action takes
    another path, which cancels every worker before any screen is pruned."""
    seen = _hold_the_reply_until_the_form_is_pruned(monkeypatch)

    async def check() -> None:
        serve_app, url = serve(_locked_vault_serve())
        app = TsbTuiApp(url)
        async with app.run_test(size=(140, 40)) as pilot:
            await _send_a_save(app, pilot, serve_app, wait_until)
            await wait_until(pilot, lambda: "answered" in seen, "the core answers the save")

    asyncio.run(check())
    assert seen == ["answered", "landed"], "the reply landed while the form was being pruned"


def _holds(obj, needle: str, seen: set | None = None) -> bool:
    seen = set() if seen is None else seen
    if id(obj) in seen:
        return False
    seen.add(id(obj))
    if isinstance(obj, str):
        return needle in obj
    if isinstance(obj, bytes):
        return needle.encode() in obj
    if isinstance(obj, dict):
        return any(_holds(k, needle, seen) or _holds(v, needle, seen) for k, v in obj.items())
    if isinstance(obj, (list, tuple, set, frozenset)):
        return any(_holds(item, needle, seen) for item in obj)
    return False


class _HeldRequest:
    """One client request held in its thread before it reaches the core, then let go: the request is in flight, sent
    by the save and not yet answered."""

    def __init__(self, monkeypatch, name: str) -> None:
        self.entered, self.release, self.finished = threading.Event(), threading.Event(), threading.Event()
        real = getattr(Client, name)

        def held(client, *args, **kwargs):
            self.entered.set()
            self.release.wait(10)
            try:
                return real(client, *args, **kwargs)
            finally:
                self.finished.set()

        monkeypatch.setattr(Client, name, held)

    def reached(self) -> bool:
        return self.entered.is_set()

    async def settle(self, pilot, wait_until) -> None:
        self.release.set()
        await wait_until(pilot, self.finished.is_set, "the held request completes")


class _MappingNotYetSent:
    """The save's worker held after the store's answer, before it hands the mapping to the client, until let go."""

    def __init__(self, monkeypatch) -> None:
        self.at_mapping = False
        self.release = asyncio.Event()
        real = vault_flow.call

        async def held(app, func, *args, **kwargs):
            if getattr(func, "__name__", "") == "map_profiles":
                self.at_mapping = True
                await self.release.wait()
            return await real(app, func, *args, **kwargs)

        monkeypatch.setattr(vault_flow, "call", held)

    def reached(self) -> bool:
        return self.at_mapping

    async def settle(self, pilot, wait_until) -> None:
        self.release.set()


STEPS = {"store sent, not answered": lambda monkeypatch: _HeldRequest(monkeypatch, "store_credential"),
         "store answered, mapping not sent": _MappingNotYetSent,
         "mapping sent, not answered": lambda monkeypatch: _HeldRequest(monkeypatch, "map_profiles")}


async def _leave_mid_save(app, pilot, serve_app, wait_until, hold, *, unlocked: bool = True,
                          before_the_answer: Callable[[], Awaitable[None]] | None = None) -> CredentialsScreen:
    """Send a save from the form over the credentials list and press Esc once it reaches `hold`'s step. Then let that
    step go, and wait until every worker the save started has ended and the list behind the form is loaded.
    `before_the_answer`, when given, runs once the form has closed and the list reloaded, before the step is let go."""
    await fixture_login(app, pilot)
    if unlocked:
        serve_app.unlocked.update(serve_app.logins)
    form = await _open_form(app, pilot, wait_until)
    listing = app.screen_stack[-2]
    assert isinstance(listing, CredentialsScreen)
    _fill(form, targets="normal", username="oper", password=PASSWORD, reference="mine")
    before = set(app.workers)
    form.query_one("#save-send", Button).press()
    await wait_until(pilot, hold.reached, "the save at the held step")
    saving = [w for w in app.workers if w not in before and not w.is_finished]
    listed_before = len(serve_app.calls("GET", "/vault/credentials"))
    await pilot.press("escape")
    await wait_until(pilot, lambda: not isinstance(app.screen, SaveLoginScreen), "the form closes")
    await wait_until(pilot, lambda: listing.loaded and len(serve_app.calls("GET", "/vault/credentials")) > listed_before,
                     "the list behind the form reloads")
    if before_the_answer is not None:
        await before_the_answer()
    await hold.settle(pilot, wait_until)
    await wait_until(pilot, lambda: all(w.is_finished for w in saving), "every worker of the save ends")
    await wait_until(pilot, lambda: listing.loaded, "the list behind the form is loaded")
    await pilot.pause()
    return listing


def _save_toasts(app) -> list[tuple[str, str]]:
    """The toasts a save's outcome gave, as (title, message)."""
    return [(str(n.title), str(n.message)) for n in app._notifications
            if "mine" in str(n.message) or str(n.message).startswith("Not saved")]


@pytest.mark.parametrize("step", list(STEPS))
def test_esc_during_a_save_leaves_no_stored_login_unlisted_or_silently_unmapped(serve, wait_until, monkeypatch,
                                                                               step) -> None:
    """Esc while a save is in flight, at each of its steps (#183). Afterwards a login the vault holds is shown in the
    credentials list behind the form, and it is mapped to the target the form named or the person is told it is not.
    Whatever the save does on Esc (finishes its steps, reports what it left done, or Esc waits for it), a person must
    not be left with a stored login they cannot see or one silently left unmapped."""
    hold = STEPS[step](monkeypatch)

    async def check() -> None:
        serve_app, url = serve(_locked_vault_serve())
        app = TsbTuiApp(url)
        async with app.run_test(size=(140, 40)) as pilot:
            listing = await _leave_mid_save(app, pilot, serve_app, wait_until, hold)
            stored = "mine" in serve_app.creds.get(_serve.USER, {})
            mapped = serve_app.profiles.get(_serve.USER, {}).get("normal") == "mine"
            listed = "mine" in listing._references
            told = (any("mine" in str(n.message) for n in app._notifications)
                    or "mine" in str(listing.query_one("#cred-status").content))
            facts = f"{step}: vault holds it {stored}, mapped {mapped}, listed {listed}, told {told}"
            print(facts)
            assert not stored or listed, f"a stored login the list does not show ({facts})"
            assert not stored or mapped or told, f"a stored login left unmapped, and nothing said so ({facts})"

    asyncio.run(check())


@pytest.mark.parametrize("step", list(STEPS))
def test_a_save_left_once_its_store_went_out_finishes_its_steps_and_says_so_once(serve, wait_until, monkeypatch,
                                                                                step) -> None:
    """Esc once the store has gone out closes the form, and the save finishes its steps on the app's worker: it stores,
    maps, says so in one toast (a save that was already mapping when the person left included) and the list behind
    the form shows the login."""
    hold = STEPS[step](monkeypatch)

    async def check() -> None:
        serve_app, url = serve(_locked_vault_serve())
        app = TsbTuiApp(url)
        async with app.run_test(size=(140, 40)) as pilot:
            listing = await _leave_mid_save(app, pilot, serve_app, wait_until, hold)
            assert serve_app.profiles.get(_serve.USER, {}).get("normal") == "mine", "the mapping is sent and lands"
            assert _save_toasts(app) == [("saved", "Saved mine for normal.")]
            assert "mine" in listing._references

    asyncio.run(check())


class _RefusesMapping(VaultServe):
    def vault_http(self, method, path, headers, body, query, user):
        if (method, path) == ("POST", "/profiles/batch"):
            return self._err(422, "invalid_request", "a target is not yours to map")
        return super().vault_http(method, path, headers, body, query, user)


_NOT_MAPPED = ("The login was stored as mine but not mapped to normal: a target is not yours to map. "
               "Map or delete it from the credentials list.")


def test_a_left_save_whose_mapping_is_refused_says_the_login_is_stored_but_not_mapped(serve, wait_until,
                                                                                       monkeypatch) -> None:
    """A save left while its store was in flight, whose mapping the core then refuses: the stored login shows in the
    list, and one toast gives the form's own "stored but not mapped" words."""
    hold = _HeldRequest(monkeypatch, "store_credential")

    async def check() -> None:
        serve_app, url = serve(_RefusesMapping(salt=CHAIN.salt, accept=CHAIN.wire))
        app = TsbTuiApp(url)
        async with app.run_test(size=(140, 40)) as pilot:
            listing = await _leave_mid_save(app, pilot, serve_app, wait_until, hold)
            assert _save_toasts(app) == [("error", _NOT_MAPPED)]
            assert "mine" in listing._references
            assert "normal" not in serve_app.profiles.get(_serve.USER, {})

    asyncio.run(check())


def test_esc_before_the_store_is_sent_stops_the_save_with_nothing_stored(serve, wait_until, monkeypatch) -> None:
    """Esc while the save still reads the salt: nothing can have been stored, so the save stops there. No store is
    sent, nothing lands, and no toast follows."""
    hold = _HeldRequest(monkeypatch, "vault_salt")

    async def check() -> None:
        serve_app, url = serve(_locked_vault_serve())
        app = TsbTuiApp(url)
        async with app.run_test(size=(140, 40)) as pilot:
            listing = await _leave_mid_save(app, pilot, serve_app, wait_until, hold)
            assert not serve_app.calls("POST", "/vault/credentials"), "no store is sent"
            assert "mine" not in serve_app.creds.get(_serve.USER, {})
            assert "mine" not in listing._references
            assert _save_toasts(app) == []

    asyncio.run(check())


def test_a_left_save_whose_store_is_answered_vault_locked_ends_there_without_asking(serve, wait_until,
                                                                                     monkeypatch) -> None:
    """A store sent before Esc and answered `vault_locked` stored nothing: the left save ends there. No passphrase
    prompt opens over the screen the person went back to, the store is not sent again, and one toast says so."""
    hold = _HeldRequest(monkeypatch, "store_credential")

    async def check() -> None:
        serve_app, url = serve(_locked_vault_serve())
        app = TsbTuiApp(url)
        async with app.run_test(size=(140, 40)) as pilot:
            listing = await _leave_mid_save(app, pilot, serve_app, wait_until, hold, unlocked=False)
            assert app.screen is listing, app.screen
            assert not any(isinstance(screen, PassphraseScreen) for screen in app.screen_stack)
            assert len(serve_app.calls("POST", "/vault/credentials")) == 1 and not serve_app.unlock_bodies
            assert "mine" not in serve_app.creds.get(_serve.USER, {})
            assert _save_toasts(app) == [("cancelled", "Not saved: the vault is locked.")]

    asyncio.run(check())


def test_a_left_save_whose_login_ends_under_it_says_nothing_at_login(serve, wait_until, monkeypatch) -> None:
    """A save left while its mapping was in flight, answered 401: the TSB login ended, and the app is back at Login.
    The save's outcome is the old login's: no toast shows its reference or targets there."""
    from tsb_tui.screens.login import LoginScreen

    class EndsAtMapping(VaultServe):
        def vault_http(self, method, path, headers, body, query, user):
            if (method, path) == ("POST", "/profiles/batch"):
                return self._err(401, "unauthenticated", "log in first")
            return super().vault_http(method, path, headers, body, query, user)

    hold = _HeldRequest(monkeypatch, "map_profiles")

    async def check() -> None:
        serve_app, url = serve(EndsAtMapping(salt=CHAIN.salt, accept=CHAIN.wire))
        app = TsbTuiApp(url)
        async with app.run_test(size=(140, 40)) as pilot:
            await _leave_mid_save(app, pilot, serve_app, wait_until, hold)
            await wait_until(pilot, lambda: isinstance(app.screen, LoginScreen), "Login after the 401")
            assert "mine" in serve_app.creds.get(_serve.USER, {}), "the store landed before the login ended"
            assert _save_toasts(app) == []

    asyncio.run(check())


class _FormRemovalHeld:
    """Textual takes a dismissed screen off the stack at once and removes it later. The save form's removal, held until
    let go: the form is off the stack and still attached and running, as it is for a moment after Esc."""

    def __init__(self, monkeypatch) -> None:
        self.form: SaveLoginScreen | None = None
        self.release = asyncio.Event()
        self._later: list[asyncio.Task] = []
        real = TsbTuiApp._replace_screen

        async def held(app, screen):
            if not isinstance(screen, SaveLoginScreen):
                return await real(app, screen)
            self.form = screen

            async def on_cue() -> None:
                await self.release.wait()
                await real(app, screen)

            self._later.append(asyncio.create_task(on_cue()))
            return screen

        monkeypatch.setattr(TsbTuiApp, "_replace_screen", held)

    async def let_go(self, pilot, wait_until) -> None:
        self.release.set()
        await wait_until(pilot, lambda: self.form is None or not self.form.is_attached, "the form is removed")


@pytest.mark.parametrize("reply", ["refused", "saved"])
def test_a_left_save_answered_before_its_form_is_removed_says_how_it_ended_in_a_toast(serve, wait_until, monkeypatch,
                                                                                    reply) -> None:
    """Esc once the store has gone out, and the core's answer lands before Textual has removed the form: the person has
    left, so the outcome goes the way of every left save (#183). A refused store is one toast with the core's words,
    never written to the departed form; a stored login is one toast and the list behind the form shows it."""
    hold = _HeldRequest(monkeypatch, "store_credential")
    removal = _FormRemovalHeld(monkeypatch)

    async def check() -> None:
        serve_app, url = serve(_locked_vault_serve())
        if reply == "refused":
            serve_app.hold_credential(_serve.USER, "mine", secret="THE-FIRST")
        app = TsbTuiApp(url)
        async with app.run_test(size=(140, 40)) as pilot:
            listing = await _leave_mid_save(app, pilot, serve_app, wait_until, hold)
            form = removal.form
            assert form is not None and form.is_attached and form.is_running, (
                "the answer landed while the form was off the stack and still there")
            toasts = [(str(n.title), str(n.message)) for n in app._notifications]
            if reply == "refused":
                assert toasts.count(("error", "that reference is in use")) == 1, toasts
                assert str(form.query_one("#save-result", Static).render()) == "Saving…", (
                    "the outcome was written to the form the person left")
            else:
                assert _save_toasts(app) == [("saved", "Saved mine for normal.")]
                assert "mine" in listing._references, "the stored login is not in the list behind the form"
            await removal.let_go(pilot, wait_until)

    asyncio.run(check())


class _HeldAnswer:
    """One client request that reaches the core and is answered there, its answer held in its thread until let go: the
    core has answered, and the answer has not landed in the TUI."""

    def __init__(self, monkeypatch, name: str) -> None:
        self.answered, self.release = threading.Event(), threading.Event()
        real = getattr(Client, name)

        def held(client, *args, **kwargs):
            try:
                return real(client, *args, **kwargs)
            finally:
                self.answered.set()
                self.release.wait(10)

        monkeypatch.setattr(Client, name, held)


def _vault_prompts(app) -> list:
    return [screen for screen in app.screen_stack if isinstance(screen, (PassphraseScreen, InitScreen))]


async def _sign_out_while_its_answer_is_held(app, pilot, wait_until, monkeypatch, name: str, user: str):
    """Send a save from the form, and once the core has answered its `name` request, before that answer lands, sign out
    (Menu Sign out's call). Then let the answer land. Returns the save's worker once it has ended or opened a prompt."""
    from tsb_tui.screens.login import LoginScreen

    await fixture_login(app, pilot, user)
    form = await _open_form(app, pilot, wait_until)
    _fill(form, targets="normal", username="oper", password=PASSWORD, reference="mine")
    hold = _HeldAnswer(monkeypatch, name)
    form.query_one("#save-send", Button).press()
    await wait_until(pilot, hold.answered.is_set, f"the core answers the save's {name}")
    worker = next(w for w in app.workers if w.name == "save-login")
    await app.sign_out()
    await wait_until(pilot, lambda: isinstance(app.screen, LoginScreen), "Login after the sign-out")
    hold.release.set()
    await wait_until(pilot, lambda: worker.is_finished or bool(_vault_prompts(app)), "the old login's answer lands")
    await pilot.pause()
    return worker


def test_a_store_answered_vault_locked_after_its_login_signed_out_opens_no_passphrase_over_login(
        serve, wait_until, monkeypatch) -> None:
    """Sign out while a save's store is answered `vault_locked` and not yet landed: the answer is the old login's, and a
    stale login's answer changes nothing. No passphrase prompt opens over Login, no unlock is sent, nothing is said
    there. The same answer for the unchanged login asks the passphrase (the test of a login holding no unlock)."""
    from tsb_tui.screens.login import LoginScreen

    async def check() -> None:
        serve_app, url = serve(_locked_vault_serve())
        app = TsbTuiApp(url)
        async with app.run_test(size=(140, 40)) as pilot:
            worker = await _sign_out_while_its_answer_is_held(app, pilot, wait_until, monkeypatch, "store_credential",
                                                              _serve.USER)
            assert not _vault_prompts(app), f"the old login's save opened a prompt over Login: {app.screen_stack}"
            assert isinstance(app.screen, LoginScreen), app.screen
            assert worker.state is WorkerState.SUCCESS, worker.error
            assert _vault_calls(serve_app).count(("POST", "/vault/credentials")) == 1 and not serve_app.unlock_bodies
            assert "mine" not in serve_app.creds.get(_serve.USER, {})
            assert _save_toasts(app) == []

    asyncio.run(check())


def test_a_salt_read_answered_after_its_login_signed_out_opens_no_vault_setup_over_login(
        serve, wait_until, monkeypatch) -> None:
    """Sign out while a save's salt read is answered (a salt minted, the vault not sealed) and not yet landed: the
    answer is the old login's. No vault setup opens over Login, nothing is minted, sealed or stored, nothing is said
    there. The same answer for the unchanged login offers setup (the test of an uninitialised vault)."""
    from tsb_tui.screens.login import LoginScreen

    async def check() -> None:
        serve_app, url = serve(_locked_vault_serve())
        assert _serve.PEER not in serve_app.vault_users
        serve_app.minted[_serve.PEER] = serve_app.salt_wire
        app = TsbTuiApp(url)
        async with app.run_test(size=(140, 40)) as pilot:
            worker = await _sign_out_while_its_answer_is_held(app, pilot, wait_until, monkeypatch, "vault_salt",
                                                              _serve.PEER)
            assert not _vault_prompts(app), f"the old login's save opened a prompt over Login: {app.screen_stack}"
            assert isinstance(app.screen, LoginScreen), app.screen
            assert worker.state is WorkerState.SUCCESS, worker.error
            assert _vault_calls(serve_app) == [("GET", "/vault/salt")] and not serve_app.init_bodies
            assert _save_toasts(app) == []

    asyncio.run(check())


def test_a_left_save_that_ends_while_the_screen_is_locked_says_how_it_ended_once_it_is_unlocked(
        serve, wait_until, monkeypatch, screen_text) -> None:
    """A save left by Esc ends while the screen is locked: its mapping is refused, the login stays stored. Nothing of it
    shows over the lock screen, neither a toast nor the credential's name. Once the person unlocks, one toast gives the
    "stored but not mapped" words and the list behind the form shows the login. No toast is drawn while the screen is
    locked, so an outcome toasted then was lost (#183)."""
    hold = _HeldRequest(monkeypatch, "store_credential")

    async def check() -> None:
        serve_app, url = serve(_RefusesMapping(salt=CHAIN.salt, accept=CHAIN.wire, locks={"screen_lock_after": 30}))
        app = TsbTuiApp(url)
        async with app.run_test(size=(140, 40)) as pilot:
            clock = _wire(app)
            locks = []

            async def lock_the_screen() -> None:
                locks.append(await _locked(app, pilot, wait_until, clock, 31))

            listing = await _leave_mid_save(app, pilot, serve_app, wait_until, hold, before_the_answer=lock_the_screen)
            lock, = locks
            assert app.screen is lock and app.screen_lock.locked, "the save ended while the screen was locked"
            assert "mine" in serve_app.creds.get(_serve.USER, {}), "the login was stored"
            assert _save_toasts(app) == [], "a toast showed over the lock screen"
            assert "mine" not in flat(screen_text(app)), "the credential's name showed over the lock screen"
            await _unlock_with(lock, _serve.PASSWORD)
            await wait_until(pilot, lambda: not app.screen_lock.locked, "the screen to be unlocked")
            await wait_until(pilot, lambda: bool(_save_toasts(app)), "the left save's outcome after the unlock")
            assert _save_toasts(app) == [("error", _NOT_MAPPED)]
            await wait_until(pilot, lambda: listing.loaded and "mine" in listing._references,
                             "the list behind the form to show the login")

    asyncio.run(check())
