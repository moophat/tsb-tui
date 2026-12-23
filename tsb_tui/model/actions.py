"""Every action once: its label, description, key and when it is available (design §2.4, §3.3).

The status row's hints, the Menu, the dialogs' buttons and (phase 9) `tsb-tui drive` all read this one
table, so a key never exists without a visible way in (D40) and drive never has an action a person
does not. A later phase adds its actions here and nowhere else.

An action has three ways in (design §2.4): a click on its hint or its Menu entry, and its key after the
leader. `scope` says where the key is read: `session` actions are reached from the terminal, with the
leader first; `who` and `size` actions are the buttons of their dialog, with a plain key while that
dialog has the keyboard (D14). Two actions may share a letter only when their scopes differ.

What an action needs is decided here, from the models, and never by the widget that shows it: `blocked`
returns the reason an action is not available now, or None when it is, so the Menu, the status row and
the dialogs agree and each can say *why* a button is grey.

Nothing here imports Textual (design §3.3).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from .attachment import AttachmentState

SCOPE_SESSION = "session"
SCOPE_WHO = "who"
SCOPE_SIZE = "size"
SCOPE_THEME = "theme"
SCOPE_REPLAY = "replay"
SCOPES = (SCOPE_SESSION, SCOPE_WHO, SCOPE_SIZE, SCOPE_THEME, SCOPE_REPLAY)

GROUP_SESSION = "This session"
GROUP_FLEET = "Targets and sessions"
GROUP_VIEW = "View"
GROUP_SETTINGS = "Settings and help"
# The replay view's actions head the Menu while the view is in front (the replay design, §6.2), and only then.
GROUP_RECORDING = "This recording"
# The Menu's groups, in the order the design lists them (§2.4).
GROUPS = (GROUP_RECORDING, GROUP_SESSION, GROUP_FLEET, GROUP_VIEW, GROUP_SETTINGS)

# Detach runs on this key from the canvas and from the lists, without the leader (the Menu keeps a Detach item).
DETACH_KEY = "ctrl+right_square_bracket"
DETACH_LABEL = "Ctrl+]"
# Textual's names of the keys after the leader that are not a printable character: the table writes them as the arrow.
LEADER_ARROWS: dict[str, str] = {"right": "→", "left": "←"}
# Unadvertised letters after the leader, kept so a hand that learned them still lands: `c` was New session's letter.
LEADER_ALIASES: dict[str, str] = {"c": "new_session"}

# How the leader key is printed in the status row (`≡ Menu ^\`), by the Textual key name the
# `keys.leader` knob holds. The design's own reasons (§2.4) rule out every Ctrl-letter: they are
# readline's, a router's or the session's. These four are the control keys that are none of those.
LEADER_LABELS: dict[str, str] = {
    "ctrl+backslash": "Ctrl+\\",
    "ctrl+right_square_bracket": "^]",
    "ctrl+circumflex_accent": "^^",
    "ctrl+underscore": "^_",
}


def leader_label(name: str) -> str:
    """The printed form of the leader key, e.g. `^\\` for `ctrl+backslash`."""
    return LEADER_LABELS[name]


@dataclass(frozen=True)
class Facts:
    """What an action's availability reads: the attachment's state (None before the first attach), inside a
    dialog the client the operator selected, and how many sessions are open here (the rail's chips)."""

    state: AttachmentState | None
    selected: str | None = None
    open_sessions: int = 1
    under_drive: bool = False
    alternate_screen: bool = False  # the session in front is on its alternate screen (no scrollback there)
    permissions: frozenset[str] = frozenset()
    target_type: str | None = None  # the type of the session in front's target, as the inventory knows it
    replay: ReplayFacts | None = None  # the replay view in front, or None


@dataclass(frozen=True)
class ReplayFacts:
    """What the replay view's actions read (the replay design, §6.1, §6.2)."""

    playing: bool = False
    at_end: bool = False
    permanent: str | None = None  # why nothing more may be sent (H3), or None
    seek_refused: bool = False  # TSB answered 409: jumps rebuild from frames
    retry: bool = False  # a failure `r` can send again
    panned: bool = False  # the grid is larger than the canvas
    input_on: bool = False
    at_start: bool = True  # the next frame not yet applied is frame 0


Blocked = Callable[[Facts], "str | None"]
# Either right lets a login write targets: shared ones (`target.edit`) or its own (`target.private`).
TARGET_WRITE_RIGHTS = ("target.edit", "target.private")


@dataclass(frozen=True)
class Action:
    id: str
    label: str  # the Menu's name for it; an ellipsis marks one that opens a dialog
    description: str  # one line, shown beside the label in the Menu
    key: str | None  # the letter after the leader (scope `session`) or the dialog's own key; None: the leader alone
    group: str
    scope: str
    hint: str | None  # the status row's word for it; None: no hint of its own
    blocked: Blocked
    glyph: str = ""  # the mark that leads its hint (`≡ Menu ^\`), when it has one
    in_menu: bool = True
    # The right the action needs; a tuple: any one of them.
    permission: str | tuple[str, ...] | None = None
    # Older names the Menu's search still finds the action by (the Menu's label moved: Credentials is Vault now).
    aliases: tuple[str, ...] = ()
    # The key that runs it without the leader, when it has one (Detach is Ctrl+]); the leader letter still works but
    # is not advertised.
    direct_key: str | None = None


def _attached(facts: Facts) -> str | None:
    state = facts.state
    if state is None or state.client_id is None or state.closed:
        return "not attached to a session"
    return None


def _always(facts: Facts) -> str | None:
    return None


def _reuse_blocked(facts: Facts) -> str | None:
    """"New session on this connection" reuses a supplied-login connection; a telnet connection carries
    one session (session model §5), so there is nothing to reuse."""
    if (why := _attached(facts)) is not None:
        return why
    if facts.target_type == "telnet":
        return "a telnet connection carries one session; there is nothing to reuse"
    return None


def _theme_blocked(facts: Facts) -> str | None:
    # TT19: drive sets the theme with --set, so its Theme action is listed and blocked with that reason.
    return ("drive sets the theme with --set theme.name=… --set theme.term.scheme=…"
            if facts.under_drive else None)


def _scroll_blocked(facts: Facts) -> str | None:
    """Scroll back needs a session and its scrollback. The engine keeps none for the alternate screen: the viewport
    stays on the active area while a full-screen program runs."""
    if (why := _attached(facts)) is not None:
        return why
    if facts.alternate_screen:
        return "the session is on its alternate screen (a full-screen program); its own keys scroll it"
    return None


def _any_open(facts: Facts) -> str | None:
    return None if facts.open_sessions >= 1 else "no session is open here"


def _another_open(facts: Facts) -> str | None:
    return None if facts.open_sessions >= 2 else "no other session is open here"


def _holder_name(state: AttachmentState) -> str | None:
    return None if state.holder is None else state.holder.get("user")


def _in_flight(state: AttachmentState) -> str | None:
    # Two hand-offs in one round trip would leave `handoff_in_flight` cleared by the first answer.
    return "a hand-off is in flight" if state.handoff_in_flight else None


def _client(state: AttachmentState, client_id: str | None) -> dict | None:
    for client in state.clients:
        if client.get("client_id") == client_id:
            return client
    return None


def _end_blocked(facts: Facts) -> str | None:
    """End session… acts on the session in front. Whether this login may end it is the core's to say (the owner
    or an admin holding `session.terminate`: session-end-by-tsb step 1), so only a session that is not there, or
    already over, is refused here."""
    return _attached(facts)


def _take_blocked(facts: Facts) -> str | None:
    if (why := _attached(facts)) is not None:
        return why
    state = facts.state
    assert state is not None
    if not state.is_owner_client:
        return "only the owner's clients can take the keyboard"
    if state.holds_keyboard:
        return "this client already holds the keyboard"
    return _in_flight(state)


def _hand_blocked(facts: Facts) -> str | None:
    if (why := _attached(facts)) is not None:
        return why
    state = facts.state
    assert state is not None
    if not state.may_type:
        return "only the keyboard holder or the owner can hand it over"
    if (why := _in_flight(state)) is not None:
        return why
    if facts.selected is None:
        return "select a client first"
    if facts.selected == state.client_id:
        return "that is this client: use Take it"
    chosen = _client(state, facts.selected)
    if chosen is None:
        return "that client is no longer attached"
    if facts.selected == state.holder_client_id:
        # `to` the client that already holds it is a case the contract leaves open (typing-ownership
        # open item 11), so nothing is sent for it.
        return f"{chosen.get('user')} already holds the keyboard"
    return None


def _aside_blocked(facts: Facts) -> str | None:
    if (why := _attached(facts)) is not None:
        return why
    state = facts.state
    assert state is not None
    if not state.is_owner_client:
        return "only the owner can put the keyboard aside"
    if state.holder is None:
        return "nobody holds the keyboard"
    return _in_flight(state)


def _remove_blocked(facts: Facts) -> str | None:
    if (why := _attached(facts)) is not None:
        return why
    state = facts.state
    assert state is not None
    if not state.is_owner_client:
        return "only the owner can remove a client"
    if facts.selected is None or _client(state, facts.selected) is None:
        return "select a client first"
    return None


def _answer_blocked(facts: Facts) -> str | None:
    if (why := _attached(facts)) is not None:
        return why
    state = facts.state
    assert state is not None
    return None if state.quiet_prompt is not None else "no question is waiting"


def _take_back_blocked(facts: Facts) -> str | None:
    return _take_blocked(facts)


def _replay_jump(facts: Facts) -> str | None:
    replay = facts.replay
    if replay is None:
        return "no recording is open"
    return replay.permanent


def _replay_step_back(facts: Facts) -> str | None:
    if (why := _replay_jump(facts)) is not None:
        return why
    return "at the first frame" if facts.replay.at_start else None


def _replay_step_forward(facts: Facts) -> str | None:
    if (why := _replay_jump(facts)) is not None:
        return why
    if facts.replay.playing:
        return "pause first"
    return "at the end" if facts.replay.at_end else None


def _replay_percent(facts: Facts) -> str | None:
    if (why := _replay_jump(facts)) is not None:
        return why
    return "press 0 to 9 in the view: 0 is the start, 9 is 90 %"


def _replay_play(facts: Facts) -> str | None:
    if facts.replay is None:
        return "no recording is open"
    return facts.replay.permanent


def _replay_retry(facts: Facts) -> str | None:
    if facts.replay is None:
        return "no recording is open"
    return None if facts.replay.retry else "nothing to retry"


def _replay_pan(facts: Facts) -> str | None:
    if facts.replay is None:
        return "no recording is open"
    return None if facts.replay.panned else "the whole recording is in view"


def _replay_open(facts: Facts) -> str | None:
    return None if facts.replay is not None else "no recording is open"


def _ask_size_blocked(facts: Facts) -> str | None:
    if (why := _attached(facts)) is not None:
        return why
    state = facts.state
    assert state is not None
    if not state.holds_keyboard:
        who = _holder_name(state)
        return f"only the typist can ask; {who} types now" if who else "only the typist can ask; nobody types now"
    if state.size_final:
        return "the target clamped the last request; ask again after the window changes"
    return None


# The actions, in the order the Menu lists them within a group. A later phase appends here. The letters in
# force after the leader: New session `n` (`c` stays, unadvertised), Next `→`, Previous `←`.
ACTIONS: tuple[Action, ...] = (
    Action("menu", "Menu", "every action, searchable", None, GROUP_SESSION, SCOPE_SESSION, "Menu",
           _always, glyph="≡", in_menu=False),
    Action("who", "Who's here…", "who types; hand off, take, put aside", "w", GROUP_SESSION,
           SCOPE_SESSION, "Who's here", _attached),
    Action("size", "Size…", "the target's size · ask for my size · auto size", "r", GROUP_SESSION,
           SCOPE_SESSION, "Size", _attached),
    Action("auto_size", "Auto size on or off", "ask for my window's size when it changes, while I type",
           "R", GROUP_SESSION, SCOPE_SESSION, None, _always),
    Action("detach", "Detach", "leave it running", "d", GROUP_SESSION, SCOPE_SESSION, "detach", _any_open,
           direct_key=DETACH_LABEL),
    Action("end", "End session…", "ends it for everyone; asks first", "x", GROUP_SESSION, SCOPE_SESSION,
           "End…", _end_blocked),
    Action("fleet", "Targets and sessions", "open or close the panel beside the terminal", "f", GROUP_FLEET,
           SCOPE_SESSION, "Targets", _always, glyph="▦", aliases=("Fleet", "Fleet sidebar")),
    Action("answer", "Answer the question…", "the session asked whether to kill it: keep it or kill it",
           "y", GROUP_SESSION, SCOPE_SESSION, "Answer: kill the session?", _answer_blocked),
    Action("full_view", "Full view", "every session you own or may join, full screen", "F",
           GROUP_FLEET, SCOPE_SESSION, None, _always, aliases=("Fleet", "Full fleet view")),
    Action("take_back", "Take back…", "the keyboard, in a session of yours someone else types in", "t",
           GROUP_FLEET, SCOPE_SESSION, "Take back", _take_back_blocked),
    Action("new_session", "New session…", "on a target you can open", "n", GROUP_FLEET, SCOPE_SESSION,
           None, _always),
    Action("new_on_connection", "New session on this connection", "reuse this session's authentication", None,
           GROUP_SESSION, SCOPE_SESSION, None, _reuse_blocked),
    Action("switch", "Switch to…", "pick a session from the side panel, or its number after the leader", "s",
           GROUP_FLEET, SCOPE_SESSION, None, _always),
    Action("next", "Next open session", "the next session open here", "→", GROUP_FLEET, SCOPE_SESSION, None,
           _another_open),
    Action("prev", "Previous open session", "the previous session open here", "←", GROUP_FLEET,
           SCOPE_SESSION, None, _another_open),
    Action("target_import", "Import targets…", "from a Tabby, SecureCRT, MobaXterm or YAML export: preview, then write",
           "I", GROUP_FLEET, SCOPE_SESSION, None, _always, permission=TARGET_WRITE_RIGHTS),
    Action("recordings", "Recordings…", "finalized recordings you may watch: list and replay", "p", GROUP_FLEET,
           SCOPE_SESSION, None, _always),
    Action("target_import_resume", "Resume import…", "finish an import by its ID", None, GROUP_FLEET,
           SCOPE_SESSION, None, _always, permission=TARGET_WRITE_RIGHTS),
    Action("event_log", "Event log", "what this session's frames told this client, newest last", "h",
           GROUP_VIEW, SCOPE_SESSION, None, _attached),
    Action("scroll", "Scroll back", "older output this client holds; Esc returns to live", "[", GROUP_VIEW,
           SCOPE_SESSION, "Scroll", _scroll_blocked),
    Action("pan", "Pan", "move the window over a bigger grid with the arrow keys", "v", GROUP_VIEW,
           SCOPE_SESSION, None, _attached),
    Action("theme", "Theme…", "chrome and terminal colours, previewed as you move", "T", GROUP_VIEW,
           SCOPE_SESSION, None, _theme_blocked),
    Action("settings", "Settings…", "the knobs in force and where each came from", None, GROUP_SETTINGS,
           SCOPE_SESSION, None, _always),
    Action("keys", "All keys", "every action's key", "?", GROUP_SETTINGS, SCOPE_SESSION, "keys", _always),
    Action("about", "About", "the TUI, the contract client and the engine", None, GROUP_SETTINGS,
           SCOPE_SESSION, None, _always),
    Action("credentials", "Vault…", "your saved logins: list, map to targets, delete", "C", GROUP_SETTINGS,
           SCOPE_SESSION, None, _always, aliases=("Credentials", "Credentials…")),
    Action("devices", "Devices…", "your trusted devices: list and revoke", "V", GROUP_SETTINGS, SCOPE_SESSION, None,
           _always),
    Action("lock_now", "Lock now", "lock your vault everywhere and this screen", "L", GROUP_SETTINGS, SCOPE_SESSION,
           None, _always),
    Action("accounts", "Accounts…", "list, create, disable, enable and set passwords", None, GROUP_SETTINGS,
           SCOPE_SESSION, None, _always, permission="account.admin"),
    Action("password_change", "Change my password…", "prove your current password and set a new one", None,
           GROUP_SETTINGS, SCOPE_SESSION, None, _always),
    Action("sign_out", "Sign out", "detach everything here and sign out; every session keeps running", None,
           GROUP_SETTINGS, SCOPE_SESSION, None, _always),
    Action("quit", "Quit", "leave the TUI; every session keeps running", ":q", GROUP_SETTINGS,
           SCOPE_SESSION, None, _always),
    # Who's here's buttons (F5).
    Action("take", "Take it", "the owner takes the keyboard", "t", GROUP_SESSION, SCOPE_WHO, "Take it",
           _take_blocked, in_menu=False),
    Action("hand", "Hand to selected", "the selected client gets the keyboard", "h", GROUP_SESSION,
           SCOPE_WHO, "Hand to selected", _hand_blocked, in_menu=False),
    Action("aside", "Put it aside", "nobody types until the owner hands it out", "e", GROUP_SESSION,
           SCOPE_WHO, "Put it aside", _aside_blocked, in_menu=False),
    Action("remove", "Remove selected…", "disconnect that client; the session lives on", "x",
           GROUP_SESSION, SCOPE_WHO, "Remove…", _remove_blocked, in_menu=False),
    # The picker's buttons (B5), keyed by the picker's own bindings; the key is the printed form.
    Action("theme_use", "Use", "keep the look previewed for this run", "⏎", GROUP_SESSION, SCOPE_THEME,
           "Use", _always, in_menu=False),
    Action("theme_save", "Save", "write this look to the per-login state file", "s", GROUP_SESSION, SCOPE_THEME,
           "Save", _always, in_menu=False),
    Action("theme_cancel", "Cancel", "put back what was in use", "Esc", GROUP_SESSION, SCOPE_THEME,
           "put back", _always, in_menu=False),
    # The replay view's keys (the replay design, §6.1): plain keys while the view has them, nothing sent to any session.
    # `key` is the Textual key name the view reads; `direct_key` is how the Menu prints it.
    Action("replay_play", "Play / Pause", "play or pause; at the end, play it again from the start", "space",
           GROUP_RECORDING, SCOPE_REPLAY, "Pause", _replay_play, direct_key="Space", in_menu=False),
    Action("replay_slower", "Slower", "the next slower speed, down to ×¼", "<", GROUP_RECORDING, SCOPE_REPLAY,
           "Speed", _replay_open, direct_key="<", in_menu=False),
    Action("replay_faster", "Faster", "the next faster speed, up to ×16", ">", GROUP_RECORDING, SCOPE_REPLAY,
           "Speed", _replay_open, direct_key=">", in_menu=False),
    Action("replay_back", "Back 5 s", "TSB rebuilds the screen 5 seconds earlier", "left", GROUP_RECORDING,
           SCOPE_REPLAY, "5 s", _replay_jump, direct_key="←", in_menu=False),
    Action("replay_forward", "Forward 5 s", "TSB rebuilds the screen 5 seconds later", "right", GROUP_RECORDING,
           SCOPE_REPLAY, "5 s", _replay_jump, direct_key="→", in_menu=False),
    Action("replay_back_tenth", "Back a tenth", "a tenth of the recording's length earlier", "shift+left",
           GROUP_RECORDING, SCOPE_REPLAY, "a tenth", _replay_jump, direct_key="Shift+← PgUp", in_menu=False),
    Action("replay_forward_tenth", "Forward a tenth", "a tenth of the recording's length later", "shift+right",
           GROUP_RECORDING, SCOPE_REPLAY, "a tenth", _replay_jump, direct_key="Shift+→ PgDn", in_menu=False),
    Action("replay_percent", "Jump to 0–90 %", "0 to 9: the start, 10 % … 90 % of the recording", "0",
           GROUP_RECORDING, SCOPE_REPLAY, None, _replay_percent, direct_key="0-9", in_menu=False),
    Action("replay_step_back", "Step back", "the screen before the last output frame", ",", GROUP_RECORDING,
           SCOPE_REPLAY, None, _replay_step_back, direct_key=",", in_menu=False),
    Action("replay_step_forward", "Step forward", "the next output frame, while paused", ".", GROUP_RECORDING,
           SCOPE_REPLAY, None, _replay_step_forward, direct_key=".", in_menu=False),
    Action("replay_goto", "Go to…", "a time or a frame of this recording", "g", GROUP_RECORDING, SCOPE_REPLAY,
           "Go to…", _replay_jump, direct_key="g", in_menu=False),
    Action("replay_input", "Show typed input…", "what was typed and the login answers; each read is audited", "i",
           GROUP_RECORDING, SCOPE_REPLAY, "Input", _replay_open, permission="recording.input", direct_key="i", in_menu=False),
    Action("replay_pan", "Pan", "move the window over a recording bigger than the view", "v", GROUP_RECORDING,
           SCOPE_REPLAY, None, _replay_pan, direct_key="v", in_menu=False),
    Action("replay_retry", "Retry", "send again what TSB did not answer", "r", GROUP_RECORDING, SCOPE_REPLAY,
           "Retry", _replay_retry, direct_key="r", in_menu=False),
    Action("replay_close", "Back", "leave the replay, back where it was opened", "escape", GROUP_RECORDING,
           SCOPE_REPLAY, "Back", _replay_open, direct_key="Esc", in_menu=False),
    # Size's button (F11); its auto toggle is the session action `auto_size`.
    Action("ask_size", "Ask for my size", "asks the target to take my window's size; it may answer "
           "differently", "r", GROUP_SESSION, SCOPE_SIZE, "Ask", _ask_size_blocked, in_menu=False),
)

BY_ID: dict[str, Action] = {action.id: action for action in ACTIONS}
assert len(BY_ID) == len(ACTIONS), "two actions share an id"


def leader_actions() -> tuple[Action, ...]:
    """The actions whose key is read after the leader."""
    return tuple(a for a in ACTIONS if a.scope == SCOPE_SESSION and a.key is not None)


# The ids `keys.leader_map` may rebind (config.py registers one knob each).
LEADER_MAP_IDS: tuple[str, ...] = tuple(a.id for a in leader_actions())


class KeymapError(ValueError):
    """A `keys.leader_map` override that cannot be used. The message names the key."""


def leader_keys(overrides: Mapping[str, str] | None = None) -> dict[str, str]:
    """The letter after the leader for each action id, the table's own unless `keys.leader_map`
    rebinds it. Raises `KeymapError` for an unknown action, a value that is not one printable
    character, or two actions left on one letter."""
    keys = {a.id: a.key for a in leader_actions() if a.key is not None}
    for action_id, letter in (overrides or {}).items():
        if action_id not in keys:
            raise KeymapError(f"keys.leader_map.{action_id}: no action of that name takes a key after the leader")
        if len(letter) != 1 or not letter.isprintable() or letter.isspace():
            raise KeymapError(
                f"keys.leader_map.{action_id}: expected one printable character, got {letter!r}")
        if letter == "/":
            raise KeymapError(f"keys.leader_map.{action_id}: '/' is reserved for Menu search")
        keys[action_id] = letter
    seen: dict[str, str] = {}
    for action_id, letter in keys.items():
        if letter in seen:
            raise KeymapError(
                f"keys.leader_map: {seen[letter]!r} and {action_id!r} are both on {letter!r} after the leader")
        seen[letter] = action_id
    return keys


def action_for_leader_key(letter: str, overrides: Mapping[str, str] | None = None) -> Action | None:
    """The action a letter pressed after the leader runs, or None."""
    keys = leader_keys(overrides)
    for action_id, bound in keys.items():
        if bound == letter:
            return BY_ID[action_id]
    alias = LEADER_ALIASES.get(letter)
    if alias is not None and letter not in keys.values():
        return BY_ID[alias]
    return None


def chord_starts(overrides: Mapping[str, str] | None = None) -> frozenset[str]:
    """The first characters of the keys that take two characters after the leader (`:q` for Quit): the character
    is pressed, and the next one decides (design §2.4, D38)."""
    return frozenset(letter[0] for letter in leader_keys(overrides).values() if len(letter) > 1)


def action_for_chord(first: str, second: str, overrides: Mapping[str, str] | None = None) -> Action | None:
    """The action a two-character key after the leader runs, or None."""
    for action_id, bound in leader_keys(overrides).items():
        if bound == first + second:
            return BY_ID[action_id]
    return None


def blocked(action_id: str, facts: Facts) -> str | None:
    """Why this action is not available now, or None when it is."""
    action = BY_ID[action_id]
    if not permitted(action, facts):
        return "not permitted"
    return action.blocked(facts)


def menu_actions() -> tuple[Action, ...]:
    """What the Menu lists, in the design's groups."""
    return tuple(sorted((a for a in ACTIONS if a.in_menu), key=lambda a: GROUPS.index(a.group)))


def replay_menu(facts: Facts) -> tuple[Action, ...]:
    """The replay view's own keys, as the group that heads the Menu while the view is in front (§6.2): each the login
    may run (the input toggle needs `recording.input`, H1)."""
    if facts.replay is None:
        return ()
    return tuple(a for a in ACTIONS if a.scope == SCOPE_REPLAY and permitted(a, facts))


REPLAY_KEYS: dict[str, str] = {a.key: a.id for a in ACTIONS if a.scope == SCOPE_REPLAY and a.key is not None}
# The keys the table's rows stand for besides their own: `-` `+` for speed, PgUp and PgDn for a tenth, every digit.
REPLAY_KEYS.update({"minus": "replay_slower", "plus": "replay_faster", "less_than_sign": "replay_slower",
                    "greater_than_sign": "replay_faster", "pageup": "replay_back_tenth",
                    "pagedown": "replay_forward_tenth", "comma": "replay_step_back", "full_stop": "replay_step_forward"})
REPLAY_KEYS.update({str(digit): "replay_percent" for digit in range(10)})


def permitted(action: Action, facts: Facts) -> bool:
    needed = action.permission
    if needed is None:
        return True
    if isinstance(needed, str):
        return needed in facts.permissions
    return any(right in facts.permissions for right in needed)
