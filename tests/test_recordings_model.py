"""The Recordings tab's query, rows and pages (the replay design, revision 2, §1.6: P21 as revised by M2 and L5; U4; the
19:35 ruling's `output incomplete`)."""

from __future__ import annotations

import time

import pytest
from tsb_contract_client import ApiError

from tsb_tui.model import recordings as REC

TARGETS = {"g-12": {"id": "g-12", "name": "rtr-core-01"}, "g-31": {"id": "g-31", "name": "rtr-core-01"},
           "g-40": {"id": "g-40", "name": "sw-agg-02"}}


@pytest.fixture(autouse=True)
def saigon(monkeypatch):
    monkeypatch.setenv("TZ", "Asia/Ho_Chi_Minh")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_query_words_go_to_tsb_as_its_filters():
    query = REC.parse_query("target:sw-agg-02 owner:tu type:shell since:2026-12-01 until:2026-12-10T14:00", TARGETS)
    assert query.filters() == {"target": "g-40", "owner": "tu", "session_type": "shell",
                               "start": "2026-11-30T17:00:00Z", "end": "2026-12-10T07:00:00Z"}


def test_a_date_alone_is_local_midnight_at_the_start_of_that_day():
    # L5: Asia/Saigon is seven hours ahead of UTC, so local midnight is 17:00 UTC the day before.
    assert REC.parse_query("since:2026-12-01", {}).start == "2026-11-30T17:00:00Z"


@pytest.mark.parametrize("text, words", [
    ("rtr", "'rtr': write field:value"),
    ("host:a", "'host:' is not a field"),
    ("owner:", "'owner:' needs a value"),
    ("owner:a owner:b", "'owner:' is given twice"),
    ("since:yesterday", "write a date"),
])
def test_a_query_tsb_cannot_take_is_refused_before_sending(text, words):
    with pytest.raises(REC.QueryError) as refused:
        REC.parse_query(text, TARGETS)
    assert words in str(refused.value)


def test_a_target_name_resolves_and_an_ambiguous_one_is_refused_with_its_ids():
    # M2: a name sends its id; a token naming no target goes as given; a name two targets carry is refused (N7).
    assert REC.parse_query("target:g-40", TARGETS).target == "g-40"
    assert REC.parse_query("target:no-such", TARGETS).target == "no-such"
    with pytest.raises(REC.AmbiguousTarget) as refused:
        REC.parse_query("target:rtr-core-01", TARGETS)
    assert refused.value.ids == ["g-12", "g-31"]
    assert str(refused.value) == "several targets are named rtr-core-01: g-12 · g-31 · use target:<id>"


def test_mine_sends_this_login_as_owner_unless_the_query_names_one():
    assert REC.parse_query("", {}, me="tu", mine=True).owner == "tu"
    assert REC.parse_query("owner:linh", {}, me="tu", mine=True).owner == "linh"
    assert REC.parse_query("", {}, me="tu", mine=False).owner is None


def _record(rid, state="complete", proven=True, start="2026-12-10T07:02:07Z", end="2026-12-10T07:31:40Z"):
    return {"id": rid, "owner": "tu", "target_id": "g-40", "session_type": "shell", "start": start, "end": end,
            "end_state": "killed", "end_reason": "idle", "accounting_state": state, "proven_initial_size": proven}


def test_rows_say_the_record_in_words():
    rows = REC.entries([_record("7f3a2c11", "unknown_suffix"), _record("9e014b22", "legacy", proven=False,
                                                                       end="2026-12-10T09:13:07Z")],
                       {"g-40": "sw-agg-02"}, min_hex=6)
    first, second = rows
    assert (first.start, first.length, first.target, first.id_label) == ("10 Dec 14:02", "29m 33s", "sw-agg-02",
                                                                         "s.7f3a2c")
    assert first.record == "▲ output incomplete" and first.record_role == "warn" and first.seek == "·"
    assert second.record == "legacy" and second.seek == "play only" and second.length == "2h 11m"
    assert first.ended == "killed · idle"


def test_the_details_line_says_output_incomplete_in_the_rulings_words():
    line = REC.details_line(_record("7f3a2c11", "unknown_suffix"), "sw-agg-02", "s.7f3a2c")
    assert "▲ output incomplete: Output after a point in this recording is unknown: TSB could not confirm it." in line


def test_pages_append_in_order_and_a_stale_answer_is_dropped():
    listing = REC.RecordingsList()
    query = REC.RecordingQuery()
    first = listing.begin(query, None)
    assert listing.apply(first, query, None, {"recordings": [_record("a")], "next_cursor": "a"})
    assert listing.count_label == "1+" and listing.next_cursor == "a"
    second = listing.begin(query, "a")
    stale = first
    assert not listing.apply(stale, query, None, {"recordings": [_record("z")]})
    assert listing.apply(second, query, "a", {"recordings": [_record("b")]})
    assert [r["id"] for r in listing.records] == ["a", "b"] and listing.count_label == "2"


def test_a_failed_list_load_says_why_and_whether_r_retries():
    assert REC.list_failure(ApiError(503, "recordings_index_unavailable", "down")) == (
        "TSB cannot list recordings now (its index is unavailable)", True)
    assert REC.list_failure(ApiError(422, "invalid_request", "bad cursor")) == ("TSB refused this query: bad cursor",
                                                                              False)
    assert REC.list_failure(ApiError(502, None, "response body is not JSON"))[1] is True
    assert REC.list_failure(ApiError(418, "teapot", "short and stout")) == (
        "TSB refused: teapot (418) · short and stout", False)


EVIL = "\x1b]0;owned\x07\x9b2J"  # an OSC title, BEL and a C1 CSI: a terminal would act on any of them


def test_broker_strings_in_rows_and_the_details_line_are_shown_as_text():
    """As the Targets tab does (`as_text`): every C0 and C1 control, ESC included, becomes its picture."""
    record = {**_record("7f\x1b3a2c11"), "owner": "tu" + EVIL, "target_id": "g-40" + EVIL, "session_type": "shell" + EVIL,
              "end_state": "killed" + EVIL, "end_reason": "idle" + EVIL, "accounting_state": "new_state" + EVIL}
    (row,) = REC.entries([record], {}, min_hex=6)
    for cell in (row.target, row.id_label, row.type, row.owner, row.ended, row.record):
        assert cell.isprintable() and "␛" in cell, cell
    (named,) = REC.entries([record], {"g-40" + EVIL: "sw" + EVIL}, min_hex=6)
    assert named.target.isprintable() and named.target.startswith("sw␛")
    line = REC.details_line(record, "sw" + EVIL, "s.7f3a2c")
    assert line.isprintable() and line.count("␛") == 5  # the name, owner, end state and reason, and the record state
