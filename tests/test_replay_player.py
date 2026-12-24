"""The replay engine against a recording that answers as TSB does (the replay view's design, revision 2, §3 and §8: T3 to
T8 and S1 to S15 at the engine; the 22:39 rulings G1 and R4)."""

from __future__ import annotations

import asyncio
import itertools

from replay_support import (
    BASE,
    GAP_LINE,
    FakeTSB,
    encode,
    player,
    record,
    recording,
    settle,
    size_line,
)
from tsb_contract_client import ApiError

from tsb_tui.model import replay as R


def run(coro):
    return asyncio.run(coro)


def sample(n_out: int = 6) -> list[R.Frame]:
    parts = [(R.SIZE, size_line(80, 24))]
    parts += [(R.OUT, f"line {i}\r\n".encode()) for i in range(n_out)]
    parts += [(R.END_KILLED, b"")]
    return recording(*parts)


def whole_output(frames) -> bytes:
    return b"".join(f.data for f in frames if f.code == R.OUT)


# -- T3: play to the end across range boundaries --


def test_play_reads_consecutive_half_open_ranges_and_applies_every_frame_once():
    async def check():
        frames = recording((R.SIZE, size_line(80, 24)), (R.OUT, b"a"), (R.IN, b"x"), (R.IN, b"y"), (R.OUT, b"b"),
                           (R.IN, b"z"), (R.OUT, b"c"), (R.END_KILLED, b""))
        tsb = FakeTSB(frames)
        p, sink, _ = player(tsb, range_frames=2)
        p.open(play=True)
        await settle(p)
        calls = tsb.frame_calls()
        assert calls[0][1] == 0
        for before, after in itertools.pairwise(calls):
            assert after[1] == before[2]  # each from_index is the last to_index, withheld frames or not
        assert all(not c[3] for c in calls)  # no input asked for (T5)
        assert bytes(sink.grid) == whole_output(frames)  # as one whole read fed at once
        assert p.at_end and p.end_marker == "killed" and not p.playing
        # No read after the end marker (OQ-3): the range that held it was the last one sent.
        assert calls[-1][1] <= 7 < calls[-1][2]
    run(check())


def test_one_range_is_read_ahead_while_playing_and_never_two_at_once():
    async def check():
        tsb = FakeTSB(sample(12))
        in_flight, most = 0, 0
        fetch = tsb.fetch_frames

        async def counting(a, b, include):
            nonlocal in_flight, most
            in_flight += 1
            most = max(most, in_flight)
            try:
                return await fetch(a, b, include)
            finally:
                in_flight -= 1
        p, _, _ = player(tsb, range_frames=3)
        p._fetch_frames = counting
        p.open(play=True)
        await settle(p)
        assert most == 1 and p.at_end
    run(check())


# -- T4: a gap line, output only into the grid --


def test_a_gap_frame_draws_tsb_line_and_its_bytes_never_reach_the_grid():
    async def check():
        frames = recording((R.SIZE, size_line(80, 24)), (R.OUT, b"before\r\n"), (R.GAP, GAP_LINE),
                           (R.OUT, b"after\r\n"), (R.END_KILLED, b""))
        p, sink, _ = player(FakeTSB(frames))
        p.open(play=True)
        await settle(p)
        assert bytes(sink.grid) == b"before\r\nafter\r\n"  # never spliced bytes: the line stands between them
        text, role = next(line for line in sink.lines if line[0])
        assert role == "warn" and text.startswith("▲ output lost here (a gap TSB declared) · 1 204 bytes from ")
        assert 2 in p.history.gaps  # the timeline's ╳
    run(check())


# -- T5 and S14 at the engine: input withheld --


def test_withheld_input_is_counted_and_said_without_asking_for_input():
    async def check():
        frames = recording((R.SIZE, size_line(80, 24)), (R.OUT, b"a"), (R.IN, b"x"), (R.IN, b"y"), (R.OUT, b"b"),
                           (R.END_KILLED, b""))
        tsb = FakeTSB(frames)
        p, _, _ = player(tsb)
        p.open(play=True)
        await settle(p)
        assert p.input_word() == "withheld" and p.withheld_count == 2
        assert not any(c[3] for c in tsb.frame_calls())
    run(check())


def test_turning_input_on_rereads_from_the_next_frame_not_yet_applied_and_shows_it():
    async def check():
        frames = recording((R.SIZE, size_line(80, 24)), (R.OUT, b"a"), (R.IN, b"typed\r"), (R.OUT, b"b"),
                           (R.END_KILLED, b""))
        tsb = FakeTSB(frames, can_input=True)
        p, sink, _ = player(tsb, range_frames=2)
        p.open(play=False)
        await p.step_forward()  # applies 0 and 1, the first output
        assert p.position == 2
        p.set_input(True)
        p.play()
        await settle(p)
        assert ("frames", 2, 4, True) in tsb.calls  # from the next frame not yet applied, with input (OQ-4 (a))
        assert [f.data for f in sink.taped] == [b"typed\r"]
        assert p.input_word() == "on" and bytes(sink.grid) == b"ab"
    run(check())


# -- T6: an empty range --


def test_an_empty_answer_ends_play_and_nothing_more_is_sent():
    async def check():
        frames = recording((R.SIZE, size_line(80, 24)), (R.OUT, b"a"))  # no end marker: an empty answer ends it
        tsb = FakeTSB(frames)
        p, _, _ = player(tsb, range_frames=2)
        p.open(play=True)
        await settle(p)
        assert p.at_end and p.end_marker is None
        assert tsb.frame_calls()[-1][1:3] == (2, 4)
        sent = len(tsb.calls)
        await settle(p)
        assert len(tsb.calls) == sent
    run(check())


# -- T7 and S15: a seek, its interim size scan, and its continuation --


def test_a_seek_scans_only_the_uncovered_interval_and_reads_on_from_tsbs_index():
    async def check():
        frames = recording((R.SIZE, size_line(80, 24)), *[(R.OUT, b"o")] * 4, (R.SIZE, size_line(132, 40)),
                           *[(R.OUT, b"p")] * 4, (R.IN, b"x"), (R.OUT, b"q"), (R.END_KILLED, b""))
        tsb = FakeTSB(frames)
        p, sink, _ = player(tsb, range_frames=4)
        p.open(play=False)
        outcome = await p.seek("index", 9)
        assert outcome.ok and outcome.by == "tsb"
        scans = [c for c in tsb.calls if c[0] == "frames"]
        assert scans == [("frames", 0, 4, False), ("frames", 4, 8, False), ("frames", 8, 9, False)]
        assert sink.dumps[-1][:2] == (132, 40)  # the last code 10 below the point
        assert p.position == p.read_from == 9
        # A later seek inside the covered prefix scans nothing.
        tsb.calls.clear()
        assert (await p.seek("index", 3)).ok
        assert [c[0] for c in tsb.calls] == ["screen"] and sink.dumps[-1][:2] == (80, 24)
        # Play goes on from TSB's index.
        tsb.calls.clear()
        p.play()
        await settle(p)
        assert tsb.frame_calls()[0][1] == 3
    run(check())


def test_a_scan_that_breaks_off_leaves_the_screen_as_before_the_seek():
    async def check():
        tsb = FakeTSB(sample(20))
        p, sink, _ = player(tsb, range_frames=4)
        p.open(play=False)
        await p.step_forward()
        before = bytes(sink.grid)
        tsb.script = [("frames", encode([], end=False))]  # the scan's first range: no end record
        outcome = await p.seek("index", 12)
        assert not outcome.ok and outcome.notice.retry == "seek"
        assert "broke off before its end record" in outcome.notice.text
        assert bytes(sink.grid) == before and not sink.dumps and p.position == 2
    run(check())


def test_a_seek_before_the_first_size_marker_opens_at_the_assumed_size():
    # R4 (22:39): no marker lies below the point, so the blank screen opens at 80x24, as play from frame 0 does.
    async def check():
        frames = recording((R.LOGIN_ANSWER, b"\r\n[TSB: login answer] tu\r\n"), (R.SIZE, size_line(132, 40)),
                           (R.OUT, b"a"), (R.END_KILLED, b""))
        p, sink, _ = player(FakeTSB(frames))
        p.open(play=False)
        assert (await p.seek("index", 1)).ok
        assert sink.dumps[-1][:2] == (80, 24) and not p.size_known
    run(check())


# -- T8: no proven initial size --


def test_a_409_rebuilds_from_frame_zero_unpaced_and_never_asks_again():
    async def check():
        frames = recording(*[(R.OUT, f"{i}".encode()) for i in range(10)], (R.END_KILLED, b""), step_s=60)
        tsb = FakeTSB(frames, proven=False)
        p, sink, waits = player(tsb, range_frames=4)
        p.open(play=False)
        first = await p.seek("index", 7)
        assert first.ok and first.by == "frames" and first.asked
        assert p.notice is not None and p.notice.text.startswith("seek is not available for this recording")
        assert bytes(sink.grid) == b"0123456" and p.position == 7 and not waits.waits  # no pacing up to the point
        second = await p.seek("index", 3)
        assert second.ok and second.by == "frames" and not second.asked
        assert bytes(sink.grid) == b"012" and p.position == 3
        assert sum(1 for c in tsb.calls if c[0] == "screen") == 1  # once per recording per open (OQ-5 (a))
    run(check())


def test_after_a_409_a_forward_jump_plays_ahead_without_rebuilding():
    async def check():
        frames = recording(*[(R.OUT, f"{i}".encode()) for i in range(10)], (R.END_KILLED, b""))
        tsb = FakeTSB(frames, proven=False)
        p, sink, _ = player(tsb, range_frames=4)
        p.open(play=False)
        await p.seek("index", 3)
        resets = sink.resets
        assert (await p.seek("index", 8)).ok
        assert sink.resets == resets and bytes(sink.grid) == b"01234567"  # P13
    run(check())


# -- S1, S3: a seek refused for now --


def test_a_429_seek_keeps_the_screen_position_and_play_state():
    async def check():
        tsb = FakeTSB(sample(8))
        p, sink, _ = player(tsb, range_frames=4)
        p.open(play=False)
        await p.step_forward()
        before, position = bytes(sink.grid), p.position
        tsb.script = [("screen", ApiError(429, "rate_limited", "too many seeks"))]
        outcome = await p.seek("index", 5)
        assert not outcome.ok and p.notice.error == "rate_limited"
        assert p.notice.text.startswith("TSB is running too many recording operations (rate limited); what is shown stays")
        assert bytes(sink.grid) == before and p.position == position and not p.playing
    run(check())


def test_a_seek_worker_503_says_so_and_play_goes_on():
    async def check():
        tsb = FakeTSB(sample(8))
        p, _, _ = player(tsb, range_frames=4)
        p.open(play=True)
        tsb.script = [("screen", ApiError(503, "seek_worker_unavailable", "no seek worker"))]
        await p.seek("index", 5)
        assert p.notice.error == "seek_worker_unavailable" and p.notice.retry == "seek"
        assert "play goes on from frame" in p.notice.text
        assert p.playing
        await settle(p)
        assert p.at_end
    run(check())


# -- S4, S13: failed answers --


def test_a_failed_range_applies_nothing_names_its_range_and_r_reads_it_again():
    async def check():
        frames = sample(8)
        tsb = FakeTSB(frames)
        p, sink, _ = player(tsb, range_frames=4)
        p.open(play=False)
        cut = encode(frames[4:8])[:-5]  # cut mid-record
        tsb.script = [("frames", encode(frames[0:4])), ("frames", cut)]
        p.play()
        await settle(p)
        assert bytes(sink.grid) == whole_output(frames[:4])  # the screen as of frame A-1
        assert p.notice.text == "TSB's answer for frames 4 to 8 was not whole; nothing from it is shown"
        assert p.notice.stopped and p.notice.retry == "frames" and not p.notice.permanent
        assert await p.retry()
        await settle(p)
        assert tsb.frame_calls()[2][1:3] == (4, 8)  # the same range again
        assert bytes(sink.grid) == whole_output(frames) and p.at_end
    run(check())


def test_an_index_outside_the_range_fails_it():
    async def check():
        frames = sample(4)
        tsb = FakeTSB(frames)
        p, sink, _ = player(tsb, range_frames=4)
        tsb.script = [("frames", encode([R.Frame(9, 1, 0, R.OUT, b"far")]))]
        p.open(play=True)
        await settle(p)
        assert p.notice.error == "answer_failed" and bytes(sink.grid) == b""
    run(check())


# -- S5: 404 mid-play --


def test_a_404_mid_play_stops_with_the_last_screen():
    async def check():
        frames = sample(8)
        tsb = FakeTSB(frames)
        p, sink, _ = player(tsb, range_frames=4)
        tsb.script = [("frames", encode(frames[0:4])),
                      ("frames", ApiError(404, "recording_not_found", "no such recording"))]
        p.open(play=True)
        await settle(p)
        assert p.notice.stopped and p.notice.back and p.notice.retry is None
        assert p.notice.text == "this recording is no longer available to you (deleted, or no longer visible)"
        assert bytes(sink.grid) == whole_output(frames[:4])
    run(check())


# -- S6 as the 19:20 ruling corrects it, and S9: permanent failures --


def test_an_unknown_frame_code_stops_for_good_and_nothing_more_is_sent():
    async def check():
        frames = sample(4)
        tsb = FakeTSB(frames)
        p, sink, _ = player(tsb, range_frames=8)
        tsb.script = [("frames", encode([frames[0], frames[1], R.Frame(2, 1, 0, 11, b"secret"), frames[2]]))]
        p.open(play=True)
        await settle(p)
        assert b"secret" not in sink.grid and bytes(sink.grid) == b""  # nothing in the range applies
        assert p.failure is not None and p.notice.permanent and p.notice.back and p.notice.retry is None
        assert p.notice.text.startswith("This recording holds a frame this TUI cannot show. Update tsb-tui.")
        sent = len(tsb.calls)
        p.play()
        assert not p.request_seek("index", 3)  # no jump past it in this open
        outcome = await p.seek("index", 3)
        assert not outcome.ok and not outcome.sent
        assert not await p.retry()
        await settle(p)
        assert len(tsb.calls) == sent
    run(check())


def test_a_malformed_size_marker_in_the_scan_is_permanent_too():
    async def check():
        frames = recording((R.SIZE, size_line(80, 24)), (R.OUT, b"a"), (R.SIZE, b"\r\n[TSB: size 0x0]\r\n"),
                           (R.OUT, b"b"), (R.END_KILLED, b""))
        tsb = FakeTSB(frames)
        p, sink, _ = player(tsb, range_frames=8)
        p.open(play=False)
        outcome = await p.seek("index", 4)
        assert not outcome.ok and p.failure is not None and p.notice.index == 2
        assert p.notice.text == ("TSB sent a size marker this TUI cannot read at frame 2; nothing from frames 0 to 4 "
                                 "is shown")
        assert not sink.dumps
        sent = len(tsb.calls)
        assert not p.request_seek("index", 1)
        assert len(tsb.calls) == sent
    run(check())


# -- S10: sizes --


def test_a_size_beyond_replay_max_size_stops_play():
    # P28 with the 22:39 ruling G1: `replay.max_size`, 1000x1000 by default.
    async def check():
        frames = recording((R.SIZE, size_line(200, 60)), (R.OUT, b"wide"), (R.SIZE, size_line(1001, 40)),
                           (R.OUT, b"never"), (R.END_KILLED, b""))
        p, sink, _ = player(FakeTSB(frames))
        p.open(play=True)
        await settle(p)
        assert sink.size == (200, 60) and bytes(sink.grid) == b"wide"  # larger than the canvas: pans, plays on
        assert p.notice.text == ("this recording's size (1001×40) is beyond what this TUI draws · Seek or Go to… to "
                                 "continue")
        assert p.notice.stopped and not p.playing
    run(check())


# -- S11, S12: pacing with an injected clock --


def test_pacing_waits_by_output_stamps_at_the_speed_with_the_idle_cap():
    async def check():
        frames = [R.Frame(0, 100, 0, R.SIZE, size_line(80, 24)), R.Frame(1, 100, 0, R.OUT, b"a"),
                  R.Frame(2, 110, 0, R.IN, b"x"),            # input: withheld here, never paced
                  R.Frame(3, 130, 0, R.SIZE, size_line(80, 24)),  # the core's clock, ahead of the output: no wait
                  R.Frame(4, 102, 0, R.OUT, b"b"),           # 2 s after the last output, at x2: 1 s
                  R.Frame(5, 102, 0, R.OUT, b"c"),           # equal stamps: no wait
                  R.Frame(6, 101, 0, R.OUT, b"d"),           # backwards: no wait
                  R.Frame(7, 2573, 0, R.OUT, b"e"),          # 41 m 12 s: shortened
                  R.Frame(8, 2573, 0, R.END_KILLED, b"")]
        p, _, waits = player(FakeTSB(frames), speed=2.0, idle_cap_s=5)
        p.open(play=True)
        await settle(p)
        assert waits.waits == [1.0, 5.0]
    run(check())


# -- U5, U6: the clock after a seek, and `,` at frame 0 --


def test_the_clock_after_a_seek_follows_m4():
    async def check():
        frames = sample(6)
        rec = record(start="2027-01-15T08:00:00Z", end="2027-01-15T08:00:07Z")
        tsb = FakeTSB(frames)
        p, _, _ = player(tsb, rec)
        p.open(play=False)
        await p.seek("index", 4)
        assert p.clock_us is None  # nothing applied before it since the last seek: --:--:--
        await p.step_forward()
        await p.step_forward()  # applies 4 and 5
        await p.seek("index", 6)
        assert p.clock_us == frames[5].stamp_us  # the last output frame applied before index 6
        far = R.to_stamp_us(R.parse_timestamp("2027-01-15T09:00:00Z"))
        await p.seek("time", far)
        assert p.clock_us == p.end_us  # clamped to the record's end
    run(check())


def test_step_back_at_frame_zero_sends_nothing():
    async def check():
        tsb = FakeTSB(sample(3))
        p, _, _ = player(tsb)
        p.open(play=False)
        assert p.step_back_target() is None and tsb.calls == []
    run(check())


def test_a_401_takes_the_apps_login_path():
    async def check():
        tsb = FakeTSB(sample(3))
        p, sink, _ = player(tsb)
        tsb.script = [("frames", ApiError(401, "unauthenticated", "log in"))]
        p.open(play=True)
        await settle(p)
        assert len(sink.unauthorized_errors) == 1 and p.notice is None and not p.playing
    run(check())


# -- one reader at a time: `.`, play and a seek never apply a range twice or a stale one --


def five_outputs() -> list[R.Frame]:
    return recording((R.SIZE, size_line(80, 24)), *[(R.OUT, bytes([97 + i])) for i in range(5)], (R.END_KILLED, b""))


def test_two_quick_steps_apply_the_next_two_output_frames_each_once():
    async def check():
        tsb = FakeTSB(five_outputs())
        p, sink, _ = player(tsb, range_frames=2)
        p.open(play=False)
        first, second = await asyncio.gather(p.step_forward(), p.step_forward())
        assert first and second
        assert bytes(sink.grid) == b"ab" and p.position == 3  # two steps: `a` then `b`, never `a` twice
        assert [c[1:3] for c in tsb.frame_calls()] == [(0, 2), (2, 4)]  # each range read once, in order
    run(check())


def test_play_pressed_while_a_step_reads_applies_every_frame_once():
    async def check():
        frames = five_outputs()
        tsb = FakeTSB(frames)
        p, sink, _ = player(tsb, range_frames=2)
        gate, held = asyncio.Event(), []

        async def slow(a, b, include_input):
            if not held:  # the step's read stays in flight until play has had its turn to read
                held.append((a, b))
                await gate.wait()
            return await tsb.fetch_frames(a, b, include_input)

        p._fetch_frames = slow
        p.open(play=False)
        step = asyncio.create_task(p.step_forward())
        await asyncio.sleep(0)
        p.play()
        for _ in range(20):
            await asyncio.sleep(0)
        gate.set()
        assert not await step  # play took over: the step applies nothing of its own
        await settle(p)
        assert bytes(sink.grid) == whole_output(frames) and p.at_end
        ranges = [c[1:3] for c in tsb.frame_calls()]
        assert len(ranges) == len(set(ranges))  # no range read twice
    run(check())


def test_a_seek_that_lands_while_a_step_reads_applies_nothing_from_the_older_read():
    async def check():
        tsb = FakeTSB(five_outputs())
        p, sink, _ = player(tsb, range_frames=2)
        gate, held = asyncio.Event(), []

        async def slow(a, b, include_input):
            if not held:  # only the step's read waits; the seek's own size scan is answered at once
                held.append((a, b))
                await gate.wait()
            return await tsb.fetch_frames(a, b, include_input)

        p._fetch_frames = slow
        p.open(play=False)
        step = asyncio.create_task(p.step_forward())
        await asyncio.sleep(0)  # the step waits on its read of [0, 2)
        assert (await p.seek("index", 4)).ok
        landed = bytes(sink.grid)
        gate.set()
        assert not await step  # the older read is dropped: the seek took the view elsewhere
        assert held == [(0, 2)] and bytes(sink.grid) == landed and p.position == p.read_from == 4
    run(check())


# -- the time-to-index rule after a 409: the first output frame at or after the time, in file order --


def test_a_time_jump_to_an_applied_output_stamp_after_a_409_lands_before_that_frame():
    async def check():
        frames = five_outputs()  # a at +1 s, b at +2 s, ...
        tsb = FakeTSB(frames, proven=False)
        p, sink, _ = player(tsb, range_frames=8)
        p.open(play=False)
        assert await p.step_forward() and await p.step_forward()
        assert bytes(sink.grid) == b"ab" and p.clock_us == frames[2].stamp_us
        assert (await p.seek("time", frames[2].stamp_us)).ok  # `b`'s own stamp: the point is `b`, index 2
        assert bytes(sink.grid) == b"a" and p.position == 2
    run(check())


def test_a_time_jump_after_a_409_follows_file_order_not_the_last_stamp():
    async def check():
        late, early = R.Frame(1, BASE + 5, 0, R.OUT, b"a"), R.Frame(2, BASE + 2, 0, R.OUT, b"b")
        frames = [R.Frame(0, BASE, 0, R.SIZE, size_line(80, 24)), late, early,
                  R.Frame(3, BASE + 6, 0, R.OUT, b"c"), R.Frame(4, BASE + 7, 0, R.END_KILLED, b"")]
        tsb = FakeTSB(frames, proven=False)
        p, sink, _ = player(tsb, range_frames=8)
        p.open(play=False)
        assert await p.step_forward() and await p.step_forward()
        assert bytes(sink.grid) == b"ab"
        # The first output frame at or after +4 s in file order is `a` (+5 s), the first output frame: index 0.
        assert (await p.seek("time", (BASE + 4) * 1_000_000)).ok
        assert bytes(sink.grid) == b"" and p.position == 0
    run(check())


# -- a notice that does not stop play stays until the user's next transport action, or the end (P18, ruled 12-24) --


async def _rate_limited(p, tsb):
    """A jump met by a 429: its sentence takes the row, play stays paused, nothing is stopped."""
    tsb.script = [("screen", ApiError(429, "rate_limited", "too many seeks"))]
    assert not (await p.seek("index", 5)).ok
    assert p.notice is not None and p.notice.error == "rate_limited" and not p.notice.stopped


def test_a_seek_worker_notice_and_its_r_stay_while_playing_and_go_at_the_end():
    async def check():
        tsb = FakeTSB(sample(8))
        p, _, _ = player(tsb, range_frames=4)
        p.open(play=True)
        tsb.script = [("screen", ApiError(503, "seek_worker_unavailable", "no seek worker"))]
        await p.seek("index", 5)
        assert p.playing and p.notice is not None and p.notice.retry == "seek"  # the `r` offer, while the notice stays
        await settle(p)
        assert p.at_end and p.notice is None  # the end line takes the row (P19)
    run(check())


def test_each_transport_action_ends_a_notice_that_did_not_stop_play():
    async def check():
        for action in ("space", "speed", "step", "jump"):
            tsb = FakeTSB(sample(8))
            p, _, _ = player(tsb, range_frames=4)
            p.open(play=False)
            await p.step_forward()
            await _rate_limited(p, tsb)
            if action == "space":
                p.toggle()
                assert p.playing
            elif action == "speed":
                p.set_speed(2.0)
            elif action == "step":
                assert await p.step_forward()
            else:
                assert (await p.seek("index", 3)).ok
            assert p.notice is None, action
            p.close()
    run(check())


def test_pausing_ends_a_notice_that_did_not_stop_play_and_a_failing_action_puts_up_its_own():
    async def check():
        tsb = FakeTSB(sample(8))
        p, _, _ = player(tsb, range_frames=4)
        p.open(play=True)
        tsb.script = [("screen", ApiError(503, "seek_worker_unavailable", "no seek worker"))]
        await p.seek("index", 5)
        assert p.playing and p.notice.error == "seek_worker_unavailable"
        p.toggle()  # Space pauses
        assert not p.playing and p.notice is None
        await _rate_limited(p, tsb)  # the next action fails: its own sentence takes the row
        p.close()
    run(check())


def test_a_409_sentence_stays_while_the_rebuild_plays_on_and_goes_at_the_end():
    async def check():
        frames = recording(*[(R.OUT, f"{i}".encode()) for i in range(10)], (R.END_KILLED, b""))
        tsb = FakeTSB(frames, proven=False)
        p, _, _ = player(tsb, range_frames=4)
        p.open(play=True)
        assert (await p.seek("index", 3)).ok
        assert p.playing and p.notice is not None and p.notice.text.startswith("seek is not available")
        await settle(p)
        assert p.at_end and p.notice is None
    run(check())


def _held_first_read(p, tsb):
    """The player's first frames read waits for the returned gate; every later read is answered at once."""
    gate, held = asyncio.Event(), []

    async def slow(a, b, include_input):
        if not held:
            held.append((a, b))
            await gate.wait()
        return await tsb.fetch_frames(a, b, include_input)

    p._fetch_frames = slow
    return gate, held


def test_closing_the_player_drops_every_step_in_flight_or_waiting():
    async def check():
        tsb = FakeTSB(five_outputs())
        p, sink, _ = player(tsb, range_frames=2)
        gate, _ = _held_first_read(p, tsb)
        p.open(play=False)
        first, second = asyncio.create_task(p.step_forward()), asyncio.create_task(p.step_forward())
        for _ in range(5):
            await asyncio.sleep(0)  # the first step waits on its read; the second waits for the first
        p.close()
        gate.set()
        assert not await first and not await second
        assert bytes(sink.grid) == b"" and p.position == 0  # nothing of the closed recording is drawn after it closes
    run(check())


def test_a_seek_drops_a_step_that_was_waiting_behind_another():
    async def check():
        tsb = FakeTSB(five_outputs())
        p, sink, _ = player(tsb, range_frames=2)
        gate, _ = _held_first_read(p, tsb)
        p.open(play=False)
        first, second = asyncio.create_task(p.step_forward()), asyncio.create_task(p.step_forward())
        for _ in range(5):
            await asyncio.sleep(0)
        assert (await p.seek("index", 4)).ok
        landed = bytes(sink.grid)
        gate.set()
        assert not await first and not await second  # both were pressed before the seek
        assert bytes(sink.grid) == landed and p.position == 4
    run(check())


def test_a_step_stops_at_a_size_marker_beyond_what_the_tui_draws():
    async def check():
        tsb = FakeTSB(recording((R.OUT, b"a"), (R.SIZE, size_line(1001, 40)), (R.OUT, b"b"), (R.END_KILLED, b"")))
        p, sink, _ = player(tsb, range_frames=2)
        p.open(play=False)
        assert await p.step_forward()
        assert not await p.step_forward()  # P28: the marker stops; the step does not read on past it
        assert bytes(sink.grid) == b"a" and p.notice is not None and p.notice.error == "size_beyond"
        assert [c[1:3] for c in tsb.frame_calls()] == [(0, 2)]
    run(check())


def test_a_failed_range_while_a_seek_rebuilds_from_frames_keeps_play_paused():
    async def check():
        tsb = FakeTSB(five_outputs(), proven=False)
        tsb.script = [("frames", ApiError(503, "recordings_index_unavailable", "index down"))]
        p, _, _ = player(tsb, range_frames=2)
        p.open(play=True)
        outcome = await p.seek("index", 3)  # TSB answers 409, and the rebuild's first range fails
        assert not outcome.ok and outcome.by == "frames"
        assert not p.playing and p.notice is not None  # §3.11: a failed range stops play; `r` reads it again
    run(check())


def test_a_401_during_a_seek_neither_resumes_play_nor_reports_success():
    async def check():
        for proven, op in ((True, "screen"), (False, "frames")):
            tsb = FakeTSB(five_outputs(), proven=proven)
            tsb.script = [(op, ApiError(401, "unauthenticated", "the login ended"))]
            p, sink, _ = player(tsb, range_frames=2)
            p.open(play=True)
            outcome = await p.seek("index", 3)
            assert not outcome.ok, (op, outcome)
            assert not p.playing and len(sink.unauthorized_errors) == 1, op  # the app's login path has it
    run(check())


def test_after_a_size_beyond_the_bound_space_and_a_step_wait_for_a_seek():
    """P28 as ruled on the #223 review (option (a)): past the stop, Space and `.` read nothing and draw nothing until a
    seek lands, and the stop says so. A seek that lands lets play go on from there."""
    async def check():
        tsb = FakeTSB(recording((R.SIZE, size_line(80, 24)), (R.OUT, b"a"), (R.SIZE, size_line(1001, 40)),
                                (R.OUT, b"b"), (R.END_KILLED, b"")))
        p, sink, _ = player(tsb, range_frames=2)
        p.open(play=True)
        await settle(p)
        assert not p.playing and p.notice.error == "size_beyond", p.notice
        assert p.notice.text.endswith(" · Seek or Go to… to continue")
        sent = len(tsb.calls)
        p.play()
        assert not p.playing
        assert not await p.step_forward()
        await settle(p)
        assert len(tsb.calls) == sent and b"b" not in bytes(sink.grid) and p.notice.error == "size_beyond"
        assert (await p.seek("index", 1)).ok
        p.play()
        assert p.playing
    run(check())
