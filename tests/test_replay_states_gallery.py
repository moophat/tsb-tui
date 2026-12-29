"""The replay view's states, as pictures a person reviews (the replay design, revision 2, §8.3 U3; the designer's D3).

The gallery's replay pictures all show the end of a recording 0 s long. These show the states the design is about, at
160x45, 80x24 and 65x30 (the phone profile): playing just past a gap with input withheld, paused, input on with its
tape, and a failure's sentence in the transport row.

The fixture server serves one more recording here, `fixture-states`: 29:33 long, with typed input, a gap, and output
around it. Playback is held at a chosen frame by the player's own sleep, so each picture is the same on every run: the
held wait never ends, and every wait before it ends at once. A TSB line holds by the recording's time (P7), so the
gap line in the playing picture is held too.

Baselines live with the gallery's (`snapshots/redesign-p6/`) and are written, as the gallery's are, only when
`TSB_TUI_SNAPSHOT_DIR` names a directory.
"""

from __future__ import annotations

import asyncio
import datetime
import time
from pathlib import Path

import pytest
from snapshot_support import settle_snapshot
from test_redesign_gallery import _normalize_svg
from test_replay_view import open_tab

from tsb_tui import config as config_mod
from tsb_tui.app import TsbTuiApp
from tsb_tui.screens import replay_view
from tsb_tui.screens.replay_view import InputConsentDialog

SNAP_DIR = Path(__file__).parent / "snapshots" / "redesign-p6"
SIZES = ((160, 45), (80, 24), (65, 30))
RID = "fixture-states"
START = "2026-12-10T07:02:07Z"  # 14:02:07 in the pictures' zone
END = "2026-12-10T07:31:40Z"  # 29:33 later
BASE = int(datetime.datetime.fromisoformat(START).timestamp())  # START, in seconds
GAP = b"\r\n[TSB gap: 1204 bytes lost from 2026-12-10T07:14:21.204000Z to 2026-12-10T07:14:29.880000Z]\r\n"
TABLE = (b"Port      Name               Status       Vlan       Duplex  Speed Type\r\n"
         b"Gi1/0/1   uplink-a           connected    trunk        full    10G 10GBase-SR\r\n"
         b"Gi1/0/2   uplink-b           notconnect   trunk        auto   auto 10GBase-SR\r\n"
         b"Gi1/0/3   srv-rack4-01       connected    120          full     1G 1000BaseTX\r\n")
# (seconds after START, code, data): the frames of `fixture-states`, in index order.
FRAMES = (
    (0.0, 10, b"\r\n[TSB: size 80x24]\r\n"),
    (1.0, 0, b"rtr-core-01#"),
    (24.0, 1, b"show interfaces status\r"),
    (24.2, 0, b"show interfaces status\r\n"),
    (25.0, 0, TABLE),
    (25.1, 0, b"rtr-core-01#"),
    (743.0, 2, GAP),
    (746.0, 0, b"\r\n%LINK-3-UPDOWN: Interface GigabitEthernet1/0/2, changed state to down\r\n"),
    (747.0, 0, b"rtr-core-01#"),
    (753.0, 1, b"show clock\r"),
    (753.5, 0, b"show clock\r\n*14:14:39.912 ICT Thu Dec 10 2026\r\nrtr-core-01#"),
    (1773.0, 3, b""),
)
PAST_THE_GAP = 8  # frames 0-7 applied: the gap, and output 3 s after it, inside the gap line's 5 s hold
FAILS_FROM = 6  # with ranges of 6 frames, the second range answers 503


def frames() -> list[dict]:
    out = []
    for index, (offset, code, data) in enumerate(FRAMES):
        sec = BASE + int(offset)
        out.append({"index": index, "code": code, "data": data, "sec": sec, "usec": round((offset % 1) * 1_000_000)})
    return out


def serve_states(server, *, fail_from: int | None = None) -> None:
    """Add `fixture-states` to what the fixture server lists and serves; with `fail_from`, a frames read starting at
    or past that index answers 503, the index unavailable (§3.11)."""
    sources, record_of, http = server._recording_sources, server._recording_record, server._recording_http
    session = {"id": RID, "owner": "fixture-user", "target_id": "fixture-target", "session_type": "shell",
               "state": "killed", "created_at": START}

    def recording_sources(user, *, export=False):
        found = sources(user, export=export)
        if export or user == session["owner"]:
            found[RID] = {"session": session, "frames": frames(), "initial": True}
        return found

    def recording_record(item):
        record = record_of(item)
        return {**record, "end": END, "end_reason": "idle"} if record["id"] == RID else record

    def recording_http(user, path, query):
        if (fail_from is not None and path.strip("/") == f"recordings/{RID}/frames"
                and int(query.get("from_index", ["0"])[0]) >= fail_from):
            return server._err(503, "recordings_index_unavailable", "the recordings index is unavailable")
        return http(user, path, query)

    server._recording_sources = recording_sources
    server._recording_record = recording_record
    server._recording_http = recording_http


def hold_at(monkeypatch, position: int) -> None:
    """Every wait of the player ends at once until frame `position` is next; that wait never ends."""
    real = replay_view.ReplayPlayer
    players = []

    async def sleep(_seconds):
        if players and players[-1].position >= position:
            await asyncio.Event().wait()

    def player(*args, **kwargs):
        players.append(real(*args, **{**kwargs, "sleep": sleep}))
        return players[-1]

    monkeypatch.setattr(replay_view, "ReplayPlayer", player)


@pytest.fixture(autouse=True)
def saigon(monkeypatch):
    monkeypatch.setenv("TZ", "Asia/Ho_Chi_Minh")
    monkeypatch.setenv("TSB_TUI_MOTION_LEVEL", "none")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def app_for(url: str, size: tuple[int, int]) -> TsbTuiApp:
    app = TsbTuiApp(url, cfg=config_mod.load(profile="phone")) if size == (65, 30) else TsbTuiApp(url)
    app.animation_level = "none"
    return app


async def open_states(app, pilot, wait_until, *, play: bool):
    screen = await open_tab(app, pilot, wait_until)
    await wait_until(pilot, lambda: screen.recordings.record(RID) is not None, "fixture-states listed")
    screen.open_replay(screen.recordings.record(RID), origin="recordings", play=play)
    await wait_until(pilot, lambda: screen.replay_open, "the replay view")
    return screen, screen.replay_view


async def picture(app, pilot, name: str, size: tuple[int, int]) -> None:
    app.clear_notifications()  # a toast lasts by the wall clock: the picture is of the rows
    await pilot.pause()
    await settle_snapshot(app, pilot, SNAP_DIR / f"{name}-{size[0]}x{size[1]}.svg", title=f"p6-{name}",
                          regen_env="TSB_TUI_SNAPSHOT_DIR", simplify=False, normalizer=_normalize_svg)


@pytest.mark.parametrize("size", SIZES)
def test_playing_just_past_a_gap_with_input_withheld(serve, wait_until, monkeypatch, size):
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, size)
        async with app.run_test(size=size) as pilot:
            screen, view = await open_states(app, pilot, wait_until, play=True)
            await wait_until(pilot, lambda: view.player.position == PAST_THE_GAP and view.player.playing,
                             "playing, held past the gap")
            await wait_until(pilot, lambda: view.transport.text.startswith((" ▶ playing ×1", " ▶ ×1")), "drawn")
            row = view.transport.text
            assert "╳" in row and "█" in row and "░" in row, row
            assert ("input withheld · 2 frames" if size[0] > 80 else "input withheld") in row
            assert "output lost here" in str(view.tsb_line.render())
            assert screen.status.text.rstrip().endswith("F1 Menu")
            await picture(app, pilot, "replay-playing", size)

    asyncio.run(check())


@pytest.mark.parametrize("size", SIZES)
def test_paused(serve, wait_until, monkeypatch, size):
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, size)
        async with app.run_test(size=size) as pilot:
            _, view = await open_states(app, pilot, wait_until, play=True)
            await wait_until(pilot, lambda: view.player.position == PAST_THE_GAP, "held past the gap")
            await pilot.press("space")
            await wait_until(pilot, lambda: not view.player.playing and view.transport.text.startswith(
                (" ▮▮ paused ×1", " ▮▮ ×1")), "paused, drawn")
            await picture(app, pilot, "replay-paused", size)

    asyncio.run(check())


@pytest.mark.parametrize("size", SIZES)
def test_input_on_with_its_tape(serve, wait_until, monkeypatch, size):
    hold_at(monkeypatch, len(FRAMES) - 2)  # both inputs applied, the last output and the end not yet

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, size)
        async with app.run_test(size=size) as pilot:
            _, view = await open_states(app, pilot, wait_until, play=False)
            await pilot.press("i")
            await wait_until(pilot, lambda: isinstance(app.screen, InputConsentDialog), "the input dialog")
            await pilot.press("enter")
            await wait_until(pilot, lambda: view.player.input_on, "input on")
            await pilot.press("space")
            await wait_until(pilot, lambda: view.player.position == len(FRAMES) - 2, "held before the last output")
            tape = str(view.input_tape.render())
            if size[0] > 65:
                assert "show interfaces status↵" in tape and "show clock↵" in tape
            else:  # the oldest entry leaves whole: no time is cut
                assert tape.strip() == "in … 14:14:40 show clock↵", tape
            if size[0] > 80:
                assert "input on · audited" in view.transport.text
            await picture(app, pilot, "replay-input-tape", size)

    asyncio.run(check())


@pytest.mark.parametrize("size", SIZES)
def test_a_failure_takes_the_transport_row(serve, wait_until, monkeypatch, size):
    monkeypatch.setenv("TSB_TUI_REPLAY_RANGE_FRAMES", str(FAILS_FROM))
    hold_at(monkeypatch, len(FRAMES) + 1)  # never held: the failure stops it

    async def check():
        server, url = serve()
        serve_states(server, fail_from=FAILS_FROM)
        app = app_for(url, size)
        async with app.run_test(size=size) as pilot:
            _, view = await open_states(app, pilot, wait_until, play=True)
            await wait_until(pilot, lambda: "TSB cannot read recordings now" in view.transport.text,
                             "the failure's sentence")
            assert view.transport.text.rstrip().endswith("r Retry")
            await picture(app, pilot, "replay-failure", size)

    asyncio.run(check())


@pytest.mark.parametrize("play", (True, False), ids=("playing", "paused"))
@pytest.mark.parametrize("size", ((40, 24), (46, 24)))
def test_below_its_width_input_withheld_is_on_the_status_row(serve, wait_until, monkeypatch, size, play):
    """tsb-tui #228, option (c): below the width where the transport row holds `input withheld` whole, the words lead
    the status row, muted, and the transport row keeps its play state, speed, time and timeline."""
    hold_at(monkeypatch, PAST_THE_GAP)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, size)
        async with app.run_test(size=size) as pilot:
            screen, view = await open_states(app, pilot, wait_until, play=True)
            await wait_until(pilot, lambda: view.player.position == PAST_THE_GAP and view.player.playing,
                             "playing, held past the gap")
            if not play:
                await pilot.press("space")
            head = " ▶ ×1   " if play else " ▮▮ ×1   "
            await wait_until(pilot, lambda: view.transport.text.startswith(head)
                             and screen.status.text.startswith("input withheld"), "drawn")
            assert "input withheld" not in view.transport.text
            await picture(app, pilot, "replay-playing" if play else "replay-paused", size)

    asyncio.run(check())


# -- tsb-tui #246 (ruled 12-29 13:3x): the seek, the end and loading at the gallery's narrowest sizes. --

NARROW_SIZES = ((40, 24), (46, 24))


def hold_answers(monkeypatch, position: int, *, screen: bool = False, frames_from: int | None = None) -> None:
    """As `hold_at`, and TSB's answers held: a seek's screen answer (`screen`), or every frames read from index
    `frames_from` on, so the transport row stays in its seek or loading state for the picture."""
    real = replay_view.ReplayPlayer
    players = []

    async def sleep(_seconds):
        if players and players[-1].position >= position:
            await asyncio.Event().wait()

    def player(*args, **kwargs):
        fetch_frames, fetch_screen = kwargs["fetch_frames"], kwargs["fetch_screen"]

        async def frames_held(a, b, include_input):
            if frames_from is not None and a >= frames_from:
                await asyncio.Event().wait()
            return await fetch_frames(a, b, include_input)

        async def screen_held(*args, **kwargs):
            if screen:
                await asyncio.Event().wait()
            return await fetch_screen(*args, **kwargs)

        players.append(real(*args, **{**kwargs, "sleep": sleep, "fetch_frames": frames_held,
                                      "fetch_screen": screen_held}))
        return players[-1]

    monkeypatch.setattr(replay_view, "ReplayPlayer", player)


@pytest.mark.parametrize("size", NARROW_SIZES)
def test_a_seek_to_a_time_at_narrow_widths(serve, wait_until, monkeypatch, size):
    """A Go to… time with TSB's screen answer held: `◐ going to 14:20:00` at 46 columns, `◐ to 14:20:00` at 40, the
    target whole and the timeline at its floor."""
    hold_answers(monkeypatch, PAST_THE_GAP, screen=True)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, size)
        async with app.run_test(size=size) as pilot:
            _screen, view = await open_states(app, pilot, wait_until, play=True)
            await wait_until(pilot, lambda: view.player.position == PAST_THE_GAP, "held past the gap")
            target = int(datetime.datetime.fromisoformat("2026-12-10T07:20:00+00:00").timestamp()) * 1_000_000
            seek = asyncio.ensure_future(view.player.seek("time", target))
            await wait_until(pilot, lambda: view.player.going is not None, "the seek under way")
            words = "◐ going to 14:20:00" if size[0] == 46 else "◐ to 14:20:00"
            await wait_until(pilot, lambda: view.transport.text.startswith(f" {words} "), "the seek's row")
            await picture(app, pilot, "replay-seek", size)
            seek.cancel()

    asyncio.run(check())


@pytest.mark.parametrize("size", NARROW_SIZES)
def test_the_end_at_narrow_widths(serve, wait_until, monkeypatch, size):
    """The recording played to its end: `■ end · killed 14:31:40` at 46 columns, `■ end · 14:31:40` at 40, the end
    time whole."""
    hold_at(monkeypatch, len(FRAMES) + 1)  # never held: it plays to its end

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, size)
        async with app.run_test(size=size) as pilot:
            _screen, view = await open_states(app, pilot, wait_until, play=True)
            await wait_until(pilot, lambda: view.player.at_end, "the end")
            words = "■ end · killed 14:31:40" if size[0] == 46 else "■ end · 14:31:40"
            await wait_until(pilot, lambda: view.transport.text.startswith(f" {words} "), "the end's row")
            await picture(app, pilot, "replay-end", size)

    asyncio.run(check())


@pytest.mark.parametrize("size", NARROW_SIZES)
def test_loading_at_narrow_widths(serve, wait_until, monkeypatch, size):
    """A frames read held (ranges of 6 frames, every read from index 6 on held): `◐ loading`, the clock whole and the
    timeline, at both sizes."""
    monkeypatch.setenv("TSB_TUI_REPLAY_RANGE_FRAMES", str(FAILS_FROM))
    hold_answers(monkeypatch, len(FRAMES) + 1, frames_from=FAILS_FROM)

    async def check():
        server, url = serve()
        serve_states(server)
        app = app_for(url, size)
        async with app.run_test(size=size) as pilot:
            _screen, view = await open_states(app, pilot, wait_until, play=True)
            await wait_until(pilot, lambda: view.player.position == FAILS_FROM and view.player.loading is not None,
                             "frame 6 next, its frames read held")
            await wait_until(pilot, lambda: view.transport.text.startswith(" ◐ loading "), "the loading row")
            await picture(app, pilot, "replay-loading", size)

    asyncio.run(check())
