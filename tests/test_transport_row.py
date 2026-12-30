"""The transport row against the replay design's mockups (revision 2, §1.4, §1.5, §3.11; M4, M5, N1 to N4)."""

from __future__ import annotations

import asyncio
import re
import time
from types import SimpleNamespace

import pytest

from tsb_tui import config as config_mod
from tsb_tui.model import replay as R
from tsb_tui.widgets.transport_row import (
    TransportRow,
    TransportState,
    clock_text,
    plain,
    transport_pieces,
    withheld_moves,
)


@pytest.fixture(autouse=True)
def saigon(monkeypatch):
    monkeypatch.setenv("TZ", "Asia/Ho_Chi_Minh")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def us(text: str) -> int:
    return R.to_stamp_us(R.parse_timestamp(text))


START, END = us("2026-12-10T07:02:07Z"), us("2026-12-10T07:31:40Z")  # 14:02:07 to 14:31:40 local, 29:33 long


def state(**kwargs) -> TransportState:
    base = {"playing": True, "at_end": False, "speed": 1.0, "clock_us": us("2026-12-10T07:14:40Z"), "start_us": START,
            "end_us": END, "position": 4812, "size": (132, 40), "size_known": True, "input_word": "withheld",
            "withheld_count": 3}
    base.update(kwargs)
    return TransportState(**base)


def test_the_wide_row_shows_every_part_in_order():
    row = plain(transport_pieces(state(gap_stamps=(us("2026-12-10T07:14:38Z"),)), 156, window_width=160))
    assert row.startswith(" ▶ playing ×1   14:14:40   ▕")
    assert row.endswith("▏   +12:33 of 29:33   at frame 4 812   132×40   input withheld · 3 frames")
    timeline = row[row.index("▕") + 1:row.index("▏")]
    assert "╳" in timeline and set(timeline) <= {"█", "░", "╳"} and len(row) <= 156


def test_at_80_columns_the_row_compacts_in_the_designs_order():
    # M5: the word goes, the timeline is at 10 cells, the frame drops, the size stays; N3: no count.
    row = plain(transport_pieces(state(playing=False), 76, window_width=80))
    assert row == " ▮▮ ×1   14:14:40   ▕████░░░░░░▏   +12:33/29:33   132×40   input withheld"


def test_on_a_phone_with_input_on_the_input_word_drops_first():
    phone = state(clock_us=us("2026-12-10T07:02:33Z"), size=(80, 24), input_word="on")
    row = plain(transport_pieces(phone, 61, window_width=65))
    assert row.startswith(" ▶ ×1   14:02:33   ▕░░░░░░░░░░▏")
    assert "input on" not in row and "at frame" not in row and "80×24" in row and "+0:26/29:33" in row


@pytest.mark.parametrize("playing", (True, False))
def test_input_withheld_stays_whole_in_the_row_or_moves_to_the_status_row(playing):
    """#228, option (c): a row drawn in 40 cells holds `input withheld` whole in its tightest form, measured with the
    paused head `▮▮` whatever the play state, so the words stay; in 39 cells they move, and the row is laid out again
    without them, the speed and the 3-space gaps back. Neither row is ever wider than its cells."""
    for drawn, window in ((40, 48), (39, 47)):
        row = plain(transport_pieces(state(playing=playing), drawn, window_width=window))
        moves = withheld_moves(state(playing=playing), drawn, window_width=window)
        assert moves == (drawn < 40), (drawn, row)
        if not moves:
            assert row.endswith("input withheld") and len(row) <= drawn, row
        else:
            rest = plain(transport_pieces(state(playing=playing), drawn, window_width=window, input_elsewhere=True))
            head = " ▶ ×1   14:14:40   " if playing else " ▮▮ ×1   14:14:40   "
            assert rest.startswith(head) and "input" not in rest and len(rest) <= drawn, rest


def test_input_withheld_by_tsb_takes_its_short_form_at_80_columns_or_less():
    """The 12-28 ruling on #228, (i): `input withheld by TSB for this recording` reads `input withheld by TSB` at 80
    columns or less."""
    narrow = plain(transport_pieces(state(input_word="withheld_by_tsb"), 76, window_width=80))
    wide = plain(transport_pieces(state(input_word="withheld_by_tsb"), 156, window_width=160))
    assert narrow.endswith("input withheld by TSB"), narrow
    assert wide.endswith("input withheld by TSB for this recording"), wide


def test_input_withheld_by_tsb_moves_by_its_own_words():
    """Ruling 1's `input withheld by TSB` is 21 cells: its tightest row needs 47, so it stays in a row drawn in 47 cells
    and moves from one drawn in 46, at 80 columns or less."""
    tsb = state(input_word="withheld_by_tsb")
    assert not withheld_moves(tsb, 47, window_width=55)
    assert plain(transport_pieces(tsb, 47, window_width=55)).endswith("input withheld by TSB")
    assert withheld_moves(tsb, 46, window_width=54)


@pytest.mark.parametrize("word", ("withheld", "withheld_by_tsb"))
def test_above_80_columns_the_move_is_measured_on_the_row_as_drawn(word):
    """Above 80 columns the row draws `▶ playing` / `▮▮ paused` (9 cells), so the move is measured with that head, never
    `▮▮` alone (the 23:50 ruling, A): at every drawn width either the words move or the row that keeps them is whole
    within its cells, and Space never changes the answer."""
    for drawn in range(40, 90):
        moves = {playing: withheld_moves(state(input_word=word, playing=playing), drawn, window_width=160)
                 for playing in (True, False)}
        assert moves[True] == moves[False], (word, drawn)
        if not moves[True]:
            for playing in (True, False):
                row = plain(transport_pieces(state(input_word=word, playing=playing), drawn, window_width=160))
                assert len(row) <= drawn and row.endswith(("frames", "this recording")), (word, drawn, row)


def test_a_zero_second_record_draws_its_marks_at_the_right():
    """A record whose end is not after its start maps every stamp to its end: at `■ end` the timeline is full and a gap's
    mark sits in its last cell."""
    zero = state(at_end=True, start_us=END, end_us=END, clock_us=END, gap_stamps=(END - 2_000_000,),
                 end_text="killed (idle) at 14:31:40")
    row = plain(transport_pieces(zero, 156, window_width=160))
    timeline = row[row.index("▕") + 1:row.index("▏")]
    assert timeline.endswith("╳") and set(timeline[:-1]) == {"█"}, timeline


def test_after_an_index_seek_with_no_output_the_clock_and_head_are_unknown():
    # M4, N1: `--:--:--`, `--:--`, and a `┄` timeline that keeps its gap marks.
    row = plain(transport_pieces(state(playing=False, clock_us=None, gap_stamps=(us("2026-12-10T07:14:38Z"),)), 156,
                                 window_width=160))
    assert "--:--:--" in row and "+--:-- of 29:33" in row
    timeline = row[row.index("▕") + 1:row.index("▏")]
    assert set(timeline) == {"┄", "╳"}


def test_the_interim_scan_says_why_it_waits():
    row = plain(transport_pieces(state(going="14:20:00", scanning=(5248, 6911)), 156, window_width=160))
    assert row.startswith(" ◐ going to 14:20:00 · reading frames 5 248 to 6 911 to learn the screen's size   ▕")


def test_a_long_silence_is_said_while_it_waits():
    row = plain(transport_pieces(state(speed=4.0, idle=2472.0), 156, window_width=160))
    assert "14:14:40 · idle 41 m 12 s shortened to 5 s" in row


def test_the_end_and_a_recording_without_a_proven_size():
    end = plain(transport_pieces(state(at_end=True, end_text="killed (idle) at 14:31:40"), 156, window_width=160))
    assert end.startswith(" ■ end · killed (idle) at 14:31:40   ▕") and end.endswith("Space plays it again")
    assumed = plain(transport_pieces(state(size=(80, 24), size_known=False, input_word=None), 156, window_width=160))
    assert assumed.endswith("size not recorded before the first output: shown at 80×24")
    narrow = plain(transport_pieces(state(size=(80, 24), size_known=False, input_word=None), 76, window_width=80))
    assert narrow.endswith("80×24 assumed")


def test_a_failure_takes_the_place_of_the_timeline_with_its_way_on():
    stopped = plain(transport_pieces(state(notice="TSB's answer for frames 5 120 to 5 248 broke off before its end "
                                           "record; nothing from it is shown", notice_stopped=True, notice_retry=True),
                                     156, window_width=160))
    assert stopped.startswith(" ■ stopped · TSB's answer for frames 5 120 to 5 248 broke off")
    assert stopped.endswith("r Retry") and "▕" not in stopped
    permanent = plain(transport_pieces(state(notice="TSB sent a size marker this TUI cannot read at frame 5 133; "
                                             "nothing from frames 5 120 to 5 248 is shown", notice_stopped=True,
                                             notice_back=True), 156, window_width=160))
    assert permanent.endswith("Esc Back") and "Retry" not in permanent
    kept = plain(transport_pieces(state(playing=False, notice="TSB is running too many recording operations (rate "
                                        "limited); what is shown stays · try again shortly"), 156, window_width=160))
    assert kept.startswith(" ▮▮ paused ×1 · TSB is running too many recording operations")


def test_the_speed_takes_its_own_click_and_the_play_state_another():
    """§6.3: a click on `▶` or `▮▮` plays or pauses; a click on the speed (`×1`) steps it (P10)."""
    for kwargs in ({}, {"playing": False}, {"notice": "TSB is running too many recording operations", "speed": 4.0}):
        for width, window in ((156, 160), (76, 80)):
            pieces = transport_pieces(state(**kwargs), width, window_width=window)
            speeds = [piece for piece in pieces if piece.text.strip().startswith("×")]
            states = [piece for piece in pieces if piece.text.lstrip().startswith(("▶", "▮▮"))]
            assert [piece.command for piece in speeds] == ["speed"], (kwargs, window)
            assert [piece.command for piece in states] == ["toggle"] and "×" not in states[0].text, (kwargs, window)


def test_at_the_end_the_timeline_is_full_and_the_elapsed_time_is_the_length():
    """The designer's D4, ruled: at the end state the timeline fills to the end, as §3.11's end row draws it; the
    elapsed time follows the head (§3.5), so it reads the length. A gap read keeps its mark."""
    gap = us("2026-12-10T07:14:38Z")
    end = transport_pieces(state(at_end=True, end_text="killed (idle) at 14:31:40", clock_us=START, gap_stamps=(gap,)),
                           156, window_width=160)
    row = plain(end)
    timeline = row[row.index("▕") + 1:row.index("▏")]
    assert set(timeline) == {"█", "╳"} and timeline.count("╳") == 1
    assert "+29:33 of 29:33" in row
    narrow = plain(transport_pieces(state(at_end=True, clock_us=START), 76, window_width=80))
    assert "▕██████████▏" in narrow and "+29:33/29:33" in narrow


def test_the_row_draws_each_timeline_part_in_its_theme_role(tmp_path):
    """P31 (the designer's D2): `╳` in `warn`, the part not yet played in `border`, the part played in `steel`; the
    rest of the row in `text`. The roles must reach the drawn text, not stop at the pieces."""
    from rich.console import Console

    from tsb_tui.config import load
    from tsb_tui.theme import role_colours
    from tsb_tui.widgets.transport_row import TransportRow

    cfg = load(config_file=tmp_path / "missing", environ={}, overrides=[])
    roles = role_colours(cfg)
    row = TransportRow(cfg)
    row.show(transport_pieces(state(gap_stamps=(us("2026-12-10T07:20:00Z"),)), 156, window_width=160))
    colours = {}
    for segment in row.render().render(Console(width=200, color_system="truecolor")):
        for char in segment.text:
            colours.setdefault(char, set()).add(segment.style.color.triplet.hex if segment.style.color else None)
    assert colours["╳"] == {roles["warn"]}
    assert colours["░"] == {roles["border"]}
    assert colours["█"] == {roles["steel"]}
    assert colours["▶"] == {roles["text"]}


# -- the designer's second check (rulings of 15:45): narrow failure sentences, the idle note, colours --

FAILURE_503 = "TSB cannot read recordings now (its index is unavailable); what is shown stays"


def notice_state(**kwargs):
    base = {"playing": False, "notice": FAILURE_503, "notice_retry": True}
    base.update(kwargs)
    return state(**base)


@pytest.mark.parametrize("width,window", [(76, 80), (61, 65), (40, 44)])
def test_a_failure_sentence_too_long_for_the_row_is_cut_at_a_word_and_keeps_its_action(width, window):
    """Ruling (a): cut at a word boundary, end with `…`, never mid-word; the way on stays on the row."""
    row = plain(transport_pieces(notice_state(), width, window_width=window))
    assert len(row) <= width, row
    assert row.endswith("…   r Retry"), row
    sentence = row[row.index(" · ") + 3:row.index("…")]
    assert FAILURE_503.startswith(sentence) and FAILURE_503[len(sentence)] == " ", sentence  # whole words only
    stopped = plain(transport_pieces(notice_state(notice_stopped=True, notice_retry=False, notice_back=True,
                                                  notice="this recording is no longer available to you (deleted, "
                                                  "or no longer visible)"), width, window_width=window))
    assert stopped.endswith("…   Esc Back") and len(stopped) <= width, stopped


def test_a_failure_sentence_that_fits_is_never_cut():
    row = plain(transport_pieces(notice_state(), 156, window_width=160))
    assert row.endswith(FAILURE_503 + "   r Retry") and "…" not in row


def test_failure_and_refusal_sentences_are_danger_except_the_409_fallback():
    """Ruling (c): P31's `danger` for every failure or refusal sentence, the 503 included; the 409 sentence, which
    says what play does next, stays `text`."""
    def sentence_role(**kwargs):
        pieces = transport_pieces(notice_state(**kwargs), 156, window_width=160)
        (role,) = {p.role for p in pieces if p.text and kwargs.get("notice", FAILURE_503).startswith(p.text.rstrip("…"))
                   and len(p.text) > 10}
        return role
    assert sentence_role() == "danger"
    assert sentence_role(notice_stopped=True) == "danger"
    assert sentence_role(notice="TSB is running too many recording operations (rate limited); what is shown stays",
                         notice_retry=False) == "danger"
    assert sentence_role(notice="seek is not available for this recording (it has no proven initial size): playing "
                         "from the start", notice_retry=False, notice_fallback=True, playing=True) == "text"


def test_on_a_narrow_row_the_idle_note_takes_its_short_form_and_the_timeline_stays():
    """Ruling (b): at 80 columns or fewer the note reads `idle 6 s → 5 s`; the timeline only shrinks."""
    for width, window in ((76, 80), (61, 65)):
        row = plain(transport_pieces(state(idle=6.5, input_word=None), width, window_width=window))
        assert "· idle 6 s → 5 s" in row and "shortened" not in row, row
        assert "▕" in row and "▏" in row and len(row[row.index("▕"):row.index("▏") + 1]) == 12, row
        assert len(row) <= width, row
    wide = plain(transport_pieces(state(idle=2472.0), 156, window_width=160))
    assert "· idle 41 m 12 s shortened to 5 s" in wide


def test_when_even_the_short_idle_note_does_not_fit_it_drops_and_the_timeline_stays():
    row = plain(transport_pieces(state(idle=2472.0, input_word="withheld"), 50, window_width=54))
    assert "idle" not in row and "▕" in row and "input withheld" in row, row
    assert len(row) <= 50, row


def test_in_the_ascii_set_the_idle_notes_arrow_is_laid_out_as_it_is_drawn():
    """The ASCII set draws the short note's `→` as `->`, two cells: the row is laid out with `->`, so it fits its
    width as drawn and a click lands on the cell shown."""
    from tsb_tui import glyphs

    for width in range(50, 81):
        row = plain(transport_pieces(state(idle=6.5, input_word=None), width, window_width=width + 4,
                                     glyph_set=glyphs.ASCII))
        shown = glyphs.render_role(row, glyphs.ASCII, "replay")
        assert len(shown) <= width, (width, shown)
        assert "→" not in row and len(shown) == len(row), (width, row)  # what is clicked is what is drawn


@pytest.mark.parametrize(("width", "window"), [(39, 47), (40, 48), (41, 49), (42, 50), (44, 52), (47, 55)])
def test_input_withheld_stays_whole_in_the_row_down_to_47_columns(width, window):
    """The designer's pick: where the row would not otherwise fit, its gaps narrow to one space first, and only
    then does the speed leave the head (`▶` alone). `input withheld` stays whole inside the row's width."""
    row = plain(transport_pieces(state(), width, window_width=window))
    assert len(row) <= width and row.endswith("input withheld"), (width, row)
    if width >= 42:
        assert "×1" in row and "   " not in row, row  # the gaps narrowed; the speed stays
    else:
        assert row.startswith(" ▶ ") and "×1" not in row and "   " not in row, row  # then the speed leaves too


def test_the_row_keeps_its_speed_and_wide_gaps_while_it_fits():
    """The narrowing is fit-driven: a row that fits as it is keeps `▶ ×1` and its three-space gaps."""
    assert plain(transport_pieces(state(), 48, window_width=56)).startswith(" ▶ ×1   ")
    no_withheld = plain(transport_pieces(state(input_word=None), 39, window_width=47))
    assert no_withheld.startswith(" ▶ ×1   ") and len(no_withheld) <= 39, no_withheld


# -- tsb-tui #227's known limit (ruled 12-29 11:45, the designer's option 3): below 32 columns playing (33 paused) the
# row keeps its smallest form and is cut at its right edge. These pin it; nothing in the row is to change. --

# The replay states gallery's shape past its gap: an 80x24 recording, input withheld, one gap mark on the timeline.
PAST_GAP = {"size": (80, 24), "gap_stamps": (us("2026-12-10T07:10:00Z"),)}
SMALLEST = re.compile(r" (▶|▮▮) \d\d:\d\d:\d\d ▕[█░╳]{10}▏")


def _view_widths(serve, wait_until, monkeypatch, windows) -> dict[int, tuple[int, int]]:
    """The replay view's own widths at each window, never a copied formula: the cells it lays the transport row out
    in (`ReplayView._transport_width`) and the cells the row is drawn in (the row's own width). The replay states
    gallery's recording, held past its gap, is resized through `windows`."""
    from test_replay_states_gallery import (
        PAST_THE_GAP,
        app_for,
        hold_at,
        open_states,
        serve_states,
    )

    hold_at(monkeypatch, PAST_THE_GAP)
    widths: dict[int, tuple[int, int]] = {}

    async def measure():
        server, url = serve()
        serve_states(server)
        size = (max(windows), 24)
        app = app_for(url, size)
        async with app.run_test(size=size) as pilot:
            _screen, view = await open_states(app, pilot, wait_until, play=True)
            await wait_until(pilot, lambda: view.player.position == PAST_THE_GAP, "held past the gap")
            for window in windows:
                await pilot.resize_terminal(window, 24)
                for _ in range(4):
                    await pilot.pause()
                widths[window] = (view._transport_width(), view.transport.size.width)

    asyncio.run(measure())
    return widths


@pytest.mark.parametrize("playing, windows", [(True, range(32, 48)), (False, range(33, 48))],
                         ids=("playing", "paused"))
def test_the_transport_rows_known_limit_cannot_creep_up(serve, wait_until, monkeypatch, playing, windows):
    """At every window from 32 columns playing (33 paused) to 47, where the words have moved to the status row, the
    row laid out in the view's own width fits whole in the cells the view draws it in. It fails if any piece of the
    smallest form grows, or if the view lays the row out in more cells than it draws."""
    widths = _view_widths(serve, wait_until, monkeypatch, windows)
    for window in windows:
        laid, drawn = widths[window]
        row = plain(transport_pieces(state(playing=playing, **PAST_GAP), laid, window_width=window,
                                     input_elsewhere=True))
        assert len(row) <= drawn, (window, laid, drawn, row)


@pytest.mark.parametrize("playing", (True, False), ids=("playing", "paused"))
def test_below_the_limit_the_row_keeps_its_smallest_form_and_only_the_timeline_is_cut(serve, wait_until,
                                                                                         monkeypatch, playing):
    """At 31, 28, 24 and 20 columns the row laid out in the view's own width is exactly the play glyph, the whole
    clock and the 10-cell timeline, one space apart, with no speed; the cells the view draws hold the glyph and the
    whole clock, so the crop reaches only the timeline. It fails if the clock shortens or moves, or the timeline goes
    under its floor."""
    windows = (31, 28, 24, 20)
    widths = _view_widths(serve, wait_until, monkeypatch, windows)
    st = state(playing=playing, **PAST_GAP)
    glyph = "▶" if playing else "▮▮"
    for window in windows:
        laid, drawn = widths[window]
        row = plain(transport_pieces(st, laid, window_width=window, input_elsewhere=True))
        assert SMALLEST.fullmatch(row), (window, row)
        assert row[:drawn].startswith(f" {glyph} {clock_text(st.clock_us)}"), (window, row[:drawn])


def test_a_visible_cell_of_a_cut_timeline_seeks_to_its_true_point(serve, wait_until, monkeypatch):
    """At 28 columns playing the row is laid out in the view's own width (20 cells): a click on the third timeline cell
    (x = 15) seeks a quarter of the way in, the point that cell stands for in the 10-cell timeline as laid out."""
    laid, _ = _view_widths(serve, wait_until, monkeypatch, (28,))[28]
    row = TransportRow(config_mod.load())
    row.show(transport_pieces(state(**PAST_GAP), laid, window_width=28, input_elsewhere=True))
    posted = []
    row.post_message = posted.append
    row.on_click(SimpleNamespace(x=15, stop=lambda: None))
    assert [(m.command, m.fraction) for m in posted] == [("timeline", 0.25)], plain(row._pieces)


# -- tsb-tui #246 (ruled 12-29 13:3x): the seek, end and loading rows step their words down through whole forms, the
# least informative first; a time is never cut. Laid out as the app lays the row out (`max(window − 8, 20)`), and
# read in the cells drawn (`window − 8`). --

END_TEXT = "killed (idle) at 14:31:40"
TARGET = "14:20:00"
SCAN = (1204, 4812)


def _laid(window: int) -> int:
    return max(window - 8, 20)


def _row(st: TransportState, window: int) -> str:
    return plain(transport_pieces(st, _laid(window), window_width=window))


def _states() -> dict[str, tuple[TransportState, str]]:
    """Each narrow state and the time its row must keep whole."""
    return {
        "end": (state(at_end=True, end_text=END_TEXT), "14:31:40"),
        "loading": (state(loading=SCAN), "14:14:40"),
        "seek": (state(going=TARGET), TARGET),
        "seek, scanning": (state(going=TARGET, scanning=SCAN), TARGET),
    }


def _forms(name: str) -> list[str]:
    """The design's forms, fullest first, as the row's words before its timeline (one-space gaps)."""
    if name == "end":
        return ["■ end · killed (idle) at 14:31:40", "■ end · killed (idle) 14:31:40", "■ end · killed 14:31:40",
                "■ end · 14:31:40", "■ 14:31:40"]
    if name == "loading":
        return ["◐ loading frames 1 204 to 4 812 14:14:40", "◐ loading 14:14:40", "◐ 14:14:40"]
    scan = ["◐ going to 14:20:00 · reading frames 1 204 to 4 812 to learn the screen's size",
            "◐ going to 14:20:00 · reading frames 1 204 to 4 812", "◐ going to 14:20:00 · reading frames"]
    return (scan if name == "seek, scanning" else []) + ["◐ going to 14:20:00", "◐ to 14:20:00", "◐ 14:20:00"]


def _words(row: str) -> str:
    """The row's words before its timeline, its gaps read as one space."""
    return re.sub(" {2,}", " ", row[:row.index("▕")]).strip()


@pytest.mark.parametrize("name", ("end", "loading", "seek", "seek, scanning"))
def test_a_narrow_states_time_is_never_cut(name):
    """#246 test 1: for every window from 20 to 80 the cells drawn hold the state's time whole, once: the end time at
    the end, the clock while loading, the target while seeking."""
    st, time = _states()[name]
    for window in range(20, 81):
        drawn = _row(st, window)[:window - 8]
        assert drawn.count(time) == 1, (window, drawn)


@pytest.mark.parametrize("window", (80, 65))
def test_a_scanning_seek_keeps_its_timeline(window):
    """#246 test 2: at 80 and at the phone's 65 columns the cells drawn of the scanning seek's row hold the whole
    10-cell timeline, and its words are one of the design's forms."""
    st, _ = _states()["seek, scanning"]
    drawn = _row(st, window)[:window - 8]
    assert re.search(r"▕[█░╳┄]{10}▏", drawn), drawn
    assert _words(drawn) in _forms("seek, scanning"), drawn


@pytest.mark.parametrize("name", ("end", "loading", "seek", "seek, scanning", "seek to a frame"))
def test_a_narrow_state_takes_the_fullest_form_that_fits(name):
    """#246 test 3: from 32 columns (35 for a frame target) to 80, the row fits whole in the cells drawn, and its words
    are the first form in the design's order that fits; never a word cut in half."""
    if name == "seek to a frame":
        st, forms, start = state(going="frame 4 812"), ["◐ going to frame 4 812", "◐ to frame 4 812", "◐ frame 4 812"], 35
    else:
        st, forms, start = _states()[name][0], _forms(name), 32
    for window in range(start, 81):
        drawn, row = window - 8, _row(st, window)
        assert len(row) <= drawn, (window, row)
        words = _words(row)
        assert words in forms, (window, row)
        fuller = forms[:forms.index(words)]
        # Each fuller form fails in the tightest layout (one-space gaps, nothing after the timeline): ` form ▕…▏`.
        assert all(1 + len(f) + 1 + 12 > drawn for f in fuller), (window, words, fuller)


@pytest.mark.parametrize("window", (31, 28, 24, 20))
@pytest.mark.parametrize("name", ("end", "loading", "seek", "seek, scanning"))
def test_below_32_columns_a_narrow_state_keeps_its_last_form(name, window):
    """#246 test 4: below the limit each state's laid-out row is its last form and the timeline; its first 11 drawn
    cells hold the glyph and the whole time, so the crop reaches only the timeline (#227's limit)."""
    st, time = _states()[name]
    row = _row(st, window)
    last = _forms(name)[-1]
    assert re.fullmatch(rf" {re.escape(last)} ▕[█░╳┄]{{10}}▏", row), (window, row)
    assert row[:11] == f" {last}" and time in row[:window - 8], (window, row)


@pytest.mark.parametrize("window", (80, 46, 40, 24))
def test_the_end_head_toggles_play_and_the_loading_clock_opens_go_to_in_every_form(window):
    """#246 test 6: the end's words, whatever their form, are one piece whose click plays again; the loading clock,
    whatever the words beside it, is a piece of its own whose click opens Go to…."""
    end = transport_pieces(_states()["end"][0], _laid(window), window_width=window)
    (head,) = [p for p in end if "■" in p.text]
    assert head.command == "toggle" and "14:31:40" in head.text, end
    loading = transport_pieces(_states()["loading"][0], _laid(window), window_width=window)
    (clock,) = [p for p in loading if p.text == "14:14:40"]
    assert clock.command == "goto", loading


def test_end_text_can_write_an_empty_reason():
    """A record whose end reason is empty gives `killed ()`: one of the texts `end_forms` must read."""
    from tsb_tui.widgets.transport_row import end_text

    assert end_text({"end_state": "killed", "end_reason": ""}) == "killed ()"


@pytest.mark.parametrize("text, forms", [
    ("killed (idle)", ["■ end · killed (idle)", "■ end · killed", "■ end"]),
    ("killed ()", ["■ end · killed ()", "■ end · killed", "■ end"]),
    ("stopped (retry) at once", ["■ end · stopped (retry) at once"]),
    ("done (part 1) and (part 2)", ["■ end · done (part 1) and (part 2)"]),
    (" (idle) at 14:31:40", ["■ end ·  (idle) at 14:31:40"]),
    ("  (idle) at 14:31:40", ["■ end ·   (idle) at 14:31:40"]),
], ids=("no time", "an empty reason", "a word for a time", "two groups", "an empty state", "a state of a space"))
def test_the_end_forms_read_only_what_end_text_writes(text, forms):
    """The review of #246, ruled: `end_forms` steps down only `state (reason)` with an optional ` at HH:MM:SS`, a state
    that starts with a non-space and holds no parenthesis, a reason that holds none; any other text keeps its single
    form, so the row never shortens it into something it does not say."""
    from tsb_tui.widgets.transport_row import end_forms

    assert end_forms(text) == forms
