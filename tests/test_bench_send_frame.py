"""The bench's own frame write (`bench/_common.py` `_send_frame`, tsb-tui #5) ends in an `OSError` on a socket that is
gone, as every caller there expects: a closed socket, and a send that takes nothing. A `ValueError` from `poll` on a
closed descriptor would kill the writer thread instead, and a send that takes nothing would loop for ever."""

from __future__ import annotations

import importlib
import socket
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from tsbc import _wsframe as wf
from tsbc._serve import ServerWS

BENCH_DIR = Path(__file__).resolve().parents[1] / "bench"
if str(BENCH_DIR) not in sys.path:
    sys.path.insert(0, str(BENCH_DIR))
common = importlib.import_module("_common")  # by name, as the benches import it: its dataclasses need sys.modules


class _TakesNothing:
    """A socket whose sends take nothing, with a real descriptor for `poll`."""

    def __init__(self, real: socket.socket) -> None:
        self._real = real

    def send(self, data, *flags) -> int:
        return 0

    def fileno(self) -> int:
        return self._real.fileno()


def _server_ws(sock) -> ServerWS:
    return ServerWS(None, SimpleNamespace(_sock=sock))


def test_a_socket_closed_before_the_write_ends_it_in_an_oserror_and_the_writer_thread_lives_on() -> None:
    srv, cli = socket.socketpair()
    with srv, cli:
        ws = _server_ws(srv)
        srv.close()
        with pytest.raises(ConnectionAbortedError):
            common._send_frame(ws, wf.OP_BINARY, b"output")
        outbox = common.Outbox(SimpleNamespace(), ws)
        outbox.thread.start()
        outbox.put(wf.OP_BINARY, b"output")
        outbox.stop()
        outbox.thread.join(5)
        assert not outbox.thread.is_alive() and outbox.closed, "the writer did not take the closed socket as gone"


def test_a_send_that_takes_nothing_ends_the_write_as_the_peer_gone() -> None:
    """On its own thread, so a write that loops fails the test instead of hanging it."""
    srv, cli = socket.socketpair()
    with srv, cli:
        raised: list[OSError] = []

        def write() -> None:
            try:
                common._send_frame(_server_ws(_TakesNothing(srv)), wf.OP_BINARY, b"output")
            except OSError as exc:
                raised.append(exc)

        writer = threading.Thread(target=write, daemon=True)
        writer.start()
        writer.join(5)
        assert not writer.is_alive(), "a send that takes nothing kept the write looping"
        assert [type(exc) for exc in raised] == [ConnectionResetError]
