"""Helpers for the import screen's tests: exports on disk, a counting read seam, a record of what the client was asked
(never the export itself), and the screen opened, filled and previewed the way a person does it."""
from __future__ import annotations

import base64
import gc
import os
import sys
from pathlib import Path

from textual.widgets import Button, DataTable, Input, RadioButton
from tsb_contract_client import Client
from tsbc import _serve
from tsbc.fixtures import load_fixtures
from vault_support import CHAIN, VaultServe
from workspace_support import fixture_login

from tsb_tui.screens import target_import
from tsb_tui.screens.target_import import TargetImportScreen

# A Tabby export with one readable login (a credential the preview lists), one key-file reference and one local
# serial row. The password is a test value, never a real one.
EXPORT_WITH_LOGIN = b"""version: 1
profiles:
  - id: lab-a
    type: ssh
    name: Lab A
    options:
      host: lab-a.invalid
      user: ops
      password: fixture-import-secret
  - id: lab-b
    type: ssh
    name: Lab B
    options:
      host: lab-b.invalid
  - id: serial-1
    type: serial
    name: Serial
"""
# The same export with no readable credential: Write or Abort.
EXPORT_PLAIN = b"""version: 1
profiles:
  - id: lab-c
    type: ssh
    name: Lab C
    options:
      host: lab-c.invalid
"""
IMPORT_ACTIONS = ("preview_import", "commit_import", "abort_import", "resume_import")
TARGET_RIGHTS = ("target.edit", "target.private")
CONTRACT = Path(__file__).resolve().parents[1] / "contract"
_WATCHED: dict[str, list[str]] = {}


def _audit(event: str, args: tuple) -> None:
    if event == "open" and args and isinstance(args[0], (str, bytes, os.PathLike)):
        name = os.fsdecode(args[0])
        if name in _WATCHED:
            _WATCHED[name].append(event)


sys.addaudithook(_audit)


def watch_opens(path: Path) -> list[str]:
    """Every `open` of `path` from now on, through Python's audit hook (installed once; hooks cannot be removed)."""
    return _WATCHED.setdefault(os.fsdecode(path), [])


def fixture_docs() -> dict[str, dict]:
    loaded, errors = load_fixtures(CONTRACT)
    assert not errors, f"the contract tree does not load: {errors}"
    return {f"{fx.seam}/{fx.name}": fx.doc for fx in loaded}


def fixture_export(fmt: str) -> bytes:
    """The sanitized export the fixture's preview step sends, in the declared format."""
    doc = fixture_docs()[f"C1/target-import-preview-{fmt}"]
    return base64.b64decode(doc["case"]["steps"][0]["http"]["body"]["export_bytes"])


class ShapedImports(VaultServe):
    """The fixture server, its import answers passed through `shape(action, status, headers, body)` when a test
    needs an answer the fixture never gives on its own; every resume body it was sent, recorded (a resume carries
    no export); and the target-write and vault rights replaced per login by `held` when given."""

    def __init__(self, shape=None, held: dict[str, tuple[str, ...]] | None = None, **kwargs) -> None:
        super().__init__(salt=CHAIN.salt, accept=CHAIN.wire, **kwargs)
        self.shape = shape
        self.resume_bodies: list[dict] = []
        if held is not None:
            self._permissions = lambda user: (
                [p for p in _serve.ServeApp._permissions(user) if p not in (*TARGET_RIGHTS, "vault.admin")]
                + list(held.get(user, ())))

    def import_http(self, user, body, cookie):
        action = body.get("action") if isinstance(body, dict) else None
        if action == "resume":
            self.resume_bodies.append(dict(body))
        answer = super().import_http(user, body, cookie)
        return self.shape(action, *answer) if self.shape is not None else answer

    def error(self, status: int, code: str, progress: dict | None = None):
        status, headers, body = self._err(status, code, "target import request refused")
        if progress is not None:
            body["error"]["import_progress"] = progress
        return status, headers + [("Cache-Control", "no-store")], body


def progress_of(result: dict, **stages) -> dict:
    """The progress a written result's effects stand for, with the stages a test names."""
    return {"import_id": result["import_id"], "credentials_stored": result["credentials"]["stored"],
            "targets_written": [target["id"] for target in result["targets"]], "mapping": "not_requested",
            "audit": "complete", "index": "pending", "effects_known": True, **stages}


class TrackedExport(bytes):
    """The read seam's answer in the memory tests: a `bytes` subclass carries a `__dict__`, so the collector tracks
    every instance and the tests can count the ones still alive."""


def live_exports() -> int:
    gc.collect()
    return sum(1 for item in gc.get_objects() if type(item) is TrackedExport)


def write_export(tmp_path: Path, data: bytes = EXPORT_WITH_LOGIN, name: str = "export.yaml") -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


class Reads:
    """The file-read seam, counted: each request the screen sends must read the file once, just before it."""

    def __init__(self, monkeypatch, tracked: bool = False) -> None:
        self.count = 0
        original = target_import.read_export

        def read(path, limit):
            self.count += 1
            data = original(path, limit)
            return TrackedExport(data) if tracked else data

        monkeypatch.setattr(target_import, "read_export", read)


class Sent:
    """What the screen asked the client, in order: the action and its arguments, with any export bytes left out so
    the record itself never holds the export."""

    def __init__(self, monkeypatch) -> None:
        self.calls: list[tuple[str, list, dict]] = []
        for name in IMPORT_ACTIONS:
            original = getattr(Client, name)

            def spy(client, *args, _name=name, _original=original, **kwargs):
                shown = [arg for arg in args if not isinstance(arg, (bytes, bytearray))]
                self.calls.append((_name, shown, dict(kwargs)))
                return _original(client, *args, **kwargs)

            monkeypatch.setattr(Client, name, spy)

    def named(self, name: str) -> list[tuple[list, dict]]:
        return [(args, kwargs) for action, args, kwargs in self.calls if action == name]


async def open_import(app, pilot, wait_until, *, login: bool = True, resume: bool = False) -> TargetImportScreen:
    if login:
        await fixture_login(app, pilot)
    app.push_screen(TargetImportScreen(resume=resume))
    await wait_until(pilot, lambda: isinstance(app.screen, TargetImportScreen) and app.screen.is_mounted
                     and bool(app.screen.query("#import-error")), "the import screen")
    return app.screen


async def choose(pilot, screen, path, fmt: str, *, kind: str | None = None, share: str = "") -> None:
    """Type the path, declare the format, and set the destination, as the chooser's controls take them."""
    screen.query_one("#import-path", Input).value = str(path)
    screen.query_one(f"#import-format-{fmt}", RadioButton).value = True
    if kind is not None:
        screen.query_one(f"#import-kind-{kind}", RadioButton).value = True
    if share:
        screen.query_one("#import-share", Input).value = share
    await pilot.pause()


async def press(pilot, wait_until, screen, button: str, *, then: str | None = None) -> None:
    """Press a button and wait until the request it sends has its answer on screen (`then`: the view it leads to)."""
    before = screen.answers
    screen.query_one(f"#{button}", Button).press()
    await wait_until(pilot, lambda: screen.answers > before and not screen.busy, f"the answer to {button}",
                     timeout_s=20)
    if then is not None:
        assert screen.view == then, (screen.view, screen.error_text)


async def previewed(pilot, wait_until, screen, path, fmt: str = "tabby", **destination) -> None:
    await choose(pilot, screen, path, fmt, **destination)
    await press(pilot, wait_until, screen, "import-preview", then="preview")


def rows(screen, table: str) -> list[tuple[str, ...]]:
    widget = screen.query_one(f"#{table}", DataTable)
    return [tuple(str(cell) for cell in widget.get_row_at(index)) for index in range(widget.row_count)]
