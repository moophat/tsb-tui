"""drive's `replay` op (the replay design, revision 2, §5 and §8.3 D1 to D4; T8 and T10 through drive; U4; the 22:39
rulings G3 and R1) against `tsbc serve`'s replay answers, and against a recording stub for what serve does not give."""

from __future__ import annotations

import asyncio
import urllib.parse

from drive_support import Rig
from recording_stub import RecordingStubApp, frames_body
from tsbc import _serve

from tsb_tui.model import replay as R


def _replay_requests(server) -> list[tuple[str, str]]:
    """The requests a replay step can send: the recordings routes. The TUI's own background refreshes (GET /targets,
    GET /sessions) land whenever their timer fires, so a count of every request would read one as replay's."""
    return [(m, p) for m, p, _ in server.requests if urllib.parse.urlsplit(p).path.startswith("/recordings")]


def test_list_frames_and_seek_answer_the_designs_fields(serve, tmp_path) -> None:
    """D1, D3, D4: `list` answers the records; `frames` reads one range to its end at once whatever the stamps, two
    calls read consecutive ranges, and a `seek` moves where the next one starts."""
    async def check() -> None:
        server, url = serve()
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            listed = await rig.cmd("replay", step="list", limit=500)
            assert listed["ok"], listed
            sample = next(r for r in listed["recordings"] if r["recording"] == "fixture-recording")
            assert sample == {"recording": "fixture-recording", "target": "fixture-target", "owner": _serve.USER,
                              "type": "shell", "start": "2026-12-18T00:00:00Z", "end": "2026-12-18T00:00:00Z",
                              "end_state": "killed", "end_reason": "owner", "accounting": "complete", "seek": True}
            first = await rig.cmd("replay", step="frames", recording="fixture-recording", count=2)
            assert first["ok"] and (first["from_index"], first["to_index"]) == (0, 2), first
            assert first["served"] == 2 and first["markers"] == [{"index": 0, "code": 10, "what": "size",
                                                                   "size": "80x24"}]
            assert first["size"] == "80x24" and first["size_known"] and first["end"] is None
            assert first["screen"]["lines"] == ["hello"] and first["screen"]["cols"] == 80
            second = await rig.cmd("replay", step="frames", recording="fixture-recording", count=2)
            assert (second["from_index"], second["to_index"]) == (2, 4)
            assert second["withheld"] and second["withheld_frames"] == 0  # the withheld input is after frame 2
            assert second["gaps"][0]["index"] == 2 and second["gaps"][0]["lost_bytes"] == 1
            assert "input" not in second
            moved = await rig.cmd("replay", step="seek", recording="fixture-recording", index=1)
            assert moved["ok"] and moved["by"] == "tsb" and moved["index"] == 1 and "seek_refused" not in moved
            third = await rig.cmd("replay", step="frames", recording="fixture-recording", count=1)
            assert (third["from_index"], third["to_index"]) == (1, 2)
            assert not [p for m, p, _ in server.requests if "include_input" in p]
    asyncio.run(check())


def test_frames_at_the_end_sends_nothing(serve, tmp_path) -> None:
    """The 22:39 ruling G3: `ok`, `served: 0`, `end`, `sent: false`, and the screen."""
    async def check() -> None:
        server, url = serve()
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            whole = await rig.cmd("replay", step="frames", recording="fixture-recording")
            assert whole["ok"] and whole["end"] == "killed"
            before = _replay_requests(server)
            again = await rig.cmd("replay", step="frames", recording="fixture-recording")
            assert again["ok"] and again["served"] == 0 and again["end"] == "killed" and again["sent"] is False
            assert again["screen"]["lines"] == ["hello", "done"]
            assert _replay_requests(server) == before, "a frames step at the end sent a replay request"
    asyncio.run(check())


def test_a_409_seek_is_rebuilt_from_frames_and_asked_once(serve, tmp_path) -> None:
    """T8 and D2 (H2 (A)): `ok`, `by: frames`, `seek_refused`, `asked: true`; a later seek sends no seek and answers
    `asked: false`."""
    async def check() -> None:
        server, url = serve()
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            first = await rig.cmd("replay", step="seek", recording="fixture-no-initial-size", index=3)
            assert first["ok"] and first["by"] == "frames" and first["asked"] is True, first
            assert first["seek_refused"] == "recording_initial_size_unknown"
            assert first["index"] == 3 and first["size"] == "80x24" and not first["size_known"]
            assert first["screen"]["lines"] == ["hello"]
            second = await rig.cmd("replay", step="seek", recording="fixture-no-initial-size", index=1)
            assert second["ok"] and second["by"] == "frames" and second["asked"] is False
            assert sum(1 for m, p, _ in server.requests if "/screen" in p) == 1
    asyncio.run(check())


def test_input_without_the_permission_is_refused_before_sending(serve, tmp_path) -> None:
    """T10 through drive: `not_permitted`, `sent: false`."""
    async def check() -> None:
        server, url = serve()
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login(user=_serve.VIEWER)
            refused = await rig.cmd("replay", step="frames", recording="fixture-recording", include_input=True)
            assert not refused["ok"] and refused["error"] == "not_permitted" and refused["sent"] is False
            assert not [p for m, p, _ in server.requests if "include_input" in p]
    asyncio.run(check())


def test_input_with_the_permission_is_served_and_shown(serve, tmp_path) -> None:
    """T9 through drive: `include_input` sends `include_input=true` and the answer lists the input."""
    async def check() -> None:
        server, url = serve()
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            served = await rig.cmd("replay", step="frames", recording="fixture-recording", include_input=True)
            assert served["ok"] and served["input"] == [{"index": 3, "code": 1, "text": "typed↵"}]
            assert not served["withheld"]
            assert any("include_input=true" in p for m, p, _ in server.requests)
    asyncio.run(check())


def test_a_target_name_resolves_and_an_ambiguous_one_sends_nothing(serve, tmp_path) -> None:
    """U4 (M2): a name sends its id; a token naming no target goes as given; a name two loaded targets carry sends
    nothing and lists both ids."""
    async def check() -> None:
        server, url = serve()
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            loaded = await rig.cmd("targets")
            assert loaded["ok"]
            first = loaded["targets"][0]
            ok = await rig.cmd("replay", step="list", target=first["name"])
            assert ok["ok"]
            asked = [p for m, p, _ in server.requests if p.startswith("/recordings?")]
            assert f"target={first['id']}" in asked[-1]
            await rig.cmd("replay", step="list", target="no-such-name")
            assert "target=no-such-name" in [p for m, p, _ in server.requests if p.startswith("/recordings?")][-1]
            twin = dict(rig.driver.commands._loaded_targets[first["id"]], id="twin-target")
            rig.driver.commands._loaded_targets["twin-target"] = twin
            before = _replay_requests(server)
            refused = await rig.cmd("replay", step="list", target=first["name"])
            assert refused["error"] == "ambiguous_target" and refused["sent"] is False
            assert sorted(refused["ids"]) == sorted([first["id"], "twin-target"])
            assert _replay_requests(server) == before, "a refused list sent a replay request"
    asyncio.run(check())


def _stub_frames(recording: list[R.Frame]):
    def answer(a: int, b: int, include: bool):
        chosen = [f for f in recording if a <= f.index < b]
        return 200, frames_body([f for f in chosen if f.code not in R.INPUT_CODES], empty=not chosen)
    return answer


def test_drives_refusals_name_tsbs_codes(serve, tmp_path) -> None:
    """D2: each code of §5's errors table, from the stub: 404, 429, 503 (both), an answer that broke off, and a size
    marker the TUI cannot read (permanent, then `sent: false`)."""
    async def check() -> None:
        stub = RecordingStubApp()
        server, url = serve(stub)
        good = [R.Frame(0, 1, 0, R.SIZE, b"\r\n[TSB: size 80x24]\r\n"), R.Frame(1, 1, 0, R.OUT, b"one\r\n"),
                R.Frame(2, 2, 0, R.OUT, b"two\r\n"), R.Frame(3, 3, 0, R.END_KILLED, b"")]
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            stub.script("frames", stub.error(404, "recording_not_found", "no such recording", op="frames"))
            gone = await rig.cmd("replay", step="frames", recording=stub.RECORDING)
            assert gone["error"] == "recording_not_found"
            stub.script("frames", stub.error(503, "recordings_index_unavailable", "index down", op="frames"))
            down = await rig.cmd("replay", step="frames", recording=stub.RECORDING)
            assert down["error"] == "recordings_index_unavailable"
            stub.script("frames", (200, frames_body(good[:2], end=False)))
            cut = await rig.cmd("replay", step="frames", recording=stub.RECORDING, count=2)
            assert cut["error"] == "answer_failed" and "permanent" not in cut
            assert (cut["from_index"], cut["to_index"]) == (0, 2)
            stub.script("frames", _stub_frames(good))
            fine = await rig.cmd("replay", step="frames", recording=stub.RECORDING, count=2)
            assert fine["ok"] and fine["from_index"] == 0  # the same range again
            stub.script("screen", stub.error(429, "rate_limited", "too many seeks", op="screen"))
            limited = await rig.cmd("replay", step="seek", recording=stub.RECORDING, index=1)
            assert limited["error"] == "rate_limited"
            stub.script("screen", stub.error(503, "seek_worker_unavailable", "no seek worker", op="screen"))
            no_worker = await rig.cmd("replay", step="seek", recording=stub.RECORDING, index=1)
            assert no_worker["error"] == "seek_worker_unavailable"
            bad = [R.Frame(2, 2, 0, R.SIZE, b"\r\n[TSB: size 0x0]\r\n")]
            stub.script("frames", (200, frames_body(bad)))
            permanent = await rig.cmd("replay", step="frames", recording=stub.RECORDING, count=2)
            assert permanent["error"] == "answer_failed" and permanent["permanent"] is True
            assert permanent["index"] == 2
            before = _replay_requests(server)
            again = await rig.cmd("replay", step="seek", recording=stub.RECORDING, index=0)
            assert again["error"] == "answer_failed" and again["permanent"] is True and again["sent"] is False
            more = await rig.cmd("replay", step="frames", recording=stub.RECORDING)
            assert more["sent"] is False
            assert _replay_requests(server) == before, "a step after a permanent failure sent a replay request"
    asyncio.run(check())


def test_an_unknown_frame_code_is_permanent_through_drive(serve, tmp_path) -> None:
    """R1 (22:39) on the 19:20 ruling: `answer_failed`, `permanent: true`, the frame's `index` and `code`."""
    async def check() -> None:
        stub = RecordingStubApp()
        _, url = serve(stub)
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            stub.script("frames", (200, frames_body([R.Frame(0, 1, 0, R.OUT, b"x"), R.Frame(1, 1, 0, 11, b"?")])))
            refused = await rig.cmd("replay", step="frames", recording=stub.RECORDING)
            assert refused["error"] == "answer_failed" and refused["permanent"] is True
            assert (refused["index"], refused["code"]) == (1, 11)
    asyncio.run(check())


def test_a_refused_step_on_another_recording_keeps_the_open_one(serve, tmp_path) -> None:
    """A step that is refused before anything is sent (a `count` out of range, a seek with both fields) leaves the
    recording the view holds open, at its position: only a step that goes ahead opens the recording it names."""
    async def check() -> None:
        stub = RecordingStubApp()
        _, url = serve(stub)
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            first = await rig.cmd("replay", step="frames", recording=stub.RECORDING, count=2)
            assert first["ok"], first
            view = rig.driver.screen().replay_view
            for refused in ({"step": "frames", "count": 0}, {"step": "seek", "index": 1, "time": "2026-12-18T00:00:00Z"}):
                answer = await rig.cmd("replay", recording="fixture-recording", **refused)
                assert answer["error"] == "bad_request", answer
                assert view.is_open and str(view.record.get("id")) == stub.RECORDING
                assert view.player.position == 2
    asyncio.run(check())


def test_a_recording_the_view_already_plays_is_paused_before_drive_steps_it(serve, tmp_path) -> None:
    """drive never paces (§5): a seek on a recording the view was playing answers where it landed, and play does not go
    on from there before the next command."""
    async def check() -> None:
        stub = RecordingStubApp()
        _, url = serve(stub)
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            screen = rig.driver.screen()
            await rig.app_call(screen.open_replay, stub.record, origin=None)
            player = screen.replay_view.player
            assert player.playing
            moved = await rig.cmd("replay", step="seek", recording=stub.RECORDING, index=1)
            assert moved["ok"] and moved["index"] == 1, moved
            assert not player.playing
            await asyncio.sleep(1.3)  # the stub's outputs are a second apart: play would have applied the next one
            assert player.position == 1
    asyncio.run(check())


def test_frames_after_a_rebuilt_seek_reads_exactly_its_range_from_where_the_view_stands(serve, tmp_path) -> None:
    """A 409 rebuild stops at the point asked for and keeps the frames it read past it unapplied. The next `frames`
    reads `count` frames from that point, and its answer describes those frames, not the rest of the recording."""
    async def check() -> None:
        stub = RecordingStubApp()
        _, url = serve(stub)
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            stub.script("screen", stub.error(409, "recording_initial_size_unknown", "no proven size", op="screen"))
            moved = await rig.cmd("replay", step="seek", recording=stub.RECORDING, index=1)
            assert moved["ok"] and moved["by"] == "frames" and moved["index"] == 1, moved
            step = await rig.cmd("replay", step="frames", recording=stub.RECORDING, count=1)
            assert step["ok"], step
            assert (step["from_index"], step["to_index"], step["served"]) == (1, 2, 1), step
            assert step["end"] is None and step["screen"]["lines"] == ["one"], step
            rest = await rig.cmd("replay", step="frames", recording=stub.RECORDING, count=2)
            assert (rest["from_index"], rest["to_index"], rest["served"]) == (2, 4, 2), rest
            assert rest["end"] == "killed" and rest["screen"]["lines"] == ["one", "two"], rest
    asyncio.run(check())
