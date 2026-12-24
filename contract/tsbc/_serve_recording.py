"""Recording playback scenarios for the fixture server."""

from __future__ import annotations

import datetime
import hashlib
import io
import json
import struct
import tarfile

_HEADER = struct.Struct(">BQIIBI")
_STAMP = "2026-12-18T00:00:00Z"
_GAP = b"\r\n[TSB gap: 1 bytes lost from 2026-01-01T00:00:00.000000Z to 2026-01-01T00:00:01.000000Z]\r\n"


def _frame(index: int, code: int, data: bytes, sec: int = 1767225601) -> dict:
    return {"index": index, "code": code, "data": data, "sec": sec, "usec": 0}


def _sample_frames() -> list[dict]:
    return [_frame(0, 10, b"\r\n[TSB: size 80x24]\r\n"), _frame(1, 0, b"hello\r\n"),
            _frame(2, 2, _GAP), _frame(3, 1, b"typed\r"), _frame(4, 0, b"done\r\n"),
            _frame(5, 3, b"")]


class RecordingMixin:
    """Serve deterministic examples alongside recordings of ended fixture sessions."""

    def _recording_sources(self, user: str, *, export: bool = False) -> dict[str, dict]:
        sources = {}
        if self.recording:
            for sid, sess in self.sessions.items():
                if sess["state"] not in ("killed", "terminated"):
                    continue
                frames = [_frame(0, 10, f"\r\n[TSB: size {sess['cols']}x{sess['rows']}]\r\n".encode())]
                frames.extend(_frame(i + 1, 0, data) for i, (_, data) in enumerate(sess["output"]))
                frames.append(_frame(len(frames), 3 if sess["state"] == "killed" else 4, b""))
                sources[sid] = {"session": sess, "frames": frames, "initial": True}
        sample = {"id": "fixture-recording", "owner": "fixture-user", "target_id": "fixture-target",
                  "session_type": "shell", "state": "killed", "created_at": _STAMP}
        sources[sample["id"]] = {"session": sample, "frames": _sample_frames(), "initial": True}
        legacy = dict(sample, id="fixture-no-initial-size")
        frames = [dict(frame, index=i) for i, frame in enumerate(_sample_frames()[1:])]
        sources[legacy["id"]] = {"session": legacy, "frames": frames, "initial": False}
        return {sid: item for sid, item in sources.items() if export or item["session"]["owner"] == user
                or {"session.join.ro", "session.join.rw"} & set(self._permissions(user))}

    @staticmethod
    def _recording_record(item: dict) -> dict:
        sess = item["session"]
        return {"id": sess["id"], "owner": sess["owner"], "target_id": sess["target_id"],
                "session_type": sess["session_type"], "start": sess["created_at"], "end": sess["created_at"],
                "end_state": sess["state"], "end_reason": "owner" if sess["state"] == "killed" else "target_closed",
                "accounting_state": "complete" if item["initial"] else "legacy",
                "proven_initial_size": item["initial"]}

    @staticmethod
    def _recording_index_for_time(frames: list[dict], value: str) -> int:
        stamp = datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        outputs = [frame for frame in frames if frame["code"] == 0]
        hit = next((frame for frame in outputs if frame["sec"] + frame["usec"] / 1_000_000 >= stamp), None)
        return len(frames) if hit is None else 0 if hit is outputs[0] else hit["index"]

    def _recording_http(self, user: str, path: str, query: dict):
        parts = path.strip("/").split("/")
        accepted = ({"target", "owner", "session_type", "from", "to", "limit", "cursor"}
                    if len(parts) == 1 else
                    {"from", "to", "from_index", "to_index", "include_input"}
                    if len(parts) == 3 and parts[2] == "frames" else
                    {"index", "time"} if len(parts) == 3 and parts[2] == "screen" else set())
        if query.keys() - accepted or any(len(values) != 1 or not values[0] for values in query.values()):
            return self._err(422, "invalid_request", "invalid recording query")
        is_export = len(parts) == 3 and parts[2] == "export"
        can_export = "recording.export" in self._permissions(user)
        sources = self._recording_sources(user, export=is_export and can_export)
        if len(parts) == 1:
            records = [self._recording_record(item) for item in sources.values()]
            for key, field in (("target", "target_id"), ("owner", "owner"), ("session_type", "session_type")):
                if key in query:
                    records = [r for r in records if r[field] == query[key][0]]
            if "from" in query:
                records = [r for r in records if r["start"] >= query["from"][0]]
            if "to" in query:
                records = [r for r in records if r["start"] < query["to"][0]]
            records.sort(key=lambda r: (r["start"], r["id"]), reverse=True)
            try:
                limit = int(query["limit"][0]) if "limit" in query else None
                if limit is not None and not 1 <= limit <= 500:
                    raise ValueError
                if "cursor" in query:
                    if limit is None:
                        raise ValueError
                    cursor = query["cursor"][0]
                    records = records[next(i for i, r in enumerate(records) if r["id"] == cursor) + 1:]
            except (ValueError, StopIteration):
                return self._err(422, "invalid_request", "invalid pagination")
            page = records if limit is None else records[:limit]
            result = {"recordings": page}
            if limit is not None and len(records) > limit:
                result["next_cursor"] = page[-1]["id"]
            return 200, [], result
        sid = parts[1]
        item = sources.get(sid)
        if item is None:
            return self._err(404, "recording_not_found", "no such recording")
        if len(parts) == 2:
            return 200, [], self._recording_record(item)
        if len(parts) != 3:
            return self._err(404, "recording_not_found", "no such recording")
        frames = item["frames"]
        octets = [("Content-Type", "application/octet-stream")]
        if parts[2] == "frames":
            try:
                if any(key in query for key in ("from", "to")) and any(key in query for key in ("from_index", "to_index")):
                    raise ValueError
                start = (self._recording_index_for_time(frames, query["from"][0]) if "from" in query
                         else int(query.get("from_index", ["0"])[0]))
                end = (self._recording_index_for_time(frames, query["to"][0]) if "to" in query
                       else int(query.get("to_index", [str(max(start, len(frames)))])[0]))
                if not 0 <= start <= end <= 2**64 - 1:
                    raise ValueError
                requested = query.get("include_input", ["false"])[0]
                if requested not in ("true", "false"):
                    raise ValueError
            except (ValueError, OverflowError):
                return self._err(422, "invalid_request", "invalid frame range")
            start, end = min(start, len(frames)), min(end, len(frames))
            reveal = requested == "true" and "recording.input" in self._permissions(user)
            selected = frames[start:end]
            withheld = any(frame["code"] in (1, 6, 7, 8) for frame in selected) and not reveal
            body = b"".join(_HEADER.pack(0, f["index"], f["sec"], f["usec"], f["code"], len(f["data"])) + f["data"]
                            for f in selected if reveal or f["code"] not in (1, 6, 7, 8))
            flags = int(withheld) | (2 if start == end else 0)
            return 200, octets, body + bytes((1, flags))
        if parts[2] == "screen":
            if not item["initial"]:
                return self._err(409, "recording_initial_size_unknown", "initial size is unknown")
            try:
                if ("index" in query) == ("time" in query):
                    raise ValueError
                index = int(query["index"][0]) if "index" in query else self._recording_index_for_time(frames, query["time"][0])
                if not 0 <= index <= 2**64 - 1:
                    raise ValueError
            except (ValueError, OverflowError):
                return self._err(422, "invalid_request", "invalid seek point")
            index = min(index, len(frames))
            prefix = b"\x1b[H\x1b[2J" + b"".join(f["data"] for f in frames[:index] if f["code"] == 0)
            return 200, octets + [("TSB-Frame-Index", str(index))], prefix
        if parts[2] == "export":
            if "recording.export" not in self._permissions(user):
                return self._err(403, "forbidden", "recording export permission required")
            return 200, octets, self._recording_tar(item, user)
        return self._err(404, "recording_not_found", "no such recording")

    def _recording_tar(self, item: dict, user: str) -> bytes:
        sess, frames = item["session"], item["frames"]
        ttyrec = b"".join(struct.pack("<III", f["sec"], f["usec"], len(f["data"])) + f["data"]
                          for f in frames)
        sidecar = bytes(f["code"] for f in frames)
        sid = sess["id"]
        members = {sid + ".ttyrec": ttyrec, sid + ".dir": sidecar}
        def fileinfo(name):
            data = members[name]
            return {"name": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        record = self._recording_record(item)
        manifest = {"session_id": sid, "owner": record["owner"], "target_id": record["target_id"],
                    "session_type": record["session_type"], "start": record["start"], "end": record["end"],
                    "end_state": record["end_state"], "end_reason": record["end_reason"],
                    "counts": {"in_bytes": sum(len(f["data"]) for f in frames if f["code"] == 1),
                               "out_bytes": sum(len(f["data"]) for f in frames if f["code"] == 0),
                               "in_frames": sum(f["code"] == 1 for f in frames),
                               "out_frames": sum(f["code"] == 0 for f in frames)},
                    "has_gap": any(f["code"] == 2 for f in frames), "has_incomplete_marker": False,
                    "accounting_state": record["accounting_state"], "proven_initial_size": item["initial"],
                    "artifact": "ttyrec", "pairs": [{"ttyrec": fileinfo(sid + ".ttyrec"), "sidecar": fileinfo(sid + ".dir")}]}
        audit = {"ts": record["end"], "action": "session.disconnect", "session_id": sid,
                 "session_type": record["session_type"], "end_state": record["end_state"],
                 "end_reason": record["end_reason"], "recording_path": sid + ".ttyrec"}
        if record["end_reason"] == "owner":
            audit["user"] = record["owner"]
        connect = {"ts": record["start"], "action": "session.connect", "session_id": sid,
                   "session_type": record["session_type"], "user": record["owner"], "target": record["target_id"]}
        finalized = {"ts": record["end"], "action": "recording.finalized", "session_id": sid,
                     "session_type": record["session_type"], "files": list(manifest["pairs"][0].values())}
        exported = {"ts": record["end"], "action": "recording.exported", "session_id": sid,
                    "session_type": record["session_type"], "user": user}
        members["manifest.json"] = json.dumps(manifest, separators=(",", ":")).encode()
        members["audit.jsonl"] = b"".join(json.dumps(event, separators=(",", ":")).encode() + b"\n"
                                         for event in (connect, audit, finalized, exported))
        members["projection.json"] = json.dumps([{"line": 1, "field": "/recording_path", "member": sid + ".ttyrec"}],
                                               separators=(",", ":")).encode()
        result = io.BytesIO()
        with tarfile.open(fileobj=result, mode="w", format=tarfile.USTAR_FORMAT) as tar:
            for name, data in members.items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        return result.getvalue()
