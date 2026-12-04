"""Windows named-pipe transport. Skipped everywhere except native Windows."""

from __future__ import annotations

import os
import threading
import time

import pytest

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows named pipes only")

from tbf_cosim.registry import Registry
from tbf_cosim.server import CosimServer
from tbf_cosim.stdlib_handlers import register_all


def test_fifo_add_2000_then_stop(tmp_path):
    reg = Registry()
    register_all(reg)
    server = CosimServer(reg, workdir=str(tmp_path), mode="fifo", call_timeout=5.0)
    server.start()
    req, rsp = server.req_path, server.rsp_path
    assert req.startswith("\\\\.\\pipe\\") and req.endswith("_req")
    assert rsp.startswith("\\\\.\\pipe\\") and rsp.endswith("_rsp")
    errors: list[str] = []

    def client() -> None:
        try:
            for i in range(2000):
                seq = i + 1
                with open(req, "w", encoding="ascii", newline="\n") as fh:
                    fh.write(f"{seq} ADD i:{i} i:1\n")
                with open(rsp, "r", encoding="ascii", newline="\n") as fh:
                    line = fh.readline().strip()
                expect = f"{seq} OK i:{seq}"
                if line != expect:
                    errors.append(f"{line!r} != {expect!r}")
                    return
        except Exception as exc:
            errors.append(repr(exc))

    thread = threading.Thread(target=client, name="tbf-pipe-client")
    thread.start()
    thread.join(timeout=120)
    assert not thread.is_alive(), "client still running"
    assert errors == []
    assert server.stats.calls == 2000
    t0 = time.monotonic()
    server.stop()
    assert time.monotonic() - t0 < 2.0


def test_stop_with_no_client(tmp_path):
    server = CosimServer(Registry(), workdir=str(tmp_path), mode="fifo", call_timeout=2.0)
    server.start()
    assert server.req_path.startswith("\\\\.\\pipe\\")
    t0 = time.monotonic()
    server.stop()
    assert time.monotonic() - t0 < 2.0
