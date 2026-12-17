"""drive's `load_older`: one page of the broker's older output per call, beside the scroll view.

Why it matters (Rule 9): an agent reading history must walk back page by page from where it stopped, never be handed an
empty answer that looks like the end while the broker has more (the no-ground answer, scroll-control rule 14), never be
told there is more once there is not, and never cost the session a byte. Servers: the contract's in-process fixture
server for the walk to the end; the page handler of this repo's (`page_stub.py`) for the no-ground answer.
"""

from __future__ import annotations

import asyncio

from drive_support import Rig
from input_server import make_session
from page_stub import NoScrollbackApp, PagesApp, answer, no_ground_answer
from stub_server import record_output
from tsbc import _serve

LINE = b"D%03d " + b"y" * 58 + b"\r\n"
FRAMES = 150


def test_load_older_walks_back_one_page_per_call_to_more_false(serve, tmp_path) -> None:
    """Each call answers the page before the oldest this drive has loaded for the session: its seqs, bytes and text, and
    `more`; the call after the last page answers `more: false` with nothing, asks the broker nothing, and the session is
    sent nothing."""

    async def check() -> None:
        server, url = serve(PagesApp())
        sid = make_session(url, _serve.USER)
        chunks = [LINE % i for i in range(FRAMES)]
        record_output(server, sid, *chunks)
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            await rig.attach(sid)
            answers = [await rig.cmd("load_older", session=sid) for _ in range(3)]
            assert all(a["ok"] for a in answers), answers
            assert [a["more"] for a in answers] == [True, True, False]
            assert answers[0]["last_seq"] == FRAMES and answers[1]["last_seq"] == answers[0]["first_seq"] - 1
            assert answers[2]["first_seq"] == 1
            assert sum(a["bytes"] for a in answers) == sum(len(c) for c in chunks)
            assert all(a["gap"] is False and a["truncated"] is False for a in answers)
            assert f"D{FRAMES - 1:03d} " + "y" * 58 == answers[0]["lines"][-1]
            assert server.page_queries == [FRAMES + 1, answers[0]["first_seq"], answers[1]["first_seq"]]

            end = await rig.cmd("load_older", session=sid)
            assert end["ok"] and end["more"] is False and end["first_seq"] is None and end["lines"] == []
            assert len(server.page_queries) == 3, "the broker said nothing is older: nothing more is asked"
            assert not rig.app.workspace().scroll_view_open, "load_older opens no view"
            assert server.received(rig.app.workspace().slot_for(sid).pump.state.client_id) == []

    asyncio.run(check())


def test_load_older_follows_a_no_ground_answer_inside_the_one_command(serve, tmp_path) -> None:
    """Rule 14: the empty no-ground answer is not an answer to the agent; the command continues at
    `TSB-Page-Next-Before-Seq` and answers with the page it finds."""

    async def check() -> None:
        script = [no_ground_answer(7), answer(b"OLDER-A\r\n", first=3, last=6, more=True)]
        server, url = serve(PagesApp(script=script))
        sid = make_session(url, _serve.USER)
        record_output(server, sid, *[LINE % i for i in range(10)])
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            await rig.attach(sid)
            got = await rig.cmd("load_older", session=sid)
            assert got["ok"] and (got["first_seq"], got["last_seq"], got["more"]) == (3, 6, True)
            assert got["lines"] == ["OLDER-A"]
            assert server.page_queries == [11, 7]

    asyncio.run(check())


def test_load_older_says_a_gap_and_refuses_a_session_without_scrollback(serve, tmp_path) -> None:
    """`gap` is the page's own flag; a session whose prefix carried no scrollback is `not_available`, asked nothing."""

    async def check() -> None:
        server, url = serve(PagesApp(script=[answer(b"GAPPED\r\n", first=4, last=6, more=True, gap=True)]))
        sid = make_session(url, _serve.USER)
        record_output(server, sid, *[LINE % i for i in range(10)])
        async with Rig(url, tmp_path=tmp_path) as rig:
            await rig.login()
            await rig.attach(sid)
            got = await rig.cmd("load_older", session=sid)
            assert got["ok"] and got["gap"] is True and got["lines"] == ["GAPPED"]

        bare, bare_url = serve(NoScrollbackApp())
        other = make_session(bare_url, _serve.USER)
        async with Rig(bare_url, tmp_path=tmp_path) as rig:
            await rig.login()
            await rig.attach(other)
            refused = await rig.cmd("load_older", session=other)
            assert not refused["ok"] and refused["error"] == "not_available"
            assert bare.page_queries == []

    asyncio.run(check())
