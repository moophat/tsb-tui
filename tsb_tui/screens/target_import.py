"""Import targets from another client's export (target-import): the person names the file and declares its format,
the core previews what it would write, and the person writes it, saving or discarding the credentials it lists.

The export is the person's secret material. It is read whole, in the request's worker thread, just before each request
(the preview, the commit, the commit sent again after an unlock), handed to the contract client and dropped before the
answer is shown; the screen keeps the path, the format and the share list, never the bytes. Nothing here parses the
file, opens a path named inside it, or shows a path the core did not send. Every string an answer carries is shown as
text, never as markup.

A committed import's ID is kept in `$XDG_STATE_HOME/tsb-tui/imports.json`, per core and username, until a complete
result arrives, so a restarted TUI can resume it.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import stat
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, DataTable, Input, RadioButton, RadioSet, Static
from tsb_contract_client import ApiError

from .. import saved_theme, vault_flow
from .._transport import HttpError
from ..model.targets import as_text
from .field_keys import STILL_BUSY, keys_handled
from .tab_keys import TAB_AT_ONCE
from .target_form import KIND_OWN, KIND_SHARED, kind_text

FORMAT_NAMES = {"tabby": "Tabby", "securecrt": "SecureCRT", "mobaxterm": "MobaXterm", "yaml": "YAML inventory"}
UNLOCK_CLASSES = {
    "user_unlocked": "user_unlocked: usable while you hold an unlock (sealed under your key)",
    "broker_unlocked": "broker_unlocked: usable whenever this deployment's broker key is present",
}
UNLOCK_CODES = ("vault_locked", "vault_not_initialized")
STALE = "import_preview_stale"
QUIT_ABORT_WAIT_S = 2.0
STATE_NAME = "imports.json"
VIEWS = {"choose": "import-choose", "preview": "import-preview-view", "org-class": "import-org-view",
         "result": "import-result-view", "progress": "import-progress-view", "resume": "import-resume-view"}
CRASHED = "The import request failed: {kind}. Nothing was confirmed; preview again."
# A request whose answer never came: the core may have recorded it before the answer was lost.
FAILED = "the request failed and its outcome is unknown"
PREVIEW_AGAIN = ("This preview no longer holds: the file changed, it expired, or it was aborted. Preview again.")


# -- the file, read only for a request --

class ExportRefused(Exception):
    """A file this screen does not send: too large for `import.max_file_bytes`, not a regular file, or unreadable.
    The message is fixed text and names no path."""


def _check_export(info: os.stat_result, limit: int) -> None:
    if not stat.S_ISREG(info.st_mode):
        raise ExportRefused("That path is not a file: name the export file itself.")
    if info.st_size > limit:
        raise ExportRefused(f"The file is larger than import.max_file_bytes ({limit} bytes); nothing was sent.")


def read_export(path: Path, limit: int) -> bytes:
    """The file's raw bytes, whole, at most `limit`: a larger file is refused before it is read (and a file that grew
    meanwhile, when it is read)."""
    try:
        _check_export(os.stat(path), limit)  # a path that is not a regular file is never opened, a device included
        with os.fdopen(os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)), "rb") as handle:
            _check_export(os.fstat(handle.fileno()), limit)  # the file opened: a pipe swapped in meanwhile never waits
            data = handle.read(limit + 1)
    except OSError as exc:
        raise ExportRefused(f"The file could not be read ({_os_words(exc) or 'read failed'}); nothing was sent.") from None
    if len(data) > limit:
        del data
        raise ExportRefused(f"The file is larger than import.max_file_bytes ({limit} bytes); nothing was sent.")
    return data


def _with_export(path: Path, limit: int, send: Callable[[bytes], dict]) -> dict:
    """Read the file and send it: the bytes live for this call only."""
    data = read_export(path, limit)
    try:
        return send(data)
    finally:
        del data


@dataclass
class Answer:
    """What a request came to, without the exception (whose frames held the export): the answer's value, or its
    code, words and progress. `local`: refused here, nothing sent."""

    value: dict | None = None
    code: str = ""
    message: str = ""
    status: int | None = None
    progress: dict | None = None
    local: bool = False
    crashed: bool = False


def _ask(call: Callable[[], dict], *, carries_export: bool = False) -> Answer:
    """Run one request (in a worker thread) and keep only what the screen shows of its answer. A request that carried
    the export and raised anything else crashed: that is no answer, and only its type is kept."""
    try:
        return Answer(call())
    except ExportRefused as exc:
        return Answer(code="refused_locally", message=str(exc), local=True)
    except ApiError as exc:
        progress = exc.detail.get("import_progress")
        return Answer(code=exc.code or "", message=exc.message, status=exc.status,
                      progress=progress if isinstance(progress, dict) else None)
    except (HttpError, OSError) as exc:
        return Answer(code="request_failed", message=_failed(exc) if carries_export else str(exc))
    except Exception as exc:
        if not carries_export:
            raise
        # Never the exception, its words or its arguments: its traceback holds the frames that held the export, and
        # whatever raised it may have put the export in its words.
        return Answer(code="request_failed", message=CRASHED.format(kind=type(exc).__name__), crashed=True)


def _os_words(exc: OSError) -> str | None:
    """An `OSError` told by its type and the OS's own text for its errno, or nothing without an errno: never its text
    or its strerror, which whatever raised it writes (and may have filled with the export)."""
    if not isinstance(exc.errno, int):
        return None
    try:
        return f"{type(exc).__name__}: {os.strerror(exc.errno)}"
    except (ValueError, OverflowError):
        return None


def _failed(exc: HttpError | OSError) -> str:
    """The words for a request that carried the export and failed: neutral, since the core may have recorded it, with
    the `OSError`'s words, or the `HttpError`'s cause (when one is kept) by its type, and its words when it is an
    `OSError`. Never any exception's text."""
    if isinstance(exc, OSError):
        words = _os_words(exc)
    else:
        cause = exc.__cause__ or exc.__context__
        words = _os_words(cause) if isinstance(cause, OSError) else type(cause).__name__ if cause else None
    return f"{FAILED}: {words}" if words else FAILED


# -- the import IDs kept across a restart --

def _state_file() -> Path:
    return saved_theme.state_path().with_name(STATE_NAME)


def _read_state() -> dict:
    try:
        state = json.loads(_state_file().read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return state if isinstance(state, dict) else {}


def _write_state(state: dict) -> None:
    """Atomic and private, as the theme's state file is written."""
    path = _state_file()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            fd = -1
            json.dump(state, stream, indent=1, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass


def _login(app: Any) -> SimpleNamespace:
    """The core and login a request is sent for, taken when it starts: its answer keeps and forgets the import ID
    under that login, whichever login holds the app by then."""
    return SimpleNamespace(_broker_url=app._broker_url, username=app.username)


def kept_imports(app: Any) -> list[str]:
    """The import IDs kept for this core and login, oldest first."""
    logins = _read_state().get(app._broker_url)
    ids = logins.get(app.username or "") if isinstance(logins, dict) else None
    return [item for item in ids if isinstance(item, str)] if isinstance(ids, list) else []


def _set_kept(app: Any, ids: list[str]) -> None:
    state = _read_state()
    logins = state.get(app._broker_url)
    logins = logins if isinstance(logins, dict) else {}
    if ids:
        logins[app.username or ""] = ids
    else:
        logins.pop(app.username or "", None)
    if logins:
        state[app._broker_url] = logins
    else:
        state.pop(app._broker_url, None)
    _write_state(state)


# A commit's worker keeps while the event loop or the quit thread forgets: each read, change and write is whole.
_STATE_LOCK = threading.Lock()


def keep_import(app: Any, import_id: str) -> None:
    with _STATE_LOCK:
        ids = kept_imports(app)
        if import_id not in ids:
            _set_kept(app, [*ids, import_id])


def forget_import(app: Any, import_id: str) -> None:
    with _STATE_LOCK:
        ids = kept_imports(app)
        if import_id in ids:
            _set_kept(app, [item for item in ids if item != import_id])


def _keeping(app: Any, who: SimpleNamespace, change: Callable[[Any, str], None], import_id: str) -> None:
    """Keep or forget an ID for the login `who`; a state file that cannot be written is said, with the ID to note
    down."""
    try:
        change(who, import_id)
    except OSError as exc:
        _unkept(app, import_id, _why(exc))


def _why(exc: OSError) -> str:
    """The words of a state file's error: its type and the OS's text for its errno, never the exception, whose
    traceback holds the frames it passed through (the commit's among them, with the export), nor its text or strerror,
    which whatever raised it writes."""
    return _os_words(exc) or "the state file could not be written"


def _unkept(app: Any, import_id: str, why: str) -> None:
    app.notify(f"The import ID could not be kept in the state file ({why}): note it down, {import_id}.",
               title="import", severity="warning", markup=False)


# -- what the screen shows of an answer --

def _locator(locator: dict) -> tuple[str, str]:
    return as_text(locator.get("index")), as_text(locator.get("name", ""))


def _planned(target: dict) -> str:
    user = f"{target['user']}@" if target.get("user") else ""
    port = f":{target['port']}" if target.get("port") else ""
    return as_text(f"{target.get('type', '')} {user}{target.get('host', '')}{port}")


def _mapping(mapping: dict | None) -> str:
    if mapping is None:
        return ""
    state = as_text(mapping.get("state"))
    return f"{state} {as_text(mapping['reference'])}" if "reference" in mapping else state


def _detail(issue: dict) -> str:
    """An option issue's fields or position; the known fields only, whatever else an issue carries."""
    parts = []
    if issue.get("fields"):
        parts.append("fields " + ", ".join(as_text(field) for field in issue["fields"]))
    if "position" in issue:
        parts.append(f"position {as_text(issue['position'])}")
    return " · ".join(parts)


def _issue_line(issue: dict) -> str:
    index, name = _locator(issue.get("locator") or {})
    detail = _detail(issue)
    return (f"  #{index} {name} · {as_text(issue.get('kind'))} · {as_text(issue.get('reason'))}"
            + (f" · {detail}" if detail else ""))


def _finished(result: dict) -> bool:
    """The import is over: written, or aborted. Any other outcome is one this TUI does not know, and proves nothing."""
    return result.get("outcome") in ("written", "aborted")


def _result_text(result: dict, kept: bool) -> str:
    """`kept`: the import's ID is recorded for Resume import…, so an outcome this TUI does not know can say it stays."""
    import_id = as_text(result.get("import_id"))
    if result.get("outcome") == "aborted":
        return f"Aborted: import {import_id}. Nothing was written."
    if not _finished(result):
        unknown = (f"Import {import_id}: the core answered an outcome this TUI does not know "
                   f"({as_text(result.get('outcome'))}). Nothing is taken as written")
        return (f"{unknown}, and its ID stays kept for Resume import…." if kept
                else f"{unknown}. Note this import ID: {import_id}.")
    targets = result.get("targets") or []
    issues = result.get("not_carried") or []
    credentials = result.get("credentials") or {}
    lines = [f"Written: import {import_id}", f"Targets written: {len(targets)}"]
    lines += [f"  {as_text(target.get('id'))}  {as_text(target.get('name', ''))}".rstrip() for target in targets]
    lines.append(f"Not carried: {len(issues)}")
    lines += [_issue_line(issue) for issue in issues]
    lines.append(f"Credentials: {as_text(credentials.get('choice'))}")
    for stored in credentials.get("stored") or []:
        lines.append(f"  stored {as_text(stored.get('reference'))} in {as_text(stored.get('layer'))} "
                     f"({as_text(stored.get('kind'))}) for {', '.join(as_text(t) for t in stored.get('target_ids') or [])}")
    for mapping in credentials.get("mappings") or []:
        reference = f" {as_text(mapping['reference'])}" if "reference" in mapping else ""
        lines.append(f"  mapping {as_text(mapping.get('target_id'))}: {as_text(mapping.get('state'))}{reference}")
    return "\n".join(lines)


def _progress_text(heading: str, progress: dict) -> str:
    stored = progress.get("credentials_stored") or []
    return "\n".join([
        heading,
        "Credentials stored: " + (", ".join(as_text(item.get("reference") if isinstance(item, dict) else item)
                                            for item in stored) or "none"),
        f"Targets written: {len(progress.get('targets_written') or [])}",
        f"Mapping: {as_text(progress.get('mapping'))}",
        f"Audit: {as_text(progress.get('audit'))}",
        f"Index: {as_text(progress.get('index'))}",
        f"Effects known: {'yes' if progress.get('effects_known') else 'no'}",
    ])


@dataclass
class Held:
    """The preview this screen holds: what its commit sends again (the path is read again, never the bytes kept)."""

    token: str
    import_id: str
    path: Path
    format: str
    share: list[str] | None
    credentials: bool


class TargetImportScreen(Screen):
    """Import targets: choose the file and its format, preview, then write; or resume an import by its ID."""

    DEFAULT_CSS = """
    TargetImportScreen { align: center middle; }
    TargetImportScreen #import-panel { width: 100%; max-width: 120; height: 100%; max-height: 45;
                                       border: round $frame; padding: 0 1; }
    TargetImportScreen .title { text-style: bold; }
    TargetImportScreen .note { color: $text-muted; }
    TargetImportScreen Static { height: auto; }
    TargetImportScreen Input { height: 1; margin: 0; border: none; }
    TargetImportScreen Input:focus, TargetImportScreen Input.-invalid:focus { height: 1; border: none !important;
                                                                              background-tint: $accent 30%; }
    TargetImportScreen RadioSet { height: auto; padding: 0; border: none; }
    TargetImportScreen Horizontal { height: auto; }
    # Compact buttons, one line each: every view keeps its controls in view at 80x24.
    TargetImportScreen Button { margin: 0 2 0 0; }
    TargetImportScreen #import-choose, TargetImportScreen #import-org-view,
    TargetImportScreen #import-share-box { height: auto; }
    TargetImportScreen #import-preview-view, TargetImportScreen #import-result-view,
    TargetImportScreen #import-progress-view, TargetImportScreen #import-resume-view { height: 1fr; }
    TargetImportScreen #import-entries { height: 1fr; min-height: 3; }
    TargetImportScreen #import-issues, TargetImportScreen #import-credentials { height: auto; max-height: 6; }
    TargetImportScreen #import-kept { height: auto; max-height: 10; }
    TargetImportScreen #import-share-you { width: auto; }
    TargetImportScreen #import-share { width: 1fr; }
    """
    BINDINGS: ClassVar[list[Binding]] = [*TAB_AT_ONCE, Binding("escape", "leave", "Back")]

    def __init__(self, *, resume: bool = False) -> None:
        super().__init__()
        self.start_resume = resume
        self._view = "resume" if resume else "choose"
        self.busy = False
        self.answers = 0  # answers shown so far, local refusals included
        self.error_text = ""
        self.import_id: str | None = None
        self._held: Held | None = None
        self._preview: dict | None = None
        self._resume_id: str | None = None
        self.kind_choice = False
        self.own = False
        self.offers_org = False
        self.caller = ""

    # -- layout --

    def compose(self) -> ComposeResult:
        rights = self.app.permissions
        self.caller = self.app.username or ""
        self.kind_choice = {"target.edit", "target.private"} <= rights
        self.own = "target.private" in rights
        self.offers_org = "vault.admin" in rights
        with Vertical(id="import-panel"):
            yield Static("Import targets", classes="title", markup=False)
            with Vertical(id="import-choose"):
                yield Static("File (its path; ~ is your home folder)", markup=False)
                yield Input(id="import-path", placeholder="~/exports/hosts.json")
                yield Static("Format, as you declare it: never taken from the file name", markup=False)
                with RadioSet(id="import-format"):
                    for fmt, name in FORMAT_NAMES.items():
                        yield RadioButton(name, id=f"import-format-{fmt}")
                if self.kind_choice:
                    yield Static("Kind", markup=False)
                    with RadioSet(id="import-kind"):
                        yield RadioButton(KIND_OWN, value=True, id="import-kind-own")
                        yield RadioButton(KIND_SHARED, id="import-kind-shared")
                else:
                    yield Static(kind_text(self.own), id="import-kind-fixed", markup=False)
                with Vertical(id="import-share-box"):
                    yield Static("Share with (comma-separated usernames, optional)", markup=False)
                    with Horizontal():
                        yield Static(f"{as_text(self.caller)} (you, always), ", id="import-share-you", markup=False)
                        yield Input(id="import-share")
                with Horizontal():
                    yield Button("Preview", id="import-preview", variant="primary", disabled=True, compact=True)
                    yield Button("Resume import…", id="import-resume-open", compact=True)
            with Vertical(id="import-preview-view"):
                yield Static("", id="import-id", markup=False)
                yield Static("", id="import-counts", markup=False)
                yield Input(id="import-filter", placeholder="filter by name, source reference or target ID")
                yield DataTable(id="import-entries", cursor_type="row", zebra_stripes=True)
                yield Static("Not carried", id="import-issues-title", classes="note", markup=False)
                yield DataTable(id="import-issues", cursor_type="row")
                yield Static("Credentials in the file (save or discard is yours to choose)",
                             id="import-credentials-title", classes="note", markup=False)
                yield DataTable(id="import-credentials", cursor_type="row")
                with Horizontal():
                    yield Button("Save", id="import-save", compact=True)
                    if self.offers_org:
                        yield Button("Save to org…", id="import-save-org", compact=True)
                    yield Button("Discard", id="import-discard", compact=True)
                    yield Button("Write", id="import-write", compact=True)
                    yield Button("Abort", id="import-abort", compact=True)
            with Vertical(id="import-org-view"):
                yield Static("Save the credentials to the org vault. Choose their unlock class: none is chosen "
                             "for you.", markup=False)
                yield self._class_choice()
                with Horizontal(id="import-org-buttons"):
                    yield Button("Save to org", id="import-org-confirm", disabled=True, compact=True)
                    yield Button("Back", id="import-org-back", compact=True)
            with Vertical(id="import-result-view"), VerticalScroll():
                yield Static("", id="import-result", markup=False)
            with Vertical(id="import-progress-view"):
                with VerticalScroll():
                    yield Static("", id="import-progress", markup=False)
                with Horizontal():
                    yield Button("Resume", id="import-resume", variant="primary", compact=True)
            with Vertical(id="import-resume-view"):
                yield Static("Resume an import by its ID. The IDs of imports committed here and not yet complete:",
                             markup=False)
                yield DataTable(id="import-kept", cursor_type="row")
                yield Input(id="import-resume-id", placeholder="imp-…")
                with Horizontal():
                    yield Button("Resume", id="import-resume-go", variant="primary", compact=True)
            yield Static("", id="import-error", markup=False)
            with Horizontal():
                yield Button("Close", id="import-close", compact=True)

    def on_mount(self) -> None:
        self.query_one("#import-entries", DataTable).add_columns("#", "Name", "Change", "Target", "Planned",
                                                                 "Mapping")
        self.query_one("#import-issues", DataTable).add_columns("#", "Name", "Kind", "Reason", "Detail")
        self.query_one("#import-credentials", DataTable).add_columns("Reference", "Kind", "Login", "Targets")
        self.query_one("#import-kept", DataTable).add_columns("Import ID")
        self.query_one("#import-share-box").display = self.own
        if self.start_resume:
            self._show_resume()
        else:
            self._show("choose")
            self.query_one("#import-path", Input).focus()

    def _show(self, view: str) -> None:
        self._view = view
        for name, widget_id in VIEWS.items():
            self.query_one(f"#{widget_id}").display = name == view

    @property
    def view(self) -> str:
        return self._view

    @property
    def holds_preview(self) -> bool:
        return self._held is not None

    @property
    def lists_credentials(self) -> bool:
        return self._held is not None and self._held.credentials

    def kept_shown(self) -> list[str]:
        table = self.query_one("#import-kept", DataTable)
        return [str(table.get_row_at(index)[0]) for index in range(table.row_count)]

    def _say(self, text: str) -> None:
        self.error_text = text
        self.query_one("#import-error", Static).update(Text(text))

    # -- the chooser --

    def _format(self) -> str | None:
        return next((fmt for fmt in FORMAT_NAMES if self.query_one(f"#import-format-{fmt}", RadioButton).value), None)

    def _is_own(self) -> bool:
        if self.kind_choice:
            return self.query_one("#import-kind-own", RadioButton).value
        return self.own

    def _share(self) -> list[str] | None:
        """An own import's list: the caller, then each comma-separated name beside them; a shared import has none."""
        if not self._is_own():
            return None
        text = self.query_one("#import-share", Input).value
        names = [name.strip() for name in text.split(",")] if text.strip() else []
        if any(not name for name in names):
            raise ValueError("Each comma-separated name must be nonempty.")
        return [self.caller, *names]

    def fill(self, path: str, fmt: str, share: list[str] | None) -> None:
        """Drive's way in: the path, the declared format, and the kind (`share` given: own, with those names beside
        the caller). A kind this login cannot import as is refused before anything is read."""
        own = share is not None
        if not self.kind_choice and own != self.own:
            raise ValueError("share: this login imports only own targets" if self.own
                             else "share: this login imports only shared targets; send no share")
        self.query_one("#import-path", Input).value = path
        self.query_one(f"#import-format-{fmt}", RadioButton).value = True
        if self.kind_choice:
            # Both set here: the set's own unpressing of the other button lands only after this returns.
            self.query_one("#import-kind-shared" if own else "#import-kind-own", RadioButton).value = False
            self.query_one("#import-kind-own" if own else "#import-kind-shared", RadioButton).value = True
        self.query_one("#import-share", Input).value = ", ".join(name for name in share or () if name != self.caller)

    def on_radio_set_changed(self, event: RadioSet.Changed) -> None:
        if event.radio_set.id == "import-format":
            self.query_one("#import-preview", Button).disabled = False
        elif event.radio_set.id == "import-kind":
            self.query_one("#import-share-box").display = event.pressed.id == "import-kind-own"
        elif event.radio_set.id == "import-class":
            self.query_one("#import-org-confirm", Button).disabled = False

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "import-filter" and self._preview is not None:
            self._fill_entries(event.value)

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id == "import-kept":
            self.query_one("#import-resume-id", Input).value = str(event.data_table.get_row_at(event.cursor_row)[0])

    # -- the buttons --

    @staticmethod
    def _class_choice() -> RadioSet:
        return RadioSet(*(RadioButton(label, id=f"import-class-{name}") for name, label in UNLOCK_CLASSES.items()),
                        id="import-class")

    async def _ask_class(self) -> None:
        """The unlock class is asked afresh each time the question opens: a new choice with none made (a radio set
        cannot be cleared once pressed) and its confirm disabled."""
        await self.query_one("#import-class", RadioSet).remove()
        choice = self._class_choice()
        await self.query_one("#import-org-view").mount(choice, before=self.query_one("#import-org-buttons"))
        self.query_one("#import-org-confirm", Button).disabled = True
        self._show("org-class")
        choice.focus()

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if self.busy:
            return
        button = event.button.id
        if button == "import-close":
            self.action_leave()
        elif button == "import-preview":
            self.busy = True  # from the press: Esc and the other buttons wait until the preview lands
            self.run_worker(self.preview(), exclusive=False)
        elif button == "import-save":
            self.run_worker(self.commit("save"), exclusive=False)
        elif button == "import-discard":
            self.run_worker(self.commit("discard"), exclusive=False)
        elif button == "import-write":
            self.run_worker(self.commit(None), exclusive=False)
        elif button == "import-save-org":
            await self._ask_class()
        elif button == "import-org-back":
            self._show("preview")
            self.query_one("#import-filter", Input).focus()
        elif button == "import-org-confirm":
            pressed = self.query_one("#import-class", RadioSet).pressed_button
            if pressed is not None and pressed.id is not None:
                self.run_worker(self.commit("save", "org", pressed.id.removeprefix("import-class-")), exclusive=False)
        elif button == "import-abort":
            self.run_worker(self.abort(), exclusive=False)
        elif button == "import-resume" and self._resume_id is not None:
            self.run_worker(self.resume(self._resume_id), exclusive=False)
        elif button == "import-resume-open":
            self._show_resume()
        elif button == "import-resume-go":
            self.busy = True  # from the press, as for Preview
            try:
                if not await keys_handled(self.query(Input)):
                    self._refuse(STILL_BUSY)  # nothing read, nothing sent
                    return
                typed = self.query_one("#import-resume-id", Input).value.strip()
            except BaseException:
                self.busy = False  # the wait or the read failed: nothing is handed on, and the screen is free
                raise
            self.run_worker(self.resume(typed), exclusive=False)  # `resume` frees it on every exit

    def action_leave(self) -> None:
        """Esc and Close. The class question goes back to the preview; otherwise the screen closes at once, and a
        preview it holds is aborted behind it."""
        if self.busy or not self.is_mounted:
            return
        if self._view == "org-class":
            self._show("preview")
            self.query_one("#import-filter", Input).focus()
            return
        held, self._held = self._held, None
        self.dismiss()
        if held is not None:
            self.app.run_worker(_abort_left(self.app, held), exclusive=False)

    # -- the requests, for a person's button and for drive alike --

    def _start(self) -> None:
        self.busy = True
        self._say("")

    def _land(self, answer: Answer) -> Answer:
        if answer.status == 401:
            self.app.notify_api_error(ApiError(401, answer.code, answer.message))
        self.busy = False
        self.answers += 1
        return answer

    def _refuse(self, text: str) -> Answer:
        self._say(text)
        return self._land(Answer(code="refused_locally", message=text, local=True))

    async def preview(self) -> Answer:
        try:
            return await self._preview_read()
        finally:
            self.busy = False  # on every exit: an answer, a refusal, a timeout, an error or a cancellation

    async def _preview_read(self) -> Answer:
        if not await keys_handled(self.query(Input)):
            return self._refuse(STILL_BUSY)  # nothing read, nothing sent
        fmt = self._format()
        if fmt is None:
            return self._refuse("Choose the file's format: it is declared, never guessed.")
        text = self.query_one("#import-path", Input).value.strip()
        if not text:
            return self._refuse("Type the export file's path.")
        try:
            share = self._share()
        except ValueError as exc:
            return self._refuse(str(exc))
        path = Path(os.path.expanduser(text))
        limit = self.app.cfg["import.max_file_bytes"]
        client = self.app.client
        self._start()
        answer = await asyncio.to_thread(_ask, lambda: _with_export(
            path, limit, lambda data: client.preview_import(fmt, data, share=share)), carries_export=True)
        if answer.value is not None:
            preview = answer.value
            token = preview.pop("preview_token")
            self._held = Held(token, preview["import_id"], path, fmt, share, bool(preview.get("credentials")))
            self._show_preview(preview)
        elif answer.code == "import_format_unsupported":
            self._say(f"The core cannot read this file as {FORMAT_NAMES[fmt]}: {answer.message}. "
                      "Check the format you declared, choose another, and preview again.")
        else:
            self._say(answer.message)
        return self._land(answer)

    async def commit(self, choice: str | None, destination: str | None = None, unlock_class: str | None = None,
                     *, unlock: bool = True) -> Answer:
        """Write the held preview. A save the core answers vault_locked or vault_not_initialized unlocks through the
        vault's own flow (which offers initialisation) and is sent once more, the file read again; under drive
        (`unlock` false) that answer is the result."""
        held = self._held
        if held is None:
            return self._refuse("No preview is open: preview the file first.")
        app = self.app
        limit = app.cfg["import.max_file_bytes"]
        client, who = app.client, _login(app)
        unkept: list[str] = []

        def send(data: bytes) -> dict:
            # The ID is on disk before the commit leaves: the core may record it before it answers, and a TUI that
            # dies meanwhile must still find the import at its next start.
            try:
                keep_import(who, held.import_id)
            except OSError as exc:
                unkept.append(_why(exc))
            return client.commit_import(held.token, held.format, data, share=held.share, credential_choice=choice,
                                        credential_destination=destination, unlock_class=unlock_class)

        self._start()
        for attempt in (1, 2):
            answer = await asyncio.to_thread(_ask, lambda: _with_export(held.path, limit, send), carries_export=True)
            while unkept:
                _unkept(app, held.import_id, unkept.pop())
            if unlock and attempt == 1 and answer.code in UNLOCK_CODES:
                result = await vault_flow.unlock(self.app, why="Unlock your vault to save the imported credentials.")
                if result.status == "unlocked":
                    continue
                self._show("preview")
                self._say(result.message or "The vault stayed locked: nothing was saved. Save again, Discard or "
                                            "Abort.")
                return self._land(answer)
            break
        self._committed(held, answer, client, who)
        return self._land(answer)

    def _committed(self, held: Held, answer: Answer, client: Any, who: SimpleNamespace) -> None:
        if answer.value is not None:
            self._held = None
            if _finished(answer.value):
                _keeping(self.app, who, forget_import, held.import_id)
            self._show_result(answer.value, who)
            self._refresh_targets()
        elif answer.code == STALE:
            self._held = None
            self._show("choose")
            self._say(PREVIEW_AGAIN)
        elif answer.crashed:
            # Nothing says what the core did: the preview is dropped and its abort sent behind, as on leaving. An
            # abort never undoes a commit the core recorded, and the ID kept before sending stays until one answers
            # aborted.
            self._held = None
            self._show("choose")
            self._say(answer.message)
            self.app.run_worker(_abort_left(self.app, held, after_crash=True, sent=(client, who)), exclusive=False)
        elif answer.progress is not None:
            other = answer.progress.get("import_id")
            if other == held.import_id:
                self._held = None  # its receipt holds it now: Resume continues it
                heading = (f"Import {as_text(other)} did not finish ({answer.message}). Resume continues it from "
                           "what the core recorded.")
            else:
                heading = (f"An unfinished import of yours, {as_text(other)}, stands in the way ({answer.message}). "
                           "Resume it, then import this file again.")
            self._show_progress(heading, answer.progress)
        elif answer.code in ("internal_error", "inventory_unavailable") or answer.status in (500, 503):
            self._show("preview")
            self._say(f"No effect is known: the core answered {answer.message} before recording any. Send it again, "
                      "or Abort.")
        elif answer.code == "request_failed":
            self._show("preview")
            self._say(f"The core did not answer ({answer.message}): whether anything was written is unknown. Send "
                      f"it again (the core continues import {held.import_id} if it recorded it), or Abort.")
        else:
            self._show("preview")
            self._say(answer.message)

    async def abort(self) -> Answer:
        held = self._held
        if held is None:
            return self._refuse("No preview is open: there is nothing to abort.")
        client, who = self.app.client, _login(self.app)
        self._start()
        answer = await asyncio.to_thread(_ask, lambda: client.abort_import(held.token))
        if answer.value is not None:
            self._held = None
            if _finished(answer.value):
                _keeping(self.app, who, forget_import, held.import_id)
            self._show_result(answer.value, who)
        elif answer.code == STALE:
            self._held = None
            self._show("choose")
            self._say(PREVIEW_AGAIN)
        elif answer.progress is not None:
            self._held = None
            self._show_progress(f"Import {as_text(answer.progress.get('import_id'))} was already committed "
                                f"({answer.message}): it cannot be aborted. Resume finishes it.", answer.progress)
        else:
            self._say(answer.message)
        return self._land(answer)

    async def resume(self, import_id: str) -> Answer:
        try:
            return await self._resume_read(import_id)
        finally:
            self.busy = False  # on every exit, as for the preview

    async def _resume_read(self, import_id: str) -> Answer:
        if not import_id:
            return self._refuse("Type or pick the import ID to resume.")
        client, who = self.app.client, _login(self.app)
        self._start()
        answer = await asyncio.to_thread(_ask, lambda: client.resume_import(import_id))
        if (answer.value is not None and _finished(answer.value)) or answer.code == STALE:
            _keeping(self.app, who, forget_import, import_id)
        # Taken away while drive awaited the resume (a 401 elsewhere went to Login): the answer is still drive's. Its
        # leaving the screen stack is the sign: a popped screen stays attached until its removal ends, its widgets
        # already pruned meanwhile, and stays mounted after.
        if self not in self.app.screen_stack:
            return self._land(answer)
        if answer.value is not None:
            self._show_result(answer.value, who)
            self._refresh_targets()
        elif answer.code == STALE:
            if self._view == "resume":
                self._fill_kept()
            self._say(f"No import {as_text(import_id)} of yours is recorded (it was never committed, or the core no "
                      "longer keeps it): there is nothing to resume.")
        elif answer.progress is not None:
            self._show_progress(f"Import {as_text(answer.progress.get('import_id'))} did not finish yet "
                                f"({answer.message}). Resume again later.", answer.progress)
        else:
            self._say(answer.message)
        return self._land(answer)

    def _refresh_targets(self) -> None:
        workspace = self.app.workspace()
        if workspace is not None:
            workspace.refresh_targets()

    # -- the views --

    def _show_preview(self, preview: dict) -> None:
        self._preview = preview
        self.import_id = preview["import_id"]
        entries = preview.get("targets") or []
        issues = preview.get("not_carried") or []
        credentials = preview.get("credentials") or []
        share = preview.get("share")
        kind = f"own, shared with {', '.join(as_text(name) for name in share)}" if share else "shared"
        self.query_one("#import-id", Static).update(Text(
            f"Import {as_text(self.import_id)} · {FORMAT_NAMES.get(preview.get('format'), '')} · {kind}"))
        creates = sum(1 for entry in entries if entry.get("change") == "create")
        updates = sum(1 for entry in entries if entry.get("change") == "update")
        skipped = sum(1 for issue in issues if issue.get("kind") == "row")
        self.query_one("#import-counts", Static).update(Text(
            f"{creates} to create · {updates} to update · {skipped} skipped · {len(credentials)} credential"
            + ("" if len(credentials) == 1 else "s")))
        self.query_one("#import-filter", Input).value = ""
        self._fill_entries("")
        issue_table = self.query_one("#import-issues", DataTable)
        issue_table.clear()
        for issue in issues:
            index, name = _locator(issue.get("locator") or {})
            issue_table.add_row(*(Text(cell) for cell in (index, name, as_text(issue.get("kind")),
                                                          as_text(issue.get("reason")), _detail(issue))))
        cred_table = self.query_one("#import-credentials", DataTable)
        cred_table.clear()
        for item in credentials:
            cred_table.add_row(*(Text(cell) for cell in (
                as_text(item.get("reference")), as_text(item.get("kind")), as_text(item.get("login_name")),
                ", ".join(as_text(target) for target in item.get("target_ids") or []))))
        self.query_one("#import-issues-title").display = issue_table.display = bool(issues)
        self.query_one("#import-credentials-title").display = cred_table.display = bool(credentials)
        for button in ("#import-save", "#import-discard", "#import-save-org"):
            for widget in self.query(button):
                widget.display = bool(credentials)
        self.query_one("#import-write").display = not credentials
        self._show("preview")
        # Never a commit button: Enter on the first focus writes nothing.
        self.query_one("#import-filter", Input).focus()

    def _fill_entries(self, needle: str) -> None:
        wanted = needle.strip().casefold()
        table = self.query_one("#import-entries", DataTable)
        table.clear()
        for entry in (self._preview or {}).get("targets") or []:
            index, name = _locator(entry.get("entry") or {})
            target = entry.get("target") or {}
            if wanted and not any(wanted in str(value).casefold() for value in (
                    entry.get("entry", {}).get("name", ""), entry.get("source_ref", ""), target.get("id", ""))):
                continue
            table.add_row(*(Text(cell) for cell in (index, name, as_text(entry.get("change")), as_text(target.get("id")),
                                                    _planned(target), _mapping(entry.get("mapping")))))

    def _show_result(self, result: dict, who: SimpleNamespace) -> None:
        kept = result.get("import_id") in kept_imports(who)
        self.query_one("#import-result", Static).update(Text(_result_text(result, kept)))
        self._show("result")
        self.query_one("#import-close", Button).focus()

    def _show_progress(self, heading: str, progress: dict) -> None:
        self._resume_id = progress.get("import_id") if isinstance(progress.get("import_id"), str) else None
        self.query_one("#import-progress", Static).update(Text(_progress_text(heading, progress)))
        self.query_one("#import-resume").display = self._resume_id is not None
        self._show("progress")
        self.query_one("#import-close", Button).focus()

    def _show_resume(self) -> None:
        self._fill_kept()
        self._show("resume")
        self.query_one("#import-resume-id", Input).focus()

    def _fill_kept(self) -> None:
        table = self.query_one("#import-kept", DataTable)
        table.clear()
        for import_id in kept_imports(self.app):
            table.add_row(Text(as_text(import_id)))


async def _abort_left(app: Any, held: Held, *, after_crash: bool = False,
                      sent: tuple[Any, SimpleNamespace] | None = None) -> None:
    """The abort of a preview whose screen was left: it runs behind; only a failure is said. After a commit that
    crashed, a conflict means the core recorded that commit (an abort never undoes one): the import may be written.
    `sent`: the client and login the commit went with, which its abort goes with too."""
    client, who = sent if sent is not None else (app.client, _login(app))
    answer = await asyncio.to_thread(_ask, lambda: client.abort_import(held.token))
    if answer.value is not None and _finished(answer.value):
        _keeping(app, who, forget_import, held.import_id)
    elif answer.value is not None:  # an outcome this TUI does not know: the preview may not be aborted, its ID stays
        app.notify(f"Import preview {held.import_id} was not aborted: the core answered an outcome this TUI does not "
                   f"know ({as_text(answer.value.get('outcome'))}). It expires on its own.", title="import",
                   severity="warning", markup=False)
    elif after_crash and answer.code == "import_conflict":
        app.notify(f"Import {held.import_id} may have been written before the request failed. Use Resume import… to "
                   "finish it.", title="import", severity="warning", markup=False)
    elif answer.code != STALE:
        app.notify(f"Import preview {held.import_id} was not aborted: {answer.message}. It expires on its own.",
                   title="import", severity="warning", markup=False)


async def abort_on_quit(app: Any) -> None:
    """Quitting with a preview open: send its abort and wait for it at most `QUIT_ABORT_WAIT_S`, then go on."""
    held = []
    for screen in app.screen_stack:
        if isinstance(screen, TargetImportScreen) and screen._held is not None:
            held.append(screen._held)
            screen._held = None
    if not held:
        return
    client, who = app.client, _login(app)
    finished = threading.Event()

    def send() -> None:
        try:
            for preview in held:
                answered = _ask(lambda token=preview.token: client.abort_import(token)).value
                if answered is not None and _finished(answered):
                    with contextlib.suppress(OSError):  # quitting: nowhere left to say so
                        forget_import(who, preview.import_id)
        finally:
            finished.set()

    threading.Thread(target=send, name="tsb-import-abort", daemon=True).start()
    await asyncio.to_thread(finished.wait, QUIT_ABORT_WAIT_S)
