"""In-memory profile and picture answers for served surfaces.

This fixture server grades wire behavior, not filesystem locking, flushes or restart durability.
Those remain owed to the provider tests named by the reference fixtures.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import math
import re
import secrets
import urllib.parse
from decimal import Decimal, DecimalException
from typing import Any

LIMITS = {"frontend_max_bytes": 32768, "pictures_max": 8,
          "picture_max_bytes": 524288, "picture_max_side_px": 2560}
VERSION = re.compile(r"[0-9]{1,16}\.[0-9a-f]{16}")
PICTURE_ID = re.compile(r"pic-[a-z2-7]{25}[aeimquy4]")
USERNAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@-]{0,127}")
TYPES = ("image/png", "image/jpeg", "image/webp")
NO_STORE = [("Cache-Control", "no-store")]
MAX_NUMBER = 9007199254740991


def profile_route(path: str) -> bool:
    path = urllib.parse.urlsplit(path).path
    return path in ("/profile", "/pictures") or path.startswith("/pictures/")


class _Pairs(list):
    """An object whose member names have not yet been checked for duplicates."""


def _object(pairs: _Pairs) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate member")
        result[key] = value
    return result


class _Number:
    """Keep a JSON number's spelling until after the expected-user check."""

    def __init__(self, text: str):
        self.text = text


def _reject_constant(value: str):
    raise ValueError("non-JSON number token")


def _duplicates(value: Any) -> None:
    if isinstance(value, _Pairs):
        value = _object(value)
    if isinstance(value, dict):
        for item in value.values():
            _duplicates(item)
    elif isinstance(value, list):
        for item in value:
            _duplicates(item)


def _blob(value: Any, depth: int = 1) -> Any:
    if isinstance(value, _Number):
        number = Decimal(value.text)
        if abs(number) > MAX_NUMBER:
            raise ValueError("number outside canonical range")
        return float(number)
    if isinstance(value, (_Pairs, dict, list)) and depth > 16:
        raise ValueError("nesting exceeds 16")
    if isinstance(value, _Pairs):
        value = _object(value)
    if isinstance(value, dict):
        return {key: _blob(item, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        return [_blob(item, depth + 1) for item in value]
    if (isinstance(value, (int, float)) and not isinstance(value, bool)
            and (not math.isfinite(value) or abs(value) > MAX_NUMBER)):
        raise ValueError("number outside canonical range")
    return value


def _number(value: float) -> str:
    """RFC 8785 number text within the profile's I-JSON magnitude bound."""
    if value == 0:
        return "0"
    if isinstance(value, int):
        return str(value)
    text = repr(value).lower()
    if "e" not in text:
        return text.removesuffix(".0")
    mantissa, exponent = text.split("e")
    power = int(exponent)
    if power < -6:
        return mantissa.removesuffix(".0") + "e" + str(power)
    negative = mantissa.startswith("-")
    digits = mantissa.lstrip("-").replace(".", "")
    point = 1 + power
    if point <= 0:
        rendered = "0." + "0" * -point + digits
    elif point >= len(digits):
        rendered = digits + "0" * (point - len(digits))
    else:
        rendered = digits[:point] + "." + digits[point:]
    return ("-" if negative else "") + rendered


def canonical(value: Any) -> bytes:
    """Render an already checked JSON value; encoding rejects lone surrogates in keys and values."""
    def render(item):
        if isinstance(item, dict):
            keys = sorted(item, key=lambda key: key.encode("utf-16-be"))
            return "{" + ",".join(render(key) + ":" + render(item[key]) for key in keys) + "}"
        if isinstance(item, list):
            return "[" + ",".join(render(v) for v in item) + "]"
        if isinstance(item, (int, float)) and not isinstance(item, bool):
            return _number(item)
        return json.dumps(item, ensure_ascii=False, separators=(",", ":"))
    return render(value).encode("utf-8")


def _signature(raw: bytes, media: str) -> bool:
    return ((media == "image/png" and raw.startswith(b"\x89PNG\r\n\x1a\n"))
            or (media == "image/jpeg" and raw.startswith(b"\xff\xd8\xff"))
            or (media == "image/webp" and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"))


class ProfileMixin:
    def profile_init(self) -> None:
        self.profile_limits = dict(LIMITS)
        self.frontends: dict[str, dict] = {}
        self.frontend_counters: dict[str, int] = {}
        self.profile_pictures: dict[str, dict] = {}

    @staticmethod
    def profile_error(status: int, code: str, message: str):
        return status, list(NO_STORE), {"error": {"code": code, "message": message}}

    def profile_preflight(self, method: str, path: str, headers: dict):
        if not profile_route(path):
            return None
        error = self.profile_error
        if self._user(headers) is None:
            return error(401, "unauthenticated", "log in first")
        path = urllib.parse.urlsplit(path).path
        route = method, path
        writing = route in (("PUT", "/profile"), ("POST", "/pictures")) or (
            method == "DELETE" and path.startswith("/pictures/"))
        if writing and headers.get("origin") and headers["origin"] != "http://" + headers.get("host", ""):
            return error(403, "forbidden", "same origin is required")
        media = headers.get("content-type", "")
        if (route == ("PUT", "/profile") and media.split(";", 1)[0].strip().lower() != "application/json"
                or route == ("POST", "/pictures") and media not in TYPES):
            return error(415, "unsupported_media_type", "the content type is not accepted")
        if route in (("PUT", "/profile"), ("POST", "/pictures")):
            limit = (6 * self.profile_limits["frontend_max_bytes"] + 1024 if path == "/profile"
                     else self.profile_limits["picture_max_bytes"])
            try:
                too_large = int(headers.get("content-length", "0")) > limit
            except ValueError:
                too_large = False
            if too_large:
                return error(413, "profile_too_large" if path == "/profile" else "picture_too_large",
                             "the request body exceeds the limit")
        return None

    def profile_version(self, user: str) -> str | None:
        if user not in self.frontends:
            return None
        digest = hashlib.sha256(canonical(self.frontends[user])).hexdigest()[:16]
        return f"{self.frontend_counters.get(user, 0)}.{digest}"

    def profile_http(self, method: str, path: str, headers: dict, body: Any):
        refusal = self.profile_preflight(method, path, headers)
        if refusal is not None:
            return refusal
        url = urllib.parse.urlsplit(path)
        path = url.path
        user = self._user(headers)
        error = self.profile_error
        route = method, path
        if route == ("GET", "/profile"):
            return 200, list(NO_STORE), {"frontend": copy.deepcopy(self.frontends.get(user, {})),
                                        "version": self.profile_version(user), "user": user,
                                        "limits": dict(self.profile_limits)}
        if route == ("PUT", "/profile"):
            return self._profile_put(user, body)
        pictures = self.profile_pictures.setdefault(user, {})
        if route == ("GET", "/pictures"):
            return 200, list(NO_STORE), {"pictures": [dict(rec["info"]) for rec in sorted(
                pictures.values(), key=lambda rec: (rec["order"], rec["info"]["id"]))],
                "user": user, "limits": dict(self.profile_limits)}
        if route == ("POST", "/pictures"):
            raw = body if isinstance(body, bytes) else b""
            if len(raw) > self.profile_limits["picture_max_bytes"]:
                return error(413, "picture_too_large", "the picture exceeds the limit")
            query = urllib.parse.parse_qs(url.query, keep_blank_values=True)
            expected = query.get("user", [""])[0]
            if not USERNAME.fullmatch(expected):
                return error(422, "invalid_request", "user must be a username")
            if expected != user:
                return error(409, "profile_user_mismatch", "the named user is not signed in")
            media = headers.get("content-type", "")
            if not _signature(raw, media):
                return error(415, "unsupported_media_type", "the leading bytes do not match the content type")
            if len(pictures) >= self.profile_limits["pictures_max"]:
                return error(409, "picture_limit_reached", "the picture count limit is reached")
            while True:
                pid = "pic-" + base64.b32encode(secrets.token_bytes(16)).decode().rstrip("=").lower()
                if pid not in pictures:
                    break
            info = {"id": pid, "type": media, "bytes": len(raw)}
            order = max((rec["order"] for rec in pictures.values()), default=0) + 1
            pictures[pid] = {"info": info, "raw": raw, "order": order}
            return 201, list(NO_STORE), dict(info)
        if path.startswith("/pictures/") and method in ("GET", "DELETE"):
            pid = urllib.parse.unquote(path[len("/pictures/"):])
            if not PICTURE_ID.fullmatch(pid) or pid not in pictures:
                return error(404, "picture_not_found", "no picture with this id")
            if method == "DELETE":
                del pictures[pid]
                return 204, [], None
            rec = pictures[pid]
            etag = '"' + pid + '"'
            extra = [("Content-Type", rec["info"]["type"]), ("X-Content-Type-Options", "nosniff"),
                     ("Content-Disposition", "inline"),
                     ("Content-Security-Policy", "default-src 'none'; sandbox"),
                     ("Cache-Control", "private, no-cache"), ("ETag", etag)]
            tags = [tag.strip().removeprefix("W/") for tag in headers.get("if-none-match", "").split(",")]
            if etag in tags or "*" in tags:
                return 304, [(key, value) for key, value in extra if key in ("Cache-Control", "ETag")], None
            return 200, extra, rec["raw"]
        return error(404, "picture_not_found", "no picture with this id")

    def _profile_put(self, user: str, body: Any):
        error = self.profile_error
        raw = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        if len(raw) > 6 * self.profile_limits["frontend_max_bytes"] + 1024:
            return error(413, "profile_too_large", "the request body exceeds the limit")
        try:
            parsed = json.loads(raw.decode("utf-8"), object_pairs_hook=_Pairs, parse_constant=_reject_constant,
                                parse_int=_Number, parse_float=_Number)
            if not isinstance(parsed, _Pairs):
                raise TypeError("body must be an object")
            envelope = _object(parsed)
            for key, value in envelope.items():
                if key != "frontend":
                    _duplicates(value)
            if not isinstance(envelope.get("frontend"), _Pairs):
                raise TypeError("frontend must be an object")
            if "version" not in envelope or not (envelope["version"] is None or
                    isinstance(envelope["version"], str) and VERSION.fullmatch(envelope["version"])):
                raise ValueError("version must be null or a version tag")
            if not isinstance(envelope.get("user"), str) or not USERNAME.fullmatch(envelope["user"]):
                raise ValueError("user must be a username")
        except (ValueError, TypeError, UnicodeError, RecursionError):
            return error(422, "invalid_request", "the profile envelope is not valid UTF-8 JSON with declared shapes")
        if envelope["user"] != user:
            return error(409, "profile_user_mismatch", "the named user is not signed in")
        try:
            blob = _blob(envelope["frontend"])
            data = canonical(blob)
        except (ValueError, UnicodeError, OverflowError, RecursionError, DecimalException):
            return error(422, "invalid_request", "the blob cannot be represented in canonical form")
        if len(data) > self.profile_limits["frontend_max_bytes"]:
            return error(413, "profile_too_large", "the canonical blob exceeds the limit")
        if self.frontend_counters.get(user, 0) >= MAX_NUMBER:
            return error(500, "profile_unreadable", "the profile counter needs administrator repair")
        if envelope["version"] != self.profile_version(user):
            return error(409, "profile_version_stale", "the profile version is not current; re-read before retrying")
        self.frontends[user] = blob
        self.frontend_counters[user] = self.frontend_counters.get(user, 0) + 1
        return 200, list(NO_STORE), {"version": self.profile_version(user)}
