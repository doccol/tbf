"""Co-sim server: fifo and file transports, one response per request line.

Fifo mode on Linux/macOS keeps the request pipe open ``O_RDONLY|O_NONBLOCK``
and the response pipe open ``O_RDWR`` for the life of the server, and waits
with ``select`` (50 ms) so a stop flag and an ``alive()`` probe are checked
without a busy spin. Fifo mode on Windows is a named-pipe pair
(``\\\\.\\pipe\\tbf_<pid>_<n>_req`` / ``_rsp``): each call connects the ready
instance, creates a spare instance immediately, then reads or writes one
line. File mode polls the request file with an adaptive sleep and publishes
the response by ``os.replace``.

Each call runs on one persistent worker thread. If it exceeds ``call_timeout``
the server replies ``ERR call timeout after <s> s``, drops that worker, and
starts another. A late result is discarded.

Service time (handler plus encode plus the response write) is recorded as
``server_times``. That interval is Python work only. It is not the VHDL
round trip: the wire protocol has no timestamps, and the gap between a
response and the next request includes the simulator. ``Session`` reports
``us_per_call = sim_wall / calls``, which includes simulator work.
"""

from __future__ import annotations

import contextvars
import errno
import os
import queue
import select
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .codec import ProtocolError, format_response, parse_request
from .registry import Registry, UnknownOp, default_registry

__all__ = [
    "CosimServer",
    "ServerStats",
    "current_server",
    "serve_forever",
]

_EAGAIN = {errno.EAGAIN, errno.EWOULDBLOCK}
_current: contextvars.ContextVar["CosimServer | None"] = contextvars.ContextVar(
    "tbf_cosim_server", default=None
)


def current_server() -> "CosimServer | None":
    """The server handling the current call, if any."""
    return _current.get()


def _fmt_seconds(value: float) -> str:
    if value == int(value):
        return str(int(value))
    return f"{value:g}"


def _move_aside(path: str, tracked: list[str] | None = None) -> None:
    """Rename ``path`` out of the way. Record the new path when ``tracked`` is set."""
    if os.path.lexists(path):
        dest = f"{path}.aside.{time.time_ns()}"
        os.rename(path, dest)
        if tracked is not None:
            tracked.append(dest)


@dataclass
class ServerStats:
    calls: int = 0
    server_times: list[float] = field(default_factory=list)
    last_request: str = ""
    last_response: str = ""
    op_counts: dict[str, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    anomalies: list[str] = field(default_factory=list)

    @property
    def mean_server_time(self) -> float | None:
        if not self.server_times:
            return None
        return sum(self.server_times) / len(self.server_times)


class _Worker:
    """One daemon thread that runs handlers. Abandoned after a timeout."""

    def __init__(self) -> None:
        self.tasks: queue.Queue[Any] = queue.Queue()
        self.thread = threading.Thread(target=self._run, name="tbf-cosim-worker", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        while True:
            item = self.tasks.get()
            if item is None:
                return
            fn, args, out, token = item
            try:
                result: tuple[str, Any] = ("ok", fn(*args))
            except Exception as exc:
                result = ("exc", exc)
            out.put((token, result))

    def submit(self, fn: Callable[..., Any], args: list[Any], token: int) -> queue.Queue[Any]:
        out: queue.Queue[Any] = queue.Queue(maxsize=1)
        self.tasks.put((fn, args, out, token))
        return out

    def retire(self) -> None:
        """Leave the in-flight call running; do not accept more work."""
        try:
            self.tasks.put_nowait(None)
        except queue.Full:
            pass


def fifo_available() -> bool:
    """Linux/macOS ``mkfifo``, or Windows named pipes (``WinPipeTransport``)."""
    if os.name == "nt":
        return True
    return hasattr(os, "mkfifo")


def resolve_mode(mode: str) -> str:
    """``auto`` follows ``TBF_COSIM_MODE``, else fifo where a fifo transport exists.

    On Windows that transport is named pipes, so ``auto`` picks ``fifo`` there
    too unless ``TBF_COSIM_MODE`` says otherwise. ``file`` stays available everywhere.
    """
    chosen = mode
    if chosen == "auto":
        env = os.environ.get("TBF_COSIM_MODE", "").strip().lower()
        chosen = env or "auto"
    if chosen == "auto":
        if not fifo_available():
            return "file"
        return "fifo"
    if chosen not in ("fifo", "file"):
        raise ValueError(f"mode must be auto, fifo, or file, got {mode!r}")
    if chosen == "fifo" and not fifo_available():
        raise ValueError("fifo mode is not available on this platform")
    return chosen


class FifoTransport:
    def __init__(self, req: str, rsp: str) -> None:
        self.req = req
        self.rsp = rsp
        self._rfd: int | None = None
        self._wfd: int | None = None
        self._dummy_w: int | None = None
        self._buf = bytearray()

    def prepare(self) -> None:
        for path in (self.req, self.rsp):
            _move_aside(path)
            os.mkfifo(path)

    def open(self) -> None:
        self._rfd = os.open(self.req, os.O_RDONLY | os.O_NONBLOCK)
        self._wfd = os.open(self.rsp, os.O_RDWR | os.O_NONBLOCK)
        # A private writer on the request pipe keeps it from ever reporting EOF
        # between VHDL calls (VHDL opens and closes its end per call), so
        # select() blocks until the next request instead of spinning.
        self._dummy_w = os.open(self.req, os.O_WRONLY | os.O_NONBLOCK)

    def close(self) -> None:
        for fd in (self._rfd, self._wfd, getattr(self, "_dummy_w", None)):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
        self._rfd = None
        self._wfd = None

    def read_line(self, stop: Callable[[], bool], alive: Callable[[], bool] | None) -> str | None:
        assert self._rfd is not None
        while True:
            if stop() or (alive is not None and not alive()):
                return None
            nl = self._buf.find(b"\n")
            if nl >= 0:
                raw = bytes(self._buf[:nl])
                del self._buf[: nl + 1]
                return raw.decode("latin-1").rstrip("\r")
            readable, _, _ = select.select([self._rfd], [], [], 0.05)
            if not readable:
                continue
            try:
                chunk = os.read(self._rfd, 65536)
            except OSError as exc:
                if exc.errno in _EAGAIN:
                    continue
                raise
            if chunk == b"":
                # Writer closed. EOF is level-triggered, so wait out of band
                # instead of spinning, then keep the same fd (a new writer
                # delivers the next line on Linux fifos).
                select.select([], [], [], 0.05)
                continue
            self._buf.extend(chunk)

    def linger(self, alive: Callable[[], bool] | None, timeout: float = 5.0) -> None:
        """Keep the response pipe open until the simulator has read the last line.

        Closing the last descriptor of a pipe discards unread data, and the VHDL
        side opens the response pipe only after it has closed the request, so
        a reply written just before a close can be lost (the simulator then
        blocks in file_open forever). FIONREAD tells us when it has been read.
        """
        if self._wfd is None:
            return
        try:
            import fcntl
            import struct
            import termios
        except ImportError:  # pragma: no cover - POSIX only
            return
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if alive is not None and not alive():
                return
            try:
                pending = struct.unpack("i", fcntl.ioctl(self._wfd, termios.FIONREAD, b"\0\0\0\0"))[0]
            except OSError:
                return
            if pending == 0:
                time.sleep(0.01)  # let the reader finish closing its end
                return
            time.sleep(0.002)

    def write_line(self, line: str, stop: Callable[[], bool], alive: Callable[[], bool] | None) -> bool:
        assert self._wfd is not None
        data = memoryview((line + "\n").encode("latin-1", errors="replace"))
        while len(data):
            if stop() or (alive is not None and not alive()):
                return False
            _, writable, _ = select.select([], [self._wfd], [], 0.05)
            if not writable:
                continue
            try:
                n = os.write(self._wfd, data)
            except OSError as exc:
                if exc.errno in _EAGAIN:
                    continue
                raise
            if n <= 0:
                continue
            data = data[n:]
        return True


_pipe_names = threading.Lock()
_pipe_counter = 0


def _next_pipe_names() -> tuple[str, str]:
    """``\\\\.\\pipe\\tbf_<pid>_<n>_req`` / ``_rsp``, unique per server."""
    global _pipe_counter
    with _pipe_names:
        _pipe_counter += 1
        n = _pipe_counter
    tag = f"tbf_{os.getpid()}_{n}"
    return rf"\\.\pipe\{tag}_req", rf"\\.\pipe\{tag}_rsp"


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _ERROR_PIPE_CONNECTED = 535
    # The client connected, wrote and closed before ConnectNamedPipe ran. Its
    # bytes are still buffered in the instance, so this is a usable connection.
    _ERROR_NO_DATA = 232
    _INVALID_HANDLE = wintypes.HANDLE(-1).value

    class WinPipeTransport:
        """Byte-mode duplex named pipes, one spare listening instance per direction.

        Same call shape as ``FifoTransport``: ``prepare`` / ``open`` / ``close`` /
        ``read_line`` / ``write_line``. Blocking calls run on the server thread;
        one monitor thread notices ``stop`` or a dead simulator within 50 ms and
        wakes the server thread (``CancelSynchronousIo`` plus a throwaway client
        connect). ``ctypes`` is imported only on Windows.
        """

        def __init__(self, req: str, rsp: str) -> None:
            del req, rsp  # VHDL receives the pipe names, not workdir files
            self.req, self.rsp = _next_pipe_names()
            self._k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32 = self._k32
            k32.CreateNamedPipeW.restype = wintypes.HANDLE
            k32.CreateNamedPipeW.argtypes = [
                wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
            ]
            k32.CreateFileW.restype = wintypes.HANDLE
            k32.CreateFileW.argtypes = [
                wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
            ]
            k32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
            k32.DisconnectNamedPipe.argtypes = [wintypes.HANDLE]
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            k32.OpenThread.restype = wintypes.HANDLE
            k32.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.GetCurrentThreadId.restype = wintypes.DWORD
            k32.CancelSynchronousIo.argtypes = [wintypes.HANDLE]
            k32.CancelSynchronousIo.restype = wintypes.BOOL
            k32.ReadFile.argtypes = [
                wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
            ]
            k32.WriteFile.argtypes = [
                wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
            ]
            k32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
            self._req_h: int | None = None
            self._rsp_h: int | None = None
            self._buf = ctypes.create_string_buffer(65536)
            # Blocking calls run on the server thread itself (no per-call helper
            # threads: those cost about 2 ms per call on Windows). One monitor
            # thread notices stop() or a dead simulator and wakes a blocked
            # ConnectNamedPipe / ReadFile / FlushFileBuffers with
            # CancelSynchronousIo plus a throwaway client connect.
            self._io_thread: int | None = None
            self._cb: tuple[Callable[[], bool], Callable[[], bool] | None] | None = None
            self._abort = False
            self._closed = threading.Event()
            self._monitor: threading.Thread | None = None

        def prepare(self) -> None:
            return None

        def open(self) -> None:
            self._req_h = self._mk(self.req)
            self._rsp_h = self._mk(self.rsp)
            # THREAD_TERMINATE (0x0001) is the access CancelSynchronousIo needs.
            self._io_thread = self._k32.OpenThread(0x0001, False, self._k32.GetCurrentThreadId())
            self._monitor = threading.Thread(target=self._watch, name="tbf-pipe-monitor", daemon=True)
            self._monitor.start()

        def close(self) -> None:
            self._closed.set()
            for attr in ("_req_h", "_rsp_h"):
                handle = getattr(self, attr)
                setattr(self, attr, None)
                self._drop(handle)
            if self._monitor is not None and self._monitor is not threading.current_thread():
                self._monitor.join(timeout=1.0)
            if self._io_thread:
                self._k32.CloseHandle(self._io_thread)
                self._io_thread = None

        def read_line(self, stop: Callable[[], bool], alive: Callable[[], bool] | None) -> str | None:
            self._cb = (stop, alive)
            handle = self._req_h
            if handle is None or self._abort:
                return None
            if not self._accept(handle) or self._abort:
                return None
            # Spare instance before any read, so the next open does not race Disconnect.
            self._req_h = self._mk(self.req)
            data = b""
            got = wintypes.DWORD()
            while b"\n" not in data:
                ok = self._k32.ReadFile(handle, self._buf, 65536, ctypes.byref(got), None)
                if not ok or got.value == 0 or self._abort:
                    break
                data += self._buf.raw[: got.value]
            self._drop(handle)
            if self._abort or b"\n" not in data:
                return None
            raw = data.split(b"\n", 1)[0]
            return raw.decode("latin-1").rstrip("\r")

        def write_line(self, line: str, stop: Callable[[], bool], alive: Callable[[], bool] | None) -> bool:
            self._cb = (stop, alive)
            handle = self._rsp_h
            if handle is None or self._abort:
                return False
            if stop() or (alive is not None and not alive()):
                return False
            if not self._accept(handle) or self._abort:
                return False
            self._rsp_h = self._mk(self.rsp)
            payload = (line + "\n").encode("latin-1", errors="replace")
            wrote = wintypes.DWORD()
            ok = self._k32.WriteFile(handle, payload, len(payload), ctypes.byref(wrote), None)
            self._k32.FlushFileBuffers(handle)
            self._drop(handle)
            return bool(ok) and wrote.value == len(payload) and not self._abort

        def _mk(self, name: str) -> int:
            # PIPE_ACCESS_DUPLEX=3, PIPE_TYPE_BYTE|PIPE_WAIT=0, PIPE_UNLIMITED_INSTANCES=255
            handle = self._k32.CreateNamedPipeW(name, 3, 0, 255, 65536, 65536, 0, None)
            if handle == _INVALID_HANDLE or not handle:
                err = ctypes.get_last_error()
                raise OSError(err, f"CreateNamedPipeW failed for {name}")
            return handle

        def _accept(self, handle: int) -> bool:
            if self._k32.ConnectNamedPipe(handle, None):
                return True
            # A client that connected between CreateNamedPipe and ConnectNamedPipe
            # (535), or connected, wrote and already closed its end (232).
            return ctypes.get_last_error() in (_ERROR_PIPE_CONNECTED, _ERROR_NO_DATA)

        def _should_abort(self) -> bool:
            cb = self._cb
            if cb is None:
                return False
            stop, alive = cb
            try:
                return bool(stop()) or (alive is not None and not alive())
            except Exception:
                return False

        def _watch(self) -> None:
            while not self._closed.wait(0.05):
                if not self._should_abort():
                    continue
                self._abort = True
                while not self._closed.is_set():
                    if self._io_thread:
                        self._k32.CancelSynchronousIo(self._io_thread)
                    for name in (self.req, self.rsp):
                        # GENERIC_READ|GENERIC_WRITE, OPEN_EXISTING: wakes ConnectNamedPipe.
                        h = self._k32.CreateFileW(name, 0xC0000000, 0, None, 3, 0, None)
                        if h and h != _INVALID_HANDLE:
                            self._k32.CloseHandle(h)
                    self._closed.wait(0.05)
                return

        def _drop(self, handle: int | None) -> None:
            if not handle or handle == _INVALID_HANDLE:
                return
            self._k32.DisconnectNamedPipe(handle)
            self._k32.CloseHandle(handle)


class FileTransport:
    def __init__(self, req: str, rsp: str) -> None:
        self.req = req
        self.rsp = rsp
        self.last_seq: int | None = None
        self._seen = ""
        self._asides: list[str] = []
        # req_reads counts reads that accept a new frame (one per call when the
        # writer publishes a whole newline-terminated line). incomplete_reads
        # counts reads that saw bytes but no terminator yet.
        self.stats: dict[str, int] = {"req_reads": 0, "incomplete_reads": 0}

    def prepare(self) -> None:
        for path in (self.req, self.rsp, self.rsp + ".tmp"):
            _move_aside(path, self._asides)

    def open(self) -> None:
        return None

    def close(self) -> None:
        self.cleanup_asides()

    def cleanup_asides(self) -> None:
        """Remove aside files this transport created in its own work directory."""
        work = os.path.abspath(os.path.dirname(self.req))
        for path in self._asides:
            ap = os.path.abspath(path)
            if os.path.dirname(ap) != work:
                continue
            try:
                os.remove(ap)
            except OSError:
                pass
        self._asides.clear()

    def read_line(self, stop: Callable[[], bool], alive: Callable[[], bool] | None) -> str | None:
        delay = 0.0
        spins = 0
        while True:
            if stop() or (alive is not None and not alive()):
                return None
            line = self._complete_line()
            if line is not None:
                return line
            if spins < 20:
                time.sleep(0)
                spins += 1
                continue
            time.sleep(delay if delay else 50e-6)
            if delay == 0.0:
                delay = 50e-6
            else:
                delay = min(delay * 2, 2e-3)

    def _read_req(self) -> bytes | None:
        try:
            with open(self.req, "rb") as fh:
                return fh.read()
        except (FileNotFoundError, OSError):
            return None

    def _complete_line(self) -> str | None:
        # A frame is the whole file and is complete only when it ends with the
        # newline VHDL writes. One read is enough for a finished frame; an
        # incomplete read is discarded and the next poll reads again.
        data = self._read_req()
        if data is None:
            return None
        if not data.endswith(b"\n"):
            if data:
                self.stats["incomplete_reads"] += 1
            return None
        text = data.decode("latin-1").rstrip("\r\n")
        if not text or text == self._seen:
            return None
        head = text.split(" ", 1)[0]
        try:
            seq = int(head, 10)
        except ValueError:
            self.stats["req_reads"] += 1
            return text
        if seq == self.last_seq:
            return None
        self.stats["req_reads"] += 1
        return text

    def write_line(self, line: str, stop: Callable[[], bool], alive: Callable[[], bool] | None) -> bool:
        tmp = self.rsp + ".tmp"
        payload = (line + "\n").encode("latin-1", errors="replace")
        # Windows: os.replace fails with PermissionError while the simulator has
        # the response file open for its poll. That poll loop is short, so keep
        # trying (1 ms back-off) until stop, simulator exit, or 30 s.
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            if stop() or (alive is not None and not alive()):
                return False
            try:
                with open(tmp, "wb") as fh:
                    fh.write(payload)
                os.replace(tmp, self.rsp)
                return True
            except (PermissionError, OSError):
                time.sleep(0.001)
        raise OSError(f"could not publish {self.rsp}")

    def consume(self, text: str) -> None:
        self._seen = text
        head = text.split(" ", 1)[0]
        try:
            self.last_seq = int(head, 10)
        except ValueError:
            self.last_seq = None


class CosimServer:
    def __init__(
        self,
        registry: Registry | None = None,
        workdir: str = ".",
        mode: str = "auto",
        call_timeout: float | None = 10.0,
        req: str = "tbf_py.req",
        rsp: str = "tbf_py.rsp",
        poll_limit: int = 2_000_000,
        alive: Callable[[], bool] | None = None,
        idle_timeout: float | None = None,
    ) -> None:
        self.registry = registry if registry is not None else default_registry
        self.workdir = workdir
        self.mode = resolve_mode(mode)
        self.call_timeout = call_timeout if call_timeout and call_timeout > 0 else None  # 0/None = no per-call timeout
        self.req_name = req
        self.rsp_name = rsp
        self.poll_limit = poll_limit
        self.alive = alive
        self.idle_timeout = idle_timeout
        self.req_path = req if os.path.isabs(req) else os.path.join(workdir, req)
        self.rsp_path = rsp if os.path.isabs(rsp) else os.path.join(workdir, rsp)
        self.stats = ServerStats()
        self.exit_reason = ""
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._worker = _Worker()
        self._worker_token = 0
        self._expected_seq = 1
        self._crashed: BaseException | None = None
        self._last_rx = time.monotonic()
        if self.mode == "fifo" and os.name == "nt":
            pipes = WinPipeTransport(self.req_path, self.rsp_path)
            self.transport = pipes
            # VHDL file_open uses these strings from tbf_py.cfg (not a workdir join).
            self.req_path = pipes.req
            self.rsp_path = pipes.rsp
            self.req_name = pipes.req
            self.rsp_name = pipes.rsp
        elif self.mode == "fifo":
            self.transport = FifoTransport(self.req_path, self.rsp_path)
        else:
            self.transport = FileTransport(self.req_path, self.rsp_path)

    def prepare(self) -> None:
        os.makedirs(self.workdir, exist_ok=True)
        self.transport.prepare()
        cfg = os.path.join(self.workdir, "tbf_py.cfg")
        body = (
            f"mode={self.mode}\n"
            f"req={self.req_name}\n"
            f"rsp={self.rsp_name}\n"
            f"poll_limit={self.poll_limit}\n"
        )
        with open(cfg, "w", encoding="ascii", newline="\n") as fh:
            fh.write(body)

    def start(self) -> None:
        if self._thread is not None:
            return
        self.prepare()
        self._thread = threading.Thread(target=self._loop, name="tbf-cosim", daemon=True)
        self._thread.start()
        if not self._ready.wait(5.0):
            raise RuntimeError(f"co-sim server failed to start: {self._crashed!r}")

    def request_stop(self) -> None:
        """Ask the loop to leave the wait (safe to call from a handler)."""
        self._stop.set()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    def join(self, timeout: float | None = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    @property
    def stopped_cleanly(self) -> bool:
        return self._stop.is_set() or self.exit_reason in ("bye", "idle", "alive", "stop")

    def _loop(self) -> None:
        try:
            self.transport.open()
            self._ready.set()
            self._last_rx = time.monotonic()
            while not self._wait_done():
                line = self.transport.read_line(self._wait_done, self.alive)
                if line is None:
                    if not self.exit_reason:
                        self.exit_reason = "stop" if self._stop.is_set() else "alive"
                    break
                self._last_rx = time.monotonic()
                self._dispatch(line)
                if self.exit_reason == "bye" or self._stop.is_set():
                    if self._stop.is_set() and self.exit_reason != "bye":
                        self.exit_reason = "stop"
                    break
        except BaseException as exc:
            self._crashed = exc
            self.stats.errors.append(f"server: {type(exc).__name__}: {exc}")
            self.exit_reason = "crash"
        finally:
            if self.exit_reason == "bye" and hasattr(self.transport, "linger"):
                self.transport.linger(self.alive)
            self.transport.close()
            self._ready.set()

    def _wait_done(self) -> bool:
        if self._stop.is_set():
            return True
        if self.alive is not None and not self.alive():
            self.exit_reason = self.exit_reason or "alive"
            return True
        if self.idle_timeout is not None and (time.monotonic() - self._last_rx) >= self.idle_timeout:
            self.exit_reason = self.exit_reason or "idle"
            return True
        return False

    def _dispatch(self, line: str) -> None:
        started = time.perf_counter()
        self.stats.last_request = line
        if isinstance(self.transport, FileTransport):
            self.transport.consume(line)
        reply = self._reply_for(line)
        if reply is None:
            return
        wrote = self.transport.write_line(reply, self._stop.is_set, self.alive)
        self.stats.last_response = reply
        self.stats.server_times.append(time.perf_counter() - started)
        if not wrote and not self.exit_reason:
            self.exit_reason = "stop" if self._stop.is_set() else "alive"

    def _reply_for(self, line: str) -> str | None:
        try:
            seq, op, args = parse_request(line)
        except ProtocolError as exc:
            text = str(exc)
            self.stats.errors.append(text)
            # A broken frame with a leading integer still gets that seq back.
            head = line.split(" ", 1)[0]
            try:
                seq = int(head, 10)
            except ValueError:
                seq = self._expected_seq
            if "bad argument" in text:
                return self._finish(seq, error=text)
            return self._finish(seq, error=text if text.startswith("bad ") else f"bad request: {text}")
        if seq != self._expected_seq:
            self.stats.anomalies.append(f"seq gap: expected {self._expected_seq} got {seq}")
        self._expected_seq = seq + 1
        self.stats.calls += 1
        self.stats.op_counts[op] = self.stats.op_counts.get(op, 0) + 1
        if op == "HELLO":
            return self._hello(seq, args)
        if op == "BYE":
            self.exit_reason = "bye"
            return self._finish(seq, None)
        if op == "PING":
            text = args[0] if len(args) == 1 and isinstance(args[0], str) else " ".join(str(a) for a in args)
            return self._finish(seq, text)
        return self._call(seq, op, args)

    def _hello(self, seq: int, args: list[Any]) -> str:
        if not args or not isinstance(args[0], str) or "/" not in args[0]:
            return self._finish(seq, error="bad HELLO")
        proto = args[0].split("/", 1)[1]
        if proto != "1":
            return self._finish(seq, error=f"protocol mismatch: {args[0]}")
        return self._finish(seq, "tbf_cosim/1")

    def _call(self, seq: int, op: str, args: list[Any]) -> str:
        try:
            fn = self.registry._handlers.get(op.upper())
            if fn is None:
                raise UnknownOp(op)
            numpy = self.registry._numpy.get(op.upper(), False)

            def invoke() -> Any:
                call_args = args
                if numpy:
                    from .registry import _as_numpy

                    call_args = [_as_numpy(a) if isinstance(a, list) else a for a in args]
                token = _current.set(self)
                try:
                    return fn(*call_args)
                finally:
                    _current.reset(token)

        except UnknownOp:
            self.stats.errors.append(f"unknown op {op}")
            return self._finish(seq, error=f"unknown op {op}")

        self._worker_token += 1
        token = self._worker_token
        box = self._worker.submit(invoke, [], token)
        deadline = None if self.call_timeout is None else time.monotonic() + self.call_timeout
        got = None
        timed_out = False
        while True:
            # Wait in short slices so a stop request or a dead simulator
            # abandons a hung handler instead of blocking shutdown.
            try:
                got = box.get(timeout=0.05)
                break
            except queue.Empty:
                pass
            if deadline is not None and time.monotonic() >= deadline:
                timed_out = True
                try:
                    got = box.get_nowait()
                except queue.Empty:
                    got = None
                break
            if self._stop.is_set() or (self.alive is not None and not self.alive()):
                self.stats.anomalies.append("handler abandoned: stop requested or simulator gone")
                self._worker.retire()
                self._worker = _Worker()
                return None
        if got is None and timed_out:
            self._worker.retire()
            self._worker = _Worker()
            seconds = _fmt_seconds(float(self.call_timeout or 0))
            msg = f"call timeout after {seconds} s"
            self.stats.errors.append(msg)
            return self._finish(seq, error=msg)
        got_token, result = got
        if got_token != token:
            self.stats.anomalies.append("discarded late handler result")
            return None
        kind, payload = result
        if kind == "exc":
            msg = _exc_text(payload)
            self.stats.errors.append(msg)
            return self._finish(seq, error=msg)
        try:
            return self._finish(seq, payload)
        except ProtocolError as exc:
            msg = _exc_text(exc)
            self.stats.errors.append(msg)
            return self._finish(seq, error=msg)

    def _finish(self, seq: int, payload: Any = None, error: str | None = None) -> str:
        if error is not None:
            return format_response(seq, error=error[:500])
        return format_response(seq, payload)


def _exc_text(exc: BaseException) -> str:
    text = f"{type(exc).__name__}: {exc}".replace("\r", " ").replace("\n", " ")
    return text[:500]


def serve_forever(
    workdir: str = ".",
    mode: str = "auto",
    handlers: list[str] | None = None,
    call_timeout: float | None = 10.0,
    idle_timeout: float | None = None,
    poll_limit: int = 2_000_000,
) -> str:
    """Run until BYE or ``idle_timeout`` seconds without a request. Returns the reason."""
    from .registry import Registry, load_handlers

    reg = Registry()
    for path in handlers or []:
        load_handlers(path, reg)
    server = CosimServer(
        reg,
        workdir=workdir,
        mode=mode,
        call_timeout=call_timeout,
        poll_limit=poll_limit,
        idle_timeout=idle_timeout,
    )
    server.start()
    while server._thread is not None and server._thread.is_alive():
        server.join(timeout=0.2)
    return server.exit_reason or "stop"
