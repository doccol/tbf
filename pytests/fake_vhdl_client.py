"""Stand-in for ``tbf_py_pkg``: one request line, then one response line.

Fifo mode opens, writes, and closes the request pipe, then opens, reads, and
closes the response pipe, matching the VHDL textio calls. File mode rewrites
the request file and polls the response until its first token is the sequence
number. Paths default to ``tbf_py.req`` and ``tbf_py.rsp`` in ``--workdir``.

Example::

    python fake_vhdl_client.py --mode fifo --workdir /tmp/cs \\
        --send '1 HELLO s:tbf_py/1' --send '2 ADD i:1 i:2'
"""

from __future__ import annotations

import argparse
import os
import select
import sys
import time


def exchange(mode: str, workdir: str, line: str, timeout: float = 10.0,
             req: str = "tbf_py.req", rsp: str = "tbf_py.rsp", read_delay: float = 0.0) -> str:
    req_path = req if os.path.isabs(req) else os.path.join(workdir, req)
    rsp_path = rsp if os.path.isabs(rsp) else os.path.join(workdir, rsp)
    seq = line.split(" ", 1)[0]
    if mode == "fifo":
        return _fifo(req_path, rsp_path, line, timeout, read_delay)
    if mode == "file":
        return _file(req_path, rsp_path, line, seq, timeout)
    raise SystemExit(f"unknown mode {mode}")


def _fifo(req: str, rsp: str, line: str, timeout: float, read_delay: float = 0.0) -> str:
    deadline = time.monotonic() + timeout
    # Blocks until the server has the read end open, same as VHDL file_open.
    fd = os.open(req, os.O_WRONLY)
    try:
        data = (line + "\n").encode("latin-1")
        view = memoryview(data)
        while len(view):
            if time.monotonic() > deadline:
                raise TimeoutError("req write")
            _, writable, _ = select.select([], [fd], [], 0.05)
            if not writable:
                continue
            n = os.write(fd, view)
            view = view[n:]
    finally:
        os.close(fd)
    if read_delay:
        time.sleep(read_delay)  # a slow simulator opening the response pipe late
    fd = os.open(rsp, os.O_RDONLY)
    try:
        buf = bytearray()
        while b"\n" not in buf:
            if time.monotonic() > deadline:
                raise TimeoutError("rsp read")
            readable, _, _ = select.select([fd], [], [], 0.05)
            if not readable:
                continue
            chunk = os.read(fd, 65536)
            if not chunk:
                raise EOFError("response pipe closed")
            buf.extend(chunk)
    finally:
        os.close(fd)
    text = bytes(buf).split(b"\n", 1)[0].decode("latin-1")
    return text


def _file(req: str, rsp: str, line: str, seq: str, timeout: float) -> str:
    deadline = time.monotonic() + timeout
    while True:  # Windows: the server may have the request open for reading right now
        try:
            with open(req, "w", encoding="latin-1", newline="\n") as fh:
                fh.write(line + "\n")
            break
        except PermissionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.0002)
    prefix = (seq + " ").encode("latin-1")
    while time.monotonic() < deadline:
        try:
            with open(rsp, "rb") as fh:
                raw = fh.read()
        except (FileNotFoundError, PermissionError):  # absent, or mid os.replace on Windows
            time.sleep(0.0002)
            continue
        if raw.startswith(prefix) and raw.endswith(b"\n"):
            return raw.decode("latin-1").rstrip("\r\n")
        time.sleep(0.0002)
    raise TimeoutError("file response poll")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="fake VHDL co-sim client")
    parser.add_argument("--mode", required=True, choices=("fifo", "file"))
    parser.add_argument("--workdir", required=True)
    parser.add_argument("--send", action="append", default=[], help="full request line")
    parser.add_argument("--script", help="file of request lines")
    parser.add_argument("--timeout", type=float, default=10.0)
    parser.add_argument("--crash-after", type=int, default=0, help="os._exit after this many replies")
    parser.add_argument("--read-delay", type=float, default=0.0, help="fifo: sleep before opening the response pipe")
    parser.add_argument("--req", default="tbf_py.req")
    parser.add_argument("--rsp", default="tbf_py.rsp")
    args = parser.parse_args(argv)
    lines = list(args.send)
    if args.script:
        with open(args.script, "r", encoding="latin-1") as fh:
            lines.extend(ln.rstrip("\n") for ln in fh if ln.strip())
    for index, line in enumerate(lines, start=1):
        reply = exchange(args.mode, args.workdir, line, timeout=args.timeout, req=args.req, rsp=args.rsp,
                         read_delay=args.read_delay)
        sys.stdout.write(reply + "\n")
        sys.stdout.flush()
        if args.crash_after and index >= args.crash_after:
            os._exit(9)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (TimeoutError, EOFError, OSError) as exc:
        sys.stderr.write(f"fake_vhdl_client: {exc}\n")
        sys.exit(3)
