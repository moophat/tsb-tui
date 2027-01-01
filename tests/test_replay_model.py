"""The replay model: the frames decoder, TSB's line grammars, the withheld count, the size history and the pacer
(the replay view's design, revision 2, §3, §8.2 S4, S6, S11-S14; the orchestrator's 19:20 ruling on unknown codes)."""

from __future__ import annotations

import struct

import pytest

from tsb_tui.model import replay as R

HEADER = struct.Struct(">BQIIBI")
SIZE_80x24 = b"\r\n[TSB: size 80x24]\r\n"
GAP = b"\r\n[TSB gap: 1204 bytes lost from 2026-12-10T07:14:30.204000Z to 2026-12-10T07:14:38.880000Z]\r\n"


def frame(index: int, code: int, data: bytes = b"", sec: int = 1_800_000_000, usec: int = 0) -> bytes:
    return HEADER.pack(0, index, sec, usec, code, len(data)) + data


def end(withheld: bool = False, empty: bool = False) -> bytes:
    return bytes((1, int(withheld) | (2 if empty else 0)))


# -- the decoder (x-binary-layout) --


def test_a_whole_answer_decodes_every_frame_in_order_and_the_next_range_starts_at_its_end():
    body = frame(0, R.SIZE, SIZE_80x24) + frame(1, R.OUT, b"hello\r\n") + frame(4, R.OUT, b"done") + end(withheld=True)
    answer = R.decode_frames(body, 0, 8)
    assert [f.index for f in answer.frames] == [0, 1, 4]
    assert [f.code for f in answer.frames] == [R.SIZE, R.OUT, R.OUT]
    assert answer.frames[1].data == b"hello\r\n"
    assert answer.withheld and not answer.empty
    # The next range starts where this one ended (8), never at the last served index plus one (5): frames 5 to 7 were
    # withheld, and asking from 5 would ask for them again.
    assert answer.next_index == 8


def test_an_empty_answer_is_its_end_record_alone():
    answer = R.decode_frames(end(empty=True), 6, 134)
    assert answer.frames == () and answer.empty and answer.next_index == 134


@pytest.mark.parametrize("body, kind", [
    (frame(0, R.OUT, b"x"), "unterminated"),                       # frames and no end record
    (b"", "unterminated"),                                         # nothing at all
    (frame(0, R.OUT, b"hello")[:-2], "not_whole"),                 # a body cut mid-record
    (frame(0, R.OUT, b"x")[:10], "not_whole"),                     # a cut header
    (frame(0, R.OUT, b"x") + bytes((1,)), "not_whole"),            # a cut end record
    (frame(0, R.OUT, b"x") + end() + b"\x00", "not_whole"),        # data after the end record
    (frame(0, R.OUT, b"x") + bytes((1, 4)), "not_whole"),          # a bad flag bit
    (bytes((2,)) + end(), "not_whole"),                            # an unknown record kind
    (frame(0, R.OUT, b"x", usec=1_000_000) + end(), "not_whole"),  # a stamp past its microseconds
    (frame(9, R.OUT, b"x") + end(), "not_whole"),                  # an index past the range
    (frame(3, R.OUT, b"x") + frame(2, R.OUT, b"y") + end(), "not_whole"),  # out of order
    (frame(2, R.OUT, b"x") + frame(2, R.OUT, b"y") + end(), "not_whole"),  # repeated
])
def test_a_broken_answer_fails_the_whole_range(body, kind):
    with pytest.raises(R.RangeFailed) as failed:
        R.decode_frames(body, 0, 8)
    assert failed.value.kind == kind
    assert not failed.value.permanent  # r Retry reads the range again
    assert (failed.value.from_index, failed.value.to_index) == (0, 8)


def test_the_failure_sentences_name_the_range():
    unterminated = R.RangeFailed("unterminated", 5120, 5248)
    assert unterminated.sentence() == ("TSB's answer for frames 5 120 to 5 248 broke off before its end record; "
                                       "nothing from it is shown")
    assert "was not whole" in R.RangeFailed("not_whole", 5120, 5248).sentence()


def test_an_unknown_frame_code_fails_the_range_for_good_and_never_reaches_the_grid():
    # The 19:20 ruling: a code above 10 fails the whole range as a malformed frame does (H3 (A)); it is never a TSB line.
    body = frame(0, R.OUT, b"before") + frame(1, 11, b"\x00" * 27) + frame(2, R.OUT, b"after") + end()
    with pytest.raises(R.RangeFailed) as failed:
        R.decode_frames(body, 0, 128)
    assert failed.value.kind == "unknown_code"
    assert failed.value.permanent
    assert (failed.value.index, failed.value.code) == (1, 11)
    assert "This recording holds a frame this TUI cannot show. Update tsb-tui." in failed.value.sentence()


@pytest.mark.parametrize("line", [
    b"\r\n[TSB: size 0x24]\r\n",          # below 1
    b"\r\n[TSB: size 080x24]\r\n",        # a leading zero
    b"\r\n[TSB: size 65536x24]\r\n",      # above 65535
    b"\r\n[TSB: size 80x24]\r\n\n",       # a byte after the line: the grammar is the whole data
    b"[TSB: size 80x24]",                 # no CR LF
    b"\r\n[TSB: size 80X24]\r\n",
])
def test_a_malformed_size_marker_fails_its_whole_range_for_good(line):
    body = frame(0, R.OUT, b"shown?") + frame(1, R.SIZE, line) + end()
    with pytest.raises(R.RangeFailed) as failed:
        R.decode_frames(body, 0, 128)
    assert failed.value.kind == "size_marker" and failed.value.permanent and failed.value.index == 1
    assert failed.value.sentence() == ("TSB sent a size marker this TUI cannot read at frame 1; "
                                       "nothing from frames 0 to 128 is shown")


def test_size_markers_read_their_columns_and_rows():
    assert R.parse_size(SIZE_80x24) == (80, 24)
    assert R.parse_size(b"\r\n[TSB: size 65535x1]\r\n") == (65535, 1)
    assert R.parse_size(b"\r\n[TSB: size 99999x1]\r\n") is None


# -- the withheld count (M3) --


def test_withheld_holes_count_only_before_the_last_served_index():
    body = frame(4, R.OUT, b"a") + frame(7, R.OUT, b"b") + end(withheld=True)
    answer = R.decode_frames(body, 4, 12)
    # 5 and 6 are holes before the last served index; 8 to 11 are past it and are not counted (they may not exist).
    assert answer.withheld_frames == 2


def test_a_range_with_nothing_served_and_not_empty_counts_whole():
    assert R.decode_frames(end(withheld=True), 10, 14).withheld_frames == 4


def test_the_count_is_zero_whenever_the_end_record_says_nothing_was_withheld():
    body = frame(4, R.OUT, b"a") + frame(7, R.OUT, b"b") + end(withheld=False)
    assert R.decode_frames(body, 4, 12).withheld_frames == 0
    assert R.decode_frames(end(withheld=True, empty=True), 10, 14).withheld_frames == 0


# -- TSB's lines --


def test_the_gap_line_reads_its_bytes_and_span():
    gap = R.parse_gap(GAP)
    assert gap is not None and gap.lost == 1204
    assert gap.start.isoformat() == "2026-12-10T07:14:30.204000+00:00"
    assert gap.end.isoformat() == "2026-12-10T07:14:38.880000+00:00"
    assert R.parse_gap(b"\r\n[TSB gap: 0 bytes lost from x to y]\r\n") is None


def test_the_broker_and_incomplete_lines_read_their_fields():
    assert R.parse_broker_choice(b"\r\n[TSB: stale screen after lost output - wiggle chosen]\r\n") == "wiggle"
    assert R.parse_broker_choice(b"\r\n[TSB: stale screen after lost output \xe2\x80\x94 wiggle chosen]\r\n") is None
    line = (b"\r\n[TSB: output incomplete after seq 42 bytes 8192; reason core_stop; observed_ns 1794708000123456789; "
            b"remaining unknown]\r\n")
    assert R.parse_incomplete_reason(line) == "core_stop"


def test_login_lines_show_their_text_with_the_escape_undone():
    assert R.parse_login(b"\r\n[TSB: login prompt] login as:\r\n") == ("prompt", "login as:")
    assert R.parse_login(b"\r\n[TSB: login answer] a\\\\b\\x1bc\r\n") == ("answer", "a\\b\x1bc")
    assert R.parse_login(b"\r\n[TSB: login answer] \\x41\r\n") is None  # an escape of a character that needs none
    assert R.parse_own_prompt(b"\r\n[TSB: own prompt] Password:\r\n") == "Password:"


def test_typed_input_shows_controls_in_caret_notation_and_cr_as_a_return():
    assert R.input_text(b"no shutdown\r") == "no shutdown↵"
    assert R.input_text(b"\x03\x1b[A\x7f") == "^C^[[A^?"
    assert R.input_text(b"caf\xc3\xa9 \xff") == "café \\xff"


# -- the size history and the covered prefix (M1) --


def test_the_covered_prefix_moves_only_with_reads_from_frame_zero_without_a_hole():
    history = R.SizeHistory()
    history.note(R.decode_frames(frame(0, R.SIZE, SIZE_80x24) + frame(1, R.OUT, b"a") + end(), 0, 2))
    assert history.covered_to == 2 and history.size_below(2) == (80, 24)
    history.note(R.decode_frames(frame(10, R.SIZE, b"\r\n[TSB: size 132x40]\r\n") + end(), 10, 12))
    assert history.covered_to == 2  # a read after a hole settles nothing
    assert history.scan_from(12) == 2 and history.scan_from(2) is None
    history.note(R.decode_frames(frame(5, R.OUT, b"b") + end(), 2, 10))
    assert history.covered_to == 10
    history.note(R.decode_frames(end(), 10, 12))
    assert history.covered_to == 12 and history.size_below(12) == (132, 40) and history.size_below(10) == (80, 24)
    assert history.size_below(0) is None


# -- pacing (P8, P9; S11, S12) --


def test_pacing_waits_the_difference_over_the_speed():
    assert R.pace(3_000_000, 1_000_000, 1.0, 5) == (2.0, None)
    assert R.pace(3_000_000, 1_000_000, 2.0, 5) == (1.0, None)
    assert R.pace(3_000_000, 1_000_000, 0.25, 0) == (8.0, None)


def test_stamps_that_go_backwards_or_stay_equal_wait_nothing():
    assert R.pace(1_000_000, 3_000_000, 1.0, 5) == (0.0, None)
    assert R.pace(1_000_000, 1_000_000, 1.0, 5) == (0.0, None)
    assert R.pace(1_000_000, None, 1.0, 5) == (0.0, None)


def test_a_long_silence_is_shortened_to_the_cap_after_the_speed():
    assert R.pace(2_472_000_000, 0, 4.0, 5) == (5.0, 2472.0)
    assert R.pace(16_000_000, 0, 4.0, 5) == (4.0, None)  # 16 s at x4 is 4 s: under the cap
    assert R.pace(2_472_000_000, 0, 1.0, 0) == (2472.0, None)  # 0 turns the cap off


def test_the_speeds_step_and_wrap():
    assert R.faster(16.0) == 16.0 and R.slower(0.25) == 0.25
    assert R.faster(1.0) == 2.0 and R.slower(1.0) == 0.5
    assert R.next_speed(16.0) == 0.25


# -- times --


def test_a_time_lands_on_the_first_output_frame_at_or_after_it():
    frames = [R.Frame(0, 10, 0, R.SIZE, SIZE_80x24), R.Frame(1, 10, 0, R.OUT, b"a"),
              R.Frame(2, 20, 0, R.IN, b"x"), R.Frame(3, 30, 0, R.OUT, b"b")]
    assert R.index_for_time(frames, 5_000_000) == 0  # the first output frame: index 0, size marker included
    assert R.index_for_time(frames, 11_000_000) == 3
    assert R.index_for_time(frames, 31_000_000) is None


def test_the_clock_after_an_index_seek_is_the_last_output_applied_before_it():
    outputs = [(1, 100), (4, 400), (9, 900)]
    assert R.last_output_before(outputs, 9) == 400
    assert R.last_output_before(outputs, 1) is None


def test_go_to_a_relative_time_far_past_the_end_goes_to_the_end() -> None:
    """§3.9: a time outside the recording goes to its end. A relative time too large for a date still does, and is not
    an error the dialog cannot show."""
    from tsb_tui.screens.replay_view import parse_goto

    record = {"start": "2027-01-15T08:00:00Z", "end": "2027-01-15T08:00:04Z"}
    end_us = R.to_stamp_us(R.parse_timestamp(record["end"]))
    assert parse_goto("+999999999999:00", "", record) == ("time", end_us)
    assert parse_goto("+0:02", "", record) == ("time", end_us - 2_000_000)


# Two days long, so that any local clock time, and any local time on 2027-01-16, falls inside it in every time zone.
TWO_DAYS = {"start": "2027-01-15T00:00:00Z", "end": "2027-01-17T00:00:00Z"}
GOTO_REFUSED = "a time: 14:20:00, +12:31, or 2026-12-10 14:20:00"


def local_clock(answer: tuple[str, int]) -> str:
    import datetime

    kind, stamp_us = answer
    assert kind == "time"
    return datetime.datetime.fromtimestamp(stamp_us / 1_000_000, tz=datetime.UTC).astimezone().strftime("%H:%M:%S")


def test_go_to_reads_a_one_digit_hour_as_the_web_does() -> None:
    """§3.9, the rule for both surfaces (tsb-web's Go to…): `H:MM`, `H:MM:SS` and a date with `H:MM[:SS]` read as their
    two-digit forms, a local time and the first such time within the recording. A one-digit hour reads as its
    zero-padded form everywhere that form reads, and means nothing else."""
    from tsb_tui.screens.replay_view import parse_goto

    start_us = R.to_stamp_us(R.parse_timestamp(TWO_DAYS["start"]))
    end_us = R.to_stamp_us(R.parse_timestamp(TWO_DAYS["end"]))
    for one, two in (("9:05", "09:05"), ("9:05:00", "09:05:00"), ("9:05:07", "09:05:07"), ("0:00", "00:00"),
                     ("2027-01-16 9:05", "2027-01-16 09:05"), ("2027-01-16 9:05:07", "2027-01-16 09:05:07"),
                     # wherever the `09` form reads today, with what it takes: a fraction, a zone, a `T`
                     ("9:05:00.5", "09:05:00.5"), ("9:05+07:00", "09:05+07:00"), ("T9:05", "T09:05"),
                     ("2027-01-16T9:05", "2027-01-16T09:05"), ("2027-01-16 9:05Z", "2027-01-16 09:05Z"),
                     ("2027-01-16 9:05:00.5", "2027-01-16 09:05:00.5")):
        answer = parse_goto(two, "", TWO_DAYS)
        assert start_us <= answer[1] < end_us, two  # inside the recording: not clamped to either end
        assert parse_goto(one, "", TWO_DAYS) == answer, one
    assert local_clock(parse_goto("9:05:07", "", TWO_DAYS)) == "09:05:07"


def test_go_to_keeps_the_two_digit_and_relative_forms() -> None:
    """`09:05` is still the first local 09:05 at or after the start, and `+12:31` still counts from the start."""
    from tsb_tui.screens.replay_view import parse_goto

    start_us = R.to_stamp_us(R.parse_timestamp(TWO_DAYS["start"]))
    answer = parse_goto("09:05", "", TWO_DAYS)
    assert local_clock(answer) == "09:05:00"
    assert start_us <= answer[1] < start_us + 86_400_000_000  # the first 09:05 within the recording
    assert parse_goto("+12:31", "", TWO_DAYS) == ("time", start_us + 751_000_000)


@pytest.mark.parametrize("text", ["24:00", "24:00:00", "9:5", "9:05:7", "9:60", "123:05", "2027-01-16 24:00",
                                  "2027-01-16 9:5", "nonsense"])
def test_go_to_refuses_an_hour_past_23_and_a_one_digit_minute_or_second_in_the_same_words(text: str) -> None:
    from tsb_tui.screens.replay_view import parse_goto

    with pytest.raises(ValueError) as refused:
        parse_goto(text, "", TWO_DAYS)
    assert str(refused.value) == GOTO_REFUSED
