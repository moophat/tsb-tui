"""The one status row (design D43, F12): who types, which session, its state, the actions you can take
now as clickable hints in their display order.

Two parts, kept apart so the layout is a pure function a test can read at any width:

* `build_pieces(inputs, width)` turns the models into a list of `Piece`s that fill exactly `width` cells.
  The session name shortens with a trailing ellipsis before hints drop by `status.hint_priority`;
  On attached-session and focused session/target list rows, Menu and keys survive ordinary hints and the name.
  Take back and Scroll remain protected on the session row. Then the words after the pill give way
  by a fixed survival order (`Item`, `_lay`): the
  session name first and, last, the state warnings; what stays is the pill, the state's key fact, the
  countdown value and `● REC`; protected keyboard hints outlast them all. A word is whole or gone, and no separator
  is left dangling. The one row never grows a second line: the stale notice is a banner over the canvas
  (`stale_banner.py`).
* `StatusRow` paints those pieces as one line and turns a click on a hint, or on the keyboard pill,
  into the action's id (D11, D12). It is its own widget, never Textual's `Footer`, so a single click
  works on every width (plan R5).

The pill says who types (D21): `‹ you type ›` filled, `‹ view only ›` outlined, `‹ nobody types ›`
muted. It gives way to `keys → …` whenever the keys go somewhere other than the session (D14): a
dialog, the Menu, the leader waiting for its letter.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from rich.cells import cell_len, set_cell_size
from rich.segment import Segment
from rich.style import Style
from textual import events
from textual.message import Message
from textual.strip import Strip
from textual.widget import Widget

from .. import glyphs
from ..model import actions as A
from ..model.attachment import AttachmentState
from ..model.countdown import countdown_parts
from ..model.targets import as_text
from ..theme import role_colours
from .mouse import mouse_on, set_tip

# Below this many columns the row is compact: the pill loses its inner spaces and a live session
# says nothing about being live (design §2.6 T2). `view.chrome` "auto" cuts by the window's cells
# (compact < 80); "full" and "compact" force one or the other.
COMPACT_BELOW = 80


def is_compact(chrome: str, width: int) -> bool:
    """Whether the chrome is compact at this window width, by the `view.chrome` knob. The phone profile sets
    it to "compact", and a window under 80 columns is compact under "auto"."""
    return chrome == "compact" or (chrome == "auto" and width < COMPACT_BELOW)
GAP = "   "  # between hints
MIN_GAP = 2  # at least this much between the left part and the hints

# The hints' left-to-right order. Menu and Fleet end the row (D5, D43); the rest follow the design's
# own examples (F12). A hint's *priority* when the width shrinks is `status.hint_priority`'s, not this.
DISPLAY_ORDER = ("answer", "take_back", "detach", "who", "size", "scroll", "end", "inspector", "keys",
                 "menu", "fleet")

NOT_SENT = "your keys were not sent"

# What a refused input says in the status row, by the contract's reason (F12, G11). A reason this
# build does not know reads as the contract says: input was refused (V5).
REFUSAL_TEXT = {
    "not_typist": "your input was refused: you do not hold the keyboard",
    "stale": "your input was refused: the screen may be wrong",
    "replaying": "◐ restoring the data path · input refused for now",
    "unreachable": "◌ unreachable · TSB cannot reach its worker · input refused · not ended",
    # The core could not write the input's seq reservation: the keys were refused, the recording kept.
    "recording_unavailable": "your keys were not sent: TSB could not record them",
}
# recording_unavailable while the data path is lost is the other cause: the recording could not be saved, so the
# core holds the session until it starts again (terminal-output-accounting §5.3: every attach then gets one
# data_path lost). Nothing is restored before that start, so the restoring note is not shown beside it.
RECORDING_HELD = ("your keys were not sent: TSB could not save the recording, so it holds this session until TSB's core "
                  "starts again")
RECORDING_HELD_SHORT = ("input refused · held until TSB's core restarts", "input refused · held", "input refused")
RESTORING = "◐ restoring the data path · input refused for now"
UNKNOWN_REFUSAL = "input was refused"


def recording_held(reason: str | None, data_path: str | None) -> bool:
    """A refusal of the recording hold: `recording_unavailable` while the data path is lost. The status row and the
    refusal toast both decide by this, so they never say two things of one refusal."""
    return reason == "recording_unavailable" and data_path == "lost"


def refusal_text(reason: str | None, data_path: str | None) -> str:
    """A refused input's whole wording, as the status row shows it: the hold's line during a recording hold, else the
    reason's line, else the contract's words for a reason this build does not know."""
    if recording_held(reason, data_path):
        return RECORDING_HELD
    return REFUSAL_TEXT.get(reason, UNKNOWN_REFUSAL)
# The same refusals, shorter, for a row too narrow for the whole text: the fact that input is refused stays.
REFUSAL_SHORT = {
    "not_typist": ("input refused",),
    "stale": ("input refused",),
    "replaying": ("◐ restoring · input refused", "◐ input refused"),
    "unreachable": ("◌ unreachable · input refused · not ended", "◌ unreachable · input refused"),
    "recording_unavailable": ("input refused",),
}

# What survives when the row is too narrow, most important first (the Menu hint is a hint and outlasts the words
# after the pill): the pill, the state's key fact, the countdown value, REC, then the other state warnings; then
# the rest, the session name the first to go. `keys not sent` outranks the who-types phrase, whose fact the pill
# already carries.
RANK_PILL, RANK_FACT = 1, 2
RANK_COUNT, RANK_REC, RANK_WARN = 3, 4, 5
RANK_KEYS, RANK_LEAD, RANK_RANGE, RANK_TOOK, RANK_LIVE, RANK_NAME = 6, 7, 8, 9, 10, 11
RANK_CORE = RANK_WARN  # the ranks up to this one are the core: they shorten before they go
LEAD_SEP = " · "


@dataclass(frozen=True)
class EndedStatus:
    """A session that is over for this client (F10): the words of the row and its hints."""

    text: str  # `✕ ended · rtr-core-01 · killed`
    recording: bool  # the session was recorded: the row says the recording is kept
    hints: tuple[Hint, ...]


@dataclass(frozen=True)
class ReattachStatus:
    """The reattach in progress (F12): which attempt is next, in how many seconds, and why."""

    attempt: int
    seconds: float
    why: str


@dataclass(frozen=True)
class Hint:
    """One entry of a dialog's own hints: `key` then `label`. `action` is an action id, `close`, or None
    for a hint that explains a key and is not clickable."""

    key: str
    label: str
    action: str | None = None


@dataclass(frozen=True)
class KeysTarget:
    """Where the keys go when it is not the session: a dialog, the Menu, the leader, the sidebar (D14). `note`
    follows the name (`keys → fleet · rtr-core-01 shows cols 1-88 of 116 ▸`)."""

    name: str
    hints: tuple[Hint, ...]
    note: str = ""
    # Words that follow the note only when the row has room for them whole beside the hints that stay: they never
    # push a hint off the row and are never cut (the replay's `rows a-b of N`, design §3.6).
    note_if_room: str = ""
    # The replay's withheld-input words when its transport row cannot hold them whole (#228, option (c)): they follow
    # `keys → <name> ·` and come before the note, never cut and never dropped; `indicator_action` is their click.
    indicator: str = ""
    indicator_action: str | None = None
    # The action of a hint shown only when it fits, and the first to leave a narrow row (the replay's `Esc Back` when
    # it is not the way on from a stop: the 12-28 ruling on #228).
    first_to_leave: str = ""
    # The replay view's own targets, its `replay` and its `pan`: either takes the row as the replay in front, so the row
    # of a session behind it that ended or is reattaching does not replace it. The live view's pan has none.
    replay: bool = False


@dataclass(frozen=True)
class StatusInputs:
    state: AttachmentState | None  # None until the first attach
    session: str  # the session's name for the operator (its target)
    range_label: str  # `cols a-b of N ▸`, or "" when the whole grid is in view
    keys_not_sent: bool
    leader: str  # the printed leader, `^\`
    leader_keys: Mapping[str, str]  # action id -> the letter after the leader
    hint_priority: Sequence[str]
    keys_indicator: bool
    target: KeysTarget | None = None
    # Seen by the status row only: an attach that is still starting.
    attaching: bool = False
    now: float = 0.0  # the client's wall clock, for the countdown (session-countdown rule 9)
    recording_bar: str | None = None  # the recording text, for a later attach (D24, G9)
    ended: EndedStatus | None = None
    reattach: ReattachStatus | None = None
    reattach_stopped: bool = False
    chrome: str = "auto"  # `view.chrome`
    glyph_set: str = glyphs.UNICODE  # `glyphs.set`
    open_sessions: int = 1  # sessions open here: Detach is offered only while one is
    login_status: str = ""
    input_notice: str = ""


@dataclass(frozen=True)
class Piece:
    text: str
    role: str
    action: str | None = None  # the action id a click on this piece runs


@dataclass(frozen=True)
class Item:
    """One whole phrase of the words after the pill. `variants` are its wordings from the fullest to the
    shortest, each complete in itself; `rank` is how long it survives a narrow row (lower stays). `sep` goes
    before it when something kept comes first. A `lead` (who types) is joined to a following lead and to the
    session name (`joins_lead`) with ` · `; whatever else follows it is set apart as usual."""

    role: str
    variants: tuple[str, ...]
    rank: int
    sep: str = "  "
    lead: bool = False
    joins_lead: bool = False
    action: str | None = None


def _width(pieces: Sequence[Piece]) -> int:
    return sum(len(p.text) for p in pieces)  # every glyph here is one cell wide


# -- the left part: the pill and what follows it --


def _kind(state: AttachmentState) -> str:
    if state.holds_keyboard:
        return "type"
    return "none" if state.holder is None else "view"


def _pill(kind: str, compact: bool) -> Item:
    word = {"type": "you type", "view": "view only", "none": "nobody types"}[kind]
    text = f"‹{word}›" if compact else f"‹ {word} ›"
    return Item(f"pill_{kind}", (text,), RANK_PILL, action="who")


def _name(client: Mapping | None) -> str:
    return "nobody" if client is None else str(client.get("user") or client.get("client_id"))


def _last_token(state: AttachmentState) -> dict | None:
    return state.token_history[-1] if state.token_history else None


def _state_notes(inputs: StatusInputs, state: AttachmentState) -> list[Item]:
    """What is wrong with the session now, each its own phrase, in the order a reader needs it: the stale
    screen, the data path, a refusal, the countdown. Empty when nothing is. Each is the state's key fact, so
    each has shorter wordings that keep it (`▲ stale`, `input refused`, `ends in 4:12`). The stale notice line
    itself is not here: it is a banner over the canvas (rule 18)."""
    notes: list[Item] = []
    stale = state.stale_state == "pending"
    if stale:
        if state.holds_keyboard:
            variants = ("▲ stale · nobody's input goes through until you choose", "▲ stale")
        else:
            who = "nobody holds the keyboard" if state.holder is None else f"{_name(state.holder)} is choosing"
            variants = (f"▲ stale · {who} · input refused", "▲ stale · input refused", "▲ stale")
        notes.append(Item("warn", variants, RANK_WARN))
    restoring = state.data_path == "lost"
    reason = state.last_input_refused if state.refusal_active else None
    if reason == "replaying":
        restoring = True
    held = recording_held(reason, state.data_path)
    if restoring and not held:
        notes.append(Item("warn", (RESTORING, *REFUSAL_SHORT["replaying"]), RANK_WARN))
    if reason is not None and reason != "replaying" and not (reason == "stale" and stale):
        short = RECORDING_HELD_SHORT if held else REFUSAL_SHORT.get(reason, ())
        notes.append(Item("warn", (refusal_text(reason, state.data_path), *short), RANK_WARN))
    if state.ending:
        parts = countdown_parts(state.ends_by, state.ends_at, inputs.now)
        if parts is not None:
            why, value, tail = parts
            variants = [f"▲ {why} · {value}{tail}" if why else f"▲ {value}{tail}"]
            if tail:
                variants.append(f"▲ {why} · {value}" if why else f"▲ {value}")
            if why:
                variants.append(f"▲ {value}")
            notes.append(Item("warn", tuple(variants), RANK_COUNT))
    return notes


def _body(inputs: StatusInputs, state: AttachmentState, kind: str, compact: bool, keys_only: bool = False) -> list[Item]:
    """The words after the pill, in F12's order: who types (when it is not you) and why, the session,
    its state and REC, how the keyboard got here, the pan range, a note on keys not sent."""
    last = _last_token(state)
    items: list[Item] = []
    lead: list[tuple[str, ...]] = []  # each phrase's wordings, the fullest first
    if kind == "view":
        if last is not None and last["reason"] == "takeover" and last["holder"] == state.holder:
            name = _name(state.holder)
            lead.append((f"{name} took the keyboard (owner)", f"{name} took it (owner)"))
        else:
            lead.append((f"{_name(state.holder)} types",))
        if state.is_owner_client:
            lead.append(("you own it: typing takes it",))
        elif not state.may_control(state.client_id):
            lead.append(("your right is read-only",))
    elif kind == "none":
        if last is not None and last["reason"] == "owner":
            who = state.owner or "the owner"
            lead.append((f"{who} put the keyboard aside", f"{who} put it aside"))
        else:
            lead.append(("nobody has the keyboard",))
    notes = _state_notes(inputs, state)
    # Who types is the key fact when nothing else is said; when a warning follows it (you own it: typing takes
    # it) the warning is; when a state's own fact is on the row, or the keys were held back (the pill already
    # says who types), who types is only the rest.
    fact = not notes and not inputs.keys_not_sent
    for n, wordings in enumerate(lead):
        rank = RANK_FACT if fact and n == len(lead) - 1 else RANK_LEAD
        items.append(Item("text", wordings, rank, lead=True))
    if keys_only:
        # Who types is the session frame's title; what the row keeps about the keys is a warning that follows it.
        items = [item for item in items if not (item.lead and (item.variants[0].endswith(" types")
                                                    or item.variants[0].startswith("nobody has the keyboard")))]
    items.append(Item("text", (inputs.session,), RANK_NAME, joins_lead=True))
    recording = state.recording or {}
    if notes:
        items.extend(notes)
    elif state.session.get("state") == "live":
        if not compact:
            items.append(Item("ok", ("● live",), RANK_LIVE))
    elif state.session.get("state"):
        items.append(Item("warn", (f"◌ {state.session['state']}",), RANK_FACT))
    if recording.get("active"):
        items.append(Item("rec", ("● REC",), RANK_REC))
    if kind == "type" and last is not None and last["reason"] == "takeover" and last["previous"]:
        # The note leaves before the pan range: the range is what tells the operator the screen is wider than their
        # window, and it stays whenever the row has room for it (a phone's 65 columns).
        items.append(Item("text", (f"you took the keyboard from {_name(last['previous'])}",), RANK_TOOK))
    if inputs.keys_not_sent:
        items.append(Item("warn", (NOT_SENT,), RANK_KEYS))
    if inputs.range_label:
        items.append(Item("muted", (inputs.range_label,), RANK_RANGE))
    return items


NO_SESSION = "no session open"


Left = list[Piece] | list[Item]  # the words before the hints: fixed pieces, or items laid out by `_lay`
INDICATOR = "indicator"  # the role of the replay's withheld-input words on the row: drawn muted, never cut
# The withheld-input words the row shows where their by-TSB form cannot be whole, at 20 columns (tsb-tui #247's
# sub-pick, ruled 12-29): whole and true, without `by TSB`.
INDICATOR_SHORT = "input withheld"


def _left(inputs: StatusInputs, compact: bool, keys_only: bool = False) -> Left:
    state = inputs.state
    if inputs.login_status:
        if inputs.target is not None and inputs.target.indicator:
            # The moved words stay protected: the login text goes before them and gives way first (`_fit`).
            return [Piece(f"{inputs.login_status} · ", "text"),
                    Piece(inputs.target.indicator, INDICATOR, inputs.target.indicator_action)]
        return [Piece(inputs.login_status, "text")]
    if inputs.target is not None and inputs.target.indicator and not inputs.keys_indicator:
        # The moved words are drawn whatever `status.keys_indicator` says (the 12-29 02:00 ruling on #243, (a)): with
        # the label off they are the row's left alone, never cut.
        return [Piece(inputs.target.indicator, INDICATOR, inputs.target.indicator_action)]
    if inputs.target is not None and inputs.keys_indicator:
        note = f" · {inputs.target.note}" if inputs.target.note else ""
        if inputs.target.indicator:
            # `keys → replay · input withheld · <note>`: the note gives way first, cut with `…`, then `keys → replay ·`
            # whole, and the indicator never (`_fit`).
            return [Piece(f"keys → {inputs.target.name} · ", "keys"),
                    Piece(inputs.target.indicator, INDICATOR, inputs.target.indicator_action),
                    *([Piece(note, "keys")] if note else [])]
        return [Piece(f"keys → {inputs.target.name}{note}", "keys")]
    if state is None:
        if not inputs.session and not inputs.attaching:
            return [] if keys_only else [Piece(NO_SESSION, "muted")]
        text = f"◐ attaching · {inputs.session}" if inputs.attaching else inputs.session
        return [Piece(text, "muted")]
    kind = _kind(state)
    if inputs.recording_bar is not None and not keys_only:
        # A later attach: the fixed recording text takes the place of the words after the pill (D24). In keys-only the
        # recording warning is the frame title's "recorded" and the row shows keys, so this branch is skipped.
        pill = _pill(kind, compact)
        return [Piece(pill.variants[0], pill.role, pill.action), Piece("  ", "text"),
                Piece(inputs.recording_bar, "rec")]
    body = _body(inputs, state, kind, compact, keys_only)
    if keys_only:
        # The session's facts live in the frame's title; the row keeps what is about the keys and the pan.
        return [item for item in body if item.rank in (RANK_FACT, RANK_COUNT, RANK_WARN, RANK_KEYS, RANK_RANGE, RANK_TOOK, RANK_LEAD)]
    return [_pill(kind, compact), *body]


def _seconds(value: float) -> str:
    """`2` for two seconds, `0.5` under one: the wait before a reattach attempt."""
    if value >= 1:
        return str(int(value + 0.999))
    return f"{max(value, 0.0):.1f}"


def _special(inputs: StatusInputs) -> tuple[Left, list[tuple[str, list[Piece]]]] | None:
    """A row that is not the session's own: it is over (F10), or being reattached (F12). None otherwise."""
    if inputs.ended is not None:
        ended = inputs.ended
        text = ended.text + (" · ● REC (the recording is kept)" if ended.recording else "")
        hints = [(f"ended{i}", [Piece(h.key, "hint_key", h.action), Piece(f" {h.label}", "hint", h.action)])
                 for i, h in enumerate(ended.hints)]
        return [Piece(text, "danger")], hints
    if inputs.reattach is not None:
        r = inputs.reattach
        left = [Item("warn", ("◐ reattaching",), RANK_PILL),
                Item("warn", (r.why,), RANK_NAME, sep=LEAD_SEP),
                Item("warn", (f"try {r.attempt} in {_seconds(r.seconds)} s",), RANK_FACT, sep=LEAD_SEP)]
        hints = [("esc", [Piece("Esc", "hint_key"), Piece(" stops", "hint")])]
        return left, hints
    if inputs.reattach_stopped:
        return ([Piece("◌ not reattaching · the session lives on", "warn")],
                [h for h in _session_hints(inputs) if h[0] == "fleet"])
    return None


# -- the right part: the hints --


def _session_hints(inputs: StatusInputs) -> list[tuple[str, list[Piece]]]:
    """The enabled actions' hints, by their name, in display order. Key first (D11)."""
    facts = A.Facts(inputs.state, open_sessions=inputs.open_sessions)
    by_name: dict[str, list[Piece]] = {}
    for action in A.ACTIONS:
        if action.scope != A.SCOPE_SESSION or action.hint is None or A.blocked(action.id, facts):
            continue
        letter = inputs.leader_keys.get(action.id)
        if action.id == "menu":
            by_name[action.id] = [Piece("F1", "hint_key", action.id),
                                  Piece(" Menu", "hint", action.id)]
        elif action.direct_key is not None:
            # A key of its own, with no leader (Detach is Ctrl+]); the leader letter is not advertised.
            by_name[action.id] = [Piece(action.direct_key, "hint_key", action.id),
                                  Piece(f" {action.hint}", "hint", action.id)]
        elif action.glyph:
            tail = f" {inputs.leader} {letter}" if letter else f" {inputs.leader}"
            by_name[action.id] = [Piece(action.glyph, "glyph", action.id),
                                  Piece(f" {action.hint}", "hint", action.id),
                                  Piece(tail, "hint_key", action.id)]
        else:
            by_name[action.id] = [Piece(f"{inputs.leader} {letter}", "hint_key", action.id),
                                  Piece(f" {action.hint}", "hint", action.id)]
    state = inputs.state
    if (state is not None and state.holds_keyboard and state.stale_state == "pending"
            and state.stale_prompt is not None):
        count = len(state.stale_prompt.get("choices", ()))
        by_name["choose"] = [Piece("1" if count == 1 else f"1-{count}", "hint_key"),
                             Piece(" choose", "hint")]
    return [(name, by_name[name]) for name in ("choose", *DISPLAY_ORDER) if name in by_name]


def _target_hints(target: KeysTarget) -> list[tuple[str, list[Piece]]]:
    return [(f"target{i}", [Piece(hint.key, "hint_key", hint.action),
                            Piece(f" {hint.label}", "hint", hint.action)])
            for i, hint in enumerate(target.hints)]


def _sep(before: Item, item: Item) -> str:
    return LEAD_SEP if before.lead and (item.lead or item.joins_lead) else item.sep


def _lay(items: Sequence[Item], avail: int | None) -> list[Piece]:
    """The items that fit `avail` cells, as pieces; `None` is no limit.

    The survival order: first the rest of the words leave, lowest rank first (the session name, then the
    state word, the keyboard note, the pan range, who types, then the keys-not-sent note); then the core (the
    pill, the key fact, the countdown value, REC, the state warnings) takes its shorter wordings; and only then
    do the warnings, then REC, then the countdown, then the key fact, go. The pill stays. A session name may end in an ellipsis; state phrases are whole or
    gone, and a separator is only ever put between two kept items, so none dangles."""
    items = list(items)
    pick = {i: 0 for i in range(len(items))}  # item index -> wording (0 the fullest); absent: gone
    if avail is not None:

        def width() -> int:
            total, before = 0, None
            for i, item in enumerate(items):
                if i in pick:
                    total += len(item.variants[pick[i]]) + (len(_sep(before, item)) if before is not None else 0)
                    before = item
            return total

        by_rank = sorted(range(len(items)), key=lambda i: (items[i].rank, i))
        core = [i for i in by_rank if items[i].rank <= RANK_CORE]
        for i in reversed([i for i in by_rank if items[i].rank > RANK_CORE]):
            if width() <= avail:
                break
            if items[i].rank == RANK_NAME and items[i].role == "text":
                name = items[i].variants[0]
                room = len(name) - (width() - avail)
                if room >= 5:
                    items[i] = replace(items[i], variants=(name[:room - 1] + "…",))
                    continue
            del pick[i]
        for i in core:
            while width() > avail and pick[i] < len(items[i].variants) - 1:
                pick[i] += 1
        for i in reversed(core):
            if width() > avail and items[i].rank != RANK_PILL:
                del pick[i]
        # Later removals can free room for a whole item that was dropped earlier.
        for i in by_rank:
            if i not in pick:
                pick[i] = 0
                if width() > avail:
                    del pick[i]
    pieces: list[Piece] = []
    before: Item | None = None
    for i, item in enumerate(items):
        if i not in pick:
            continue
        if before is not None:
            pieces.append(Piece(_sep(before, item), "text"))
        pieces.append(Piece(item.variants[pick[i]], item.role, item.action))
        before = item
    return pieces


def _fit(left: Left, hints: list[tuple[str, list[Piece]]], drop_order: list[str],
         width: int) -> tuple[list[Piece], list[tuple[str, list[Piece]]]]:
    """Shorten the session name first, then drop ordinary hints in `drop_order`; protected keyboard
    hints stay. Then give the words before them up by the survival order (`_lay`), or, for a
    row of fixed words, cut the last with an ellipsis."""
    hints = list(hints)
    items = bool(left) and isinstance(left[0], Item)

    def hints_width() -> int:
        gaps = len(GAP) * max(len(hints) - 1, 0)
        return (MIN_GAP if hints else 0) + sum(_width(p) for _, p in hints) + gaps

    original = list(left)

    def shorten_name() -> None:
        nonlocal left
        left = list(original)
        if items:
            for i, item in enumerate(left):
                if item.rank == RANK_NAME and item.role == "text":
                    excess = _width(_lay(left, None)) + hints_width() - width
                    if excess > 0:
                        name = item.variants[0]
                        room = max(5, len(name) - excess)
                        if room < len(name):
                            left[i] = replace(item, variants=(name[:room - 1] + "…",))

    def total() -> int:
        return _width(_lay(left, None) if items else left) + hints_width()

    shorten_name()
    for name in drop_order:
        if total() <= width:
            break
        hints = [h for h in hints if h[0] != name]
        shorten_name()
    if items:
        return _lay(left, width - hints_width()), hints
    left = list(left)
    kept = next((i for i, piece in enumerate(left) if piece.role == INDICATOR), None)
    if kept is not None:
        # The words after the indicator give way first, cut with `…`; then the words before it, whole; never it.
        while total() > width and len(left) > kept + 1:
            last = left[-1]
            room = len(last.text) - (total() - width)
            if room >= len(" · ") + 2:
                left[-1] = Piece(last.text[:room - 1] + "…", last.role, last.action)
                break
            left.pop()
        if total() > width and kept > 0:
            left = left[kept:]
        return left, hints
    while total() > width and left:
        last = left[-1]
        room = len(last.text) - (total() - width)
        if room >= 2:
            left[-1] = Piece(last.text[:room - 1] + "…", last.role, last.action)
            break
        if len(left) == 1:
            left = []  # not even a cut word fits beside the hints that stay: the words go, the row keeps its width
            break
        left.pop()
    return left, hints


def build_pieces(inputs: StatusInputs, width: int, *, keys_only: bool = False) -> list[Piece]:
    """The status row's content at `width` cells: exactly that wide, hints right-aligned, in the chosen glyph set
    (`glyphs.set`): each chrome glyph is replaced by its ASCII stand-in when the operator's terminal needs that.
    One glyph is one cell either way. The row is always one line."""
    compact = is_compact(inputs.chrome, width)
    # The replay view in front takes the row: the session behind it, ended or reattaching, is not what it shows, and
    # Esc there goes back, so the session's own over or reattach row would name keys the view does not take.
    replay_in_front = inputs.target is not None and (inputs.target.name == "replay" or inputs.target.replay)
    special = None if replay_in_front else _special(inputs)
    left = special[0] if special is not None else _left(inputs, compact, keys_only)
    if inputs.input_notice:
        left = [Piece(inputs.input_notice, "warn")]
        if inputs.target is not None and inputs.target.indicator:
            # The notice, then the moved words, as `keys → targets · input withheld` composes: the notice gives way
            # first, whole, and the words are never cut (`_fit`).
            left = [Piece(f"{inputs.input_notice} · ", "warn"),
                    Piece(inputs.target.indicator, INDICATOR, inputs.target.indicator_action)]
    if special is not None:
        hints = special[1]
    elif inputs.target is not None:
        hints = _target_hints(inputs.target)
    else:
        hints = _session_hints(inputs)

    def action_of(hint: tuple[str, list[Piece]]) -> str:
        return next((p.action.rsplit(":", 1)[-1] for p in hint[1] if p.action), hint[0])

    target = inputs.target
    stale = inputs.state is not None and inputs.state.stale_state == "pending"
    # Alerts shares the full view with Sessions, but has no session pick/take-back action.
    session_list = target is not None and (target.name == "sessions" or (
        target.name == "full view" and any(action_of(h) in {"pick", "take_back"} for h in hints)))
    protected_row = special is None and not inputs.input_notice and (
        (target is None and inputs.state is not None and not inputs.attaching and not stale)
        or (target is not None and target.name in ("targets", "rail")) or session_list)
    # Detach carries the key that leaves a session (Ctrl+]): it is protected at every width, and under 80 columns it
    # leaves after Scroll and `? keys`, before Take back and the Menu (below).
    protected = {"take_back", "scroll", "detach"} if target is None and special is None else set()
    # The replay view's row ends with the Menu hint, the last to go (the replay design's P4, D43). A replay has no
    # typist, so it takes no other hint of the session's. Space shows always (§6.1), and a failure's way on, `r Retry`,
    # at every width (ruling (a) of 12-24 15:45): the other hints go before them.
    replay_row = special is None and target is not None and target.name == "replay"
    if protected_row:
        protected |= {"menu", "keys", "take_back", "scroll", "detach"}
        present = {action_of(h) for h in hints}
        hints = [*hints, *(h for h in _session_hints(inputs)
                             if h[0] in {"menu", "keys", "detach"} and h[0] not in present)]
    else:
        hints = [h for h in hints if action_of(h) not in {"menu", "keys"}]
        if replay_row:
            protected = {"menu", "replay_play", "replay_retry"}
            hints = [*hints, *(h for h in _session_hints(inputs) if h[0] == "menu")]
    ordinary = [name for name, parts in hints if action_of((name, parts)) not in protected
                and not (not protected_row and (special is not None or target is not None)
                         and parts[0].text == "Esc")]
    if special is not None or target is not None:
        # Hints drop from the right on the replay row too (the replay design's P4).
        drop_order = list(reversed(ordinary)) if protected_row or replay_row else ordinary
        if target is not None and target.first_to_leave:
            first = [name for name, parts in hints if action_of((name, parts)) == target.first_to_leave]
            drop_order = first + [name for name in drop_order if name not in first]
    else:
        rank = {name: i for i, name in enumerate(inputs.hint_priority)}
        drop_order = sorted(ordinary, key=lambda n: rank.get(n, len(rank)), reverse=True)
    # Where the by-TSB words cannot be whole, the row shows `input withheld` (tsb-tui #247's sub-pick).
    left = [replace(p, text=INDICATOR_SHORT) if p.role == INDICATOR and len(p.text) > width
            and p.text.startswith(INDICATOR_SHORT) else p for p in left]
    # Below even that form's width (14 cells) the words are cut at their right edge to the row, and nothing else is
    # drawn: the row is never wider than its width (tsb-tui #251, on #227's known limit, under the 80x24 minimum). This
    # comes before any hint is fitted, since a hint no rule drops (an Esc on a row an input notice unprotects) would
    # otherwise stay beside the cut words; the notice before the words goes too.
    cut = next((p for p in left if p.role == INDICATOR and len(p.text) > width), None)
    if cut is not None:
        left, hints, drop_order, protected = [replace(cut, text=cut.text[:width])], [], [], set()
    original_left = left
    left, hints = _fit(original_left, hints, drop_order, width)
    if protected and width < 80:
        # Only after ordinary hints and facts have yielded may protected hints leave: Scroll, `? keys`, Detach, Take
        # back, and the Menu last. On the replay row that happens only below the phone's 65 columns: Space, then Esc
        # Back, then `r Retry`, and the Menu last.
        for action in ("scroll", "keys", "detach", "take_back", "replay_play", "replay_close", "replay_retry", "menu"):
            used = _width(left) + sum(_width(p) for _, p in hints) + len(GAP) * max(len(hints) - 1, 0)
            if used + (MIN_GAP if hints and left else 0) <= width:
                break
            # The Menu is the last to go, and on every row it stays only with MIN_GAP between it and the words before it
            # (tsb-tui #247, #248): where those words never go (the keyboard pill, the replay's moved withheld-input
            # words), the hint gives way when the words, the gap and the hint do not all fit. A row whose words give
            # way keeps the hint alone, since the gap is owed only to words.
            hints = [h for h in hints if action_of(h) != action]
            left, hints = _fit(original_left, hints, [], width)
    if (target is not None and target.note_if_room and left and left == _left(inputs, compact, keys_only)
            and (inputs.keys_indicator or not target.indicator)):
        more = Piece(f" · {target.note_if_room}", left[-1].role)
        used = _width(left) + sum(_width(p) for _, p in hints) + len(GAP) * max(len(hints) - 1, 0)
        if used + len(more.text) + (MIN_GAP if hints else 0) <= width:
            left = [*left, more]
    pieces = list(left)
    used = _width(left) + sum(_width(p) for _, p in hints) + len(GAP) * max(len(hints) - 1, 0)
    pieces.append(Piece(" " * max(width - used, 0), "text"))
    for i, (_, parts) in enumerate(hints):
        if i:
            pieces.append(Piece(GAP, "text"))
        pieces.extend(parts)
    if inputs.glyph_set != glyphs.UNICODE:
        pieces = [replace(piece, text=glyphs.render(piece.text, inputs.glyph_set)) for piece in pieces]
    return _cut_at_the_right_edge(pieces, width)


def _cut_at_the_right_edge(pieces: list[Piece], width: int) -> list[Piece]:
    """The last rule of every status row (tsb-tui #251, on #227's known limit, under the 80x24 minimum): below 80
    columns, a row still wider than its width after fitting, whatever survived (at width 1 a pill, or an Esc hint no
    rule drops), is cut at its right edge to the width. At 80 columns and more a row is what fitting made it, so the
    ruled order in which protected hints leave holds there. Fitting is unchanged: a row that fits is returned as is."""
    if width >= 80 or sum(cell_len(p.text) for p in pieces) <= width:
        return pieces
    out: list[Piece] = []
    used = 0
    for piece in pieces:
        cells = cell_len(piece.text)
        if used + cells > width:
            if width > used:
                out.append(replace(piece, text=set_cell_size(piece.text, width - used)))
            break
        out.append(piece)
        used += cells
    return out


def frame_title(inputs: StatusInputs, number: int, width: int) -> str:
    """The front session's facts, shortened in dispatch Amendment 1's exact order."""
    state = inputs.state
    if state is None:
        return "No session open" if not inputs.attaching else f"{number} · attaching"
    target = as_text(inputs.session)
    status = as_text(state.session.get("state") or "live")
    owner = "yours" if state.owner == state.user else f"owner {as_text(state.owner)}"
    typist = None if state.holder is None else as_text(state.holder.get("user") or state.holder.get("client_id"))
    recorded = bool((state.recording or {}).get("active"))

    def text() -> str:
        who = "you type" if state.holds_keyboard else ("nobody types" if typist is None else f"{typist} types")
        return " · ".join(part for part in (str(number), target, status, owner, who,
                                              "recorded" if recorded else "") if part)

    if cell_len(text()) <= width:
        return text()
    owner = ""
    if cell_len(text()) <= width:
        return text()
    original = target
    for length in range(cell_len(original) - 1, 7, -1):
        target = set_cell_size(original, length - 1).rstrip() + "…"
        if cell_len(text()) <= width:
            return text()
    recorded = False
    if cell_len(text()) <= width:
        return text()
    if typist is not None and not state.holds_keyboard:
        original = typist
        for length in range(cell_len(original) - 1, 5, -1):
            typist = set_cell_size(original, length - 1).rstrip() + "…"
            if cell_len(text()) <= width:
                return text()
    return text()


# -- the widget --


class StatusRow(Widget):
    """One line. Content comes from `set_inputs`; a click on a hint or the pill posts `Activated`."""

    DEFAULT_CSS = """
    StatusRow {
        height: 1;
        width: 1fr;
    }
    """
    can_focus = False

    class Activated(Message):
        """A click on a piece that runs an action (a hint, or the keyboard pill)."""

        def __init__(self, action: str) -> None:
            super().__init__()
            self.action = action

    def __init__(self, config: Mapping, *, keys_only: bool = False) -> None:
        super().__init__()
        self.keys_only = keys_only
        self._build_styles(role_colours(config))
        self._inputs: StatusInputs | None = None
        self._line: list[Piece] = []

    def _build_styles(self, roles: dict[str, str]) -> None:
        """The status row's style table from the role colours (TT14): every colour is a role, so a theme
        switch that rebuilds this table recolours every piece without moving any role."""
        base = Style(color=roles["text"], bgcolor=roles["surface"])
        accent = roles["accent"]
        self._styles: dict[str, Style] = {
            "text": base,
            "muted": base + Style(color=roles["text_muted"]),
            INDICATOR: base + Style(color=roles["text_muted"]),
            "hint_key": base + Style(color=roles["text_muted"], bold=True),
            "hint": base,
            "glyph": base + Style(color=accent),
            "keys": base + Style(bold=True),
            "ok": base + Style(color=roles["ok"]),
            "warn": base + Style(color=roles["warn"]),
            "danger": base + Style(color=roles["danger"]),
            "rec": base + Style(color=roles["rec"]),
            "pill_type": Style(color=roles["on_accent"], bgcolor=accent, bold=True),
            "pill_view": base + Style(color=roles["steel"], bold=True),
            "pill_none": base + Style(color=roles["text_muted"]),
        }

    def apply_theme(self, config: Mapping) -> None:
        """A run-time look switch (B4): rebuild the table from the resolved roles and repaint."""
        self._build_styles(role_colours(config))
        self.refresh()

    # -- content --

    def set_inputs(self, inputs: StatusInputs) -> None:
        self._inputs = inputs
        self._layout()

    def _layout(self) -> None:
        width = self.size.width
        if self._inputs is None or width <= 0:
            return
        line = build_pieces(self._inputs, width, keys_only=self.keys_only)
        if line != self._line:
            self._line = line
            self.refresh()

    def on_resize(self, event: events.Resize) -> None:
        self._layout()

    @property
    def _pieces(self) -> list[Piece]:
        return self._line

    @property
    def text(self) -> str:
        """The row as the operator reads it."""
        return "".join(piece.text for piece in self._line)

    def hit_x(self, action: str, after: int = 0) -> int | None:
        """The column of the first cell, at or after column `after`, of the first piece that runs
        `action`, for a test that clicks (the keyboard pill and the Who's here hint run the same action)."""
        x = 0
        for piece in self._pieces:
            if piece.action == action and x >= after:
                return x
            x += len(piece.text)
        return None

    def actions(self) -> list[str]:
        """The action ids a click can reach on this row, left to right, once each."""
        seen: list[str] = []
        for piece in self._pieces:
            if piece.action is not None and piece.action not in seen:
                seen.append(piece.action)
        return seen

    # -- painting and clicking --

    def render_line(self, y: int) -> Strip:
        if y >= 1:
            return Strip.blank(self.size.width)
        segments = [Segment(piece.text, self._styles[piece.role]) for piece in self._line if piece.text]
        return Strip(segments).adjust_cell_length(self.size.width, self._styles["text"])

    def on_mouse_move(self, event: events.MouseMove) -> None:
        """A hint's tooltip says what the action is in full, whatever its shortened label (D13)."""
        tip = None
        x = 0
        for piece in self._line:
            if x <= event.x < x + len(piece.text):
                action = A.BY_ID.get(piece.action) if piece.action else None
                if action is not None:
                    tip = f"{action.label} · {action.description}"
                break
            x += len(piece.text)
        set_tip(self, tip, self._inputs.glyph_set if self._inputs is not None else glyphs.UNICODE)

    def on_click(self, event: events.Click) -> None:
        if not mouse_on(self):
            return
        x = 0
        for piece in self._line:
            if x <= event.x < x + len(piece.text):
                if piece.action is not None:
                    event.stop()
                    self.post_message(self.Activated(piece.action))
                return
            x += len(piece.text)
