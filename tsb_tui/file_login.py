"""The one-shot holder for a password that came from a file (`--user` with `--password-file`), and the screen lock's
re-check from that file.

Textual's crash report prints the locals of every frame (`App._fatal_error`, `show_locals=True`), so the value must
sit in no named local and no widget. `FileLogin` holds it, shows `<password: withheld>` wherever it is printed, and
gives it up once through `take()`.

A client with a screen whose login came from a file (Frontend §10.4; screen-lock step 2): its keys resume its lock only
with the typed password, and a signal sent from outside (`SIGUSR1`, never a key or a command) makes it read the password
again from the file its login came from for the core's re-check, keeping no copy. `FileLogin` keeps the path for that
(never the value), only when the file can be read again (`rereadable_password_path`), and the login the file made."""

from __future__ import annotations

import sys
from typing import Any

from tsb_contract_client import ApiError

from ._transport import HttpError


class FileLogin:
    """The user and, until `take()`, the password read from the file. `repr` never shows the value.

    `source` is the path the password was read from. `path` is the one the outside signal reads again: the source when it
    is a regular file named as one, else None (a descriptor cannot be read again). `generation` is the `_login_gen` of
    the login the file made, set by the Login screen when it succeeds: only that login's lock has the signal's door, never
    a typed login after a sign-out or a 401. `rechecking`: a signalled re-check is in flight (one at a time)."""

    def __init__(self, user: str, password: str, source: str | None = None) -> None:
        # Imported here, not at module scope: drive.commands imports the screens, and the screens import this module.
        from .drive.commands import rereadable_password_path

        self.user = user
        self._value: str | None = password
        self.path: str | None = rereadable_password_path(source)
        self.generation: int | None = None
        self.rechecking = False

    def door(self, generation: int) -> str | None:
        """The file the signal reads again for the lock of login `generation`, or None: not the file's login, a
        descriptor login, or a door withdrawn after a 403 or an unreadable file."""
        return self.path if generation == self.generation else None

    def withdraw(self) -> None:
        """No more re-checks from the file: the user's failed-login budget is not spent on it again. No later login has
        the door anyway, so forgetting the path withdraws it for the rest of the run."""
        self.path = None

    @property
    def pending(self) -> bool:
        """Whether the password has not been taken yet: only then is the Login screen in file mode."""
        return self._value is not None

    def take(self) -> str:
        """The password, once: the holder forgets it as it hands it over."""
        value, self._value = self._value, None
        if value is None:
            raise RuntimeError("the password from the file was already used")
        return value

    def __repr__(self) -> str:
        return "<password: withheld>"


class FileLoginCrashed(Exception):
    """An unexpected failure of the login worker, named by its type only: the original is dropped (`from None`)
    because the frames it carries (the contract client's `login(user, password)`) hold the password as a local."""


def login_from_file(client: Any, holder: FileLogin) -> dict:
    """The login worker (runs off the UI thread): `client.login(user, password)` with the password passed inline, never
    bound to a name here. `ApiError`, `HttpError` and `OSError` are the login's ordinary refusals and go on to the
    caller's `on_error`; anything else is re-raised as `FileLoginCrashed`, so a crash report never walks into
    frames that hold the value."""
    try:
        return client.login(holder.user, holder.take())
    except (ApiError, HttpError, OSError):
        raise
    except Exception:  # noqa: BLE001 — any other failure is re-raised by type only (the password is in its frames)
        raise FileLoginCrashed(type(sys.exc_info()[1]).__name__) from None


class PasswordFileUnreadable(OSError):
    """The login's password file could not be read again (gone, no longer a regular file, empty, too long, not UTF-8).
    It carries no words of the reader's: those name the path, and the lock screen shows neither path nor value."""


def screen_unlock_from_file(client: Any, path: str) -> Any:
    """The signalled re-check's worker (runs off the UI thread): the password read again from `path`, a regular file
    only (a pipe put in its place is refused before it is read), passed inline to `client.screen_unlock` and never
    bound to a name here, so no copy is kept. An unreadable file is `PasswordFileUnreadable`; `ApiError`, `HttpError`
    and `OSError` are the re-check's ordinary answers; anything else is re-raised as `FileLoginCrashed`, as the login
    does, because the frames it carries hold the value."""
    from .drive.commands import DriveError, read_password_file

    try:
        return client.screen_unlock(read_password_file(path, regular_only=True))
    except DriveError:
        raise PasswordFileUnreadable() from None
    except (ApiError, HttpError, OSError):
        raise
    except Exception:  # noqa: BLE001 — any other failure is re-raised by type only (the password is in its frames)
        raise FileLoginCrashed(type(sys.exc_info()[1]).__name__) from None
