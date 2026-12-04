"""File-mode transport without a simulator: whole frames, torn writes, aside cleanup."""

from __future__ import annotations

import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tbf_cosim.codec import parse_response
from tbf_cosim.registry import Registry
from tbf_cosim.server import CosimServer
from tbf_cosim.stdlib_handlers import register_all

from fake_vhdl_client import exchange


def test_file_transport_one_read_split_frame_and_asides(tmp_path):
    work = tmp_path
    foreign = work / "old-run.aside.1"
    foreign.write_text("leave me", encoding="ascii")
    # A leftover request so prepare() creates an aside this process tracks.
    (work / "tbf_py.req").write_text("0 OLD\n", encoding="latin-1")

    reg = Registry()
    register_all(reg)
    server = CosimServer(reg, workdir=str(work), mode="file", call_timeout=5.0)
    server.start()
    transport = server.transport
    tracked = list(transport._asides)
    assert tracked, "prepare should have moved the pre-existing request aside"
    assert all(os.path.isfile(p) for p in tracked)

    replies: list[str] = []
    errors: list[BaseException] = []

    def drive() -> None:
        try:
            for n in range(1, 501):
                replies.append(exchange("file", str(work), f"{n} ADD i:1 i:{n}", timeout=10.0))
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=drive, name="fake-vhdl")
    thread.start()
    thread.join(timeout=60.0)
    assert not thread.is_alive(), "writer thread did not finish"
    assert not errors, errors
    assert len(replies) == 500
    for n, reply in enumerate(replies, start=1):
        seq, kind, payload = parse_response(reply)
        assert seq == n
        assert kind == "OK"
        assert payload == 1 + n
    assert transport.stats["req_reads"] == 500
    assert server.stats.calls == 500

    # Incomplete frame: first chunk has no newline, second finishes the line.
    before_inc = transport.stats["incomplete_reads"]
    req = str(work / "tbf_py.req")
    rsp = str(work / "tbf_py.rsp")
    held = open(req, "wb")
    try:
        held.write(b"501 ADD i:3 i:4")
        held.flush()
        deadline = time.monotonic() + 5.0
        while transport.stats["incomplete_reads"] == before_inc:
            if time.monotonic() > deadline:
                raise AssertionError("server never observed the incomplete request")
            time.sleep(0.0002)
        held.write(b"\n")
        held.flush()
    finally:
        held.close()

    prefix = b"501 "
    deadline = time.monotonic() + 5.0
    raw = b""
    while time.monotonic() < deadline:
        try:
            with open(rsp, "rb") as fh:
                raw = fh.read()
        except OSError:
            raw = b""
        if raw.startswith(prefix) and raw.endswith(b"\n"):
            break
        time.sleep(0.0002)
    else:
        raise AssertionError(f"no response for split write, last={raw!r}")
    seq, kind, payload = parse_response(raw.decode("latin-1").rstrip("\r\n"))
    assert (seq, kind, payload) == (501, "OK", 7)
    assert transport.stats["incomplete_reads"] > before_inc
    assert transport.stats["req_reads"] == 501

    server.stop()
    for path in tracked:
        assert not os.path.lexists(path), path
    assert foreign.is_file()
    assert foreign.read_text(encoding="ascii") == "leave me"
