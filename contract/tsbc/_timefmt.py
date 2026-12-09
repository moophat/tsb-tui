"""The one time format the runner reads outside the byte formats: a common.schema.json timestamp."""

from __future__ import annotations

import calendar
import datetime

_NS = 1_000_000_000


def rfc3339_ns(text: str) -> int:
    """Nanoseconds since the Unix epoch for a common.schema.json timestamp (UTC, Z, up to nine
    fractional digits), without the rounding a float would add."""
    whole, _, frac = text.rstrip("Z").partition(".")
    moment = datetime.datetime.strptime(whole, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=datetime.UTC)
    return calendar.timegm(moment.timetuple()) * _NS + int((frac or "0").ljust(9, "0")[:9])
