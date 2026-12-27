"""Device-login pilot helpers. Answers exist only in memory."""
import json
from contextlib import asynccontextmanager
from pathlib import Path

from stub_server import DeviceLoginApp, StubServer
from textual.widgets import Input
from workspace_support import fixture_login

from tsb_tui.app import TsbTuiApp
from tsb_tui.screens.new_session import NewSessionScreen

SHAPE_FIXTURE = Path(__file__).resolve().parents[1] / "contract" / "fixtures" / "C2" / "ws-frames-shape-device-login.json"


def shape_frames(t, **fields):
    """The valid `t` frames of the pinned contract's C2/ws-frames-shape-device-login whose `fields` hold these values."""
    instances = json.loads(SHAPE_FIXTURE.read_text(encoding="utf-8"))["case"]["instances"]
    return [instance["doc"] for instance in instances if instance["valid"] and instance["doc"]["t"] == t
            and all(instance["doc"].get(key) == value for key, value in fields.items())]


def record_answers(monkeypatch):
    """Every `device_login_answer` the pane sends, as (prompt_id, how many answers), by wrapping the pinned client's call."""
    from tsb_contract_client import AsyncDeviceLogin

    sent = []
    real_answer = AsyncDeviceLogin.answer

    async def recording_answer(self, prompt_id, answers):
        sent.append((prompt_id, len(answers)))
        await real_answer(self, prompt_id, answers)

    monkeypatch.setattr(AsyncDeviceLogin, "answer", recording_answer)
    return sent


def password(prompt_id=1, attempt=1):
    return {"t": "device_login_prompt", "v": 1, "method": "password",
            "prompt_id": prompt_id, "attempt": attempt}


def code(prompt_id=2, attempt=1, *, text="Code:", echo=False):
    return {"t": "device_login_prompt", "v": 1, "method": "keyboard-interactive",
            "prompt_id": prompt_id, "attempt": attempt, "name": "Device", "instruction": "",
            "prompts": [{"text": text, "echo": echo}]}


@asynccontextmanager
async def opened(wait_until, *, rounds=None, recording=False, login_input=False,
                 outcome="connected", hostkey=False, **kwargs):
    stub = DeviceLoginApp(rounds=rounds if rounds is not None else [password()],
                          outcome=outcome, hostkey=hostkey, login_input=login_input,
                          recording_on_create=recording, **kwargs)
    with StubServer(stub) as url:
        app = TsbTuiApp(url)
        async with app.run_test(size=(120, 40)) as pilot:
            screen = await fixture_login(app, pilot)
            await wait_until(pilot, lambda: any(row.id == "normal" for row in app.workspace().targets.rows),
                             "the inventory")
            screen._new_session_dialog("normal", "ssh")
            await wait_until(pilot, lambda: isinstance(app.screen, NewSessionScreen) and app.screen.is_mounted
                             and bool(app.screen.query("#create-button")), "the prefilled dialog")
            dialog = app.screen
            await wait_until(pilot, lambda: stub.me_reads > 0, "login recording settings")
            await pilot.pause()
            try:
                yield app, pilot, screen, dialog, stub
            finally:
                stub.finish_gate.set()


async def pane_for(dialog, pilot, wait_until, *, consent=True):
    dialog.query_one("#device-login-start").press()
    await wait_until(pilot, lambda: dialog.app.workspace().front is not None
                     and bool(dialog.app.workspace().front.device_login), "device login slot")
    pane = dialog.app.workspace().front.device_login
    await wait_until(pilot, lambda: pane.is_mounted, "device login pane")
    if consent and pane.query_one("#login-consent").display:
        pane.query_one("#login-consent").press()
        await pilot.pause()
    return pane


async def start(dialog, pilot, wait_until):
    pane = await pane_for(dialog, pilot, wait_until)
    pane.query_one("#device-user", Input).value = "fixture-account"
    await pane.submit_user()
    await wait_until(pilot, lambda: pane.prompt is not None or pane.hostkey_pending, "device question")
    return pane


async def answer(pane, pilot, wait_until, value="", *, remember=False):
    if remember:
        pane.query_one("#device-remember").value = True
        await pilot.pause()
    boxes = list(pane.query(".device-answer"))
    for box in boxes:
        box.value = value
    await pane.send_answers()
    assert all(box.value == "" for box in boxes), "a sent answer remains in a widget"
    await pilot.pause()


def watch_sockets(monkeypatch, app):
    """Count every WebSocket the client opens from here on, by wrapping the two openers the TUI uses (the device-login
    socket and the session attach) and delegating. The fixture server records neither in its `requests`.

    Any reattach the code could schedule is made immediate: the pump's backoff and steady delays are forced to 1 ms, so a
    reattach scheduled after a close lands within a few loop turns and a short observation window covers it."""
    from tsb_contract_client import AsyncDeviceLogin

    from tsb_tui.model import attachment

    opens = []
    real_open = AsyncDeviceLogin.open
    real_attach = type(app.client).async_attach

    async def counting_open(*args, **kwargs):
        opens.append("device_login")
        return await real_open(*args, **kwargs)

    async def counting_attach(self, *args, **kwargs):
        opens.append("attach")
        return await real_attach(self, *args, **kwargs)

    real_init = attachment.AttachmentPump.__init__

    def fast_init(self, *args, **kwargs):
        kwargs.update(backoff_ms=(1,), steady_ms=1)
        real_init(self, *args, **kwargs)

    monkeypatch.setattr(AsyncDeviceLogin, "open", counting_open)
    monkeypatch.setattr(type(app.client), "async_attach", counting_attach)
    monkeypatch.setattr(attachment.AttachmentPump, "__init__", fast_init)
    return opens
