"""The attached TUI logs in from a password file: `tsb-tui --user U --password-file PATH`
(plans/reports/design-261128-tui-password-file.md, § 1 D1-D5, § 2 D6-D9, § 3 option B1, § 4 D10-D11, tests 1 to 24).

Why it matters (Rule 9): the file is the only door by which a client agent hands a password to the attached TUI
(session model §7: "by a file or a descriptor"), so what is graded is that (1) the flags and the file checks are
drive's, refuse what cannot work (`-`, `--smoke`) and fail before Textual owns the terminal; (2) the login is the
ordinary one (the Login screen's own `_on_login_done`, so `locks` arrive) with no key pressed; (3) the password is
never in a widget, on the screen or in a crash dump, and never leaves a trace in stdout, stderr or the logs;
(4) a refused login falls back to the ordinary form and spends one attempt only; (5) sign-out and a 401 never log in
from the file again; (6) the lock of a file login (Frontend §10.4; screen-lock step 2, option B1): its keys resume it
only with the typed password, and `SIGUSR1` sent from outside reads the password again from the regular file the login
came from for the core's re-check, keeping no copy. A descriptor login has no such door, and a 403 or an unreadable
file withdraws it for the rest of the login (both the MAY of screen-lock step 2, the orchestrator's decisions of
2026-12-06); a 429, a 5xx or a transport failure keeps it.

Servers: `tsbc serve` (`VaultServe` + the held-request, late-answer and input-recording fixtures), never a real broker.
The signal is a real `SIGUSR1` to this process, sent only once the app's handler is in place. Every password here is a
synthetic constant.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import logging
import os
import signal
import stat
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from input_server import InputRecordingApp
from signout_support import HeldRequestApp
from stub_server import emit_live_output, record_output
from test_screen_lock import _locked, _unlock_with, _wire
from test_screen_lock_races import LateAnswerServe
from textual.widgets import Button, Input, Static
from textual.worker import WorkerFailed
from tsbc import _serve
from vault_support import VaultServe
from workspace_support import login, named_sessions, open_here

from tsb_tui import __main__ as entry
from tsb_tui import app as app_mod
from tsb_tui import config
from tsb_tui._transport import HttpError
from tsb_tui.app import TsbTuiApp
from tsb_tui.drive import commands
from tsb_tui.drive.commands import (
    DriveError,
    read_password_file,
    rereadable_password_path,
)
from tsb_tui.file_login import FileLogin
from tsb_tui.screens.lock import LockScreen
from tsb_tui.screens.login import LoginScreen
from tsb_tui.screens.terminal import TerminalScreen

FILE_PASSWORD = "FIXTURE-NOT-A-PASSWORD-file"       # the password the served account holds in these tests
WRONG_PASSWORD = "FIXTURE-NOT-A-PASSWORD-wrong"
ROTATED = ("FIXTURE-NOT-A-PASSWORD-rotated-1", "FIXTURE-NOT-A-PASSWORD-rotated-2")
SESSION_BYTE = b"SESSION-BYTE-ONE-d41d8cd9\r\n"
SESSION_BYTE_TWO = b"SESSION-BYTE-TWO-98f00b20\r\n"
BROKER = "http://127.0.0.1:9"                       # never connected to: main() stops before any request
WELCOME = "Logging in as "


class FileLoginServe(VaultServe, HeldRequestApp, InputRecordingApp):
    """The served account's password is `FILE_PASSWORD`. `login_bodies` keeps the raw bodies of `POST /auth/login`
    (the server redacts the password from `requests`)."""

    def __init__(self, *args, file_password: str = FILE_PASSWORD, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.login_bodies: list[dict] = []
        self.users[_serve.USER]["password_hash"] = self._account_hash(file_password)

    def http(self, method, path, headers, body):
        if (method, path) == ("POST", "/auth/login") and isinstance(body, dict):
            self.login_bodies.append(dict(body))
        return super().http(method, path, headers, body)


def _password_file(tmp_path: Path, content: str = FILE_PASSWORD, *, name: str = "pw") -> Path:
    path = tmp_path / name
    path.write_text(content + "\n", encoding="utf-8")
    path.chmod(0o600)
    return path


def _file_login(content: str = FILE_PASSWORD, user: str = _serve.USER) -> FileLogin:
    return FileLogin(user, content)


def _dump(app) -> str:
    return "\n".join(strip.text.rstrip() for strip in app.screen._compositor.render_strips())


def _no_trace(text: str) -> None:
    for secret in (FILE_PASSWORD, WRONG_PASSWORD, _serve.PASSWORD, *ROTATED):
        assert secret not in text, "a password value leaked"


def _forbid_app(monkeypatch) -> list:
    built: list = []
    monkeypatch.setattr(app_mod, "TsbTuiApp", lambda *a, **kw: built.append((a, kw)) or SimpleNamespace(
        run=lambda: None, return_code=0))
    return built


def _main_exits(argv: list[str], capsys) -> tuple[int, str]:
    with pytest.raises(SystemExit) as exit_:
        entry.main(argv)
    captured = capsys.readouterr()
    _no_trace(captured.out + captured.err)
    return exit_.value.code, captured.err


# -- flags and start (design § 1) --


@pytest.mark.parametrize("flags", [["--user", "someone"], ["--password-file", "somewhere"]])
def test_user_and_password_file_go_together(flags, capsys, monkeypatch) -> None:
    built = _forbid_app(monkeypatch)
    code, err = _main_exits(["--broker", BROKER, *flags], capsys)
    assert code == 2
    assert "--user and --password-file go together" in err
    assert not built


def test_password_file_dash_is_refused_and_stdin_is_not_read(capsys, monkeypatch) -> None:
    built = _forbid_app(monkeypatch)
    stdin = io.StringIO(f"{WRONG_PASSWORD}\n")
    monkeypatch.setattr(sys, "stdin", stdin)
    code, err = _main_exits(["--broker", BROKER, "--user", "someone", "--password-file", "-"], capsys)
    assert code == 2
    assert "--password-file: - is stdin, which the attached TUI reads its keys from" in err
    assert "/dev/fd/N" in err
    assert stdin.tell() == 0 and stdin.read() == f"{WRONG_PASSWORD}\n", "stdin was read"
    assert not built


def _case_missing(tmp_path: Path) -> str:
    return str(tmp_path / "absent")


def _case_directory(tmp_path: Path) -> str:
    return str(tmp_path)


def _case_device(tmp_path: Path) -> str:
    return "/dev/null"


def _case_empty(tmp_path: Path) -> str:
    path = tmp_path / "empty"
    path.write_bytes(b"")
    path.chmod(0o600)
    return str(path)


def _case_too_long(tmp_path: Path) -> str:
    path = tmp_path / "long"
    path.write_bytes(b"L" * 1025)
    path.chmod(0o600)
    return str(path)


def _case_not_utf8(tmp_path: Path) -> str:
    path = tmp_path / "binary"
    path.write_bytes(b"\xff\xfe-not-text\n")
    path.chmod(0o600)
    return str(path)


@pytest.mark.parametrize("make,words", [
    (_case_missing, "does not name a file"),
    (_case_directory, "does not name a file"),
    (_case_device, "is not a regular file or a pipe"),
    (_case_empty, "is empty"),
    (_case_too_long, "holds a password longer than 1024 bytes"),
    (_case_not_utf8, "is not UTF-8 text"),
], ids=["missing", "directory", "character-device", "empty", "1025-bytes", "not-utf8"])
def test_password_file_errors_are_drives(make, words, tmp_path, capsys, monkeypatch) -> None:
    built = _forbid_app(monkeypatch)
    path = make(tmp_path)
    with pytest.raises(DriveError) as drive:
        read_password_file(path)
    code, err = _main_exits(["--broker", BROKER, "--user", "someone", "--password-file", path], capsys)
    assert code == 2
    assert f"--password-file: {drive.value.why}" in err, "drive's own words, from drive's own reader"
    assert words in err
    assert "L" * 20 not in err and "-not-text" not in err, "what was read is never in the message"
    assert not built, "the app is not built before the file is checked"


def test_a_group_readable_file_warns_as_drive_does(tmp_path, capsys, monkeypatch) -> None:
    built = _forbid_app(monkeypatch)
    path = _password_file(tmp_path)
    path.chmod(0o640)
    assert stat.S_IMODE(path.stat().st_mode) & stat.S_IRWXG
    assert entry.main(["--broker", BROKER, "--user", "someone", "--password-file", str(path)]) == 0
    err = capsys.readouterr().err
    if sys.platform == "win32":
        assert "NOTICE: password file mode check skipped on Windows; stdin is the safer door" in err
    else:
        assert f"WARNING: {path} is group- or other-readable; it should be owner-only" in err
    _no_trace(err)
    assert len(built) == 1, "the login goes on: the app is built with the file login"
    assert repr(built[0][1]["file_login"]) == "<password: withheld>"


def test_password_file_with_smoke_is_refused(tmp_path, capsys, monkeypatch) -> None:
    from tsb_tui import smoke

    monkeypatch.setattr(smoke, "run", lambda *a, **kw: pytest.fail("the smoke path ran"))
    path = _password_file(tmp_path)
    code, err = _main_exits(["--smoke", "--target", "t", "--broker", BROKER,
                             "--user", "someone", "--password-file", str(path)], capsys)
    assert code == 2
    assert ("--user and --password-file are for the interactive TUI; "
            "--smoke takes its password from TSB_SUPERADMIN_PASSWORD_FILE") in err


def test_no_flag_or_variable_takes_a_password() -> None:
    parser = entry.build_parser()
    options = {option for action in parser._actions for option in action.option_strings}
    assert {option for option in options if "pass" in option or "secret" in option} == {"--password-file"}
    taking = [action for action in parser._actions if "--password-file" in action.option_strings]
    assert taking and taking[0].metavar == "PATH", "the one flag names a path"
    for name in ("TSB_TUI_PASSWORD", "TSB_TUI_PASSWORD_FILE"):
        with pytest.raises(config.ConfigError, match="unknown configuration key"):
            config.load(config_file=Path("/nonexistent"), environ={name: "x"})
    knobs = {key for key in config.KNOB_TYPES if "password" in key.lower() or "secret" in key.lower()}
    assert not knobs, f"a knob takes a password: {sorted(knobs)}"


# -- the login (design § 2) --


def test_a_file_login_reaches_the_workspace_with_no_key(serve, wait_until, caplog) -> None:
    async def check() -> None:
        serve_app, url = serve(FileLoginServe(locks={"screen_lock_after": 777}))
        app = TsbTuiApp(url, file_login=_file_login())
        with caplog.at_level(logging.DEBUG):
            async with app.run_test(size=(120, 40)) as pilot:             # the pilot presses no key
                await wait_until(pilot, lambda: isinstance(app.screen, TerminalScreen) and app.screen.is_mounted
                                 and app.screen.sidebar is not None, "the workspace, with no key pressed")
                assert serve_app.login_bodies == [{"username": _serve.USER, "password": FILE_PASSWORD}]
                assert app.username == _serve.USER
                assert app.screen_lock.settings is not None
                assert app.screen_lock.settings["screen_lock_after"] == 777, "locks came from the login answer"
                assert app.screen_lock.settings == serve_app.vault_locks()
        _no_trace(caplog.text)

    asyncio.run(check())


def test_the_file_password_never_enters_a_widget_or_the_screen(serve, wait_until) -> None:
    async def check() -> None:
        serve_app, url = serve(FileLoginServe())
        release = serve_app.holds[("POST", "/auth/login")] = threading.Event()
        app = TsbTuiApp(url, file_login=_file_login())
        async with app.run_test(size=(120, 40)) as pilot:
            try:
                await wait_until(pilot, serve_app.arrived.is_set, "the login to reach the server")
                login = app.screen
                assert isinstance(login, LoginScreen)
                username, password = login.query_one("#username", Input), login.query_one("#password", Input)
                assert username.value == _serve.USER and username.disabled
                assert password.value == "" and password.disabled
                assert login.query_one("#login-button", Button).disabled
                assert WELCOME + _serve.USER in str(login.query_one("#login-error", Static).render())
                assert "password from the file" in str(login.query_one("#login-error", Static).render())
                during = _dump(app)
                assert FILE_PASSWORD not in during and "•" not in during and "●" not in during, \
                    "no value and no bullets: a masked field would show the password's length"
                assert repr(app.file_login) == "<password: withheld>"
            finally:
                release.set()
            await wait_until(pilot, lambda: isinstance(app.screen, TerminalScreen) and app.screen.is_mounted,
                             "the workspace")
            assert FILE_PASSWORD not in _dump(app)
            assert not [w for w in app.screen.query(Input) if w.value == FILE_PASSWORD]

    asyncio.run(check())


def test_a_refused_file_login_shows_the_ordinary_form_and_does_not_retry(serve, wait_until) -> None:
    async def check() -> None:
        serve_app, url = serve(FileLoginServe())
        app = TsbTuiApp(url, file_login=_file_login(WRONG_PASSWORD))
        async with app.run_test(size=(120, 40)) as pilot:
            login = app.screen
            assert isinstance(login, LoginScreen)
            button = login.query_one("#login-button", Button)
            await wait_until(pilot, lambda: len(serve_app.login_bodies) == 1, "the one login")
            await wait_until(pilot, lambda: not button.disabled, "the form to come back")
            await pilot.pause(0.3)                                 # a retry would have arrived by now
            assert app.screen is login and not isinstance(app.screen, TerminalScreen), "no exit, no workspace"
            error = str(login.query_one("#login-error", Static).render())
            assert error == "The login with the password from the file was refused: unknown user or wrong password"
            username, password = login.query_one("#username", Input), login.query_one("#password", Input)
            assert username.value == _serve.USER and not username.disabled
            assert password.value == "" and not password.disabled
            assert app.focused is password
            assert not button.disabled
            assert len(serve_app.login_bodies) == 1, "the file is not read again and no second login is sent"
            _no_trace(error + _dump(app))
            # A person may type from here: the ordinary form works.
            username.value, password.value = _serve.USER, FILE_PASSWORD
            await pilot.click("#login-button")
            await wait_until(pilot, lambda: isinstance(app.screen, TerminalScreen), "a typed login to work")
            assert len(serve_app.login_bodies) == 2

    asyncio.run(check())


def test_a_crash_during_the_file_login_dumps_no_password(serve, wait_until) -> None:
    async def check() -> None:
        _serve_app, url = serve(FileLoginServe())
        app = TsbTuiApp(url, file_login=_file_login())

        def boom(user, password):                   # a frame that holds the password as a named local
            raise RuntimeError("synthetic failure")

        app.client.login = boom
        reports: list[str] = []

        def reported() -> bool:
            # Textual keeps the report as rendered segments (`Segments(console.render(Traceback(show_locals=True)))`)
            # and clears them once it has printed them at exit, so it is read here, while the app still holds it.
            reports.extend("".join(segment.text for segment in renderable.segments)
                           for renderable in app._exit_renderables)
            return bool(reports)

        with pytest.raises(WorkerFailed) as failed:             # run_test re-raises the crash that ended the app
            async with app.run_test(size=(120, 40)) as pilot:
                await wait_until(pilot, reported, "the crash dump", timeout_s=15)
        _no_trace(str(failed.value) + repr(failed.value.__cause__))
        dump = "\n".join(reports)
        assert "FileLoginCrashed" in dump and "RuntimeError" in dump, "the crash is reported, by type"
        _no_trace(dump)
        _no_trace(repr(app.file_login))
        assert "<password: withheld>" in repr(app.file_login) or app.file_login is None

    asyncio.run(check())


# -- sign-out, a 401, Lock now (design § 4) --


async def _logged_in_from_a_file(app, pilot, wait_until, serve_app, path: Path) -> TerminalScreen:
    await wait_until(pilot, lambda: isinstance(app.screen, TerminalScreen) and app.screen.is_mounted
                     and app.screen.sidebar is not None, "the workspace")
    assert len(serve_app.login_bodies) == 1
    path.unlink()                                       # nothing may read the file again
    return app.screen


async def _assert_ordinary_empty_form(app, pilot, wait_until, serve_app) -> None:
    await wait_until(pilot, lambda: isinstance(app.screen, LoginScreen) and app.screen.is_mounted, "the Login form")
    await pilot.pause(0.4)                              # a file login would have been sent by now
    login = app.screen
    username, password = login.query_one("#username", Input), login.query_one("#password", Input)
    assert username.value == _serve.USER, "the username is filled from --user"
    assert password.value == "" and not password.disabled and not username.disabled, "the ordinary form"
    assert not login.query_one("#login-button", Button).disabled
    assert str(login.query_one("#login-error", Static).render()).strip() == "", "no error: no file was read"
    assert len(serve_app.login_bodies) == 1, "no POST /auth/login after the first"
    _no_trace(_dump(app))


def test_sign_out_after_a_file_login_reads_no_file(serve, wait_until, tmp_path) -> None:
    async def check() -> None:
        serve_app, url = serve(FileLoginServe())
        path = _password_file(tmp_path)
        app = TsbTuiApp(url, file_login=_file_login(path.read_text().strip()))
        async with app.run_test(size=(120, 40)) as pilot:
            await _logged_in_from_a_file(app, pilot, wait_until, serve_app, path)
            await app.sign_out()
            await _assert_ordinary_empty_form(app, pilot, wait_until, serve_app)

    asyncio.run(check())


def test_a_401_after_a_file_login_returns_to_the_ordinary_form(serve, wait_until, tmp_path) -> None:
    async def check() -> None:
        serve_app, url = serve(FileLoginServe())
        path = _password_file(tmp_path)
        app = TsbTuiApp(url, file_login=_file_login(path.read_text().strip()))
        async with app.run_test(size=(120, 40)) as pilot:
            await _logged_in_from_a_file(app, pilot, wait_until, serve_app, path)
            serve_app.logins.clear()                    # the core ended the login (expiry, revocation, restart)
            app.call_api(app.client.me, on_done=lambda _me: None, on_error=app.notify_api_error)
            await _assert_ordinary_empty_form(app, pilot, wait_until, serve_app)

    asyncio.run(check())


def test_lock_now_under_a_file_login_locks_and_calls_the_operation(serve, wait_until) -> None:
    async def check() -> None:
        # `named_sessions` logs in with the fixture's own password, so this account holds it
        serve_app, url = serve(FileLoginServe(file_password=_serve.PASSWORD, locks={"screen_lock_after": 100000}))
        app = TsbTuiApp(url, file_login=_file_login(_serve.PASSWORD))
        async with app.run_test(size=(120, 40)) as pilot:
            await wait_until(pilot, lambda: isinstance(app.screen, TerminalScreen) and app.screen.is_mounted
                             and app.screen.sidebar is not None, "the workspace")
            workspace = app.screen
            sid, = named_sessions(url, serve_app, "rtr-7")
            record_output(serve_app, sid, SESSION_BYTE)
            await open_here(app, pilot, wait_until, sid)
            await wait_until(pilot, lambda: "SESSION-BYTE-ONE" in _dump(app), "the session's output")
            logins = len(serve_app.login_bodies)             # `named_sessions` made its own login on the server
            await workspace.run_action_id("lock_now")
            await wait_until(pilot, lambda: isinstance(app.screen, LockScreen) and app.screen.is_mounted,
                             "the lock screen")
            await wait_until(pilot, lambda: len(serve_app.calls("POST", "/auth/lock")) == 1, "the operation")
            dump = _dump(app)
            assert "SESSION-BYTE-ONE" not in dump and "rtr-7" not in dump, "no session content on the lock screen"
            assert len(serve_app.login_bodies) == logins, "the lock never logs in again"
            _no_trace(dump)

    asyncio.run(check())


@pytest.mark.skipif(sys.platform == "win32", reason="/dev/fd pipes are POSIX; Windows takes a file only")
def test_a_pipe_whose_writer_stays_open_returns_the_first_line() -> None:
    r, w = os.pipe()
    os.write(w, b"FIXTURE-NOT-A-PASSWORD-pipe\n")
    outcome: dict[str, object] = {}

    def read() -> None:
        try:
            outcome["value"] = read_password_file(f"/dev/fd/{r}")
        except BaseException as exc:  # noqa: BLE001
            outcome["error"] = exc

    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    try:
        thread.join(5)
        alive = thread.is_alive()
    finally:
        os.close(w)
        try:
            os.close(r)
        except OSError:
            pass
    assert not alive, "the reader waited on the pipe's writer to close"
    assert outcome.get("value") == "FIXTURE-NOT-A-PASSWORD-pipe"


# -- the lock of a file login, option B1 (design § 3, § 5 tests 14 to 24) --

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="SIGUSR1 is POSIX: Windows has no signal door")


class FileLockServe(LateAnswerServe):
    """The lock half's server. Its account holds the fixture's own password, so its sessions open for the file login.
    `screen_unlock_bodies` keeps the raw bodies of `POST /auth/screen-unlock` (the server redacts the password from
    `requests`); `screen_limited` answers it 429, `unlock_status` with that status, and `hold_route` holds its answer
    back (`LateAnswerServe`). `unlock_cookies` keeps the login cookie each of them came with. `login_bodies` as
    `FileLoginServe`; `rotate` changes the account's password."""

    def __init__(self, *args, **kwargs) -> None:
        kwargs.setdefault("locks", {"screen_lock_after": 30})
        super().__init__(*args, **kwargs)
        self.login_bodies: list[dict] = []
        self.unlock_cookies: list[str | None] = []
        self.unlock_status: int | None = None

    def http(self, method, path, headers, body):
        if (method, path) == ("POST", "/auth/login") and isinstance(body, dict):
            self.login_bodies.append(dict(body))
        if (method, path) == ("POST", "/auth/screen-unlock"):
            self.unlock_cookies.append(self._cookie(headers))
        return super().http(method, path, headers, body)

    def vault_http(self, method, path, headers, body, query, user):
        if (method, path) == ("POST", "/auth/screen-unlock") and self.unlock_status is not None:
            return self._err(self.unlock_status, "internal_error", "the broker could not check the password")
        return super().vault_http(method, path, headers, body, query, user)

    def rotate(self, password: str) -> None:
        self.users[_serve.USER]["password_hash"] = self._account_hash(password)


def _holder(path: Path | str) -> FileLogin:
    """The holder exactly as `tsb-tui --user … --password-file PATH` builds it (`__main__._read_file_login`)."""
    return entry._read_file_login(argparse.Namespace(user=_serve.USER, password_file=str(path)))


def _file_app(url: str, path: Path | str) -> tuple[TsbTuiApp, object]:
    """The app on the fake idle clock, wired before it mounts: the file login runs at mount and starts the clock."""
    app = TsbTuiApp(url, file_login=_holder(path))
    return app, _wire(app)


def _signal() -> None:
    """The outside signal, as `kill -USR1 <pid>` sends it. With no handler of the app's its default action would end
    this process, so the handler is asserted first."""
    assert callable(signal.getsignal(signal.SIGUSR1)), "no SIGUSR1 handler: the outside signal would end the TUI"
    os.kill(os.getpid(), signal.SIGUSR1)


def _lock_error(lock: LockScreen) -> str:
    return str(lock.query_one("#lock-error", Static).render())


async def _file_workspace(app, pilot, wait_until) -> TerminalScreen:
    await wait_until(pilot, lambda: isinstance(app.screen, TerminalScreen) and app.screen.is_mounted
                     and app.screen.sidebar is not None, "the workspace, logged in from the file")
    return app.screen


async def _resumed(app, pilot, wait_until, workspace, what: str) -> None:
    await wait_until(pilot, lambda: app.screen is workspace and not app.screen_lock.locked, what)


async def _nothing_sent(app, pilot, serve_app, lock: LockScreen, count: int = 0) -> None:
    await pilot.pause(0.4)                              # a re-check would have reached the server by now
    assert len(serve_app.screen_unlock_bodies) == count, "a re-check from the file was sent"
    assert app.screen is lock and app.screen_lock.locked, "the lock lifted"


def _traceless(caplog, capsys) -> None:
    _no_trace(caplog.text)
    captured = capsys.readouterr()
    _no_trace(captured.out + captured.err)


@posix_only
def test_the_trigger_re_checks_from_the_file_and_resumes(serve, wait_until, tmp_path, caplog, capsys) -> None:
    """Test 14: the signal reads the file and sends it to the re-check; the 204 lifts the lock, and the session's output
    that came behind it is current."""
    async def check() -> None:
        serve_app, url = serve(FileLockServe())
        app, clock = _file_app(url, _password_file(tmp_path, _serve.PASSWORD))
        async with app.run_test(size=(120, 40)) as pilot:
            workspace = await _file_workspace(app, pilot, wait_until)
            sid, = named_sessions(url, serve_app, "rtr-7")
            record_output(serve_app, sid, SESSION_BYTE)
            await open_here(app, pilot, wait_until, sid)
            await wait_until(pilot, lambda: "SESSION-BYTE-ONE" in _dump(app), "the session's output")
            await _locked(app, pilot, wait_until, clock, 31)
            assert "SESSION-BYTE-ONE" not in _dump(app), "no session content on the lock screen"
            emit_live_output(serve_app, serve_app.sessions[sid], SESSION_BYTE_TWO)      # the session runs on
            await pilot.pause(0.2)
            assert serve_app.screen_unlock_bodies == [], "nothing is re-checked before the signal"
            _signal()
            await _resumed(app, pilot, wait_until, workspace, "the signal's re-check to lift the lock")
            assert serve_app.screen_unlock_bodies == [{"password": _serve.PASSWORD}], "the file's content, once"
            await wait_until(pilot, lambda: "SESSION-BYTE-TWO" in _dump(app), "the output that came behind the lock")
            _no_trace(_dump(app))

    with caplog.at_level(logging.DEBUG):
        asyncio.run(check())
    _traceless(caplog, capsys)


@posix_only
def test_the_file_is_read_again_at_each_re_check(serve, wait_until, tmp_path, caplog, capsys) -> None:
    """Test 15: no copy is kept. The file is rewritten after the login (the account's password changed with it), and
    each re-check sends the file as it is then."""
    async def check() -> None:
        serve_app, url = serve(FileLockServe())
        app, clock = _file_app(url, _password_file(tmp_path, _serve.PASSWORD))
        async with app.run_test(size=(120, 40)) as pilot:
            workspace = await _file_workspace(app, pilot, wait_until)
            for n, rotated in enumerate(ROTATED, start=1):
                serve_app.rotate(rotated)
                _password_file(tmp_path, rotated)
                await _locked(app, pilot, wait_until, clock, 31)
                _signal()
                await _resumed(app, pilot, wait_until, workspace, f"re-check {n} to lift the lock")
                assert serve_app.screen_unlock_bodies[-1] == {"password": rotated}, "the file as it is now"
                _no_trace(_dump(app))
            assert len(serve_app.screen_unlock_bodies) == 2
            assert serve_app.login_bodies == [{"username": _serve.USER, "password": _serve.PASSWORD}]

    with caplog.at_level(logging.DEBUG):
        asyncio.run(check())
    _traceless(caplog, capsys)


@posix_only
def test_a_refused_file_re_check_keeps_the_lock_and_the_login_and_withdraws_the_door(
        serve, wait_until, tmp_path, caplog, capsys) -> None:
    """Test 16: a 403 is not a lost login (screen-lock "MUST NOT log out on it"): the lock and the login stay, the
    refusal is shown, and the door is withdrawn so the user's failed-login budget is not spent on the file again."""
    async def check() -> None:
        serve_app, url = serve(FileLockServe())
        app, clock = _file_app(url, _password_file(tmp_path, _serve.PASSWORD))
        async with app.run_test(size=(120, 40)) as pilot:
            workspace = await _file_workspace(app, pilot, wait_until)
            _password_file(tmp_path, WRONG_PASSWORD)              # the file no longer holds the login's password
            lock = await _locked(app, pilot, wait_until, clock, 31)
            _signal()
            await wait_until(pilot, lambda: _lock_error(lock) == "The password in the file was refused.", "the 403")
            assert serve_app.screen_unlock_bodies == [{"password": WRONG_PASSWORD}]
            assert app.screen is lock and app.screen_lock.locked, "a 403 keeps the lock"
            assert not isinstance(app.screen, LoginScreen) and not serve_app.calls("POST", "/auth/logout")
            _password_file(tmp_path, _serve.PASSWORD)             # even a file that would pass now is not read again
            _signal()
            await _nothing_sent(app, pilot, serve_app, lock, count=1)
            _no_trace(_dump(app))
            await _unlock_with(lock, _serve.PASSWORD)              # the login is whole: the typed password resumes it
            await _resumed(app, pilot, wait_until, workspace, "the typed password to resume")

    with caplog.at_level(logging.DEBUG):
        asyncio.run(check())
    _traceless(caplog, capsys)


def _removed(path: Path) -> None:
    path.unlink()


def _a_fifo(path: Path) -> None:
    path.unlink()
    os.mkfifo(path)


@posix_only
@pytest.mark.parametrize("replace", [_removed, _a_fifo], ids=["removed", "replaced-by-a-fifo"])
def test_an_unreadable_file_keeps_the_lock_and_sends_nothing(replace, serve, wait_until, tmp_path, caplog,
                                                              capsys) -> None:
    """Test 17: a file that is gone, or a pipe put in its place, is never followed: no request, the lock stays, the
    message names no path, and the door is withdrawn even once a readable file is back."""
    async def check() -> None:
        serve_app, url = serve(FileLockServe())
        path = _password_file(tmp_path, _serve.PASSWORD)
        app, clock = _file_app(url, path)
        async with app.run_test(size=(120, 40)) as pilot:
            workspace = await _file_workspace(app, pilot, wait_until)
            lock = await _locked(app, pilot, wait_until, clock, 31)
            replace(path)
            _signal()
            await wait_until(pilot, lambda: _lock_error(lock) == "The password file could not be read.", "the message")
            await _nothing_sent(app, pilot, serve_app, lock)
            path.unlink(missing_ok=True)
            _password_file(tmp_path, _serve.PASSWORD)
            _signal()
            await _nothing_sent(app, pilot, serve_app, lock)
            assert str(path) not in _dump(app) and str(tmp_path) not in _dump(app), "the path is never shown"
            await _unlock_with(lock, _serve.PASSWORD)
            await _resumed(app, pilot, wait_until, workspace, "the typed password to resume")

    with caplog.at_level(logging.DEBUG):
        asyncio.run(check())
    _traceless(caplog, capsys)


@posix_only
def test_429_and_transport_failures_keep_the_door_for_the_next_trigger(serve, wait_until, tmp_path, monkeypatch,
                                                                       caplog, capsys) -> None:
    """Test 18: a 429, a 5xx and a transport failure are not final: the message is shown, the lock stays, and the next
    signal re-checks again."""
    async def check() -> None:
        serve_app, url = serve(FileLockServe())
        app, clock = _file_app(url, _password_file(tmp_path, _serve.PASSWORD))
        async with app.run_test(size=(120, 40)) as pilot:
            workspace = await _file_workspace(app, pilot, wait_until)
            lock = await _locked(app, pilot, wait_until, clock, 31)
            serve_app.screen_limited = True
            _signal()
            await wait_until(pilot, lambda: _lock_error(lock) == "too many failed attempts; try again later", "the 429")
            assert len(serve_app.screen_unlock_bodies) == 1 and app.screen is lock
            serve_app.screen_limited = False
            serve_app.unlock_status = 503
            _signal()
            await wait_until(pilot, lambda: _lock_error(lock) == "the broker could not check the password", "the 503")
            assert len(serve_app.screen_unlock_bodies) == 2 and app.screen is lock
            serve_app.unlock_status = None
            client = app.client
            original = client.screen_unlock
            attempts: list[bool] = []

            def request(value):
                attempts.append(True)
                if len(attempts) == 1:
                    raise HttpError("connection reset")
                return original(value)

            monkeypatch.setattr(client, "screen_unlock", request)
            _signal()
            await wait_until(pilot, lambda: _lock_error(lock) == "connection reset", "the transport failure")
            assert len(serve_app.screen_unlock_bodies) == 2 and app.screen is lock, "nothing reached the server"
            _signal()
            await _resumed(app, pilot, wait_until, workspace, "the next signal to resume")
            assert len(attempts) == 2
            assert serve_app.screen_unlock_bodies[-1] == {"password": _serve.PASSWORD}
            _no_trace(_dump(app))

    with caplog.at_level(logging.DEBUG):
        asyncio.run(check())
    _traceless(caplog, capsys)


def _pipe_descriptor(tmp_path: Path, closing: list[int]) -> str:
    read_end, write_end = os.pipe()
    closing += [read_end, write_end]
    os.write(write_end, (_serve.PASSWORD + "\n").encode())
    return f"/dev/fd/{read_end}"


def _file_descriptor(tmp_path: Path, closing: list[int]) -> str:
    fd = os.open(_password_file(tmp_path, _serve.PASSWORD), os.O_RDONLY)
    closing.append(fd)
    return f"/dev/fd/{fd}"


def _file_descriptor_unnormalized(tmp_path: Path, closing: list[int]) -> str:
    """The same descriptor spelled with a `.` in it: still a descriptor, though it does not start with `/dev/fd/`."""
    return _file_descriptor(tmp_path, closing).replace("/dev/fd/", "/dev/./fd/")


@posix_only
@pytest.mark.parametrize("descriptor", [_pipe_descriptor, _file_descriptor, _file_descriptor_unnormalized],
                         ids=["pipe", "regular-file-on-a-descriptor", "regular-file-on-a-descriptor-unnormalized"])
def test_a_descriptor_login_has_no_file_re_check(descriptor, serve, wait_until, tmp_path, caplog, capsys) -> None:
    """Test 19: a login from a descriptor cannot be read again, so the signal sends nothing for it (the MAY of
    screen-lock step 2; the orchestrator's decision of 2026-12-06), whatever the descriptor names, and the TUI lives on
    through it; the typed field still resumes the lock."""
    closing: list[int] = []

    async def check() -> None:
        serve_app, url = serve(FileLockServe())
        app, clock = _file_app(url, descriptor(tmp_path, closing))
        async with app.run_test(size=(120, 40)) as pilot:
            workspace = await _file_workspace(app, pilot, wait_until)
            assert serve_app.login_bodies == [{"username": _serve.USER, "password": _serve.PASSWORD}]
            lock = await _locked(app, pilot, wait_until, clock, 31)
            _signal()
            await _nothing_sent(app, pilot, serve_app, lock)
            await _unlock_with(lock, _serve.PASSWORD)
            await _resumed(app, pilot, wait_until, workspace, "the typed password to resume")
            assert serve_app.screen_unlock_bodies == [{"password": _serve.PASSWORD}], "the typed one only"

    try:
        with caplog.at_level(logging.DEBUG):
            asyncio.run(check())
    finally:
        for fd in closing:
            os.close(fd)
    _traceless(caplog, capsys)


@posix_only
@pytest.mark.parametrize("spelling", ["/dev/fd/{fd}", "/dev/./fd/{fd}", "//dev/fd/{fd}", "/dev/fd/../fd/{fd}",
                                      "/proc/self/fd/{fd}", "/proc/self/./fd/{fd}"])
def test_a_descriptor_is_classified_on_its_normalized_path(spelling, tmp_path) -> None:
    """A descriptor is one however its path is spelled: the rule reads the normalized absolute path and never follows
    the descriptor's link to the regular file behind it. That file's own path stays eligible."""
    path = _password_file(tmp_path, _serve.PASSWORD)
    fd = os.open(path, os.O_RDONLY)
    try:
        assert rereadable_password_path(spelling.format(fd=fd)) is None
        assert rereadable_password_path(str(path)) == str(path)
    finally:
        os.close(fd)


@posix_only
def test_the_typed_field_still_resumes_a_file_login_lock(serve, wait_until, tmp_path, caplog, capsys) -> None:
    """Test 20: the door does not replace the typed field. The typed password resumes a lock that has the door, and the
    door is still there afterwards."""
    async def check() -> None:
        serve_app, url = serve(FileLockServe())
        app, clock = _file_app(url, _password_file(tmp_path, _serve.PASSWORD))
        async with app.run_test(size=(120, 40)) as pilot:
            workspace = await _file_workspace(app, pilot, wait_until)
            lock = await _locked(app, pilot, wait_until, clock, 31)
            await _unlock_with(lock, _serve.PASSWORD)
            await _resumed(app, pilot, wait_until, workspace, "the typed password to resume")
            await _locked(app, pilot, wait_until, clock, 31)
            _signal()
            await _resumed(app, pilot, wait_until, workspace, "the signal to resume the next lock")
            assert serve_app.screen_unlock_bodies == [{"password": _serve.PASSWORD}] * 2
            _no_trace(_dump(app))

    with caplog.at_level(logging.DEBUG):
        asyncio.run(check())
    _traceless(caplog, capsys)


@posix_only
def test_a_late_file_re_check_never_unlocks_a_newer_login(serve, wait_until, tmp_path, caplog, capsys) -> None:
    """Test 21: a 204 for the file login's re-check that arrives after a sign-out and a new login lifts nothing."""
    async def check() -> None:
        serve_app, url = serve(FileLockServe())
        app, clock = _file_app(url, _password_file(tmp_path, _serve.PASSWORD))
        async with app.run_test(size=(120, 40)) as pilot:
            await _file_workspace(app, pilot, wait_until)
            old_lock = await _locked(app, pilot, wait_until, clock, 31)
            serve_app.hold_route = ("POST", "/auth/screen-unlock")
            _signal()
            await wait_until(pilot, serve_app.arrived.is_set, "the re-check to be handled")
            await app.sign_out()
            await wait_until(pilot, lambda: isinstance(app.screen, LoginScreen) and app.screen.is_mounted, "Login")
            await login(app, pilot, _serve.USER, _serve.PASSWORD)
            new_lock = await _locked(app, pilot, wait_until, clock, 31)
            assert new_lock is not old_lock
            serve_app.release.set()
            await wait_until(pilot, serve_app.answered.is_set, "the late answer to go out")
            await pilot.pause(0.3)
            assert app.screen is new_lock and app.screen_lock.locked, "the file login's answer lifted the new lock"
            assert serve_app.screen_unlock_bodies == [{"password": _serve.PASSWORD}]

    with caplog.at_level(logging.DEBUG):
        asyncio.run(check())
    _traceless(caplog, capsys)


@posix_only
def test_a_file_re_check_never_goes_out_with_the_login_typed_after_a_401(serve, wait_until, tmp_path, monkeypatch,
                                                                         caplog, capsys) -> None:
    """The re-check is bound to the login that started it. While its worker reads the file, the core ends that login,
    a 401 sends the app to Login, and the same user logs in again by typing. The file's password then goes out only
    with the ended login's cookie, never with the new login's, and the stale answer ends the re-check (a later signal
    is not shut out) without touching the new login's screen."""
    reading, release = threading.Event(), threading.Event()
    read = commands.read_password_file

    def held_read(*args, **kwargs):
        reading.set()
        release.wait(10)
        return read(*args, **kwargs)

    async def check() -> None:
        serve_app, url = serve(FileLockServe())
        app, clock = _file_app(url, _password_file(tmp_path, _serve.PASSWORD))
        async with app.run_test(size=(120, 40)) as pilot:
            await _file_workspace(app, pilot, wait_until)
            await _locked(app, pilot, wait_until, clock, 31)
            ended = set(serve_app.logins)                        # the file login's cookie
            monkeypatch.setattr(commands, "read_password_file", held_read)
            _signal()
            await wait_until(pilot, reading.is_set, "the re-check's worker to read the file")
            serve_app.logins.clear()                             # the core ends the file's login
            app.call_api(app.client.me, on_done=lambda _me: None, on_error=app.notify_api_error)
            await wait_until(pilot, lambda: isinstance(app.screen, LoginScreen) and app.screen.is_mounted, "Login")
            workspace = await login(app, pilot, _serve.USER, _serve.PASSWORD)
            typed = set(serve_app.logins)                        # the typed login's cookie
            release.set()
            await wait_until(pilot, lambda: serve_app.unlock_cookies, "the re-check's request")
            assert serve_app.unlock_cookies[0] not in typed, "the file's password went out with the typed login's cookie"
            assert serve_app.unlock_cookies == [*ended], "the re-check went out on the ended login"
            await wait_until(pilot, lambda: not app.file_login.rechecking, "the dropped answer to end the re-check")
            assert app.screen is workspace and not app.screen_lock.locked, "the stale answer touched the new login"

    try:
        with caplog.at_level(logging.DEBUG):
            asyncio.run(check())
    finally:
        release.set()
    _traceless(caplog, capsys)


@posix_only
def test_a_typed_login_after_sign_out_has_no_file_re_check(serve, wait_until, tmp_path, caplog, capsys) -> None:
    """Test 22: the door belongs to the login the file made. After a sign-out and a typed login, the file is still
    there and still right, and the signal sends nothing."""
    async def check() -> None:
        serve_app, url = serve(FileLockServe())
        app, clock = _file_app(url, _password_file(tmp_path, _serve.PASSWORD))
        async with app.run_test(size=(120, 40)) as pilot:
            await _file_workspace(app, pilot, wait_until)
            await app.sign_out()
            await wait_until(pilot, lambda: isinstance(app.screen, LoginScreen) and app.screen.is_mounted, "Login")
            workspace = await login(app, pilot, _serve.USER, _serve.PASSWORD)
            lock = await _locked(app, pilot, wait_until, clock, 31)
            _signal()
            await _nothing_sent(app, pilot, serve_app, lock)
            await _unlock_with(lock, _serve.PASSWORD)
            await _resumed(app, pilot, wait_until, workspace, "the typed password to resume")
            assert serve_app.screen_unlock_bodies == [{"password": _serve.PASSWORD}], "the typed one only"
            assert len(serve_app.login_bodies) == 2, "the file login, then the typed one"

    with caplog.at_level(logging.DEBUG):
        asyncio.run(check())
    _traceless(caplog, capsys)


@posix_only
def test_the_file_re_check_dumps_no_password_on_a_crash(serve, wait_until, tmp_path) -> None:
    """Test 23: as test 10, for the re-check: an unexpected failure is reported by type, and Textual's locals dump holds
    no password."""
    async def check() -> None:
        _serve_app, url = serve(FileLockServe())
        app, clock = _file_app(url, _password_file(tmp_path, _serve.PASSWORD))
        reports: list[str] = []

        def reported() -> bool:
            reports.extend("".join(segment.text for segment in renderable.segments)
                           for renderable in app._exit_renderables)
            return bool(reports)

        def boom(password):                         # a frame that holds the password as a named local
            raise RuntimeError("synthetic failure")

        with pytest.raises(WorkerFailed) as failed:
            async with app.run_test(size=(120, 40)) as pilot:
                await _file_workspace(app, pilot, wait_until)
                app.client.screen_unlock = boom
                await _locked(app, pilot, wait_until, clock, 31)
                _signal()
                await wait_until(pilot, reported, "the crash dump", timeout_s=15)
        _no_trace(str(failed.value) + repr(failed.value.__cause__))
        dump = "\n".join(reports)
        assert "FileLoginCrashed" in dump and "RuntimeError" in dump, "the crash is reported, by type"
        _no_trace(dump)

    asyncio.run(check())


@posix_only
def test_no_key_lifts_a_file_login_lock(serve, wait_until, tmp_path, caplog, capsys) -> None:
    """Test 24 (B only): no key reaches the file's door, not `ctrl+r`, not Enter on an empty field, not the leader;
    the signal does (the control that shows the door is there)."""
    async def check() -> None:
        serve_app, url = serve(FileLockServe())
        app, clock = _file_app(url, _password_file(tmp_path, _serve.PASSWORD))
        async with app.run_test(size=(120, 40)) as pilot:
            workspace = await _file_workspace(app, pilot, wait_until)
            lock = await _locked(app, pilot, wait_until, clock, 31)
            for key in ("ctrl+r", "enter", "ctrl+backslash", "f1", "escape", "tab", "ctrl+q", "ctrl+u"):
                await pilot.press(key)
            await _nothing_sent(app, pilot, serve_app, lock)
            _signal()
            await _resumed(app, pilot, wait_until, workspace, "the signal to resume")
            assert serve_app.screen_unlock_bodies == [{"password": _serve.PASSWORD}]
            _no_trace(_dump(app))

    with caplog.at_level(logging.DEBUG):
        asyncio.run(check())
    _traceless(caplog, capsys)
