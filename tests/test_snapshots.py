"""Snapshots of the screens the design draws, at the three sizes it draws them (design §3.4 test 7, last bullet).

Why it matters (Rule 9): the mockups are what the operator approved, and a reviewer compares pictures with pictures.
Each state the design shows (T1 the terminal, S1 the sidebar, F5 Who's here, F7 the stale dialog, F12 the status row's
states, A2 the agent's headless TUI) is built here in the running app at 65x30, 120x40 and 200x60, exported as text
and as SVG into the directory named by `TSB_TUI_SNAPSHOT_DIR` (a temporary one when it is not set), and its content is
asserted: the pill's words, the rail's glyphs at their cells, `cols a-b of N ▸` when the window pans, and each state's
status-row text. The files exist for a person and an Opus reviewer to open against the mockups (the orchestrator's
review, PR B gate 3); the assertions exist so that a screen that is wrong in a way a reviewer would miss, or drawn at
only two of the three sizes, still fails. Servers: the contract's in-process fixture server (DT7).
"""

from __future__ import annotations

import asyncio
import os
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from colour_canvas import COLOUR
from drive_support import Rig
from input_server import InputRecordingApp, attached, make_session, other_client
from model_frames import attached_frame, token_frame
from model_frames import clients_frame as _clients_frame
from prompt_support import NOW, iso, notice, validated
from rich.text import Text
from stub_server import create_owner_session, record_output
from tsbc import _serve
from workspace_support import fixture_login, named_sessions

from tsb_tui.app import TsbTuiApp
from tsb_tui.screens.theme_picker import ThemePicker
from tsb_tui.widgets.stale_banner import STALE_NOTICE
from tsb_tui.widgets.status_row import frame_title

SIZES = ((65, 30), (120, 40), (200, 60))
ROUTER = (b"rtr-core-01#show clock\r\n*14:02:07.311 ICT Sat Oct 10 2026\r\n"
          b"rtr-core-01#show version | include uptime\r\nrtr-core-01 uptime is 41 weeks, 3 days, 7 hours, 12 minutes\r\n"
          b"rtr-core-01#")


@pytest.fixture(scope="module")
def snapshot_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    chosen = os.environ.get("TSB_TUI_SNAPSHOT_DIR")
    directory = Path(chosen) if chosen else tmp_path_factory.mktemp("snapshots")
    directory.mkdir(parents=True, exist_ok=True)
    return directory


QUIET_ALERT_STREAM = b": keepalive\n\n"
SHOWN_ALERTS = 0  # what the rail's `!n` says in every picture: the stream below raises nothing


@pytest.fixture
def serve(serve) -> Callable:
    """The contract's fixture server with an alert stream that raises nothing. The fixture's own stream raises an alert
    and clears it a moment later, on the streamer's thread: a picture taken in between shows `!1` or an alert popup over
    the output, one taken after shows `!0`, so the same state read differently at each size. These pictures are about
    the rail, the canvas and the row, and the popup has its own tests (test_alerts_popup.py), so the count is fixed:
    the stream is open, as it is for any broker.health holder, and says nothing."""

    def start(app=None):
        served, url = serve(app)
        served.alerts_body = QUIET_ALERT_STREAM
        return served, url

    return start


def _shown_alerts(lines: list[str]) -> list[int]:
    """The alert count the screen says: the rail's `!n` cell or the sidebar's `! n alerts` line."""
    return [int(m.group(1)) for line in lines if (m := re.match(r" ?!(?: Alerts)?\s?(\d+)", line))]


@pytest.fixture
def shoot(snapshot_dir: Path, screen_text) -> Callable:
    """`shoot(app, id, size) -> text`: the screen as the operator reads it, written beside its SVG. The alert count it
    shows is the fixed one, at every size, so no picture depends on when the alert stream was read."""

    def take(app: TsbTuiApp, state: str, size: tuple[int, int], *, rail_covered: bool = False) -> str:
        text = screen_text(app)
        stem = f"{state}-{size[0]}x{size[1]}"
        (snapshot_dir / f"{stem}.txt").write_text(text + "\n", encoding="utf-8")
        svg = app.export_screenshot(title=stem)
        (snapshot_dir / f"{stem}.svg").write_text(svg, encoding="utf-8")
        assert svg.lstrip().startswith("<svg") and "</svg>" in svg, f"{stem}: not an SVG"
        lines = text.splitlines()
        assert len(lines) == size[1], f"{stem}: {len(lines)} lines tall"
        assert all(len(line) <= size[0] for line in lines), f"{stem}: a line is wider than the window"
        if rail_covered:
            # The Menu's palette is drawn over the rail, so the count is not on the screen: read the model the rail reads.
            assert app.alerts.allowed and app.alerts.count == SHOWN_ALERTS, (
                f"{stem}: the alert model holds {app.alerts.count}, expected {SHOWN_ALERTS}")
            return text
        shown = _shown_alerts(lines)
        assert shown and set(shown) == {SHOWN_ALERTS}, f"{stem}: the alert count reads {shown}, expected {SHOWN_ALERTS}"
        return text

    return take


async def _open_in_order(app, pilot, wait_until, screen, *session_ids: str) -> None:
    """Open the sessions here, past the gate, the first in front and the rest behind: chip 1 is the one in front."""
    for index, sid in enumerate(session_ids):
        app.gated_sessions.add(sid)
        screen.open_session(app.client.session(sid), front=index == 0)
        await wait_until(pilot, lambda sid=sid: (slot := screen.slot_for(sid)) is not None and slot.pump is not None
                         and slot.pump.state.dump_seen, f"{sid} to attach")


def _rail(lines: list[str]) -> list[str]:
    """The rail's columns, row by row: the four of the marks, or the twelve that carry words (P2a)."""
    return [line[:12] for line in lines]


def _menu_on_rail(lines: list[str], size: tuple[int, int]) -> bool:
    """The rail's Menu entry: `≡` in the four columns at 80 or below, the word Menu in the twelve above."""
    width = 12 if size[0] > 80 else 4
    return any(("Menu" if size[0] > 80 else "≡") in cell[:width] for cell in _rail(lines))


def _sessions_and_targets_on_rail(lines: list[str], size: tuple[int, int], need: int = 0) -> bool:
    """The rail's first two rows: Sessions and Targets, as words above 80 columns and marks at 80 or below. While
    `need` sessions need you the Sessions mark is `▲` and its count follows it (`▲1 Sessions`, `▲1`)."""
    rail = _rail(lines)
    mark = f"▲{need}" if need else "▸"
    if size[0] > 80:
        return rail[0].startswith(mark) and "Sessions" in rail[0] and "Targets" in rail[1]
    return rail[0].startswith(mark) and rail[1].startswith("▦")


def _chip_rows(lines: list[str]) -> list[str]:
    """The rail's session rows as number and mark (`◂` in front, `•` printed in the background): since P2b a row is its
    number and name, with the mark at its end, and says nothing of who types."""
    rows = []
    for cell in _rail(lines):
        if not re.match(r"^\d[ ◂•]", cell):
            continue
        rail = cell[:4] if cell[3] == "│" else cell[:12]
        rows.append(cell[0] + next((mark for mark in "◂•" if mark in rail), ""))
    return rows


def _status(lines: list[str]) -> str:
    return lines[-1]


def _canvas_row(line: str, size: tuple[int, int]) -> str:
    """A row's session part: past the rail and inside the session frame's borders and padding."""
    return line[12 if size[0] > 80 else 4:].strip("│┃┌┐└┘┏┓┗┛─━ ")


async def _frame_title_settled(pilot, wait_until, screen) -> None:
    """Wait until the session frame's title is the one laid out for the width the frame has now. The title is built
    after the frame's layout pass, so the pass that follows closing the panel decides how many columns it gets; a
    picture taken before it holds the title built for the narrower, panel-open frame (names cut to `fixtu…`)."""
    frame = screen.query_one("#canvases")

    def settled() -> bool:
        if screen.sidebar.display or frame.outer_size.width + screen.rail.outer_size.width != screen.size.width:
            return False
        number = screen.slots.index(screen.front) + 1
        return Text.from_markup(str(frame.border_title)).plain == frame_title(screen.status_inputs(), number, frame.outer_size.width - 6)

    await wait_until(pilot, settled, "the frame's title laid out at its final width")
    await pilot.pause()


def _title(lines: list[str]) -> str:
    """The session frame's top border: the front session's number, state, who types and `recorded` (P2a)."""
    return re.sub(r"\s+", " ", lines[0])


_MOVED = {"● live": "live", "● REC": "recorded"}


def _row_or_title(phrase: str, status: str, title: str) -> bool:
    """Whether each part of `phrase` is on the keys row, or is a session fact now on the frame's title."""
    for part in re.split(r"  | · ", re.sub(r"\s+", " ", phrase).replace("● live ● REC", "● live  ● REC")):
        part = part.strip()
        if part and part not in status and _MOVED.get(part, part) not in title and part.removesuffix(" ") not in title:
            return False
    return True


@pytest.fixture(autouse=True)
def _no_recording_bar(monkeypatch) -> None:
    """The recording text replaces the row's left part for a few seconds after the first attach (G9); the states the
    design draws are the steady ones."""
    monkeypatch.setenv("TSB_TUI_GATES_RECORDING_BAR_S", "0")


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_t1_the_terminal_with_three_sessions_open(size, serve, wait_until, shoot, snapshot_dir) -> None:
    """Mockups T1 and T2. You type in 1; another login types in 2 and 3; a fourth session cannot be reached. The rail
    shows the Menu and the fleet at its first two rows, `▲1` and the alerts, a chip for each session with who types
    (`●` you, `◆` another login) and `◂` for the one in front, and `+`; the status row shows the pill, the session and
    `≡ Menu`. The session is 132 columns wide: a 65 or 120 column window shows its range with `▸`, a 200 column one
    shows the whole grid and says nothing of panning. The canvas's background is painted: rects filled with theme.bg
    (#0a0a0a) sit under the canvas's columns, right of the rail (phase 1, B1)."""

    async def check() -> None:
        serve_app, url = serve(InputRecordingApp())
        first, second, third, broken = named_sessions(
            url, serve_app, "rtr-core-01", "infra-db-02", "k8s-node-07", "fw-edge-01", cols=132, rows=40)
        serve_app.sessions[broken]["state"] = "unreachable"
        record_output(serve_app, first, ROUTER)
        with other_client(url, _serve.PEER, second), other_client(url, _serve.PEER, third):
            app = TsbTuiApp(url)
            async with app.run_test(size=size) as pilot:
                screen = await fixture_login(app, pilot)
                await _open_in_order(app, pilot, wait_until, screen, first, second, third)
                screen.close_sidebar()
                await wait_until(pilot, lambda: not screen.sidebar_open and screen.rail._model.need_you == 1
                                 and screen.canvas.painted, "the rail to count")
                await pilot.pause(0.2)
                await wait_until(pilot, lambda: "rtr-core-01#" in "".join(
                    s.text for s in app.screen._compositor.render_strips()), "the router's screen")
                if size[0] - 4 < 132:
                    # The row is drawn a repaint after the canvas widens; wait for the drawn row to say the range the
                    # canvas has now, rather than for a fixed time.
                    await wait_until(pilot, lambda: screen.status._inputs.range_label == screen.canvas.view_range.label, "the row to draw the range")
                lines = shoot(app, "T1-terminal", size).splitlines()

                rail = _rail(lines)
                assert _menu_on_rail(lines, size) and _sessions_and_targets_on_rail(lines, size, need=1), rail[:6]
                assert screen.rail._model.need_you == 1, "the rail does not count the session that needs you"
                assert any(cell.startswith(("!", "! Alerts")) for cell in rail), "no alerts row on the rail"
                assert _chip_rows(lines) == ["1◂", "2", "3"], _chip_rows(lines)
                assert any(cell.strip().startswith("+") for cell in rail), "no + on the rail"
                assert "rtr-core-01#" in lines[1][4:], "the session's own screen is not drawn beside the rail"

                status = _status(lines)
                assert "you type" in _title(lines) and "Ctrl+\\ [ Scroll" in status, (status, lines[0])
                if size[0] >= 120:
                    assert "rtr-core-01" in _title(lines) and "▦ Targets" in status, (status, lines[0])
                label = screen.canvas.view_range.label
                if size[0] - 4 < 132:
                    assert label.startswith("cols 1-") and label.endswith("of 132 ▸") and (label in status if size[0] >= 120 else "F1 Menu" in status), (label, status)
                else:
                    assert "cols" not in status, status
                svg = (snapshot_dir / f"T1-terminal-{size[0]}x{size[1]}.svg").read_text(encoding="utf-8")
                bg_rects = re.findall(r'<rect fill="#0a0a0a" x="([0-9.]+)"', svg)
                assert bg_rects, "no rect filled with theme.bg is under the canvas"
                assert min(float(x) for x in bg_rects) >= 40, (
                    "a theme.bg rect starts left of the rail, so it is a full-window overlay, not the canvas")

    asyncio.run(check())


def _shoot_t1c(monkeypatch, serve, wait_until, shoot, snapshot_dir, size, *, env: dict[str, str],
               stem: str) -> tuple[list[str], str]:
    """Drive the T1c state (T1 with the coloured Linux host in front) under `env`'s look and shoot it.

    One body shared by phase 1's tsb-default picture and phase 3's per-scheme pictures: the look is set
    in the environment the app reads at start-up (`TSB_TUI_THEME_*`), so no two callers copy the state
    and drift. Returns the screen lines and the SVG text."""
    for key, value in env.items():
        monkeypatch.setenv("TSB_TUI_" + key.upper().replace(".", "_"), value)

    async def check() -> tuple[list[str], str]:
        serve_app, url = serve(InputRecordingApp())
        first, second, third, broken = named_sessions(
            url, serve_app, "infra-db-02", "rtr-core-01", "k8s-node-07", "fw-edge-01", cols=132, rows=40)
        serve_app.sessions[broken]["state"] = "unreachable"
        record_output(serve_app, first, COLOUR)
        with other_client(url, _serve.PEER, second), other_client(url, _serve.PEER, third):
            app = TsbTuiApp(url)
            async with app.run_test(size=size) as pilot:
                screen = await fixture_login(app, pilot)
                await _open_in_order(app, pilot, wait_until, screen, first, second, third)
                screen.close_sidebar()
                await wait_until(pilot, lambda: not screen.sidebar_open and screen.rail._model.need_you == 1
                                 and screen.canvas.painted, "the rail to count")
                await wait_until(pilot, lambda: "normal 0-7" in "".join(
                    s.text for s in app.screen._compositor.render_strips()), "the coloured screen",
                    timeout_s=30)
                await wait_until(pilot, lambda: screen.status._inputs.range_label == screen.canvas.view_range.label,
                                 "the row to draw the range")
                await pilot.pause(0.2)
                lines = shoot(app, stem, size).splitlines()
                svg = (snapshot_dir / f"{stem}-{size[0]}x{size[1]}.svg").read_text(encoding="utf-8")
                return lines, svg

    return asyncio.run(check())


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_t1c_the_terminal_with_coloured_output_shows_the_scheme(size, monkeypatch, serve, wait_until, shoot,
                                                                 snapshot_dir) -> None:
    """Phase 1: T1c, state of T1 with a coloured Linux host in front. The canvas paints its background:
    every snapshot SVG has rects filled with theme.bg (#0a0a0a) inside the canvas's columns (right of
    the rail). The prompt text and a coloured cell's fill assert content.

    fails today: the canvas paints no background, so no rects sit under it."""

    lines, svg = _shoot_t1c(monkeypatch, serve, wait_until, shoot, snapshot_dir, size,
                            env={"theme.term.scheme": "tsb-default"}, stem="T1c-terminal-colour")

    # Content assertions: the T1c state's prompt and the ANSI swatch are drawn.
    assert "ops@infra-db-02" in lines[1][4:], "the prompt is not drawn"
    assert "normal 0-7" in "\n".join(lines), "the swatch is not drawn"
    # The canvas paints its own background: rects filled with theme.bg (#0a0a0a) sit under
    # the canvas's columns (right of the rail), never as a full-window overlay.
    bg_rects = re.findall(r'<rect fill="#0a0a0a" x="([0-9.]+)"', svg)
    assert bg_rects, "no rect filled with theme.bg is under the canvas"
    assert min(float(x) for x in bg_rects) >= 40, (
        "a theme.bg rect starts left of the rail, so it is a full-window overlay, not the canvas")


# The six third-party schemes the design draws T1c with (design §5). The chrome is terracotta, whose
# `surface` is #191919: the rail must keep it (ruling 2: the chrome and the scheme do not move each other).
T1C_SCHEMES = ("dracula", "nord", "solarized-dark", "solarized-light", "catppuccin-mocha", "one-half-dark")
TERRACOTTA_SURFACE = "#1f1f1f"
# The colours are asserted from the shipped files, never the design's aggregator copies (phase 2's cross-check
# listed where they differ); `parse_scheme` on the packaged file is the ground truth.
_SHIPPED = Path(__file__).resolve().parents[1] / "tsb_tui" / "schemes"


@pytest.mark.parametrize("slug", T1C_SCHEMES)
@pytest.mark.parametrize("size", ((65, 30), (120, 40)), ids=lambda s: f"{s[0]}x{s[1]}")
def test_t1c_scheme_colours_reach_the_canvas_and_leave_the_chrome(slug, size, monkeypatch, serve, wait_until,
                                                                  shoot, snapshot_dir) -> None:
    """Phase 3: T1c on terracotta with each design scheme. The session paints the scheme: the canvas's
    background rects are the scheme's `background`, a red cell's fill is the scheme's `ansi[1]`, and the
    rail keeps terracotta's `surface` (ruling 2: the chrome does not move with the scheme).

    fails today: `theme.term.scheme` is an unknown key, so start-up refuses the environment."""
    from tsb_tui.theme_files import parse_scheme

    scheme = parse_scheme(_SHIPPED / f"{slug}.json")
    lines, svg = _shoot_t1c(monkeypatch, serve, wait_until, shoot, snapshot_dir, size,
                            env={"theme.name": "terracotta", "theme.term.scheme": slug},
                            stem=f"T1c-scheme-{slug}")

    assert "ops@infra-db-02" in lines[1][4:], "the prompt is not drawn"
    assert "normal 0-7" in "\n".join(lines), "the swatch is not drawn"

    # The canvas's background is the scheme's, right of the rail, never a full-window overlay.
    bg_rects = re.findall(rf'<rect fill="{scheme.background}" x="([0-9.]+)"', svg)
    assert bg_rects, f"no rect filled with {slug}'s background ({scheme.background}) is under the canvas"
    assert min(float(x) for x in bg_rects) >= 40, (
        f"a {slug}-background rect starts left of the rail, so it is a full-window overlay")

    # A red cell (ANSI 1) carries the scheme's red, as the CSS fill of its text run.
    fills = set(re.findall(r"fill: (#[0-9a-f]{6})", svg))
    assert scheme.ansi[1] in fills, f"no text run carries {slug}'s ansi[1] ({scheme.ansi[1]})"

    # The rail is terracotta's: a rect under the rail columns keeps theme.surface.
    rail_rects = re.findall(r'<rect fill="(#[0-9a-f]{6})" x="([0-9.]+)"', svg)
    assert any(fill == TERRACOTTA_SURFACE and float(x) < 40 for fill, x in rail_rects), (
        f"the rail lost terracotta's surface ({TERRACOTTA_SURFACE}) with {slug}")


# The packaged chrome themes, each shot with the scheme its own file suggests (the `scheme` key).
# ansi16 is not shipped yet.
GALLERY_THEMES = ("terracotta", "paper", "contrast", "nord", "dracula", "tsb")
_THEMES_DIR = Path(__file__).resolve().parents[1] / "tsb_tui" / "themes"


@pytest.mark.parametrize("theme_id", GALLERY_THEMES)
@pytest.mark.parametrize("size", ((65, 30), (120, 40)), ids=lambda s: f"{s[0]}x{s[1]}")
def test_the_gallery_pictures_each_packaged_theme_with_its_suggested_scheme(theme_id, size, monkeypatch, serve,
                                                                            wait_until, shoot, snapshot_dir) -> None:
    """The gallery (design §4): T1c for each packaged chrome theme with the scheme its file suggests, at 65x30 and
    120x40. The chrome is the theme's — the rail keeps its `surface`, the status row's pill ("you type", the typist in
    T1c) keeps its `accent` — and the canvas paints the scheme's `background`; the text holds T1c's prompt and the
    rail's chips, so a picture that is only a colour swatch, with no session drawn, fails. The two picks are
    independent (ruling 2): the theme colours the chrome, the scheme colours the session, neither moves the other.

    fails today: on `main` `theme.name` selects nothing and `theme.term.scheme` is unknown, so start-up refuses the
    environment and no theme is painted."""
    from tsb_tui.theme_files import parse_scheme, parse_theme

    theme = parse_theme(_THEMES_DIR / f"{theme_id}.toml")
    slug = theme.scheme
    scheme = parse_scheme(_SHIPPED / f"{slug}.json")
    surface, accent = theme.roles["surface"], theme.roles["accent"]

    lines, svg = _shoot_t1c(monkeypatch, serve, wait_until, shoot, snapshot_dir, size,
                            env={"theme.name": theme_id, "theme.term.scheme": slug},
                            stem=f"gallery-{theme_id}-{slug}-T1c")

    # The text is T1c's: the prompt beside the rail, and the chips as the T1 test asserts (test_snapshots.py:161-166).
    assert "ops@infra-db-02" in lines[1][4:], "the prompt is not drawn"
    assert _chip_rows(lines) == ["1◂", "2", "3"], _chip_rows(lines)

    # The canvas paints the scheme's background, right of the rail, never a full-window overlay.
    bg_rects = re.findall(rf'<rect fill="{scheme.background}" x="([0-9.]+)"', svg)
    assert bg_rects, f"no rect filled with {slug}'s background ({scheme.background}) is under the canvas"
    assert min(float(x) for x in bg_rects) >= 40, (
        f"a {slug}-background rect starts left of the rail, so it is a full-window overlay")

    # The chrome is the theme's: a rect under the rail keeps its `surface`, and the who-types words in the session
    # frame's title (the pill's successor) keep the theme's `accent`, on the window's first row. Neither follows
    # the scheme.
    rect_fills = re.findall(r'<rect fill="(#[0-9a-f]{6})" x="([0-9.]+)"', svg)
    assert any(fill == surface and float(x) < 40 for fill, x in rect_fills), (
        f"the rail lost {theme_id}'s surface ({surface})")
    title_rects = re.findall(r'<rect fill="(#[0-9a-f]{6})" x="([0-9.]+)" y="([0-9.]+)"', svg)
    assert any(fill == accent and float(y) < 24 for fill, _x, y in title_rects), (
        f"the frame title's who-types words lost {theme_id}'s accent ({accent})")


def test_a_switch_at_run_time_draws_the_picture_a_start_with_that_look_draws(serve, wait_until, shoot,
                                                                            snapshot_dir) -> None:
    """Phase 7 (B4, TT23): start on terracotta/tsb-default, open T1c, `apply_look("dracula", "dracula")`,
    shoot `switched-dracula-dracula-T1c-120x40`. The canvas fills are Dracula's `background` and the rail's
    fill Dracula's `surface` — the same picture phase 6's gallery shot of dracula/dracula draws, so a switch
    at run time is what a start with that look draws.

    fails today: no `apply_look`, so a run-time switch paints nothing."""
    from tsb_tui.theme_files import parse_scheme, parse_theme

    size = (120, 40)
    dracula_scheme = parse_scheme(_SHIPPED / "dracula.json")
    dracula_surface = parse_theme(_THEMES_DIR / "dracula.toml").roles["surface"]

    async def check() -> None:
        serve_app, url = serve(InputRecordingApp())
        first, second, third, broken = named_sessions(
            url, serve_app, "infra-db-02", "rtr-core-01", "k8s-node-07", "fw-edge-01", cols=132, rows=40)
        serve_app.sessions[broken]["state"] = "unreachable"
        record_output(serve_app, first, COLOUR)
        with other_client(url, _serve.PEER, second), other_client(url, _serve.PEER, third):
            app = TsbTuiApp(url)
            async with app.run_test(size=size) as pilot:
                screen = await fixture_login(app, pilot)
                await _open_in_order(app, pilot, wait_until, screen, first, second, third)
                screen.close_sidebar()
                await wait_until(pilot, lambda: not screen.sidebar_open and screen.rail._model.need_you == 1
                                 and screen.canvas.painted, "the rail to count")
                await wait_until(pilot, lambda: "normal 0-7" in "".join(
                    s.text for s in app.screen._compositor.render_strips()), "the coloured screen",
                    timeout_s=30)
                app.apply_look("dracula", "dracula")
                await pilot.pause(0.2)
                lines = shoot(app, "switched-dracula-dracula-T1c", size).splitlines()
                svg = (snapshot_dir / "switched-dracula-dracula-T1c-120x40.svg").read_text(encoding="utf-8")

                assert "ops@infra-db-02" in lines[1][4:], "the prompt is not drawn"
                bg_rects = re.findall(rf'<rect fill="{dracula_scheme.background}" x="([0-9.]+)"', svg)
                assert bg_rects, (
                    f"no rect filled with Dracula's background ({dracula_scheme.background}) is under the canvas")
                assert min(float(x) for x in bg_rects) >= 40, (
                    "a Dracula-background rect starts left of the rail, so it is a full-window overlay")
                rail_rects = re.findall(r'<rect fill="(#[0-9a-f]{6})" x="([0-9.]+)"', svg)
                assert any(fill == dracula_surface and float(x) < 40 for fill, x in rail_rects), (
                    f"the rail lost Dracula's surface ({dracula_surface}) after the switch")

    asyncio.run(check())


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_s1_the_rail_widens_in_place_into_the_fleet_sidebar(size, serve, wait_until, shoot) -> None:
    """Mockups S1 and S2. Opening the sidebar widens the rail beside the terminal, never over it: the groups (Needs you,
    Open here), a row for each session with its chip number and who types, the filter and the mine│all toggle, the
    alerts row and New session; the status row says the keys are the sidebar's (`keys → fleet`) and the terminal pans
    to make room (`cols a-b of 132 ▸`, unless the window is wide enough to show all 132 columns beside it) without the
    session being asked for a size."""

    async def check() -> None:
        serve_app, url = serve(InputRecordingApp())
        first, second, broken = named_sessions(
            url, serve_app, "rtr-core-01", "infra-db-02", "fw-edge-01", cols=132, rows=40)
        serve_app.sessions[broken]["state"] = "unreachable"
        record_output(serve_app, first, ROUTER)
        with other_client(url, _serve.PEER, second):
            app = TsbTuiApp(url)
            # Not NOW (2027-01-15): the fixture server gives every session `ends_at` 2026-09-30T12:00:00Z, so NOW is after
            # it and the sidebar would show an expired countdown. This clock stands four days before it, outside the
            # 72 h warning window, and is fixed so a countdown reads the same at every size.
            before_the_end = datetime(2026, 9, 26, 12, 0, 0, tzinfo=UTC).timestamp()
            app.wall_clock = lambda: before_the_end
            async with app.run_test(size=size) as pilot:
                screen = await fixture_login(app, pilot)
                await _open_in_order(app, pilot, wait_until, screen, first, second)
                screen.open_sidebar(pane="sessions")
                await wait_until(pilot, lambda: screen.sidebar_open and screen._sidebar_has_keys()
                                 and len(screen.sidebar.view.rows) == 2 and screen.targets.fetched,
                                 "the sidebar to fill")
                await pilot.pause(0.2)
                text = shoot(app, "S1-sidebar", size)
                lines = text.splitlines()
                width = screen.sidebar.size.width
                rail = screen.rail.region.width  # the rail stays beside the panel (P2a)
                side = [line[rail:rail + width] for line in lines]

                assert width in (30, 32, 42), width
                # P2a: the panel is two framed sections, Targets and the sessions open here; the groups, the
                # filter's mine│all, New session and the alerts are the full view's, the rail's and the keys'.
                assert side[0].startswith("┌─ ▦ Targets"), side[0]
                assert any(row.startswith(("┌─ ▸ Sessions", "┏━ ▸ Sessions")) for row in side), side
                assert any("1 rtr-core-01" in row for row in side), side
                # The ruled session rows (P3 part 1): the state word beside its mark and the owner, then the
                # typer words — `yours` or the other login's — on the row's own lines; at the wide budget the
                # name yields with an ellipsis when the ruled words do not leave it room.
                assert any("2 infra-db-02" in row or "2 … ◆ live" in row for row in side), side
                assert any("● live · yours" in row for row in side), side
                assert any("◆ live · yours" in row for row in side), side
                assert any("you type" in row for row in side), side
                assert any("fixture-peer types" in row for row in side), side
                assert not any(w in row for row in side for w in ("Needs you", "Open here", "mine│all", "New session")), side
                assert not any("fw-edge-01" in row for row in side), "a session not open here is the full view's"
                assert lines[0][rail + width:].strip(), "nothing is drawn beside the sidebar"
                assert not [row for row in side if "0:00" in row], (
                    f"a sidebar row reads an expired countdown: {[row for row in side if '0:00' in row]}")
                status = _status(lines)
                # Detach is protected at every width, so a 65-column row cuts the words before it.
                assert "keys → sessions" in status or (size[0] < 80 and status.startswith("keys → se")), status
                label = screen.canvas.view_range.label
                if screen.canvas.size.width < 132:
                    assert label.startswith("cols 1-") and label.endswith("of 132 ▸"), label
                    if size[0] >= 120:
                        assert label in status and "rtr-core-01 shows" in status, (label, status)  # mockup S1
                    else:
                        # Mockup S2: the phone's row. The protected Detach, keys and Menu hints take the room first, so
                        # the note gives way to them.
                        assert "t Take back" in status and "Ctrl+] detach" in status, status
                else:
                    assert "cols" not in status, f"a window that shows the whole grid says it pans: {status}"
                assert not [f for f in serve_app.frames if f.get("t") == "resize"], "opening the sidebar asked for a size"

    asyncio.run(check())


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_f5_whos_here_lists_who_types_and_offers_the_four_moves(size, serve, wait_until, shoot) -> None:
    """Mockup F5. Three clients are on one session: you (the owner, typing), another login that may type, and one whose
    right is read-only. The dialog over the terminal names the session, lists each client with its right and says
    who has the keyboard, has the four moves as buttons (Take it, Hand to selected, Put it aside, Remove selected…) and
    a line saying what Hand to selected would do; the status row says the dialog has the keys (`keys → who's here`)."""

    async def check() -> None:
        serve_app, url = serve(InputRecordingApp())
        sid = make_session(url, _serve.USER, 132, 40)
        record_output(serve_app, sid, ROUTER)
        app = TsbTuiApp(url)
        async with app.run_test(size=size) as pilot:
            screen = await fixture_login(app, pilot)
            await _open_in_order(app, pilot, wait_until, screen, sid)
            with other_client(url, _serve.PEER, sid), other_client(url, _serve.VIEWER, sid):
                await wait_until(pilot, lambda: len(screen.pump.state.clients) == 3, "three clients")
                screen.close_sidebar()
                await screen.run_action_id("who")
                await wait_until(pilot, lambda: app.screen is not screen and "Who's here" in "".join(
                    s.text for s in app.screen._compositor.render_strips()), "the dialog")
                await pilot.pause(0.2)
                text = shoot(app, "F5-whos-here", size)
                lines = text.splitlines()
                joined = "\n".join(lines)

                assert re.search(r"Who's here · fixture-target · s\.[0-9a-z-]+", joined), "the title names the session (F5)"
                for word in ("who", "client", "right", "keyboard"):
                    assert re.search(rf"\b{word}\b", joined), f"no {word!r} column"
                for user in (_serve.USER, _serve.PEER, _serve.VIEWER):
                    assert user[:8] in joined, f"{user} is not listed"
                assert "can type" in joined and "read-only" in joined
                assert "● types · owner" in joined, "who has the keyboard is not said"
                if size[0] >= 120:
                    assert "this client" in joined, "the holder's own row does not say it is this client"
                for button in ("Take it", "Hand to selected", "Put it aside", "Remove selected"):
                    assert button in joined, f"no {button!r} button"
                status = _status(lines)
                assert "keys → who's here" in status and "Esc close" in status, status
                assert _menu_on_rail(lines, size), "the rail is gone behind the dialog"

    asyncio.run(check())


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_f7_the_stale_dialog_offers_the_four_choices_to_the_one_who_types(size, serve, wait_until, shoot) -> None:
    """Mockup F7. The session's screen could not be rebuilt, and the one who types is asked what to do: the dialog
    carries the contract's own sentence and the four fixed choices in order (redraw, Ctrl-L, keep going, a fresh
    session), says they are clickable or 1-4, that keys are ignored for a second and that the choice is recorded; the
    status row carries the contract's notice line (the screen may be stale until a choice is made)."""

    async def check() -> None:
        _serve_app, url = serve(InputRecordingApp())
        app = TsbTuiApp(url)
        async with app.run_test(size=size) as pilot:
            session_id = create_owner_session(app, "stale-pending", 132, 40)
            screen = await attached(pilot, app, session_id, wait_until)
            await wait_until(pilot, lambda: screen.stale_active() and "Choose" in "".join(
                s.text for s in app.screen._compositor.render_strips()), "the stale dialog")
            await pilot.pause(0.2)
            text = shoot(app, "F7-stale", size)
            lines = text.splitlines()
            joined = "\n".join(lines)

            assert "TSB: lost output - the screen may be wrong. Choose:" in re.sub(r"\s+", " ", joined) or (
                "the screen may be wrong" in joined and "Choose" in joined), "the contract's sentence is missing"
            order = [joined.index(f"[{n}]") for n in (1, 2, 3, 4)]
            assert order == sorted(order), "the four choices are not in order"
            squeezed = re.sub(r"[\s│┃]+", " ", joined)
            assert "(no guarantee the screen is right)" in squeezed, (
                "a choice's text must reach the person whole, wrapped when the window is narrow, never cut off")
            for words in ("Redraw the screen", "Send Ctrl-L", "Keep going without a redraw", "Start a fresh session"):
                assert words in squeezed, f"no {words!r}"
            assert "1-4" in squeezed and "recorded" in squeezed, "the footer is missing"
            status = _status(lines)
            assert "you type" in _title(lines) and "F1 Menu" not in status, status
            assert "F1 Menu" not in status and "Ctrl+\\ ? keys" not in status, status
            if size[0] >= 80:
                assert "recorded" in _title(lines) and "Ctrl+\\ [ Scroll" in status
            assert screen.status.size.height == 1, "the status row never grows a second line"
            # The row is one row; the contract's notice line (stale-screen rule 18) is the banner at the top of the
            # canvas, whole, wrapped at spaces on a phone, never cut.
            assert STALE_NOTICE in " ".join(
                _canvas_row(line, size) for line in lines[1:5]), lines[:5]
            assert _menu_on_rail(lines, size)

    asyncio.run(check())


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_a2_an_agents_headless_tui_snapshot_is_the_same_ui(size, serve, snapshot_dir, tmp_path, screen_text) -> None:
    """Mockup A2. `tsb-tui drive`'s `snapshot` shows an agent the same screen a person would see: the rail with a chip for
    each session (`1●◂` the one in front, `2●•` output waiting in another, `3◆` held by another login), the terminal
    beside it and the status row with the pill; in text and as an SVG, equal to what the pilot of the same app shows.
    The agent reads the UI the way a person does (design honesty rule 1), so what it sees is what a reviewer is shown."""

    async def check() -> None:
        serve_app, url = serve(InputRecordingApp())
        first, second, third = (make_session(url, _serve.USER, 132, 40) for _ in range(3))
        record_output(serve_app, first, b"ops@infra-db-02:~$ df -h /var/lib/postgresql\r\nFilesystem  Size  Used Avail Use%\r\n"
                      b"/dev/mapper/vg0-pgdata  800G  731G   69G  92%\r\nops@infra-db-02:~$ ")
        with other_client(url, _serve.PEER, third):
            async with Rig(url, tmp_path=tmp_path, profile="harness", overrides=("input.guard=true",),
                           size=size) as rig:
                await rig.login(_serve.USER)
                for sid in (first, second, third):
                    await rig.attach(sid)
                assert (await rig.cmd("switch", session=first))["ok"]
                screen = rig.app.workspace()
                screen.close_sidebar()
                with serve_app.lock:
                    serve_app._emit_output(serve_app.sessions[second], b"active\r\n")
                for _ in range(300):
                    if "•" in screen.rail.text:
                        break
                    await asyncio.sleep(0.02)
                await asyncio.sleep(0.2)
                answer = await rig.cmd("snapshot")
                svg = (await rig.cmd("snapshot", format="svg"))["svg"]
                stem = f"A2-agent-{size[0]}x{size[1]}"
                (snapshot_dir / f"{stem}.txt").write_text(answer["text"] + "\n", encoding="utf-8")
                (snapshot_dir / f"{stem}.svg").write_text(svg, encoding="utf-8")
                assert svg.lstrip().startswith("<svg") and "</svg>" in svg
                lines = answer["text"].splitlines()
                assert answer["text"] == screen_text(rig.app), "the agent's snapshot differs from the screen a pilot reads"
                assert len(lines) == size[1]

                rail = _rail(lines)
                assert _menu_on_rail(lines, size) and _sessions_and_targets_on_rail(lines, size), rail[:6]
                assert _chip_rows(lines) == ["1◂", "2•", "3"], _chip_rows(lines)
                assert set(_shown_alerts(lines)) == {SHOWN_ALERTS}, _shown_alerts(lines)
                assert "ops@infra-db-02:~$" in "".join(line[4:] for line in lines[:8])
                status = _status(lines)
                assert "you type" in _title(lines) and "Ctrl+\\ [ Scroll" in status, status

    asyncio.run(check())


# -- F12: the status row in each state --

ME_ID = "client-me"


def _deliver(screen, slot, *frames: dict) -> None:
    """Each frame the way a pump hands it over: applied to the attachment's state, then to the screen's own frame
    handler, which is what moves the typist's cursor, the rail, the prompts and the row. Applying a frame to the state
    alone leaves all of those as they were, and a picture of that is a state no operator can reach."""
    state = slot.pump.state
    for frame in frames:
        state.apply_frame(frame)
        screen._on_event(slot, state, frame)


def _as_non_owner(state, *, holder: tuple[str, str] | None, may_control: bool = True) -> list[dict]:
    """This client, attached to a session somebody else owns: the `attached` and `clients` frames a core would send."""
    me = state.client_id
    peers = [("client-peer", _serve.PEER, True)]
    return [
        attached_frame(client_id=me, owner=_serve.PEER, holder=holder),
        _clients_frame((me, _serve.USER, may_control), *peers),
    ]


# (id, the frames that put the live state there, words on the row at every width, words from 120 columns, a hint that
# fits from 200 columns). The Answer and Take back hints keep their place at 120 columns, as mockup F12 draws them
# (`status.hint_priority`, the orchestrator's DEFAULT for the operator's veto).
F12_STATES: list[tuple[str, Callable, str, str, str]] = []


def _f12(state_id: str, always: str, wide: str, from_200: str = ""):
    def register(fn: Callable) -> Callable:
        F12_STATES.append((state_id, fn, always, wide, from_200))
        return fn
    return register


@_f12("you-type", "you type", "● live  ● REC")
def _you_type(state) -> list[dict]:
    return []


@_f12("owner-view-only", "view only", "fixture-peer types · you own it: typing takes it")
def _owner_view_only(state) -> list[dict]:
    return [token_frame(("client-peer", _serve.PEER), "handoff")]


@_f12("took-the-keyboard", "you type", "you took the keyboard from fixture-peer")
def _took(state) -> list[dict]:
    return [token_frame(("client-peer", _serve.PEER), "handoff"), token_frame((state.client_id, _serve.USER), "takeover")]


@_f12("someone-else-types", "view only", "fixture-peer types · ")
def _someone(state) -> list[dict]:
    return _as_non_owner(state, holder=("client-peer", _serve.PEER))


@_f12("read-only-right", "view only", "your right is read-only")
def _read_only(state) -> list[dict]:
    return _as_non_owner(state, holder=("client-peer", _serve.PEER), may_control=False)


@_f12("nobody-types", "nobody types", "fixture-peer put the keyboard aside")
def _nobody(state) -> list[dict]:
    return [*_as_non_owner(state, holder=(state.client_id, _serve.USER)), token_frame(None, "owner")]


@_f12("owner-took-it", "view only", "fixture-peer took the keyboard (owner)")
def _owner_took(state) -> list[dict]:
    return [*_as_non_owner(state, holder=(state.client_id, _serve.USER)),
            token_frame(("client-peer", _serve.PEER), "takeover")]


@_f12("notice-link", "you type", "▲ not answering · ends in 4:12 unless it answers")
def _notice_link(state) -> list[dict]:
    return [validated(notice(252, "link_timeout", session_id=state.session_id))]


@_f12("notice-idle", "you type", "▲ no bytes either way · ends in 2d 23h · any byte keeps it")
def _notice_idle(state) -> list[dict]:
    return [validated(notice(2 * 86400 + 23 * 3600 + 60, "idle", session_id=state.session_id))]


@_f12("data-path-lost", "you type", "◐ restoring the data path · input refused for now")
def _data_path(state) -> list[dict]:
    return [validated({"t": "data_path", "v": 1, "session_id": state.session_id, "state": "lost", "at": iso(NOW)})]


@_f12("quiet-prompt", "you type", "● live  ● REC")
def _quiet(state) -> list[dict]:
    return [validated({"t": "quiet_prompt", "v": 1, "prompt_id": "f" * 32, "code": "quiet_prompt.kill",
                       "text": "Kill the session?"})]


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
@pytest.mark.parametrize(("state_id", "make", "always", "wide", "from_200"), F12_STATES, ids=[s[0] for s in F12_STATES])
def test_f12_the_status_row_in_each_state(state_id, make, always, wide, from_200, size, serve, wait_until,
                                          shoot) -> None:
    """Mockup F12. The one status row says who types and what the session is going through, in the same words at every
    width and with fewer hints as the window narrows, and `≡ Menu` is the last thing to go. Each state is the row the
    mockup draws: you type; view only (the owner whose keyboard another holds, a client who must wait, one whose right is
    read-only); nobody types; a take-over either way; a session inside its warning window (the link, an idle timeout);
    the data path lost; a question the session asks. The states arrive as the core's own frames (validated against the
    contract's schema) delivered through the screen's own frame handler, as a pump does, so the rail chip and the
    canvas cursor follow the pill; the screen is the running app's."""

    async def check() -> None:
        serve_app, url = serve(InputRecordingApp())
        (sid,) = named_sessions(url, serve_app, "rtr-core-01", cols=116, rows=39)  # the 120-column window's own canvas
        record_output(serve_app, sid, ROUTER)
        app = TsbTuiApp(url)
        app.wall_clock = lambda: NOW
        async with app.run_test(size=size) as pilot:
            screen = await fixture_login(app, pilot)
            await _open_in_order(app, pilot, wait_until, screen, sid)
            screen.close_sidebar()
            # Hiding the sidebar only marks it gone; Textual gives the width back to the canvas on the next layout
            # pass, and `close_sidebar` reads the row before that. Until it does, `view_range` still says
            # `cols 1-88 of 116 ▸` (120 less the 32-column sidebar), and that extra range drops `^\ t Take back`
            # at 120. Wait for the canvas to take the width back before delivering the frames the row is read from.
            await wait_until(
                pilot,
                lambda: not screen.sidebar_open and screen.canvas is not None
                and screen.canvas.size.width == size[0] - screen.rail.size.width - 4,  # less the frame and its padding
                "the canvas to take the width the closed sidebar gave back")
            slot = screen.slot_for(sid)
            state = slot.pump.state
            _deliver(screen, slot, *make(state))
            await pilot.pause(0.3)
            lines = shoot(app, f"F12-{state_id}", size).splitlines()
            status = re.sub(r"\s+", " ", " ".join(line.strip() for line in lines[-3:] if line.strip(" │")))
            title = _title(lines)
            title_words = {"view only": "fixture-peer types"}.get(always, always)  # who types, in the frame's words
            assert title_words in title, f"{state_id} at {size[0]}: {title_words!r} not in {title!r}"
            # The rail's row is the session's number, name and mark (P2b): who types and what needs you are the frame
            # title's and the status row's, the same at every size. The cursor follows who types alone (D21: the
            # typist's cursor is a block, a viewer's an underline).
            assert _chip_rows(lines) == ["1◂"], f"{state_id} at {size[0]}: the rail row: {_chip_rows(lines)}"
            typing = always == "you type"
            assert slot.canvas.typist is typing, f"{state_id} at {size[0]}: the cursor is not the {always!r} one"
            palette = slot.canvas._palette
            assert (palette.cursor_typist if slot.canvas.typist else palette.cursor_viewer).shape == (
                "block" if typing else "underline"), f"{state_id} at {size[0]}: wrong cursor shape for {always!r}"
            assert ("Ctrl+\\ [ Scroll" in status if size[0] >= 80 or state_id != "owner-view-only" else "Ctrl+\\ t Take back" in status), status
            if size[0] >= 120 and state_id in ("you-type", "quiet-prompt"):
                assert "rtr-core-01" in title or any(
                    f" {"rtr-core-01"[:n]}… " in title for n in range(len("rtr-core-01"))), title
            if size[0] >= 200:
                assert _row_or_title(wide, status, title), f"{state_id} at {size[0]}: {wide!r} not in {status!r} or {title!r}"
            if state_id == "owner-view-only" and size[0] >= 120:
                assert "Ctrl+\\ t Take back" in status, status
                if size[0] == 120:
                    assert "rtr-" not in status and "F1 Menu" in status, status
            if state_id == "quiet-prompt" and size[0] >= 120:
                assert "Ctrl+\\ y Answer: kill the session?" in status, status
            if state_id == "quiet-prompt" and size[0] == 120:
                assert "Ctrl+] detach" in status, f"Detach (protected) is not on the row at 120: {status}"
            if size[0] >= 200 and from_200:
                assert from_200 in status, f"{state_id} at {size[0]}: the hint {from_200!r} is not on the row: {status!r}"
            if state_id == "quiet-prompt":
                assert "asks you" in "\n".join(lines), "the question is not on the screen"

    asyncio.run(check())


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_f12_the_row_for_an_unreachable_worker_comes_from_the_poll_and_says_the_session_is_not_ended(
        size, serve, wait_until, shoot) -> None:
    """Mockup F12, row "unreachable". The worker behind the session is down: the core says so on the session's record and
    the next poll tells the attachment. The row says the session is unreachable, that input is refused and that nothing
    has ended, at every width where the row has room for the sentence, with `≡ Menu` kept."""

    async def check() -> None:
        serve_app, url = serve(InputRecordingApp())
        (sid,) = named_sessions(url, serve_app, "rtr-core-01", cols=116, rows=39)
        record_output(serve_app, sid, ROUTER)
        app = TsbTuiApp(url)
        async with app.run_test(size=size) as pilot:
            screen = await fixture_login(app, pilot)
            await _open_in_order(app, pilot, wait_until, screen, sid)
            screen.close_sidebar()
            serve_app.sessions[sid]["state"] = "unreachable"
            screen._refresh_fleet()
            await wait_until(pilot, lambda: screen.pump.state.session.get("state") == "unreachable", "the poll to tell the row")
            # The core then refuses what is typed, with its reason (byte-relay's refusal table).
            refusal = validated({"t": "input_refused", "v": 1, "reason": "unreachable"})
            _deliver(screen, screen.slot_for(sid), refusal)
            await pilot.pause(0.3)
            lines = shoot(app, "F12-unreachable", size).splitlines()
            status = re.sub(r"\s+", " ", " ".join(line.strip() for line in lines[-3:] if line.strip(" │")))
            assert "F1 Menu" in status and "Ctrl+\\ [ Scroll" in status, status
            if size[0] >= 80:
                assert "◌ unreachable" in status
            if size[0] >= 200:
                assert "◌ unreachable · TSB cannot reach its worker · input refused · not ended" in status, status

    asyncio.run(check())


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_f12_the_row_while_reattaching_says_which_try_is_next_and_that_esc_stops_it(
        size, serve, monkeypatch, wait_until, shoot) -> None:
    """Mockup F12, row "reattaching". The core closed the view (4011) and the session lives on: the row says so, which
    try comes next and in how many seconds, and that Esc stops it, with `≡ Menu` kept; the status row does not claim
    the session ended."""
    monkeypatch.setenv("TSB_TUI_REATTACH_BACKOFF_MS", "60000,60000,60000")

    async def check() -> None:
        serve_app, url = serve(InputRecordingApp())
        (sid,) = named_sessions(url, serve_app, "rtr-core-01", cols=116, rows=39)
        record_output(serve_app, sid, ROUTER)
        app = TsbTuiApp(url)
        async with app.run_test(size=size) as pilot:
            screen = await fixture_login(app, pilot)
            await _open_in_order(app, pilot, wait_until, screen, sid)
            screen.close_sidebar()
            with serve_app.lock:
                serve_app._drop_client(serve_app.sessions[sid], next(iter(serve_app.clients[sid])), code=4011, reason="")
            await wait_until(pilot, lambda: "reattaching" in screen.status.text, "the reattaching row")
            await pilot.pause(0.3)
            lines = shoot(app, "F12-reattaching", size).splitlines()
            status = re.sub(r"\s+", " ", " ".join(line.strip() for line in lines[-3:] if line.strip(" │")))
            assert "◐ reattaching" in status, status
            assert "Esc stops" in status, status
            assert "F1 Menu" not in status and "? keys" not in status, status
            assert "ended" not in status.replace("not ended", ""), status
            if size[0] >= 120:
                assert re.search(r"the session lives on · try \d+ in \d+ s", status), status
                assert "Esc stops" in status, status

    asyncio.run(check())


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_f12_a_stale_screen_someone_else_is_choosing_shows_no_dialog_and_says_who(
        size, serve, wait_until, shoot) -> None:
    """Mockup F12, row "stale, someone else chooses". Only the one who types is asked: this client, which does not hold
    the keyboard, gets no dialog; the contract's notice line is the banner at the top of the canvas, and its one-row
    status row says the screen is stale, who is choosing and that its input is refused meanwhile."""

    async def check() -> None:
        _serve_app, url = serve(InputRecordingApp())
        sid = make_session(url, _serve.USER, 116, 39, target="stale-pending")
        with other_client(url, _serve.PEER, sid):
            app = TsbTuiApp(url)
            async with app.run_test(size=size) as pilot:
                screen = await fixture_login(app, pilot)
                await _open_in_order(app, pilot, wait_until, screen, sid)
                screen.close_sidebar()
                await wait_until(pilot, lambda: screen.pump.state.stale_state == "pending", "the stale state")
                await _frame_title_settled(pilot, wait_until, screen)
                lines = shoot(app, "F12-stale-someone-else", size).splitlines()
                joined = "\n".join(lines)
                status = _status(lines)
                assert "fixture-peer types" in _title(lines) and "F1 Menu" not in status, status
                assert "F1 Menu" not in status and "Ctrl+\\ ? keys" not in status, status
                if size[0] >= 80:
                    assert "recorded" in _title(lines) and "Ctrl+\\ [ Scroll" in status
                assert screen.status.size.height == 1, "the status row never grows a second line"
                assert STALE_NOTICE in " ".join(
                _canvas_row(line, size) for line in lines[1:5]), lines[:5]
                assert "Choose:" not in joined, "a client that does not type was shown the dialog"
                if size[0] >= 200:  # who is choosing fits where the row has room; a phone keeps `▲ stale · input refused`
                    assert "fixture-peer is choosing · input refused" in status, status

    asyncio.run(check())


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_f12_the_menu_takes_the_keys_and_says_how_to_use_it(size, serve, wait_until, shoot) -> None:
    """Mockup F12, row "menu". The Menu is a searchable list of every action; while it is open the keys are its own and
    the row says so and what they do: choose, run, type to find, close."""

    async def check() -> None:
        serve_app, url = serve(InputRecordingApp())
        sid = make_session(url, _serve.USER, 116, 39)
        record_output(serve_app, sid, ROUTER)
        app = TsbTuiApp(url)
        async with app.run_test(size=size) as pilot:
            session_id = create_owner_session(app, _serve.TARGET, 116, 39)
            screen = await attached(pilot, app, session_id, wait_until)
            screen.close_sidebar()
            await wait_until(pilot, lambda: screen.status.hit_x("scroll") is not None, "the row to fill")
            screen.app.open_menu()
            await wait_until(pilot, lambda: app.screen is not screen and "Find an action" in "".join(
                s.text for s in app.screen._compositor.render_strips()), "the Menu")
            await pilot.pause(0.3)
            lines = shoot(app, "F12-menu", size, rail_covered=True).splitlines()
            joined = "\n".join(lines)
            assert "Who's here…" in joined and "Size…" in joined, "the Menu lists no actions"
            status = lines[-1]
            assert "keys → menu" in status and "Esc close" in status, status
            if size[0] >= 120:
                assert "↑↓ choose" in status and "⏎ run" in status and "type to find" in status, status

    asyncio.run(check())


@pytest.mark.parametrize("size", ((120, 40), (200, 60)), ids=lambda s: f"{s[0]}x{s[1]}")
def test_the_picker_over_T1c_shows_the_panel_and_the_previewed_scheme(size, monkeypatch, serve,
                                                                       wait_until, shoot, snapshot_dir) -> None:
    """Phase 8 (B5, TT23): T1c on terracotta/tsb-default with the picker open and the scheme highlight
    moved to Solarized Dark, as the mock draws it (`tools/mock-picker.py`). The panel's frame sits in
    the rightmost 54 columns; the canvas left of it is filled with Solarized Dark's `background`; the
    rail keeps terracotta's `surface` (ruling 2); `✓` marks the terracotta and TSB Default rows and
    `▸` the Solarized Dark row; the last line reads `keys → theme`.

    fails today: no picker, so nothing draws the panel."""
    from tsb_tui.theme_files import parse_scheme

    scheme = parse_scheme(_SHIPPED / "solarized-dark.json")
    for key, value in {"theme.name": "terracotta", "theme.term.scheme": "tsb-default"}.items():
        monkeypatch.setenv("TSB_TUI_" + key.upper().replace(".", "_"), value)

    async def check() -> None:
        serve_app, url = serve(InputRecordingApp())
        first, second, third, broken = named_sessions(
            url, serve_app, "infra-db-02", "rtr-core-01", "k8s-node-07", "fw-edge-01", cols=132, rows=40)
        serve_app.sessions[broken]["state"] = "unreachable"
        record_output(serve_app, first, COLOUR)
        with other_client(url, _serve.PEER, second), other_client(url, _serve.PEER, third):
            app = TsbTuiApp(url)
            async with app.run_test(size=size) as pilot:
                screen = await fixture_login(app, pilot)
                await _open_in_order(app, pilot, wait_until, screen, first, second, third)
                screen.close_sidebar()
                await wait_until(pilot, lambda: not screen.sidebar_open and screen.rail._model.need_you == 1
                                 and screen.canvas.painted, "the rail to count")
                await wait_until(pilot, lambda: "normal 0-7" in "".join(
                    s.text for s in app.screen._compositor.render_strips()), "the coloured screen",
                    timeout_s=30)
                await screen.run_action_id("theme")
                await wait_until(pilot, lambda: isinstance(app.screen, ThemePicker), "the picker to open")
                picker = app.screen
                await wait_until(pilot, lambda: picker.query("#theme-schemes > Static"), "the lists to fill")
                idx = [s.slug for s in picker._schemes].index("solarized-dark")
                picker.set_highlight("schemes", idx)
                await pilot.pause(0.2)
                lines = shoot(app, "picker-T1c", size).splitlines()
                svg = (snapshot_dir / f"picker-T1c-{size[0]}x{size[1]}.svg").read_text(encoding="utf-8")

                px = size[0] - 54
                assert "╭─" in lines[0] and lines[0].rstrip().endswith("╮"), (
                    f"the panel's top border is not a full frame line: {lines[0]!r}")
                # B5 and the CSS (`align: right top`): the panel docks at the right edge, so the session
                # is drawn beside it. A centred panel covers the middle of the canvas a pick previews.
                left = lines[0].index("╭")
                assert left == px, (
                    f"the panel is not docked at the right edge: its left border is at column {left}, "
                    f"expected {px}")
                assert lines[size[1] - 2].rstrip().endswith("╯"), (
                    "the panel does not end one line above the status row")
                # the panel background pins it to the rightmost 54 columns, above the status row
                panel_rects = re.findall(
                    rf'<rect fill="{TERRACOTTA_SURFACE}" x="([0-9.]+)" y="([0-9.]+)"', svg)
                assert any(float(x) >= px and float(y) < size[1] - 1 for x, y in panel_rects), (
                    f"the panel is not docked in the rightmost {54} columns")
                bg_rects = re.findall(rf'<rect fill="{scheme.background}" x="([0-9.]+)"', svg)
                assert bg_rects, (
                    f"no rect filled with Solarized Dark's background ({scheme.background}) is under the canvas")
                assert min(float(x) for x in bg_rects) >= 4, "a scheme-background rect starts left of the rail"
                assert any(float(x) < px * 12.2 for x in bg_rects), "the canvas left of the panel did not preview the scheme"  # x is in pixels, a cell is 12.2
                rect_fills = re.findall(r'<rect fill="(#[0-9a-f]{6})" x="([0-9.]+)"', svg)
                assert any(fill == TERRACOTTA_SURFACE and float(x) < 4 for fill, x in rect_fills), (
                    f"the rail lost terracotta's surface ({TERRACOTTA_SURFACE})")
                assert any("✓" in line and "terracotta" in line for line in lines), "no ✓ on the terracotta row"
                assert any("✓" in line and "TSB Default" in line for line in lines), (
                    "no ✓ on the TSB Default row")
                assert any("▸" in line and "Solarized Dark" in line for line in lines), "no ▸ on Solarized Dark"
                assert "keys → theme" in lines[-1], f"the last line: {lines[-1]!r}"
                # Phase 11: the header shows the filter and toggle
                header_lines = [l for l in lines if "Terminal colours" in l]
                assert header_lines, "no Terminal colours header"
                header = header_lines[0]
                assert "/ filter" in header or "/" in header, f"header does not show filter: {header!r}"
                assert "dark" in header and "light" in header and "all" in header, \
                    f"header does not show variant toggle: {header!r}"
                # Phase 11: the footer shows scheme metadata and contrast ratios (laptop only, two lines)
                footer_line1 = [l for l in lines if "Solarized Dark" in l and "Ethan Schoonover" in l]
                assert footer_line1, "no footer with scheme metadata"
                assert "MIT" in footer_line1[0], f"footer does not show license: {footer_line1[0]!r}"
                footer_line2 = [l for l in lines if "text" in l and ":1" in l and "lowest colour" in l]
                assert footer_line2, "no footer with contrast ratios"
                # Review round 1, OPEN-T6 d(2): Solarized Dark's lowest colour is 2.79:1, under the
                # ruled 4.5:1, so the footer carries the warning line as its third line.
                footer_warn = [l for l in lines if "▲ low on a phone" in l]
                assert footer_warn, (
                    f"no low-on-a-phone line for Solarized Dark's 2.79:1 lowest colour: {lines[-4:]!r}")
                assert "minimum_contrast can lift it" in footer_warn[0], (
                    f"the warning line is not the mock's text: {footer_warn[0]!r}")

    asyncio.run(check())


def test_the_picker_on_the_phone_over_T1c(serve, monkeypatch, wait_until, shoot, snapshot_dir) -> None:
    """Phase 9's picture (TT23): the picker at 65x30 with the Terminal colours tab active and Solarized
    Dark highlighted, as the mock draws it (`png/mock-picker-terracotta-solarized-dark-65x30.png`). The
    panel is the lower half beside the rail; the rail's fill is terracotta's `surface` on every row
    (ruling 2: a scheme does not move the chrome); the canvas rows above the panel are filled with
    Solarized Dark's background; the tab line reads `Chrome │ Terminal colours`; the last line reads
    `keys → theme`.

    fails today: at phone width the picker draws the laptop panel in the rightmost 54 columns, with no
    tab line and both lists shown."""
    from tsb_tui.theme_files import parse_scheme

    scheme = parse_scheme(_SHIPPED / "solarized-dark.json")
    for key, value in {"theme.name": "terracotta", "theme.term.scheme": "tsb-default"}.items():
        monkeypatch.setenv("TSB_TUI_" + key.upper().replace(".", "_"), value)

    async def check() -> None:
        serve_app, url = serve(InputRecordingApp())
        first, second, third, broken = named_sessions(
            url, serve_app, "infra-db-02", "rtr-core-01", "k8s-node-07", "fw-edge-01", cols=132, rows=40)
        serve_app.sessions[broken]["state"] = "unreachable"
        record_output(serve_app, first, COLOUR)
        with other_client(url, _serve.PEER, second), other_client(url, _serve.PEER, third):
            app = TsbTuiApp(url)
            async with app.run_test(size=(65, 30)) as pilot:
                screen = await fixture_login(app, pilot)
                await _open_in_order(app, pilot, wait_until, screen, first, second, third)
                screen.close_sidebar()
                await wait_until(pilot, lambda: not screen.sidebar_open and screen.rail._model.need_you == 1
                                 and screen.canvas.painted, "the rail to count")
                await screen.run_action_id("theme")
                await wait_until(pilot, lambda: isinstance(app.screen, ThemePicker), "the picker to open")
                picker = app.screen
                await wait_until(pilot, lambda: picker.query("#theme-themes > Static"), "the lists to fill")
                idx = [s.slug for s in picker._schemes].index("solarized-dark")
                picker.set_highlight("schemes", idx)
                # `scroll_visible` animates; the highlighted row must be on screen before the picture.
                await wait_until(pilot, lambda: any("▸" in s.text and "Solarized Dark" in s.text
                                                    for s in app.screen._compositor.render_strips()),
                                 "the Solarized Dark row to scroll into view")
                lines = shoot(app, "picker-T1c", (65, 30)).splitlines()
                svg = (snapshot_dir / "picker-T1c-65x30.svg").read_text(encoding="utf-8")

                top = next(i for i, line in enumerate(lines) if "╭" in line)
                assert top >= 15, f"the panel's top border is at row {top}, not the lower half of 30 rows"
                rects = re.findall(r'<rect fill="(#[0-9a-f]{6})" x="([0-9.]+)" y="([0-9.]+)"', svg)
                ys = sorted({float(y) for _, _, y in rects})
                row_of = {y: i for i, y in enumerate(ys)}
                rail_rows = {row_of[float(y)] for fill, x, y in rects
                             if fill == TERRACOTTA_SURFACE and float(x) < 4}
                missing = set(range(29)) - rail_rows
                assert not missing, f"the rail lost terracotta's surface on rows {sorted(missing)}"
                canvas_rows = {row_of[float(y)] for fill, x, y in rects
                               if fill == scheme.background and float(x) >= 4}
                above = set(range(1, top)) - canvas_rows  # row 0 is the session frame's top border
                assert not above, f"the canvas rows above the panel are not Solarized Dark's background: {sorted(above)}"
                tab_line = lines[top + 1]
                assert "Chrome │ Terminal colours" in tab_line and "Tab switches" in tab_line, tab_line
                assert any("▸" in line and "Solarized Dark" in line for line in lines), "no ▸ on Solarized Dark"
                assert "keys → theme" in lines[-1], f"the last line: {lines[-1]!r}"

    asyncio.run(check())


@pytest.mark.parametrize("size", ((80, 24), (160, 45)), ids=lambda s: f"{s[0]}x{s[1]}")
def test_tsb_gallery_main_picker_and_about(size, monkeypatch, serve, wait_until, shoot, snapshot_dir) -> None:
    """The brand theme renders real session chrome, the picker and About at both adoption sizes.

    Select the look inside the test; each captured screen must carry charcoal background and bone
    text, so a fallback look or an empty colour sample cannot stand in for the shipped theme.
    """
    from tsb_tui.screens.chrome_dialogs import TextScreen

    monkeypatch.setenv("TSB_TUI_THEME_NAME", "tsb")
    monkeypatch.setenv("TSB_TUI_THEME_TERM_SCHEME", "tsb-default")
    monkeypatch.setenv("TSB_TUI_MOTION_LEVEL", "none")
    monkeypatch.setattr("tsb_tui.app.library_path", lambda cfg: Path("vendor/libghostty-vt/libghostty-vt.so"))
    monkeypatch.setattr("tsb_tui.screens.chrome_dialogs._package_version", lambda: "0.0.0")

    async def check() -> None:
        serve_app, url = serve(InputRecordingApp())
        (sid,) = named_sessions(url, serve_app, "rtr-core-01", cols=132, rows=40)
        record_output(serve_app, sid, ROUTER)
        app = TsbTuiApp(url)
        async with app.run_test(size=size) as pilot:
            screen = await fixture_login(app, pilot)
            await _open_in_order(app, pilot, wait_until, screen, sid)
            screen.close_sidebar()
            await wait_until(
                pilot,
                lambda: not screen.sidebar_open and screen.canvas is not None
                and screen.canvas.size.width == size[0] - screen.rail.size.width - 4,
                "the canvas to take the width the closed sidebar gave back")
            await wait_until(pilot, lambda: screen.canvas.painted and "rtr-core-01#" in "".join(
                strip.text for strip in app.screen._compositor.render_strips()), "the router screen")
            await wait_until(pilot, lambda: screen.status._inputs.range_label == screen.canvas.view_range.label,
                             "the row to draw the range")
            assert app.cfg["theme.name"] == "tsb"
            assert "rtr-core-01#" in shoot(app, "tsb-main", size)

            await screen.run_action_id("theme")
            await wait_until(pilot, lambda: isinstance(app.screen, ThemePicker)
                             and any("tsb" in strip.text and "✓" in strip.text
                                     for strip in app.screen._compositor.render_strips()), "the tsb picker row")
            assert "tsb" in shoot(app, "tsb-picker", size)
            app.screen.action_cancel()
            await wait_until(pilot, lambda: app.screen is screen, "the picker to close")

            screen.do_about()
            await wait_until(pilot, lambda: isinstance(app.screen, TextScreen)
                             and any("contract client" in strip.text
                                     for strip in app.screen._compositor.render_strips()), "About to render")
            assert "About tsb-tui" in shoot(app, "tsb-about", size)
            for state in ("main", "picker", "about"):
                svg = (snapshot_dir / f"tsb-{state}-{size[0]}x{size[1]}.svg").read_text(encoding="utf-8")
                assert '<rect fill="#1b1f23"' in svg, f"{state}: no charcoal background"
                assert "fill: #e8e6df" in svg, f"{state}: no bone text"

    asyncio.run(check())
