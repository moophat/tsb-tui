"""Servers for the "Load older" tests: the contract's in-process fixture server, shaped to answer pages the way a core does
where the released `tsbc serve` cannot (it always answers with Gap and No-Ground false, so a no-ground answer and a gap
need a controllable page handler of the TUI's own, ruling 2).

The header names are read from the contract's `outputPage` description, never typed from memory; the answers' shapes
are the C1 `output-page*` fixtures': a no-ground answer is an empty body, `TSB-Page-No-Ground` true, `TSB-Page-Gap` false,
`TSB-Page-Next-Before-Seq`, and no `TSB-Page-More`; any other answer carries `More`, `Gap` and `No-Ground`; the seq headers
come only with a body.
"""

from __future__ import annotations

import json
from pathlib import Path

from input_server import InputRecordingApp

OPENAPI = Path(__file__).resolve().parents[1] / "contract" / "openapi" / "tsb.openapi.json"
OUTPUT_PATH = "/sessions/{id}/output"


def page_headers() -> dict[str, str]:
    """The `TSB-Page-*` response header names `outputPage` describes, keyed by their short names."""
    spec = json.loads(OPENAPI.read_text(encoding="utf-8"))
    names = spec["paths"][OUTPUT_PATH]["get"]["responses"]["200"]["headers"]
    return {name.removeprefix("TSB-Page-").lower().replace("-", "_"): name for name in names}


HEADERS = page_headers()


def answer(body: bytes = b"", *, first: int | None = None, last: int | None = None, more: bool | None = False,
           gap: bool = False, no_ground: bool = False, next_before: int | None = None):
    """One 200 answer as `(status, headers, body)`: what `outputPage` and the C1 output-page fixtures say it carries."""
    headers = [("Content-Type", "application/octet-stream")]
    if body:
        assert first is not None and last is not None, "a page with a body names its first and last seq"
        headers += [(HEADERS["first_seq"], str(first)), (HEADERS["last_seq"], str(last))]
    if more is not None:
        headers.append((HEADERS["more"], "true" if more else "false"))
    headers += [(HEADERS["gap"], "true" if gap else "false"), (HEADERS["no_ground"], "true" if no_ground else "false")]
    if next_before is not None:
        headers.append((HEADERS["next_before_seq"], str(next_before)))
    return 200, headers, body


def no_ground_answer(next_before: int):
    """The empty answer that says no ground start lies within the page cap: it leaves `More` out (rule 8)."""
    return answer(more=None, no_ground=True, next_before=next_before)


class PagesApp(InputRecordingApp):
    """The fixture server that remembers each page request's `before_seq`, and answers them from `script` when it has one."""

    def __init__(self, *args, script: list | None = None, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.script = list(script) if script is not None else None
        self.page_queries: list[int | None] = []

    def _output_page(self, user, sess, query):
        before = query.get("before_seq")
        self.page_queries.append(int(before[0]) if before else None)
        if self.script is None:
            return super()._output_page(user, sess, query)
        assert self.script, "the TUI asked for a page the test did not script"
        return self.script.pop(0)


class NoScrollbackApp(PagesApp):
    """A core whose `prefix` carries no `scrollback`: a session with no ring, which a consumer never pages (rule 13)."""

    def _prefix_step(self, sess):
        frame, dump = super()._prefix_step(sess)
        frame.pop("scrollback")
        return frame, dump
