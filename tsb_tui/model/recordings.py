"""The Recordings tab: its query, its pages and its rows (the replay design, revision 2, §1.6, P21 as revised by M2 and
L5). No Textual, no I/O.

TSB queries and the tab renders what TSB says, in TSB's order (start, then id, descending). The query's words go to TSB
as `listRecordings`' filters; a word with no field is refused before anything is sent. `target:` takes a name or an id:
a name resolves to its id from the targets the TUI has loaded, a token matching no name passes through as an id, and a
name matching several targets is refused before sending (the ruled gap).
"""

from __future__ import annotations

import datetime
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from tsb_contract_client import ApiError

from . import replay as R
from .fleet import display_id_map
from .targets import as_text

FIELDS = ("target", "owner", "type", "since", "until")
FIELD_LIST = ", ".join(f"{name}:" for name in FIELDS)
# The record's accounting state as the RECORD column says it; `unknown_suffix` is "output incomplete" (the 19:35 ruling).
RECORD_WORDS = {"complete": "complete", "unknown_suffix": "▲ output incomplete", "unsettled": "▲ unsettled",
                "outside_scope": "not a terminal", "legacy": "legacy"}
RECORD_SENTENCES = {
    "complete": "recording complete",
    "unknown_suffix": "▲ output incomplete: Output after a point in this recording is unknown: TSB could not confirm it.",
    "unsettled": "▲ unsettled: TSB quarantined part of this recording",
    "outside_scope": "not a terminal recording",
    "legacy": "a legacy recording",
}


class QueryError(ValueError):
    """A query the tab refuses before sending anything; the message is the sentence it shows."""


@dataclass(frozen=True)
class RecordingQuery:
    target: str | None = None
    owner: str | None = None
    session_type: str | None = None
    start: str | None = None  # `from`, RFC 3339 UTC
    end: str | None = None  # `to`, RFC 3339 UTC

    def filters(self) -> dict[str, Any]:
        """The keyword arguments of `Client.list_recordings` (without `limit` and `cursor`)."""
        return {"target": self.target, "owner": self.owner, "session_type": self.session_type, "start": self.start,
                "end": self.end}


def _local_moment(value: str) -> datetime.datetime:
    """A local date (local midnight at the start of that day, L5) or a local date and time, as an aware moment."""
    try:
        if len(value) == 10:
            moment = datetime.datetime.fromisoformat(f"{datetime.date.fromisoformat(value).isoformat()}T00:00:00")
        else:
            moment = datetime.datetime.fromisoformat(value)
    except ValueError:
        raise QueryError(f"'{value}': write a date, 2026-12-01, or a date and time, 2026-12-01T14:00") from None
    return moment if moment.tzinfo is not None else moment.astimezone()


def resolve_target(token: str, targets: Mapping[str, Mapping[str, Any]]) -> str:
    """M2: a target name resolves to its id from the loaded targets; a token that names none is sent as given; a name
    that several targets carry is refused before sending, naming their ids."""
    named = sorted(tid for tid, record in targets.items() if str(record.get("name") or "") == token)
    if len(named) > 1:
        raise AmbiguousTarget(token, named)
    return named[0] if named else token


class AmbiguousTarget(QueryError):
    def __init__(self, name: str, ids: list[str]) -> None:
        self.name, self.ids = name, ids
        super().__init__(f"several targets are named {name}: {' · '.join(ids)} · use target:<id>")


def parse_query(text: str, targets: Mapping[str, Mapping[str, Any]], *, me: str | None = None,
                mine: bool = False) -> RecordingQuery:
    """`target:rtr-core-01 since:2026-12-01` as the filters TSB takes. `mine` sends this login as `owner` unless the
    query names an owner itself."""
    values: dict[str, str] = {}
    for word in text.split():
        name, colon, value = word.partition(":")
        if not colon:
            raise QueryError(f"'{word}': write field:value, with one of {FIELD_LIST}")
        if name not in FIELDS:
            raise QueryError(f"'{name}:' is not a field: use one of {FIELD_LIST}")
        if not value:
            raise QueryError(f"'{name}:' needs a value")
        if name in values:
            raise QueryError(f"'{name}:' is given twice")
        values[name] = value
    target = resolve_target(values["target"], targets) if "target" in values else None
    start = R.to_wire(_local_moment(values["since"])) if "since" in values else None
    end = R.to_wire(_local_moment(values["until"])) if "until" in values else None
    owner = values.get("owner") or (me if mine else None)
    return RecordingQuery(target=target, owner=owner, session_type=values.get("type"), start=start, end=end)


def length_text(record: Mapping[str, Any]) -> str:
    """LENGTH: `29m 33s`, `2h 11m`, `41s`, from the record's start to its end."""
    try:
        seconds = int((R.parse_timestamp(str(record["end"])) - R.parse_timestamp(str(record["start"]))).total_seconds())
    except (KeyError, ValueError):
        return "?"
    seconds = max(seconds, 0)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m {secs:02d}s" if minutes else f"{secs}s"


def start_text(record: Mapping[str, Any]) -> str:
    try:
        moment = R.parse_timestamp(str(record["start"])).astimezone()
    except (KeyError, ValueError):
        return "?"
    return moment.strftime("%d %b %H:%M")


@dataclass(frozen=True)
class RecordingEntry:
    """One row, every cell already in words."""

    recording_id: str
    start: str
    length: str
    target: str
    id_label: str
    type: str
    owner: str
    ended: str
    record: str
    record_role: str
    seek: str


def entries(records: Iterable[Mapping[str, Any]], target_names: Mapping[str, str], *, min_hex: int) -> list[RecordingEntry]:
    rows = list(records)
    labels = display_id_map((str(r.get("id", "")) for r in rows), min_hex)
    out = []
    for record in rows:
        rid = str(record.get("id", ""))
        state = str(record.get("accounting_state", ""))
        # TSB's strings reach the screen as text, never as a terminal's commands (as the Targets tab, `as_text`).
        out.append(RecordingEntry(
            recording_id=rid, start=start_text(record), length=length_text(record),
            target=as_text(target_names.get(str(record.get("target_id", ""))) or record.get("target_id", "")),
            id_label=as_text(labels.get(rid, rid)), type=as_text(record.get("session_type", "")),
            owner=as_text(record.get("owner", "")),
            ended=as_text(f"{record.get('end_state', '?')} · {str(record.get('end_reason', '?')).replace('_', ' ')}"),
            record=as_text(RECORD_WORDS.get(state, state)),
            record_role="warn" if state in ("unknown_suffix", "unsettled") else "text",
            seek="·" if record.get("proven_initial_size") else "play only"))
    return out


def details_line(record: Mapping[str, Any], target_name: str, label: str) -> str:
    """The line under the table that names the selected recording in full (as the Targets tab does)."""
    try:
        start = R.parse_timestamp(str(record["start"])).astimezone()
        end = R.parse_timestamp(str(record["end"])).astimezone()
        span = f"{start.strftime('%d %b %H:%M:%S')} to {end.strftime('%H:%M:%S')}"
    except (KeyError, ValueError):
        span = "?"
    state = str(record.get("accounting_state", ""))
    seek = "seek available" if record.get("proven_initial_size") else "play only: no proven initial size"
    ended = f"{record.get('end_state', '?')} ({str(record.get('end_reason', '?')).replace('_', ' ')})"
    return as_text(" · ".join((label, target_name or str(record.get("target_id", "")),
                               f"owner {record.get('owner', '?')}", span, ended, RECORD_SENTENCES.get(state, state),
                               seek)))


@dataclass
class RecordingsList:
    """The pages loaded for one query, in TSB's order. A newer query starts afresh; a page answer for an older query
    or generation is dropped."""

    query_text: str = ""
    query: RecordingQuery = field(default_factory=RecordingQuery)
    records: list[Mapping[str, Any]] = field(default_factory=list)
    next_cursor: str | None = None
    loaded: bool = False
    loading: bool = False
    note: str = ""  # the failed load's sentence, shown in the tab's status row with `r Retry`
    retry: bool = False
    query_error: str = ""
    generation: int = 0
    last_request: tuple[RecordingQuery, str | None] | None = None

    def begin(self, query: RecordingQuery, cursor: str | None) -> int:
        self.generation += 1
        self.loading = True
        self.last_request = (query, cursor)
        return self.generation

    def apply(self, generation: int, query: RecordingQuery, cursor: str | None, page: Mapping[str, Any]) -> bool:
        if generation != self.generation:
            return False
        if cursor is None:
            self.records = []
        self.query = query
        self.records.extend(page.get("recordings") or ())
        next_cursor = page.get("next_cursor")
        self.next_cursor = str(next_cursor) if next_cursor else None
        self.loaded, self.loading, self.note, self.retry = True, False, "", False
        return True

    def failed(self, generation: int, sentence: str, *, retry: bool) -> bool:
        if generation != self.generation:
            return False
        self.loading = False
        self.note, self.retry = sentence, retry
        return True

    @property
    def count_label(self) -> str | None:
        """The tab's count: the rows loaded, with `+` while more exist (P21)."""
        if not self.loaded:
            return None
        return f"{len(self.records)}{'+' if self.next_cursor else ''}"

    def record(self, recording_id: str) -> Mapping[str, Any] | None:
        return next((r for r in self.records if str(r.get("id")) == recording_id), None)


def list_failure(exc: BaseException) -> tuple[str, bool]:
    """A failed list load's sentence, and whether `r Retry` is offered (§2 row 1.1, §3.11)."""
    if not isinstance(exc, ApiError):
        return f"TSB could not be reached ({exc})", True
    if exc.code == "invalid_request":
        return f"TSB refused this query: {exc.message}", False
    if exc.code == "recordings_index_unavailable":
        return "TSB cannot list recordings now (its index is unavailable)", True
    if exc.code is None and exc.status in (502, 503, 504):
        return "the front answered while TSB did not (TSB may be restarting); what is shown stays", True
    shown = f"{exc.code} ({exc.status})" if exc.code else f"({exc.status})"
    if 400 <= exc.status < 500:
        return f"TSB refused: {shown} · {exc.message}", False
    return f"TSB failed: {shown} · {exc.message}", True
